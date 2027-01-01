"""제작 건 등록과 작업지시 확정 API (PRC-01).

- 제작 건은 확정된 수주(엑셀로 올린 sales_orders)에서 만든다. 수주 1건(수주번호) = 제작 1건 [가정].
  수주번호가 같은 라인이 여러 개면 한 제작 건으로 묶는다(제품 이름은 첫 라인 품목,
  납기는 가장 이른 납기).
- 수주 확정 시각은 등록할 때 받는다(수주 자료에는 수주일자만 있고 시각이 없다.
  추측해서 채우지 않는다).
- 작업지시 확정 = 작업지시 확정 시각을 기록하는 것. 제조 리드타임의 시작 시각이다.
  작업지시번호를 비우면 서버가 부여한다(`<접두어>-<확정일 YYMMDD>-<순번>`, 접두어는 설정값).
  이미 확정한 건을 다시 보내면 시각을 고친다(전·후를 감사 로그에 남긴다). 번호는 바꾸지 않는다.
- 삭제 API는 없다. 금액은 다루지 않는다.
권한: PRC 읽기 / 쓰기(생산·품질, 관리자).
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import false, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.already import AlreadyExists
from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import profile_for, worded
from app.config import Settings, get_settings
from app.db import get_db
from app.models import Customer, Item, ProductionOrder, SalesOrder
from app.numbering import next_day_number
from app.permissions import require_permission
from app.trace import local_date

router = APIRouter(prefix="/prc", tags=["prc"])

CANDIDATE_LIMIT = 50
NUMBER_TRIES = 5

Reader = Annotated[CurrentUser, Depends(require_permission("PRC", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("PRC", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

No = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50, pattern=r"^[^\s]+$")
]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Remarks = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
# 수량: 0보다 큰 수. 자릿수·단위는 아직 정하지 않았다(업무 요구사항 확정 뒤)
Quantity = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]

SALES_ORDER_NOT_FOUND_DETAIL = "확정된 수주에 없는 수주번호입니다."
# {production_order}는 회사별 말로 채운다(app.company.worded)
ALREADY_EXISTS_DETAIL = "이 수주번호의 {production_order}이 이미 있습니다."
SEQ_FAILED_DETAIL = "순번을 부여하지 못했습니다. 다시 시도해 주세요."
ORDER_NOT_FOUND_DETAIL = "{production_order}을 찾을 수 없습니다."
FUTURE_DETAIL = "지금보다 뒤의 시각은 넣을 수 없습니다."
BEFORE_ORDER_DETAIL = "작업지시 확정 시각은 수주 확정 시각보다 앞설 수 없습니다."
DUPLICATE_WORK_ORDER_DETAIL = "이미 쓰고 있는 작업지시번호입니다."
NUMBER_FAILED_DETAIL = "작업지시번호를 부여하지 못했습니다. 다시 시도해 주세요."


class OrderCandidate(BaseModel):
    """아직 제작 건이 없는 수주(수주번호 단위)."""

    order_no: str
    order_date: date
    customer_name: str
    line_count: int
    # 첫 라인의 품목 이름(제품 이름 기본값)
    first_item_name: str
    # 라인들의 납기 가운데 가장 이른 날. 납기가 하나도 없으면 null
    due_date: date | None
    data_source: str


class OrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_no: No
    order_confirmed_at: AwareDatetime
    # 비우면 첫 라인의 품목 이름(라인이 여럿이면 " 외 n건")
    product_name: Name | None = None
    remarks: Remarks | None = None
    # 이 건으로 만들 수량(없으면 비운다). 수주 1건에 여러 건을 만드는 회사가 쓴다
    planned_quantity: Quantity | None = None
    # 이 수주에 만든 건이 이미 있어도 하나 더 만든다(사람이 확인하고 고른 것)
    again: bool = False


class WorkOrderConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmed_at: AwareDatetime
    work_order_no: No | None = None


class OrderOut(BaseModel):
    id: int
    order_no: str
    # 그 수주 안의 순번(1부터). 수주 1건에 1건만 만드는 회사는 늘 1이다
    work_order_seq: int
    planned_quantity: Decimal | None
    customer_name: str
    product_name: str
    drawing_no: str | None
    quote_no: str | None
    order_confirmed_at: datetime | None
    due_date: date | None
    work_order_no: str | None
    work_order_confirmed_at: datetime | None
    remarks: str | None
    data_source: str


def _out(db: Session, order: ProductionOrder) -> OrderOut:
    customer_name = db.scalar(
        select(Customer.customer_name).where(Customer.id == order.customer_id)
    )
    return OrderOut(
        id=order.id,
        order_no=order.order_no,
        work_order_seq=order.work_order_seq,
        planned_quantity=order.planned_quantity,
        customer_name=customer_name or "",
        product_name=order.product_name,
        drawing_no=order.drawing_no,
        quote_no=order.quote_no,
        order_confirmed_at=order.order_confirmed_at,
        due_date=order.due_date,
        work_order_no=order.work_order_no,
        work_order_confirmed_at=order.work_order_confirmed_at,
        remarks=order.remarks,
        data_source=order.data_source,
    )


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(UTC).isoformat()


def _snapshot(order: ProductionOrder) -> dict[str, Any]:
    snapshot: dict[str, Any] = {
        "id": order.id,
        "order_no": order.order_no,
        "customer_id": order.customer_id,
        "product_name": order.product_name,
        "order_confirmed_at": _iso(order.order_confirmed_at),
        "due_date": None if order.due_date is None else order.due_date.isoformat(),
        "work_order_no": order.work_order_no,
        "work_order_confirmed_at": _iso(order.work_order_confirmed_at),
    }
    # 순번·수량은 쓰는 경우에만 남긴다(수주 1건 = 1건인 회사의 기록 모양은 그대로)
    if order.work_order_seq != 1:
        snapshot["work_order_seq"] = order.work_order_seq
    if order.planned_quantity is not None:
        snapshot["planned_quantity"] = str(order.planned_quantity)
    return snapshot


@router.get("/order-candidates")
def list_order_candidates(
    _: Reader,
    db: Db,
    settings: AppSettings,
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> list[OrderCandidate]:
    """제작 건을 만들 수 있는 수주(최근 수주일자 먼저, 최대 50건). q는 수주번호·고객사의 일부.

    수주 1건에 1건만 만드는 회사는 아직 만들지 않은 수주만, 여러 건을 만드는 회사는 모든 수주를
    준다.
    """
    existing = select(ProductionOrder.order_no)
    if profile_for(settings).work_orders_per_order == "many":
        existing = existing.where(false())
    first_line = func.min(SalesOrder.line_no)
    statement = (
        select(
            SalesOrder.order_no,
            func.min(SalesOrder.order_date).label("order_date"),
            func.min(Customer.customer_name).label("customer_name"),
            func.count().label("line_count"),
            first_line.label("first_line"),
            func.min(SalesOrder.due_date).label("due_date"),
            func.min(SalesOrder.data_source).label("data_source"),
        )
        .join(Customer, Customer.id == SalesOrder.customer_id)
        .where(SalesOrder.order_no.not_in(existing))
        .group_by(SalesOrder.order_no)
    )
    if q and q.strip():
        like = f"%{q.strip()}%"
        statement = statement.where(
            or_(SalesOrder.order_no.ilike(like), Customer.customer_name.ilike(like))
        )
    rows = db.execute(
        statement.order_by(func.min(SalesOrder.order_date).desc(), SalesOrder.order_no).limit(
            CANDIDATE_LIMIT
        )
    ).all()
    result = []
    for row in rows:
        item_name = db.scalar(
            select(Item.item_name)
            .join(SalesOrder, SalesOrder.item_id == Item.id)
            .where(SalesOrder.order_no == row.order_no, SalesOrder.line_no == row.first_line)
        )
        result.append(
            OrderCandidate(
                order_no=row.order_no,
                order_date=row.order_date,
                customer_name=row.customer_name,
                line_count=row.line_count,
                first_item_name=item_name or "",
                due_date=row.due_date,
                data_source=row.data_source,
            )
        )
    return result


@router.post("/orders", status_code=status.HTTP_201_CREATED)
def create_order(
    body: OrderCreate, request: Request, current: Writer, db: Db, settings: AppSettings
) -> OrderOut:
    if body.order_confirmed_at > datetime.now(UTC):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, FUTURE_DETAIL)
    lines = db.execute(
        select(SalesOrder, Item.item_name)
        .join(Item, Item.id == SalesOrder.item_id)
        .where(SalesOrder.order_no == body.order_no)
        .order_by(SalesOrder.line_no)
        # 두 번 눌러도 아래의 "이미 있는가"를 차례로 보게 한다
        .with_for_update(of=SalesOrder)
    ).all()
    if not lines:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, SALES_ORDER_NOT_FOUND_DETAIL)
    first, first_item = lines[0]
    default_name = first_item if len(lines) == 1 else f"{first_item} 외 {len(lines) - 1}건"
    due_dates = [line.due_date for line, _name in lines if line.due_date is not None]
    many = profile_for(settings).work_orders_per_order == "many"
    if many and not body.again:
        made = db.scalars(
            select(ProductionOrder)
            .where(ProductionOrder.order_no == body.order_no)
            .order_by(ProductionOrder.work_order_seq)
        ).all()
        if made:
            label = made[0].work_order_no or f"{made[0].order_no}-{made[0].work_order_seq}"
            more = f" 외 {len(made) - 1}건" if len(made) > 1 else ""
            raise AlreadyExists(
                f"{worded(settings, ALREADY_EXISTS_DETAIL)} ({label}{more})", made[0].id, label
            )
    order: ProductionOrder | None = None
    # 수주 1건 = 1건인 회사: 순번은 늘 1이고, 이미 있으면 고유 조건에 걸려 409.
    # 여러 건을 만드는 회사: 그 수주의 다음 순번. 동시에 등록해 순번이 겹치면 다시 고른다.
    for _attempt in range(NUMBER_TRIES if many else 1):
        seq = 1
        if many:
            last = db.scalar(
                select(func.max(ProductionOrder.work_order_seq)).where(
                    ProductionOrder.order_no == body.order_no
                )
            )
            seq = (last or 0) + 1
        candidate = ProductionOrder(
            order_no=body.order_no,
            work_order_seq=seq,
            planned_quantity=body.planned_quantity,
            customer_id=first.customer_id,
            product_name=body.product_name or default_name[:200],
            drawing_no=next((line.drawing_no for line, _n in lines if line.drawing_no), None),
            quote_no=next((line.quote_no for line, _n in lines if line.quote_no), None),
            order_confirmed_at=body.order_confirmed_at,
            due_date=min(due_dates) if due_dates else None,
            remarks=body.remarks or None,
            data_source=settings.data_kind,
        )
        try:
            with db.begin_nested():
                db.add(candidate)
                db.flush()
        except IntegrityError:
            continue
        order = candidate
        break
    if order is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            SEQ_FAILED_DETAIL if many else worded(settings, ALREADY_EXISTS_DETAIL),
        )
    record_audit(
        db,
        AuditContext.from_request(request),
        action="production_order.created",
        target_type="production_order",
        target_id=order.id,
        actor_user_id=current.user.id,
        after=_snapshot(order),
    )
    db.commit()
    return _out(db, order)


@router.post("/orders/{order_id}/work-order")
def confirm_work_order(
    order_id: int,
    body: WorkOrderConfirm,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> OrderOut:
    order = db.scalars(
        select(ProductionOrder).where(ProductionOrder.id == order_id).with_for_update()
    ).one_or_none()
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, worded(settings, ORDER_NOT_FOUND_DETAIL))
    if body.confirmed_at > datetime.now(UTC):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, FUTURE_DETAIL)
    if order.order_confirmed_at is not None and body.confirmed_at < order.order_confirmed_at:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, BEFORE_ORDER_DETAIL)
    before = _snapshot(order)
    order.work_order_confirmed_at = body.confirmed_at
    if order.work_order_no is None:
        day: date = db.scalar(select(local_date(body.confirmed_at)))  # type: ignore[assignment]
        saved = False
        for attempt in range(1 if body.work_order_no else NUMBER_TRIES):
            order.work_order_no = body.work_order_no or next_day_number(
                db, ProductionOrder.work_order_no, settings.work_order_prefix, day, attempt
            )
            try:
                with db.begin_nested():
                    db.flush()
            except IntegrityError:
                if body.work_order_no:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT, DUPLICATE_WORK_ORDER_DETAIL
                    ) from None
                continue
            saved = True
            break
        if not saved:
            raise HTTPException(status.HTTP_409_CONFLICT, NUMBER_FAILED_DETAIL)
    if _snapshot(order) == before:
        db.rollback()
        return _out(db, order)
    order.updated_at = func.now()
    db.flush()
    db.refresh(order)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="production_order.work_order_confirmed",
        target_type="production_order",
        target_id=order.id,
        actor_user_id=current.user.id,
        before=before,
        after=_snapshot(order),
    )
    db.commit()
    return _out(db, order)
