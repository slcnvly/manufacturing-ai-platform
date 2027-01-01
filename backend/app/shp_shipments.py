"""출하관리 API (SHP-01): 출하 등록·수정·조회, 제품 LOT 부여.

- 출하 1건 = 제품 LOT 1개 = 제작 건 1건 [가정: 분할 출하 없음].
  같은 제작 건에 출하를 두 번 만들 수 없다.
- 출하번호와 제품 LOT 번호는 서버가 부여한다(`<접두어>-<등록일 YYMMDD>-<순번>`, 접두어는 설정값).
- 출하 완료 시각(shipped_at)은 출하에 필요한 검사(회사 프로필의 required_for_shipment)에 모두
  합격한 제작 건에만 넣을 수 있다(SHP-03 "합격 LOT만 출하"). 출하 예정 등록은 검사와 무관하다.
- 납기 준수 여부는 출하 완료일(업무 시간대 날짜) ≤ 납기일.
  납기일이나 출하 시각이 없으면 판단하지 않는다(null).
- 금액은 다루지 않는다. 삭제 API는 없다.
권한: 조회는 SHP 읽기, 등록·수정은 동작 권한 shipment.write(입고·출하, 관리자).
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import Select, case, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import business_settings
from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import CompanyProfile, profile_for, worded
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.list_summary import focus_conditions
from app.models import Claim, Customer, ProductionOrder, Shipment, ShipmentLine
from app.numbering import next_day_number
from app.permissions import require_action, require_permission
from app.trace import inspection_gaps, local_date, shipment_checks

router = APIRouter(prefix="/shp", tags=["shp"])

MAX_PAGE_SIZE = 200
NUMBER_TRIES = 5
ORDER_OPTION_LIMIT = 50

Reader = Annotated[CurrentUser, Depends(require_permission("SHP", "read"))]
# 출하 등록은 검사 등록 권한과 따로다(입고·출하 역할, 사용자 결정 2026-11-22)
Writer = Annotated[CurrentUser, Depends(require_action("shipment.write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

LotNo = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50, pattern=r"^[^\s]+$")
]
Remarks = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
# 수량: 0보다 큰 수. 자릿수·단위는 아직 정하지 않았다(업무 요구사항 확정 뒤)
Quantity = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]

SHIPMENT_NOT_FOUND_DETAIL = "출하를 찾을 수 없습니다."
# {production_order}는 회사별 말로 채운다(app.company.worded)
ORDER_NOT_FOUND_DETAIL = "{production_order}(수주번호)을 찾을 수 없습니다."
ALREADY_SHIPMENT_DETAIL = "이 {production_order}에는 이미 출하가 등록되어 있습니다."
DUPLICATE_LOT_DETAIL = "이미 등록된 제품 LOT 번호입니다."
NUMBER_FAILED_DETAIL = "출하번호를 부여하지 못했습니다. 다시 시도해 주세요."
FUTURE_DETAIL = "출하 완료 시각은 지금보다 뒤일 수 없습니다."
HAS_CLAIM_DETAIL = "클레임이 접수된 출하는 출하 완료를 취소할 수 없습니다."
NOT_PASSED_PREFIX = "출하에 필요한 검사에 합격하지 않았습니다: "


class ShipmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    production_order_id: int
    product_lot_no: LotNo | None = None
    planned_ship_date: date | None = None
    shipped_at: AwareDatetime | None = None
    remarks: Remarks | None = None
    # 이 제품 LOT의 수량(없으면 비운다). 한 건에 LOT을 여러 개 내는 회사가 쓴다
    quantity: Quantity | None = None


class ShipmentUpdate(BaseModel):
    """보낸 항목만 바꾼다. 출하번호·제품 LOT 번호·제작 건은 바꾸지 않는다(추적 키)."""

    model_config = ConfigDict(extra="forbid")

    planned_ship_date: date | None = None
    shipped_at: AwareDatetime | None = None
    remarks: Remarks | None = None


class ShipmentOut(BaseModel):
    id: int
    shipment_no: str
    product_lot_no: str
    production_order_id: int
    order_no: str
    work_order_no: str | None
    product_name: str
    customer_name: str
    due_date: date | None
    quantity: Decimal | None
    planned_ship_date: date | None
    shipped_at: datetime | None
    # 납기 준수(출하 완료일 ≤ 납기일). 출하 전이거나 납기일이 없으면 null
    on_time: bool | None
    claim_count: int
    # 이 출하에 든 출하 줄(출하 서류의 줄) 수. 줄을 쓰지 않는 출하는 0
    line_count: int
    # 다발번호의 수와, 실을 때 확인한 수. 다르면 화면이 출하 완료 전에 알린다(막지는 않는다)
    bundle_count: int
    checked_bundle_count: int
    remarks: str | None
    data_source: str
    created_at: datetime


class RequiredInspection(BaseModel):
    code: str
    name: str


class ShipmentPage(BaseModel):
    data_kind: DataKind
    # 출하 완료에 필요한 검사(회사 프로필)
    required_inspections: list[RequiredInspection]
    items: list[ShipmentOut]
    total: int
    page: int
    page_size: int


class OrderOption(BaseModel):
    """출하를 등록할 수 있는(아직 출하가 없는) 제작 건."""

    id: int
    order_no: str
    work_order_no: str | None
    product_name: str
    customer_name: str
    due_date: date | None
    # 아직 합격하지 않은 필수 검사 이름. 비어 있으면 출하 완료를 넣을 수 있다
    missing_inspections: list[str]


def _required(profile: CompanyProfile) -> list[Any]:
    return [t for t in profile.inspection_types if t.required_for_shipment]


def _query() -> Select[Any]:
    claims = (
        select(Claim.shipment_id, func.count().label("claim_count"))
        .group_by(Claim.shipment_id)
        .subquery()
    )
    lines = (
        select(
            ShipmentLine.shipment_id,
            func.count().label("line_count"),
            func.count(ShipmentLine.bundle_no.distinct()).label("bundle_count"),
            func.count(
                case((ShipmentLine.checked_at.is_not(None), ShipmentLine.bundle_no)).distinct()
            ).label("checked_bundle_count"),
        )
        .group_by(ShipmentLine.shipment_id)
        .subquery()
    )
    columns: list[Any] = [
        Shipment,
        ProductionOrder.order_no,
        ProductionOrder.work_order_no,
        ProductionOrder.product_name,
        ProductionOrder.due_date,
        ProductionOrder.data_source,
        Customer.customer_name,
        func.coalesce(claims.c.claim_count, 0).label("claim_count"),
        func.coalesce(lines.c.line_count, 0).label("line_count"),
        func.coalesce(lines.c.bundle_count, 0).label("bundle_count"),
        func.coalesce(lines.c.checked_bundle_count, 0).label("checked_bundle_count"),
        (local_date(Shipment.shipped_at) <= ProductionOrder.due_date).label("on_time"),
    ]
    return (
        select(*columns)
        .join(ProductionOrder, ProductionOrder.id == Shipment.production_order_id)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .outerjoin(claims, claims.c.shipment_id == Shipment.id)
        .outerjoin(lines, lines.c.shipment_id == Shipment.id)
    )


def _out(row: Any, rate_visible: bool) -> ShipmentOut:
    shipment: Shipment = row.Shipment
    return ShipmentOut(
        id=shipment.id,
        shipment_no=shipment.shipment_no,
        product_lot_no=shipment.product_lot_no,
        production_order_id=shipment.production_order_id,
        order_no=row.order_no,
        work_order_no=row.work_order_no,
        product_name=row.product_name,
        customer_name=row.customer_name,
        due_date=row.due_date if rate_visible else None,
        quantity=shipment.quantity,
        planned_ship_date=shipment.planned_ship_date,
        shipped_at=shipment.shipped_at,
        # 납기 비율을 숨기는 환경에서는 건마다의 판단도 보내지 않는다(세어 보면 비율이 된다)
        on_time=row.on_time if rate_visible else None,
        claim_count=row.claim_count,
        line_count=row.line_count,
        bundle_count=row.bundle_count,
        checked_bundle_count=row.checked_bundle_count,
        remarks=shipment.remarks,
        data_source=row.data_source,
        created_at=shipment.created_at,
    )


def _one(db: Session, settings: Settings, shipment_id: int) -> ShipmentOut:
    row = db.execute(_query().where(Shipment.id == shipment_id)).one()
    return _out(row, business_settings.delivery_rate_visible(db, settings))


def _snapshot(shipment: Shipment) -> dict[str, Any]:
    snapshot = _base_snapshot(shipment)
    # 수량은 쓰는 경우에만 남긴다(수량을 쓰지 않는 회사의 기록 모양은 그대로)
    if shipment.quantity is not None:
        snapshot["quantity"] = str(shipment.quantity)
    return snapshot


def _base_snapshot(shipment: Shipment) -> dict[str, Any]:
    return {
        "id": shipment.id,
        "shipment_no": shipment.shipment_no,
        "product_lot_no": shipment.product_lot_no,
        "production_order_id": shipment.production_order_id,
        "planned_ship_date": (
            None if shipment.planned_ship_date is None else shipment.planned_ship_date.isoformat()
        ),
        "shipped_at": (
            None if shipment.shipped_at is None else shipment.shipped_at.astimezone(UTC).isoformat()
        ),
        "remarks": shipment.remarks,
    }


def _check_can_ship(
    db: Session, profile: CompanyProfile, order_id: int, shipped_at: datetime
) -> None:
    if shipped_at > datetime.now(UTC):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, FUTURE_DETAIL)
    gaps = inspection_gaps(db, order_id, shipment_checks(profile))
    if gaps:
        raise HTTPException(
            status.HTTP_409_CONFLICT, NOT_PASSED_PREFIX + ", ".join(t.name for t in gaps)
        )


@router.get("/shipments")
def list_shipments(
    _: Reader,
    db: Db,
    settings: AppSettings,
    q: Annotated[str | None, Query(max_length=100)] = None,
    state: Annotated[Literal["all", "planned", "shipped"], Query()] = "all",
    focus: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> ShipmentPage:
    """출하 목록(최근 등록 먼저). q는 출하번호·제품 LOT·수주번호·고객사 이름의 일부.

    focus는 화면 위 요약의 칸(app/list_summary.py)이다.
    """
    conditions = focus_conditions("shipments", focus, db, settings)
    if q and q.strip():
        like = f"%{q.strip()}%"
        conditions.append(
            or_(
                Shipment.shipment_no.ilike(like),
                Shipment.product_lot_no.ilike(like),
                ProductionOrder.order_no.ilike(like),
                Customer.customer_name.ilike(like),
            )
        )
    if state == "planned":
        conditions.append(Shipment.shipped_at.is_(None))
    elif state == "shipped":
        conditions.append(Shipment.shipped_at.is_not(None))
    base = _query().where(*conditions)
    rate_visible = business_settings.delivery_rate_visible(db, settings)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(
        base.order_by(Shipment.shipped_at.desc().nulls_first(), Shipment.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    profile = profile_for(settings)
    return ShipmentPage(
        data_kind=settings.data_kind,
        required_inspections=[
            RequiredInspection(code=t.code, name=t.name) for t in _required(profile)
        ],
        items=[_out(row, rate_visible) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/shippable-orders")
def list_shippable_orders(
    _: Reader,
    db: Db,
    settings: AppSettings,
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> list[OrderOption]:
    """출하를 등록할 수 있는 제작 건(수주번호 순, 최대 50건)과 합격하지 않은 필수 검사.

    한 건에 출하 1건인 회사는 아직 출하가 없는 건만, 제품 LOT을 여러 개 내는 회사는 모든 건을 준다.
    """
    statement = select(
        ProductionOrder.id,
        ProductionOrder.order_no,
        ProductionOrder.work_order_no,
        ProductionOrder.product_name,
        ProductionOrder.due_date,
        Customer.customer_name,
    ).join(Customer, Customer.id == ProductionOrder.customer_id)
    if profile_for(settings).lots_per_work_order != "many":
        statement = statement.where(ProductionOrder.id.not_in(select(Shipment.production_order_id)))
    if q and q.strip():
        like = f"%{q.strip()}%"
        # 수주번호·작업지시번호·품명·고객사 이름의 일부로 찾는다
        statement = statement.where(
            or_(
                ProductionOrder.order_no.ilike(like),
                ProductionOrder.work_order_no.ilike(like),
                ProductionOrder.product_name.ilike(like),
                Customer.customer_name.ilike(like),
            )
        )
    rows = db.execute(
        statement.order_by(ProductionOrder.order_no, ProductionOrder.work_order_seq).limit(
            ORDER_OPTION_LIMIT
        )
    ).all()
    checks = shipment_checks(profile_for(settings))
    return [
        OrderOption(
            id=row.id,
            order_no=row.order_no,
            work_order_no=row.work_order_no,
            product_name=row.product_name,
            customer_name=row.customer_name,
            due_date=row.due_date,
            missing_inspections=[t.name for t in inspection_gaps(db, row.id, checks)],
        )
        for row in rows
    ]


@router.post("/shipments", status_code=status.HTTP_201_CREATED)
def create_shipment(
    body: ShipmentCreate, request: Request, current: Writer, db: Db, settings: AppSettings
) -> ShipmentOut:
    order = db.scalars(
        select(ProductionOrder)
        .where(ProductionOrder.id == body.production_order_id)
        .with_for_update()
    ).one_or_none()
    if order is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, worded(settings, ORDER_NOT_FOUND_DETAIL)
        )
    # 한 건에 출하 1건인 회사만 두 번째 출하를 막는다(제품 LOT을 여러 개 내는 회사는 더 등록한다)
    if profile_for(settings).lots_per_work_order != "many":
        exists = db.scalar(
            select(Shipment.id).where(Shipment.production_order_id == order.id).limit(1)
        )
        if exists is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, worded(settings, ALREADY_SHIPMENT_DETAIL))
    if body.shipped_at is not None:
        _check_can_ship(db, profile_for(settings), order.id, body.shipped_at)
    shipment = add_shipment(db, settings, body, request, current)
    db.commit()
    return _one(db, settings, shipment.id)


def add_shipment(
    db: Session,
    settings: Settings,
    body: ShipmentCreate,
    request: Request,
    current: CurrentUser,
    location_id: int | None = None,
) -> Shipment:
    """번호를 붙여 출하 한 줄을 넣는다(커밋하지 않는다). 현장 화면의 마감도 이 함수로 만든다."""
    today: date = db.scalar(select(local_date(func.now())))  # type: ignore[assignment]
    shipment: Shipment | None = None
    for attempt in range(NUMBER_TRIES):
        candidate = Shipment(
            shipment_no=next_day_number(
                db, Shipment.shipment_no, settings.shipment_prefix, today, attempt
            ),
            product_lot_no=body.product_lot_no
            or next_day_number(
                db, Shipment.product_lot_no, settings.product_lot_prefix, today, attempt
            ),
            production_order_id=body.production_order_id,
            quantity=body.quantity,
            planned_ship_date=body.planned_ship_date,
            shipped_at=body.shipped_at,
            location_id=location_id,
            remarks=body.remarks or None,
            created_by=current.user.id,
        )
        try:
            with db.begin_nested():
                db.add(candidate)
                db.flush()
        except IntegrityError:
            if body.product_lot_no and db.scalar(
                select(Shipment.id).where(Shipment.product_lot_no == body.product_lot_no)
            ):
                raise HTTPException(status.HTTP_409_CONFLICT, DUPLICATE_LOT_DETAIL) from None
            continue
        shipment = candidate
        break
    if shipment is None:
        raise HTTPException(status.HTTP_409_CONFLICT, NUMBER_FAILED_DETAIL)
    db.refresh(shipment)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="shipment.created",
        target_type="shipment",
        target_id=shipment.id,
        actor_user_id=current.user.id,
        after=_snapshot(shipment),
    )
    return shipment


@router.patch("/shipments/{shipment_id}")
def update_shipment(
    shipment_id: int,
    body: ShipmentUpdate,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> ShipmentOut:
    changes = body.model_dump(exclude_unset=True)
    shipment = db.scalars(
        select(Shipment).where(Shipment.id == shipment_id).with_for_update()
    ).one_or_none()
    if shipment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, SHIPMENT_NOT_FOUND_DETAIL)
    if "shipped_at" in changes:
        if changes["shipped_at"] is None:
            has_claim = db.scalar(select(Claim.id).where(Claim.shipment_id == shipment.id).limit(1))
            if has_claim is not None:
                raise HTTPException(status.HTTP_409_CONFLICT, HAS_CLAIM_DETAIL)
        else:
            _check_can_ship(
                db, profile_for(settings), shipment.production_order_id, changes["shipped_at"]
            )
    before = _snapshot(shipment)
    for name, value in changes.items():
        setattr(shipment, name, value or None if name == "remarks" else value)
    if _snapshot(shipment) == before:
        db.rollback()
        return _one(db, settings, shipment_id)
    shipment.updated_at = func.now()
    db.flush()
    db.refresh(shipment)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="shipment.updated",
        target_type="shipment",
        target_id=shipment.id,
        actor_user_id=current.user.id,
        before=before,
        after=_snapshot(shipment),
    )
    db.commit()
    return _one(db, settings, shipment_id)
