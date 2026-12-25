"""검사결과관리 API (SHP-03): 검사 결과 등록·조회.

- 검사 종류(이름, 대상이 원자재 LOT인지 제작 건인지, 출하에 필요한지)는 회사 프로필에서 받는다.
- 대상은 번호로 받는다: 원자재 LOT 검사는 원자재 LOT 번호, 제작 건 검사는 수주번호.
- 결과는 합격(pass) / 불합격(fail). 같은 대상·같은 종류에 여러 번 넣을 수 있고 가장 최근 검사
  시각의 결과로 판단한다(재검사). 그래서 수정·삭제 API가 없다 [가정: 잘못 넣은 값은 다시 등록].
- "합격 LOT만 출하": 출하에 필요한 검사의 최근 결과가 모두 합격이어야 출하 완료를 넣을 수 있다.
  판단은 출하관리(SHP-01)가 한다. 이 화면은 지금 출하가 막혀 있는 제작 건을 함께 보여준다.
권한: 조회는 SHP 읽기, 등록은 동작 권한 inspection.write(생산·품질, 관리자). 금액은 다루지 않는다.
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import CompanyProfile, InspectionType, profile_for, worded
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.list_summary import focus_conditions
from app.models import Customer, Inspection, MaterialLot, Measurement, ProductionOrder
from app.permissions import require_action, require_permission
from app.trace import completed_shipments, inspection_gaps, order_target_no, shipment_checks

router = APIRouter(prefix="/shp", tags=["shp"])

MAX_PAGE_SIZE = 200
BLOCKED_LIMIT = 50

Reader = Annotated[CurrentUser, Depends(require_permission("SHP", "read"))]
# 검사 결과 등록은 출하 권한과 따로다(생산·품질 역할, 사용자 결정 2026-11-22)
Writer = Annotated[CurrentUser, Depends(require_action("inspection.write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

TargetNo = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
Text100 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
Text500 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]

UNKNOWN_TYPE_DETAIL = "이 회사의 검사 종류에 없는 코드입니다."
LOT_NOT_FOUND_DETAIL = "원자재 LOT 번호를 찾을 수 없습니다."
# {production_order}는 회사별 말로 채운다(app.company.worded)
ORDER_NOT_FOUND_DETAIL = "수주번호({production_order})를 찾을 수 없습니다."
SEVERAL_ORDERS_DETAIL = (
    "이 수주번호에는 작업지시가 여러 건 있습니다. 작업지시번호로 대상을 지정하세요."
)
FUTURE_DETAIL = "검사 시각은 지금보다 뒤일 수 없습니다."


class InspectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inspection_type: Code
    # 원자재 LOT 검사면 원자재 LOT 번호, 제작 건 검사면 작업지시번호 또는 수주번호
    # (수주 1건에 만드는 일이 여러 건이면 작업지시번호)
    target_no: TargetNo
    result: Literal["pass", "fail"]
    inspected_at: AwareDatetime
    inspector: Text100 | None = None
    details: Text500 | None = None


class InspectionOut(BaseModel):
    id: int
    inspection_type: str
    inspection_name: str
    target: Literal["material_lot", "production_order"]
    target_no: str
    # 원자재 LOT이면 재질·규격, 제작 건이면 제품 이름
    target_description: str
    result: str
    inspected_at: datetime
    inspector: str | None
    details: str | None
    # 현장 화면에서 넣은 측정기와 실측값("항목 값 단위"). 없으면 null·빈 목록
    instrument: str | None
    measurements: list[str]
    data_source: str
    created_at: datetime


class InspectionTypeOut(BaseModel):
    code: str
    name: str
    target: str
    required_for_shipment: bool


class InspectionPage(BaseModel):
    data_kind: DataKind
    types: list[InspectionTypeOut]
    items: list[InspectionOut]
    total: int
    page: int
    page_size: int


class BlockedOrder(BaseModel):
    """공정은 진행됐지만 출하에 필요한 검사에 아직 합격하지 않은(출하 완료 전인) 제작 건."""

    order_no: str
    # 수주 1건에 만드는 일이 여러 건일 수 있어 작업지시번호를 함께 준다
    work_order_no: str | None
    product_name: str
    customer_name: str
    due_date: date | None
    missing_inspections: list[str]
    # 최근 결과가 불합격인 검사 이름(검사 전과 구분)
    failed_inspections: list[str]


def _types(profile: CompanyProfile) -> dict[str, InspectionType]:
    return {t.code: t for t in profile.inspection_types}


def measured_texts(db: Session, inspection_ids: Sequence[int]) -> dict[int, list[str]]:
    """검사 결과별 실측값 글("항목 값 단위", 잰 순서)."""
    texts: dict[int, list[str]] = {}
    for m in db.scalars(
        select(Measurement)
        .where(Measurement.inspection_id.in_(inspection_ids))
        .order_by(Measurement.id)
    ):
        assert m.inspection_id is not None
        text = f"{m.item_name} {m.value.normalize():f}{' ' + m.unit if m.unit else ''}"
        texts.setdefault(m.inspection_id, []).append(text)
    return texts


def _out(
    row: Any,
    types: dict[str, InspectionType],
    many: bool = False,
    measured: dict[int, list[str]] | None = None,
) -> InspectionOut:
    inspection: Inspection = row.Inspection
    on_lot = inspection.material_lot_id is not None
    kind = types.get(inspection.inspection_type)
    return InspectionOut(
        id=inspection.id,
        inspection_type=inspection.inspection_type,
        inspection_name=kind.name if kind else inspection.inspection_type,
        target="material_lot" if on_lot else "production_order",
        target_no=(
            row.lot_no if on_lot else order_target_no(many, row.order_no, row.work_order_no)
        ),
        target_description=(
            f"{row.material_grade} {row.spec}" if on_lot else (row.product_name or "")
        ),
        result=inspection.result,
        inspected_at=inspection.inspected_at,
        inspector=inspection.inspector,
        details=inspection.details,
        instrument=inspection.instrument,
        measurements=(measured or {}).get(inspection.id, []),
        data_source=row.lot_source if on_lot else row.order_source,
        created_at=inspection.created_at,
    )


def _query() -> Any:
    return (
        select(
            Inspection,
            MaterialLot.lot_no,
            MaterialLot.material_grade,
            MaterialLot.spec,
            MaterialLot.data_source.label("lot_source"),
            ProductionOrder.order_no,
            ProductionOrder.work_order_no,
            ProductionOrder.product_name,
            ProductionOrder.data_source.label("order_source"),
        )
        .outerjoin(MaterialLot, MaterialLot.id == Inspection.material_lot_id)
        .outerjoin(ProductionOrder, ProductionOrder.id == Inspection.production_order_id)
    )


@router.get("/inspections")
def list_inspections(
    _: Reader,
    db: Db,
    settings: AppSettings,
    q: Annotated[str | None, Query(max_length=100)] = None,
    result: Annotated[Literal["all", "pass", "fail"], Query()] = "all",
    inspection_type: Annotated[str | None, Query(max_length=32)] = None,
    focus: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> InspectionPage:
    """검사 결과 목록(최근 검사 먼저). q는 원자재 LOT 번호·수주번호·검사자의 일부.

    focus는 화면 위 요약의 칸(app/list_summary.py)이다.
    """
    profile = profile_for(settings)
    types = _types(profile)
    conditions = focus_conditions("inspections", focus, db, settings)
    if q and q.strip():
        like = f"%{q.strip()}%"
        conditions.append(
            or_(
                MaterialLot.lot_no.ilike(like),
                ProductionOrder.order_no.ilike(like),
                Inspection.inspector.ilike(like),
            )
        )
    if result != "all":
        conditions.append(Inspection.result == result)
    if inspection_type:
        conditions.append(Inspection.inspection_type == inspection_type)
    base = _query().where(*conditions)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(
        base.order_by(Inspection.inspected_at.desc(), Inspection.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    measured = measured_texts(db, [row.Inspection.id for row in rows])
    many = profile.work_orders_per_order == "many"
    return InspectionPage(
        data_kind=settings.data_kind,
        types=[
            InspectionTypeOut(
                code=t.code,
                name=t.name,
                target=t.target,
                required_for_shipment=t.required_for_shipment,
            )
            for t in profile.inspection_types
        ],
        items=[_out(row, types, many, measured) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/blocked-orders")
def list_blocked_orders(_: Reader, db: Db, settings: AppSettings) -> list[BlockedOrder]:
    """출하가 막혀 있는 제작 건: 제작 건 검사를 한 번이라도 받았고, 출하 완료 전이고,
    출하에 필요한 검사 가운데 최근 결과가 합격이 아닌 것이 있다(수주번호 순, 최대 50건)."""
    profile = profile_for(settings)
    required = shipment_checks(profile)
    if not required:
        return []
    shipped = select(completed_shipments().c.production_order_id)
    inspected = select(Inspection.production_order_id).where(
        Inspection.production_order_id.is_not(None)
    )
    rows = db.execute(
        select(ProductionOrder, Customer.customer_name)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .where(ProductionOrder.id.in_(inspected), ProductionOrder.id.not_in(shipped))
        .order_by(ProductionOrder.order_no)
    ).all()
    blocked: list[BlockedOrder] = []
    for order, customer_name in rows:
        gaps = inspection_gaps(db, order.id, required)
        if not gaps:
            continue
        failed = set(
            db.scalars(
                select(Inspection.inspection_type).where(
                    Inspection.production_order_id == order.id, Inspection.result == "fail"
                )
            )
        )
        blocked.append(
            BlockedOrder(
                order_no=order.order_no,
                work_order_no=order.work_order_no,
                product_name=order.product_name,
                customer_name=customer_name,
                due_date=order.due_date,
                missing_inspections=[t.name for t in gaps],
                failed_inspections=[t.name for t in gaps if t.code in failed],
            )
        )
        if len(blocked) >= BLOCKED_LIMIT:
            break
    return blocked


@router.post("/inspections", status_code=status.HTTP_201_CREATED)
def create_inspection(
    body: InspectionCreate, request: Request, current: Writer, db: Db, settings: AppSettings
) -> InspectionOut:
    types = _types(profile_for(settings))
    kind = types.get(body.inspection_type)
    if kind is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, UNKNOWN_TYPE_DETAIL)
    if body.inspected_at > datetime.now(UTC):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, FUTURE_DETAIL)
    lot_id = order_id = None
    if kind.target == "material_lot":
        lot_id = db.scalar(select(MaterialLot.id).where(MaterialLot.lot_no == body.target_no))
        if lot_id is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, LOT_NOT_FOUND_DETAIL)
    else:
        # 작업지시번호가 먼저, 없으면 수주번호. 수주 1건에 만드는 일이 여러 건이면 수주번호로는
        # 한 건을 고를 수 없다(작업지시번호로 지정해야 한다).
        order_id = db.scalar(
            select(ProductionOrder.id).where(ProductionOrder.work_order_no == body.target_no)
        )
        if order_id is None:
            ids = db.scalars(
                select(ProductionOrder.id).where(ProductionOrder.order_no == body.target_no)
            ).all()
            if len(ids) > 1:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, SEVERAL_ORDERS_DETAIL)
            order_id = ids[0] if ids else None
        if order_id is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, worded(settings, ORDER_NOT_FOUND_DETAIL)
            )
    inspection = Inspection(
        inspection_type=kind.code,
        material_lot_id=lot_id,
        production_order_id=order_id,
        result=body.result,
        inspected_at=body.inspected_at,
        inspector=body.inspector or None,
        details=body.details or None,
        created_by=current.user.id,
    )
    db.add(inspection)
    db.flush()
    record_audit(
        db,
        AuditContext.from_request(request),
        action="inspection.created",
        target_type="inspection",
        target_id=inspection.id,
        actor_user_id=current.user.id,
        after={
            "id": inspection.id,
            "inspection_type": kind.code,
            "target": kind.target,
            "target_no": body.target_no,
            "result": body.result,
            "inspected_at": body.inspected_at.astimezone(UTC).isoformat(),
            "inspector": inspection.inspector,
            "details": inspection.details,
        },
    )
    db.commit()
    many = profile_for(settings).work_orders_per_order == "many"
    return _out(db.execute(_query().where(Inspection.id == inspection.id)).one(), types, many)
