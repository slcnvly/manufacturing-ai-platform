"""확정한 견적이 다음 일로 이어지는 길 (QTE-03, PRC-01, SHP-01).

- 할 일: 확정(최종)했지만 아직 작업지시가 없는 견적은 작업지시를 만드는 역할의 할 일에 뜬다.
- 견적 → 작업지시: 회사 견적 도구가 만드는 방법을 정한다(없으면 견적 한 건 = 작업지시 한 건).
  만든 건에는 그 견적의 id가 남는다(production_orders.estimate_id).
- 한 건의 서류: 도면 → 견적 → 작업지시 → 출하를 한 번에 준다. 금액은 넣지 않는다
  (금액을 볼 수 없는 역할도 본다).

이 파일에는 회사 이름·회사별 값이 없다.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.config import Settings, get_settings
from app.db import get_db
from app.estimate import EstimateKit, WorkError, WorkRequest, kit_for
from app.estimate_api import FirstStepOut, first_step_out
from app.models import Customer, Estimate, ProductionOrder, Shipment
from app.numbering import next_day_number
from app.permissions import has_permission, require_permission
from app.trace import local_date

router = APIRouter(prefix="/flow", tags=["flow"])

NO_KIT = "이 회사에는 견적 작성 기능이 없습니다."
NOT_FOUND = "견적을 찾을 수 없습니다."
NOT_FINAL = "확정한 최종 견적으로만 작업지시를 만들 수 있습니다."
ALREADY_MADE = "이 견적의 작업지시가 이미 있습니다."
NEED_CUSTOMER = "받는 곳이 거래처 기준정보에 없습니다. 견적서의 받는 곳을 거래처로 골라 주세요."
FUTURE = "수주 확정 시각이 지금보다 뒤입니다."
NUMBER_FAILED = "작업지시번호를 만들지 못했습니다. 다시 시도해 주세요."
NUMBER_TRIES = 5
TODO_LIMIT = 100

PrcWrite = Annotated[CurrentUser, Depends(require_permission("PRC", "write"))]
# 작업지시를 볼 수 있는 역할이면 할 일과 한 건의 서류를 본다(금액은 주지 않는다)
User = Annotated[CurrentUser, Depends(require_permission("PRC", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def _kit(settings: Settings) -> EstimateKit:
    kit = kit_for(settings)
    if kit is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NO_KIT)
    return kit


def _estimate(db: Session, settings: Settings, estimate_id: int, *, lock: bool = False) -> Estimate:
    row = db.get(Estimate, estimate_id, with_for_update=lock)
    if row is None or row.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
    return row


def _made(db: Session, kit: EstimateKit, row: Estimate) -> bool:
    """이 견적(같은 견적번호의 어느 판이든)의 일이 이미 작업지시가 됐는가."""
    count = db.scalar(
        select(func.count())
        .select_from(ProductionOrder)
        .join(Estimate, Estimate.id == ProductionOrder.estimate_id)
        .where(Estimate.estimate_no == row.estimate_no)
    )
    if count:
        return True
    return kit.work_made(db, row) if kit.work_made is not None else False


# ---------------------------------------------------------------- 할 일


class TodoEstimate(BaseModel):
    estimate_id: int
    estimate_no: str
    revision: int
    title: str
    customer_name: str | None
    source_label: str | None
    confirmed_at: datetime | None
    # 작업지시를 만들기 전에 먼저 끝내야 하는 일(없으면 null)
    first_step: FirstStepOut | None = None


class TodosOut(BaseModel):
    # 작업지시를 만들 견적(작업지시를 만드는 역할에게만 채워서 준다)
    work_orders_to_make: list[TodoEstimate]
    can_make_work_orders: bool


@router.get("/todos")
def list_todos(current: User, db: Db, settings: AppSettings) -> TodosOut:
    """내 역할의 할 일. 지금은 "작업지시 만들기"(확정한 최종 견적 가운데 작업지시가 없는 것)."""
    can_make = has_permission(current.user.role, "PRC", "write")
    kit = kit_for(settings)
    if kit is None or not can_make:
        return TodosOut(work_orders_to_make=[], can_make_work_orders=can_make and kit is not None)
    rows = db.scalars(
        select(Estimate)
        .where(Estimate.is_final.is_(True), Estimate.data_source == settings.data_kind)
        .order_by(Estimate.confirmed_at.desc(), Estimate.id.desc())
        .limit(TODO_LIMIT)
    )
    items = [
        TodoEstimate(
            estimate_id=row.id,
            estimate_no=row.estimate_no,
            revision=row.revision,
            title=row.title,
            customer_name=row.customer_name,
            source_label=row.source_label,
            confirmed_at=row.confirmed_at,
            first_step=first_step_out(kit.first_step(db, row) if kit.first_step else None),
        )
        for row in rows
        if not _made(db, kit, row)
    ]
    return TodosOut(work_orders_to_make=items, can_make_work_orders=True)


# ---------------------------------------------------------------- 한 건의 서류


class ChainEstimate(BaseModel):
    id: int
    estimate_no: str
    revision: int
    title: str
    customer_name: str | None
    source_label: str | None
    status: str
    is_final: bool
    confirmed_at: datetime | None


class ChainDrawing(BaseModel):
    file_id: int
    label: str


class ChainOrder(BaseModel):
    id: int
    order_no: str
    work_order_seq: int
    work_order_no: str | None
    product_name: str
    planned_quantity: Decimal | None
    due_date: date | None
    planned_ship_date: date | None
    order_confirmed_at: datetime | None
    work_order_confirmed_at: datetime | None
    site_id: int | None


class ChainShipment(BaseModel):
    id: int
    shipment_no: str
    product_lot_no: str
    production_order_id: int
    planned_ship_date: date | None
    shipped_at: datetime | None


class ChainOut(BaseModel):
    estimate: ChainEstimate
    drawings: list[ChainDrawing]
    work_orders: list[ChainOrder]
    shipments: list[ChainShipment]
    # 다음에 할 일(화면의 말)과 내가 그 일을 할 수 있는가
    next_step: str
    can_make_work_orders: bool
    # 다른 길(다른 화면)로 이미 작업지시가 된 견적인가
    made_elsewhere: bool
    # 작업지시를 만들기 전에 먼저 끝내야 하는 일(없으면 null)
    first_step: FirstStepOut | None = None


def _order_out(order: ProductionOrder) -> ChainOrder:
    return ChainOrder(
        id=order.id,
        order_no=order.order_no,
        work_order_seq=order.work_order_seq,
        work_order_no=order.work_order_no,
        product_name=order.product_name,
        planned_quantity=order.planned_quantity,
        due_date=order.due_date,
        planned_ship_date=order.planned_ship_date,
        order_confirmed_at=order.order_confirmed_at,
        work_order_confirmed_at=order.work_order_confirmed_at,
        site_id=order.site_id,
    )


def _chain(db: Session, kit: EstimateKit, row: Estimate, current: CurrentUser) -> ChainOut:
    # 같은 견적번호의 어느 판으로 만들었든 그 건의 작업지시다
    orders = list(
        db.scalars(
            select(ProductionOrder)
            .join(Estimate, Estimate.id == ProductionOrder.estimate_id)
            .where(Estimate.estimate_no == row.estimate_no)
            .order_by(ProductionOrder.order_no, ProductionOrder.work_order_seq)
        )
    )
    shipments: list[Shipment] = []
    if orders:
        shipments = list(
            db.scalars(
                select(Shipment)
                .where(Shipment.production_order_id.in_([o.id for o in orders]))
                .order_by(Shipment.id)
            )
        )
    files = kit.drawings(db, row.source_type, row.source_id) if kit.drawings else []
    elsewhere = not orders and kit.work_made is not None and kit.work_made(db, row)
    before = kit.first_step(db, row) if kit.first_step and not orders and not elsewhere else None
    if before is not None:
        step = before.action
    elif row.status != "confirmed":
        step = "견적 확인·확정"
    elif not orders and not elsewhere:
        step = "작업지시 만들기" if row.is_final else "최종 판 확정"
    elif not shipments:
        step = "생산·출하 등록"
    elif any(s.shipped_at is None for s in shipments):
        step = "출하 완료"
    else:
        step = "끝남"
    return ChainOut(
        estimate=ChainEstimate(
            id=row.id,
            estimate_no=row.estimate_no,
            revision=row.revision,
            title=row.title,
            customer_name=row.customer_name,
            source_label=row.source_label,
            status=row.status,
            is_final=row.is_final,
            confirmed_at=row.confirmed_at,
        ),
        drawings=[ChainDrawing(file_id=f.source_id, label=f.label) for f in files],
        work_orders=[_order_out(o) for o in orders],
        shipments=[
            ChainShipment(
                id=s.id,
                shipment_no=s.shipment_no,
                product_lot_no=s.product_lot_no,
                production_order_id=s.production_order_id,
                planned_ship_date=s.planned_ship_date,
                shipped_at=s.shipped_at,
            )
            for s in shipments
        ],
        next_step=step,
        can_make_work_orders=has_permission(current.user.role, "PRC", "write"),
        made_elsewhere=elsewhere,
        first_step=first_step_out(before),
    )


@router.get("/estimates/{estimate_id}/chain")
def get_chain(estimate_id: int, current: User, db: Db, settings: AppSettings) -> ChainOut:
    """그 견적 한 건의 도면 · 견적 · 작업지시 · 출하(금액 없음)."""
    return _chain(db, _kit(settings), _estimate(db, settings, estimate_id), current)


# ---------------------------------------------------------------- 견적 → 작업지시


class WorkIn(BaseModel):
    order_confirmed_at: AwareDatetime
    due_date: date | None = None
    planned_ship_date: date | None = None


def _one_order(request: WorkRequest) -> list[Any]:
    """공통 방식: 견적 한 건 = 작업지시 한 건.

    수주번호 자리에 견적번호를 쓰고 작업지시번호를 매긴다.
    """
    db, row, settings = request.db, request.estimate, request.settings
    customer = db.scalar(
        select(Customer).where(
            Customer.customer_name == (row.customer_name or ""),
            Customer.data_source == settings.data_kind,
            Customer.is_active.is_(True),
        )
    )
    if customer is None:
        raise WorkError(NEED_CUSTOMER)
    order = ProductionOrder(
        order_no=row.estimate_no[:50],
        work_order_seq=1,
        customer_id=customer.id,
        product_name=row.title[:200],
        quote_no=row.estimate_no[:50],
        order_confirmed_at=request.order_confirmed_at,
        due_date=request.due_date,
        planned_ship_date=request.planned_ship_date,
        work_order_confirmed_at=request.order_confirmed_at,
        estimate_id=row.id,
        data_source=settings.data_kind,
    )
    db.add(order)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        raise WorkError(ALREADY_MADE) from None
    day: date = db.scalar(select(local_date(request.order_confirmed_at)))  # type: ignore[assignment]
    for attempt in range(NUMBER_TRIES):
        order.work_order_no = next_day_number(
            db, ProductionOrder.work_order_no, settings.work_order_prefix, day, attempt
        )
        try:
            with db.begin_nested():
                db.flush()
        except IntegrityError:
            continue
        return [order]
    raise WorkError(NUMBER_FAILED)


@router.post("/estimates/{estimate_id}/work-orders", status_code=status.HTTP_201_CREATED)
def make_work_orders(
    estimate_id: int,
    body: WorkIn,
    request: Request,
    current: PrcWrite,
    db: Db,
    settings: AppSettings,
) -> ChainOut:
    """확정한 최종 견적으로 작업지시를 만든다(작업지시를 만드는 역할만)."""
    kit = _kit(settings)
    row = _estimate(db, settings, estimate_id, lock=True)
    if row.status != "confirmed" or not row.is_final:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_FINAL)
    if body.order_confirmed_at > datetime.now(body.order_confirmed_at.tzinfo):
        raise HTTPException(status_code=422, detail=FUTURE)
    if _made(db, kit, row):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=ALREADY_MADE)
    work = WorkRequest(
        db=db,
        settings=settings,
        estimate=row,
        order_confirmed_at=body.order_confirmed_at,
        due_date=body.due_date,
        planned_ship_date=body.planned_ship_date,
    )
    try:
        orders = (kit.to_work or _one_order)(work)
    except WorkError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
    record_audit(
        db,
        AuditContext.from_request(request),
        action="estimate.work_orders_created",
        target_type="estimate",
        target_id=row.id,
        actor_user_id=current.user.id,
        after={
            "estimate_no": row.estimate_no,
            "revision": row.revision,
            "work_order_count": len(orders),
        },
    )
    db.commit()
    db.refresh(row)
    return _chain(db, kit, row, current)
