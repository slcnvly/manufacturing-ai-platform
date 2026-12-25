"""입고관리 API (INB-01): 원자재 입고 등록·수정·조회, 원자재 LOT 부여.

- 입고 1건 = 원자재 LOT 1개. LOT 번호를 비우면 서버가 부여한다(`<접두어>-<입고일 YYMMDD>-<순번>`,
  접두어는 설정 material_lot_prefix [가정: 실제 LOT 번호 체계 확인 전]).
- 단가는 can_view_prices 역할만 보고 입력할 수 있다. 권한이 없으면 응답에서 뺀다
  (null + price_visible=false).
- 삭제 API는 없다(추적이 끊기지 않게). 잘못 넣은 값은 수정한다.
권한: INB 읽기 / 쓰기.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.list_summary import focus_conditions
from app.models import Customer, InboundPlan, Inspection, MaterialLot, MaterialUsage
from app.numbering import next_day_number
from app.permissions import can_view_prices, require_permission
from app.trace import local_date

router = APIRouter(prefix="/inb", tags=["inb"])

MAX_PAGE_SIZE = 200
LOT_NUMBER_TRIES = 5

Reader = Annotated[CurrentUser, Depends(require_permission("INB", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("INB", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

LotNo = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50, pattern=r"^[^\s]+$")
]
Text100 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Text200 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Remarks = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Weight = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=3)]
Price = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]

DUPLICATE_LOT_DETAIL = "이미 등록된 원자재 LOT 번호입니다."
LOT_NOT_FOUND_DETAIL = "입고(원자재 LOT)를 찾을 수 없습니다."
SUPPLIER_NOT_FOUND_DETAIL = "공급처를 찾을 수 없거나 사용 중지된 거래처입니다."
PRICE_FORBIDDEN_DETAIL = "단가를 입력할 권한이 없습니다."
LOT_NUMBER_FAILED_DETAIL = "LOT 번호를 부여하지 못했습니다. 다시 시도해 주세요."
PLAN_NOT_FOUND_DETAIL = "입고 예정을 찾을 수 없습니다."
PLAN_RECEIVED_DETAIL = "이미 입고를 등록한 입고 예정입니다."


class LotCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lot_no: LotNo | None = None
    received_on: date
    supplier_id: int
    material_grade: Text100
    spec: Text200
    weight_kg: Weight
    unit_price: Price | None = None
    mill_cert_no: Text100 | None = None
    heat_no: Text100 | None = None
    remarks: Remarks | None = None
    # 입고 예정의 줄에서 등록할 때 그 예정의 id. 등록되면 그 예정은 "들어올 것"에서 빠진다
    inbound_plan_id: int | None = None


class LotUpdate(BaseModel):
    """보낸 항목만 바꾼다. LOT 번호는 바꾸지 않는다(추적 키)."""

    model_config = ConfigDict(extra="forbid")

    received_on: date | None = None
    supplier_id: int | None = None
    material_grade: Text100 | None = None
    spec: Text200 | None = None
    weight_kg: Weight | None = None
    unit_price: Price | None = None
    mill_cert_no: Text100 | None = None
    heat_no: Text100 | None = None
    remarks: Remarks | None = None


class LotOut(BaseModel):
    id: int
    lot_no: str
    received_on: date
    supplier_id: int
    supplier_name: str
    material_grade: str
    spec: str
    weight_kg: Decimal
    unit_price: Decimal | None
    mill_cert_no: str | None
    heat_no: str | None
    remarks: str | None
    # 이 LOT의 가장 최근 검사 결과(pass / fail). 검사 기록이 없으면 null
    latest_inspection: str | None
    used_order_count: int
    data_source: str
    created_at: datetime
    updated_at: datetime


class LotPage(BaseModel):
    data_kind: DataKind
    # 단가를 볼 수 있는 역할인가(아니면 unit_price는 항상 null)
    price_visible: bool
    items: list[LotOut]
    total: int
    page: int
    page_size: int


class SupplierOut(BaseModel):
    id: int
    code: str
    name: str


class PlanOut(BaseModel):
    id: int
    plan_no: str
    expected_on: date
    supplier_id: int
    supplier_name: str
    material_grade: str
    spec: str
    weight_kg: Decimal
    remarks: str | None
    data_source: str


class PlanList(BaseModel):
    data_kind: DataKind
    today: date
    items: list[PlanOut]


def _snapshot(lot: MaterialLot) -> dict[str, Any]:
    return {
        "id": lot.id,
        "lot_no": lot.lot_no,
        "received_on": lot.received_on.isoformat(),
        "supplier_id": lot.supplier_id,
        "material_grade": lot.material_grade,
        "spec": lot.spec,
        "weight_kg": str(lot.weight_kg),
        "unit_price": None if lot.unit_price is None else str(lot.unit_price),
        "mill_cert_no": lot.mill_cert_no,
        "heat_no": lot.heat_no,
        "remarks": lot.remarks,
    }


def lot_out(db: Session, lot: MaterialLot, price_visible: bool) -> LotOut:
    supplier_name = db.scalar(select(Customer.customer_name).where(Customer.id == lot.supplier_id))
    latest = db.scalar(
        select(Inspection.result)
        .where(Inspection.material_lot_id == lot.id)
        .order_by(Inspection.inspected_at.desc(), Inspection.id.desc())
        .limit(1)
    )
    used = db.scalar(
        select(func.count())
        .select_from(MaterialUsage)
        .where(MaterialUsage.material_lot_id == lot.id)
    )
    return LotOut(
        id=lot.id,
        lot_no=lot.lot_no,
        received_on=lot.received_on,
        supplier_id=lot.supplier_id,
        supplier_name=supplier_name or "",
        material_grade=lot.material_grade,
        spec=lot.spec,
        weight_kg=lot.weight_kg,
        unit_price=lot.unit_price if price_visible else None,
        mill_cert_no=lot.mill_cert_no,
        heat_no=lot.heat_no,
        remarks=lot.remarks,
        latest_inspection=latest,
        used_order_count=used or 0,
        data_source=lot.data_source,
        created_at=lot.created_at,
        updated_at=lot.updated_at,
    )


def _check_supplier(db: Session, supplier_id: int) -> None:
    found = db.scalar(
        select(Customer.id).where(Customer.id == supplier_id, Customer.is_active.is_(True))
    )
    if found is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, SUPPLIER_NOT_FOUND_DETAIL)


def next_lot_no(db: Session, prefix: str, received_on: date, attempt: int = 0) -> str:
    """`<접두어>-<YYMMDD>-<순번 3자리>`. 그날 번호 가운데 가장 큰 순번 + 1."""
    return next_day_number(db, MaterialLot.lot_no, prefix, received_on, attempt)


@router.get("/suppliers")
def list_suppliers(_: Reader, db: Db) -> list[SupplierOut]:
    """입고 등록 화면의 공급처 선택 목록(사용 중인 거래처)."""
    rows = db.execute(
        select(Customer.id, Customer.customer_code, Customer.customer_name)
        .where(Customer.is_active.is_(True))
        .order_by(Customer.customer_code)
    ).all()
    return [SupplierOut(id=r.id, code=r.customer_code, name=r.customer_name) for r in rows]


@router.get("/material-lots")
def list_lots(
    current: Reader,
    db: Db,
    settings: AppSettings,
    q: Annotated[str | None, Query(max_length=100)] = None,
    focus: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> LotPage:
    """입고 목록(최근 입고일 먼저). q는 LOT 번호·재질·규격·공급처 이름의 일부.

    focus는 화면 위 요약의 칸(app/list_summary.py)이다.
    """
    conditions = focus_conditions("lots", focus, db, settings)
    if q and q.strip():
        like = f"%{q.strip()}%"
        conditions.append(
            or_(
                MaterialLot.lot_no.ilike(like),
                MaterialLot.material_grade.ilike(like),
                MaterialLot.spec.ilike(like),
                Customer.customer_name.ilike(like),
            )
        )
    base = select(MaterialLot).join(Customer, Customer.id == MaterialLot.supplier_id)
    total = db.scalar(select(func.count()).select_from(base.where(*conditions).subquery())) or 0
    lots = db.scalars(
        base.where(*conditions)
        .order_by(MaterialLot.received_on.desc(), MaterialLot.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    visible = can_view_prices(current.user.role)
    return LotPage(
        data_kind=settings.data_kind,
        price_visible=visible,
        items=[lot_out(db, lot, visible) for lot in lots],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/inbound-plans")
def list_inbound_plans(
    _: Reader,
    db: Db,
    settings: AppSettings,
    days_ahead: Annotated[int, Query(ge=0, le=60)] = 0,
) -> PlanList:
    """아직 들어오지 않은 입고 예정(INB-01). 오늘부터 days_ahead일 뒤까지와, 지났는데 안 들어온 것.

    예정일이 이른 순서다(지난 것이 맨 위). 입고를 등록한 예정은 나오지 않는다. 단가는 없다.
    """
    today: date = db.scalar(select(local_date(func.now())))  # type: ignore[assignment]
    rows = db.execute(
        select(InboundPlan, Customer.customer_name)
        .join(Customer, Customer.id == InboundPlan.supplier_id)
        .where(
            InboundPlan.material_lot_id.is_(None),
            InboundPlan.expected_on <= today + timedelta(days=days_ahead),
            InboundPlan.data_source == settings.data_kind,
        )
        .order_by(InboundPlan.expected_on, InboundPlan.id)
        .limit(MAX_PAGE_SIZE)
    ).all()
    return PlanList(
        data_kind=settings.data_kind,
        today=today,
        items=[
            PlanOut(
                id=plan.id,
                plan_no=plan.plan_no,
                expected_on=plan.expected_on,
                supplier_id=plan.supplier_id,
                supplier_name=name,
                material_grade=plan.material_grade,
                spec=plan.spec,
                weight_kg=plan.weight_kg,
                remarks=plan.remarks,
                data_source=plan.data_source,
            )
            for plan, name in rows
        ],
    )


@router.post("/material-lots", status_code=status.HTTP_201_CREATED)
def create_lot(
    body: LotCreate, request: Request, current: Writer, db: Db, settings: AppSettings
) -> LotOut:
    visible = can_view_prices(current.user.role)
    if body.unit_price is not None and not visible:
        raise HTTPException(status.HTTP_403_FORBIDDEN, PRICE_FORBIDDEN_DETAIL)
    _check_supplier(db, body.supplier_id)
    plan: InboundPlan | None = None
    if body.inbound_plan_id is not None:
        plan = db.scalars(
            select(InboundPlan)
            .where(
                InboundPlan.id == body.inbound_plan_id,
                InboundPlan.data_source == settings.data_kind,
            )
            .with_for_update()
        ).one_or_none()
        if plan is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, PLAN_NOT_FOUND_DETAIL)
        if plan.material_lot_id is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, PLAN_RECEIVED_DETAIL)
    lot: MaterialLot | None = None
    for attempt in range(1 if body.lot_no else LOT_NUMBER_TRIES):
        lot_no = body.lot_no or next_lot_no(
            db, settings.material_lot_prefix, body.received_on, attempt
        )
        candidate = MaterialLot(
            lot_no=lot_no,
            received_on=body.received_on,
            supplier_id=body.supplier_id,
            material_grade=body.material_grade,
            spec=body.spec,
            weight_kg=body.weight_kg,
            unit_price=body.unit_price,
            mill_cert_no=body.mill_cert_no,
            heat_no=body.heat_no,
            remarks=body.remarks or None,
            data_source=settings.data_kind,
            created_by=current.user.id,
            updated_by=current.user.id,
        )
        try:
            with db.begin_nested():
                db.add(candidate)
                db.flush()
        except IntegrityError:
            if body.lot_no:
                raise HTTPException(status.HTTP_409_CONFLICT, DUPLICATE_LOT_DETAIL) from None
            continue
        lot = candidate
        break
    if lot is None:
        raise HTTPException(status.HTTP_409_CONFLICT, LOT_NUMBER_FAILED_DETAIL)
    db.refresh(lot)
    after = _snapshot(lot)
    if plan is not None:
        plan.material_lot_id = lot.id
        plan.updated_at = func.now()
        after["inbound_plan_no"] = plan.plan_no
    record_audit(
        db,
        AuditContext.from_request(request),
        action="material_lot.created",
        target_type="material_lot",
        target_id=lot.id,
        actor_user_id=current.user.id,
        after=after,
    )
    db.commit()
    return lot_out(db, lot, visible)


@router.patch("/material-lots/{lot_id}")
def update_lot(lot_id: int, body: LotUpdate, request: Request, current: Writer, db: Db) -> LotOut:
    visible = can_view_prices(current.user.role)
    changes = body.model_dump(exclude_unset=True)
    if "unit_price" in changes and not visible:
        raise HTTPException(status.HTTP_403_FORBIDDEN, PRICE_FORBIDDEN_DETAIL)
    lot = db.scalars(
        select(MaterialLot).where(MaterialLot.id == lot_id).with_for_update()
    ).one_or_none()
    if lot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, LOT_NOT_FOUND_DETAIL)
    for name in ("received_on", "supplier_id", "material_grade", "spec", "weight_kg"):
        if name in changes and changes[name] is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "필수 항목은 비울 수 없습니다."
            )
    if "supplier_id" in changes:
        _check_supplier(db, changes["supplier_id"])
    before = _snapshot(lot)
    for name, value in changes.items():
        setattr(lot, name, value or None if name == "remarks" else value)
    if _snapshot(lot) == before:
        db.rollback()
        return lot_out(db, lot, visible)
    lot.updated_by = current.user.id
    lot.updated_at = func.now()
    db.flush()
    db.refresh(lot)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="material_lot.updated",
        target_type="material_lot",
        target_id=lot.id,
        actor_user_id=current.user.id,
        before=before,
        after=_snapshot(lot),
    )
    db.commit()
    return lot_out(db, lot, visible)
