"""공정실적관리 API (PRC-01): 제작 건의 공정별 시작·종료 시각을 손으로 등록하고 조회한다.

- 공정 목록·이름·외주 여부는 회사 프로필의 표준 공정에서 받는다. 표에는 공정 코드만 있다.
- 제작 건 × 공정마다 실적 1줄(시작·종료 시각, 외주처, 비고). 같은 공정을 다시 저장하면 덮어쓴다.
- 종료 시각만 넣을 수 없고, 종료는 시작보다 앞설 수 없고, 지금보다 뒤의 시각은 넣을 수 없다.
- 소요 시간은 시작·종료가 모두 있을 때만 돌려준다(없으면 null, 0으로 치지 않는다).
- 제작 건 상태: 마지막 공정(회사 프로필의 포장 공정, 없으면 표준 공정의 마지막)의 종료 시각이
  있거나 출하가 모두 나갔으면 "완료", 실적이 없으면 "시작 전", 그 밖은 "진행 중".
  첫 화면의 "납기 지남"도 같은 기준을 쓴다(app.trace.order_finished).
- 제작 건 자체(수주번호, 작업지시 확정 시각)는 이 화면에서 만들거나 고치지 않는다. 삭제 API는 없다.
권한: PRC 읽기 / 쓰기. 금액은 다루지 않는다.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import CompanyProfile, final_process_code, profile_for, worded
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.list_summary import focus_conditions
from app.models import Customer, ProcessResult, ProductionOrder
from app.permissions import require_permission
from app.process_routes import NOT_IN_ROUTE, processes_for_order, processes_of, spec_shapes
from app.trace import order_finished

router = APIRouter(prefix="/prc", tags=["prc"])

MAX_PAGE_SIZE = 200

Reader = Annotated[CurrentUser, Depends(require_permission("PRC", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("PRC", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

Remarks = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
ProcessCode = Annotated[str, StringConstraints(min_length=1, max_length=50, pattern=r"^[^\s/]+$")]
State = Literal["not_started", "in_progress", "completed"]

# {production_order}는 회사별 말로 채운다(app.company.worded)
ORDER_NOT_FOUND_DETAIL = "{production_order}을 찾을 수 없습니다."
UNKNOWN_PROCESS_DETAIL = "이 회사의 공정 목록에 없는 공정 코드입니다."
END_WITHOUT_START_DETAIL = "시작 시각 없이 종료 시각만 넣을 수 없습니다."
TIME_ORDER_DETAIL = "종료 시각은 시작 시각보다 앞설 수 없습니다."
FUTURE_DETAIL = "지금보다 뒤의 시각은 넣을 수 없습니다."
EMPTY_DETAIL = "시작 시각을 넣으세요."
VENDOR_NOT_FOUND_DETAIL = "외주처를 찾을 수 없거나 사용 중지된 거래처입니다."


class ProcessSave(BaseModel):
    """공정 실적 1줄 전체를 저장한다(보내지 않은 값은 비운다)."""

    model_config = ConfigDict(extra="forbid")

    started_at: AwareDatetime | None = None
    ended_at: AwareDatetime | None = None
    vendor_id: int | None = None
    remarks: Remarks | None = None


class ProcessOut(BaseModel):
    process_code: str
    process_name: str
    is_outsourced: bool
    # 이 공정의 실적 줄이 있는가
    recorded: bool
    started_at: datetime | None
    ended_at: datetime | None
    # 시작·종료가 모두 있을 때만(초). 없으면 null
    duration_seconds: int | None
    vendor_id: int | None
    vendor_name: str | None
    remarks: str | None


class OrderProgress(BaseModel):
    id: int
    order_no: str
    work_order_no: str | None
    work_order_confirmed_at: datetime | None
    product_name: str
    customer_name: str
    due_date: date | None
    state: State
    # 종료 시각이 있는 공정 수 / 이 회사의 표준 공정 수
    done_count: int
    process_count: int
    # 시작했고 아직 끝나지 않은 공정(여럿이면 공정 순서상 마지막). 없으면 null
    current_process_name: str | None
    # 이 건으로 만들 수량(없으면 null)
    planned_quantity: Decimal | None
    data_source: str


class OrderProgressPage(BaseModel):
    data_kind: DataKind
    items: list[OrderProgress]
    total: int
    page: int
    page_size: int


class OrderProcesses(BaseModel):
    data_kind: DataKind
    order: OrderProgress
    processes: list[ProcessOut]


class VendorOut(BaseModel):
    id: int
    code: str
    name: str


def _names(profile: CompanyProfile) -> dict[str, str]:
    return {p.code: p.name for p in profile.standard_processes}


def _progress(
    order: ProductionOrder,
    customer_name: str,
    rows: list[ProcessResult],
    profile: CompanyProfile,
    finished: bool,
    shape: str | None = None,
) -> OrderProgress:
    names = _names(profile)
    position = {p.code: i for i, p in enumerate(profile.standard_processes)}
    running = sorted(
        (r for r in rows if r.started_at is not None and r.ended_at is None),
        key=lambda r: position.get(r.process_code, len(position)),
    )
    state: State = "in_progress"
    if finished:
        state = "completed"
    elif not rows:
        state = "not_started"
    return OrderProgress(
        id=order.id,
        order_no=order.order_no,
        work_order_no=order.work_order_no,
        work_order_confirmed_at=order.work_order_confirmed_at,
        product_name=order.product_name,
        customer_name=customer_name,
        due_date=order.due_date,
        state=state,
        done_count=sum(1 for r in rows if r.ended_at is not None),
        process_count=len(processes_of(profile, order.product_name, shape)),
        current_process_name=(
            names.get(running[-1].process_code, running[-1].process_code) if running else None
        ),
        planned_quantity=order.planned_quantity,
        data_source=order.data_source,
    )


def _process_out(
    code: str, profile: CompanyProfile, row: ProcessResult | None, vendors: dict[int, str]
) -> ProcessOut:
    standard = next((p for p in profile.standard_processes if p.code == code), None)
    duration = None
    if row is not None and row.started_at is not None and row.ended_at is not None:
        duration = int((row.ended_at - row.started_at).total_seconds())
    return ProcessOut(
        process_code=code,
        process_name=standard.name if standard else code,
        is_outsourced=row.is_outsourced if row else bool(standard and standard.outsourced),
        recorded=row is not None,
        started_at=row.started_at if row else None,
        ended_at=row.ended_at if row else None,
        duration_seconds=duration,
        vendor_id=row.vendor_id if row else None,
        vendor_name=vendors.get(row.vendor_id) if row and row.vendor_id else None,
        remarks=row.remarks if row else None,
    )


def order_processes(db: Session, order: ProductionOrder, settings: Settings) -> OrderProcesses:
    profile = profile_for(settings)
    rows = list(
        db.scalars(select(ProcessResult).where(ProcessResult.production_order_id == order.id))
    )
    by_code = {r.process_code: r for r in rows}
    vendor_ids = {r.vendor_id for r in rows if r.vendor_id}
    vendors: dict[int, str] = {}
    if vendor_ids:
        vendors = {
            vendor_id: name
            for vendor_id, name in db.execute(
                select(Customer.id, Customer.customer_name).where(Customer.id.in_(vendor_ids))
            )
        }
    shape = spec_shapes(db, [order]).get(order.spec_id or 0)
    codes = [p.code for p in processes_of(profile, order.product_name, shape)]
    # 이 제품의 순서나 표준 공정에 없는 코드로 들어온 실적도 숨기지 않는다(목록 끝에)
    codes += sorted(code for code in by_code if code not in set(codes))
    customer_name = db.scalar(
        select(Customer.customer_name).where(Customer.id == order.customer_id)
    )
    finished = db.scalar(
        select(order_finished(final_process_code(profile))).where(ProductionOrder.id == order.id)
    )
    return OrderProcesses(
        data_kind=settings.data_kind,
        order=_progress(order, customer_name or "", rows, profile, bool(finished), shape),
        processes=[_process_out(code, profile, by_code.get(code), vendors) for code in codes],
    )


def _snapshot(row: ProcessResult) -> dict[str, Any]:
    def text(value: datetime | None) -> str | None:
        return None if value is None else value.astimezone(UTC).isoformat()

    return {
        "production_order_id": row.production_order_id,
        "process_code": row.process_code,
        "started_at": text(row.started_at),
        "ended_at": text(row.ended_at),
        "is_outsourced": row.is_outsourced,
        "vendor_id": row.vendor_id,
        "remarks": row.remarks,
    }


@router.get("/vendors")
def list_vendors(_: Reader, db: Db) -> list[VendorOut]:
    """외주처 선택 목록(사용 중인 거래처)."""
    rows = db.execute(
        select(Customer.id, Customer.customer_code, Customer.customer_name)
        .where(Customer.is_active.is_(True))
        .order_by(Customer.customer_code)
    ).all()
    return [VendorOut(id=r.id, code=r.customer_code, name=r.customer_name) for r in rows]


@router.get("/orders")
def list_orders(
    _: Reader,
    db: Db,
    settings: AppSettings,
    q: Annotated[str | None, Query(max_length=100)] = None,
    state: Annotated[Literal["all", "not_started", "in_progress", "completed"], Query()] = "all",
    focus: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> OrderProgressPage:
    """제작 건 목록과 공정 진행(최근 수주번호 먼저). q는 수주·작업지시번호·제품·고객사의 일부.

    focus는 화면 위 요약의 칸(app/list_summary.py)이다.
    """
    profile = profile_for(settings)
    conditions = focus_conditions("orders", focus, db, settings)
    if q and q.strip():
        like = f"%{q.strip()}%"
        conditions.append(
            or_(
                ProductionOrder.order_no.ilike(like),
                ProductionOrder.work_order_no.ilike(like),
                ProductionOrder.product_name.ilike(like),
                Customer.customer_name.ilike(like),
            )
        )
    any_row = exists().where(ProcessResult.production_order_id == ProductionOrder.id)
    finished = order_finished(final_process_code(profile))
    if state == "not_started":
        conditions.extend([~any_row, ~finished])
    elif state == "completed":
        conditions.append(finished)
    elif state == "in_progress":
        conditions.extend([any_row, ~finished])
    base = (
        select(ProductionOrder, Customer.customer_name, finished.label("is_finished"))
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .where(*conditions)
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    found = db.execute(
        base.order_by(ProductionOrder.order_no.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    rows: dict[int, list[ProcessResult]] = {order.id: [] for order, _name, _done in found}
    if rows:
        for row in db.scalars(
            select(ProcessResult).where(ProcessResult.production_order_id.in_(rows))
        ):
            rows[row.production_order_id].append(row)
    shapes = spec_shapes(db, [order for order, _name, _done in found])
    return OrderProgressPage(
        data_kind=settings.data_kind,
        items=[
            _progress(
                order, name, rows[order.id], profile, bool(done), shapes.get(order.spec_id or 0)
            )
            for order, name, done in found
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/orders/{order_id}")
def get_order(order_id: int, _: Reader, db: Db, settings: AppSettings) -> OrderProcesses:
    order = db.get(ProductionOrder, order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, worded(settings, ORDER_NOT_FOUND_DETAIL))
    return order_processes(db, order, settings)


@router.put("/orders/{order_id}/processes/{process_code}")
def save_process(
    order_id: int,
    process_code: ProcessCode,
    body: ProcessSave,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> OrderProcesses:
    profile = profile_for(settings)
    order = db.scalars(
        select(ProductionOrder).where(ProductionOrder.id == order_id).with_for_update()
    ).one_or_none()
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, worded(settings, ORDER_NOT_FOUND_DETAIL))
    standard = next((p for p in profile.standard_processes if p.code == process_code), None)
    if profile.standard_processes and standard is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, UNKNOWN_PROCESS_DETAIL)
    if body.ended_at is not None and body.started_at is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, END_WITHOUT_START_DETAIL)
    if body.started_at and body.ended_at and body.ended_at < body.started_at:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, TIME_ORDER_DETAIL)
    now = datetime.now(UTC)
    if any(value is not None and value > now for value in (body.started_at, body.ended_at)):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, FUTURE_DETAIL)
    if body.vendor_id is not None:
        vendor = db.scalar(
            select(Customer.id).where(Customer.id == body.vendor_id, Customer.is_active.is_(True))
        )
        if vendor is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, VENDOR_NOT_FOUND_DETAIL)
    row = db.scalars(
        select(ProcessResult).where(
            ProcessResult.production_order_id == order.id,
            ProcessResult.process_code == process_code,
        )
    ).one_or_none()
    before = None if row is None else _snapshot(row)
    if row is None:
        # 이미 적힌 실적은 고칠 수 있고, 거치지 않는 공정의 새 실적만 막는다
        if standard and standard not in processes_for_order(db, profile, order):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, NOT_IN_ROUTE)
        if body.started_at is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, EMPTY_DETAIL)
        row = ProcessResult(
            production_order_id=order.id,
            process_code=process_code,
            is_outsourced=bool(standard and standard.outsourced),
        )
        db.add(row)
    row.started_at = body.started_at
    row.ended_at = body.ended_at
    row.vendor_id = body.vendor_id
    row.remarks = body.remarks or None
    if before is not None and _snapshot(row) == before:
        db.rollback()
        return order_processes(db, order, settings)
    row.updated_by = current.user.id
    row.updated_at = func.now()
    db.flush()
    db.refresh(row)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="process_result.saved",
        target_type="process_result",
        target_id=row.id,
        actor_user_id=current.user.id,
        before=before,
        after=_snapshot(row),
    )
    db.commit()
    return order_processes(db, order, settings)
