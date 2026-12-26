"""LOT추적관리 API (SHP-02). 읽기 전용, 역방향 추적.

제품 LOT 번호(또는 출하번호·수주번호) 하나로 출하 → 제작 건 → 공정 실적 → 검사 → 사용한
원자재 LOT(공급처·입고검사) → 클레임을 한 번에 보여준다. 원자재 LOT에서 앞으로 가는 조회는
원자재 이력조회(INB-02)다.
공정·검사·클레임 유형의 이름은 회사 프로필에서 받는다. 원자재 단가는 돌려주지 않는다.
제작 건의 도면번호·견적번호와 번호가 같은 도면 파일·견적서가 있으면 함께 알려 준다(견적까지 추적).
견적 금액은 금액 열람 권한(can_view_prices)이 있는 역할에게만 돌려준다.
권한: SHP 읽기.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.company import profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import (
    Claim,
    Customer,
    Estimate,
    Inspection,
    MaterialLot,
    MaterialUsage,
    ProcessResult,
    ProductionOrder,
    Shipment,
)
from app.permissions import can_view_prices, require_permission
from app.trace import linked_documents

router = APIRouter(prefix="/shp", tags=["shp"])

Reader = Annotated[CurrentUser, Depends(require_permission("SHP", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

NOT_FOUND_DETAIL = "제품 LOT·출하번호·수주번호 가운데 일치하는 것이 없습니다."
SEVERAL_SHOWN = 5


class SeveralWorkOrders(Exception):
    """수주번호 하나에 만드는 일(작업지시)이 여러 건이라 한 건을 고를 수 없다."""

    def __init__(self, count: int, work_order_nos: list[str | None]) -> None:
        super().__init__(count)
        numbers = [n for n in work_order_nos if n][:SEVERAL_SHOWN]
        hint = f" 작업지시번호: {', '.join(numbers)}" if numbers else ""
        self.detail = (
            f"이 수주번호에는 작업지시가 {count}건 있습니다. "
            f"작업지시번호·제품 LOT·출하번호로 조회하세요.{hint}"
        )


class TraceOrder(BaseModel):
    order_no: str
    work_order_no: str | None
    product_name: str
    model_code: str | None
    drawing_no: str | None
    quote_no: str | None
    customer_name: str
    order_confirmed_at: datetime | None
    work_order_confirmed_at: datetime | None
    due_date: date | None
    data_source: str
    # 제작 건의 도면번호·견적번호와 번호가 정확히 같은 도면 파일·견적서(없으면 null)
    drawing_file_id: int | None
    drawing_file_name: str | None
    quote_document_id: int | None
    quote_cost_status: str | None
    # 견적 금액은 금액 열람 권한이 있는 역할에게만(아니면 null이고 quote_amount_visible = false)
    quote_total_amount: Decimal | None
    quote_amount_visible: bool
    # 견적 작성 화면에서 만든 견적(작업지시를 만들 때 이어진 것). 금액은 위와 같은 권한을 따른다
    estimate_id: int | None = None
    estimate_total_amount: Decimal | None = None
    # 현장 단위 회사: 도면이 이 현장에 있다
    site_id: int | None = None


class TraceShipment(BaseModel):
    shipment_no: str
    product_lot_no: str
    planned_ship_date: date | None
    shipped_at: datetime | None


class TraceProcess(BaseModel):
    process_code: str
    process_name: str
    is_outsourced: bool
    started_at: datetime | None
    ended_at: datetime | None
    vendor_name: str | None


class TraceInspection(BaseModel):
    inspection_type: str
    inspection_name: str
    result: str
    inspected_at: datetime
    inspector: str | None
    details: str | None


class TraceMaterial(BaseModel):
    lot_no: str
    received_on: date
    supplier_name: str
    material_grade: str
    spec: str
    mill_cert_no: str | None
    # 이 원자재 LOT의 가장 최근 검사 결과. 검사 기록이 없으면 null
    latest_inspection: str | None
    # 같은 원자재 LOT을 쓴 다른 제작 건 수(영향 범위는 원자재 이력조회에서 본다)
    other_order_count: int


class TraceClaim(BaseModel):
    claim_no: str
    received_on: date
    claim_type: str
    claim_type_name: str
    description: str
    cause_process_name: str | None
    status: str


class LotTraceOut(BaseModel):
    data_kind: DataKind
    # 무엇으로 찾았는가: product_lot / shipment / order
    matched_by: str
    order: TraceOrder
    # 출하가 없으면 null(제작 중인 건)
    shipment: TraceShipment | None
    processes: list[TraceProcess]
    inspections: list[TraceInspection]
    materials: list[TraceMaterial]
    claims: list[TraceClaim]


def _find(db: Session, key: str) -> tuple[str, ProductionOrder, Shipment | None] | None:
    """제품 LOT → 출하번호 → 작업지시번호 → 수주번호 순으로 정확히 일치하는 것을 찾는다.

    수주번호로 찾았는데 만드는 일이 여러 건이면 SeveralWorkOrders를 낸다.
    """
    for matched_by, column in (
        ("product_lot", Shipment.product_lot_no),
        ("shipment", Shipment.shipment_no),
    ):
        shipment = db.scalars(select(Shipment).where(column == key)).one_or_none()
        if shipment is not None:
            order = db.get(ProductionOrder, shipment.production_order_id)
            if order is not None:
                return matched_by, order, shipment
    matched_by = "work_order"
    order = db.scalars(
        select(ProductionOrder).where(ProductionOrder.work_order_no == key)
    ).one_or_none()
    if order is None:
        # 수주번호: 수주 1건에 만드는 일이 여러 건이면 한 건을 고를 수 없다(번호를 더 좁혀야 한다)
        matched_by = "order"
        orders = db.scalars(
            select(ProductionOrder)
            .where(ProductionOrder.order_no == key)
            .order_by(ProductionOrder.work_order_seq)
        ).all()
        if not orders:
            return None
        if len(orders) > 1:
            raise SeveralWorkOrders(len(orders), [o.work_order_no for o in orders])
        order = orders[0]
    shipment = db.scalars(
        select(Shipment).where(Shipment.production_order_id == order.id).order_by(Shipment.id)
    ).first()
    return matched_by, order, shipment


@router.get("/lot-trace")
def get_lot_trace(
    current: Reader,
    db: Db,
    settings: AppSettings,
    q: Annotated[str, Query(min_length=1, max_length=50)],
) -> LotTraceOut:
    try:
        trace = build_lot_trace(db, settings, q.strip(), can_view_prices(current.user.role))
    except SeveralWorkOrders as several:
        raise HTTPException(status.HTTP_409_CONFLICT, several.detail) from None
    if trace is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND_DETAIL)
    return trace


def build_lot_trace(
    db: Session, settings: Settings, key: str, amount_visible: bool
) -> LotTraceOut | None:
    """번호 하나의 역방향 추적. 화면(SHP-02)과 Agent 도구가 같은 함수를 쓴다. 없으면 None."""
    found = _find(db, key)
    if found is None:
        return None
    linked = linked_documents(db, found[1])
    matched_by, order, shipment = found
    estimate = db.get(Estimate, order.estimate_id) if order.estimate_id is not None else None
    profile = profile_for(settings)
    process_names = {p.code: p.name for p in profile.standard_processes}
    position = {p.code: i for i, p in enumerate(profile.standard_processes)}
    inspection_names = {t.code: t.name for t in profile.inspection_types}

    process_rows = sorted(
        db.scalars(select(ProcessResult).where(ProcessResult.production_order_id == order.id)),
        key=lambda r: (position.get(r.process_code, len(position)), r.process_code),
    )
    partner_ids = {order.customer_id, *(r.vendor_id for r in process_rows if r.vendor_id)}
    partner_names: dict[int, str] = {
        partner_id: name
        for partner_id, name in db.execute(
            select(Customer.id, Customer.customer_name).where(Customer.id.in_(partner_ids))
        )
    }
    inspections = db.scalars(
        select(Inspection)
        .where(Inspection.production_order_id == order.id)
        .order_by(Inspection.inspected_at, Inspection.id)
    ).all()

    lots = db.execute(
        select(MaterialLot, Customer.customer_name)
        .join(MaterialUsage, MaterialUsage.material_lot_id == MaterialLot.id)
        .join(Customer, Customer.id == MaterialLot.supplier_id)
        .where(MaterialUsage.production_order_id == order.id)
        .order_by(MaterialLot.lot_no)
    ).all()
    lot_ids = [lot.id for lot, _name in lots]
    latest: dict[int, str] = {}
    others: dict[int, int] = {}
    if lot_ids:
        for lot_id, result in db.execute(
            select(Inspection.material_lot_id, Inspection.result)
            .where(Inspection.material_lot_id.in_(lot_ids))
            .order_by(Inspection.inspected_at, Inspection.id)
        ):
            if lot_id is not None:
                latest[lot_id] = result
        others = {
            lot_id: n
            for lot_id, n in db.execute(
                select(MaterialUsage.material_lot_id, func.count())
                .where(
                    MaterialUsage.material_lot_id.in_(lot_ids),
                    MaterialUsage.production_order_id != order.id,
                )
                .group_by(MaterialUsage.material_lot_id)
            )
        }
    claims = (
        db.scalars(
            select(Claim)
            .join(Shipment, Shipment.id == Claim.shipment_id)
            .where(Shipment.production_order_id == order.id)
            .order_by(Claim.received_on, Claim.id)
        ).all()
        if shipment is not None
        else []
    )
    return LotTraceOut(
        data_kind=settings.data_kind,
        matched_by=matched_by,
        order=TraceOrder(
            order_no=order.order_no,
            work_order_no=order.work_order_no,
            product_name=order.product_name,
            model_code=order.model_code,
            drawing_no=order.drawing_no,
            quote_no=order.quote_no,
            customer_name=partner_names.get(order.customer_id, ""),
            order_confirmed_at=order.order_confirmed_at,
            work_order_confirmed_at=order.work_order_confirmed_at,
            due_date=order.due_date,
            data_source=order.data_source,
            drawing_file_id=linked.drawing_file_id,
            drawing_file_name=linked.drawing_file_name,
            quote_document_id=linked.quote_document_id,
            quote_cost_status=linked.quote_cost_status,
            quote_total_amount=linked.quote_total_amount if amount_visible else None,
            quote_amount_visible=amount_visible,
            estimate_id=estimate.id if estimate is not None else None,
            estimate_total_amount=(
                estimate.total_amount if estimate is not None and amount_visible else None
            ),
            site_id=order.site_id,
        ),
        shipment=(
            None
            if shipment is None
            else TraceShipment(
                shipment_no=shipment.shipment_no,
                product_lot_no=shipment.product_lot_no,
                planned_ship_date=shipment.planned_ship_date,
                shipped_at=shipment.shipped_at,
            )
        ),
        processes=[
            TraceProcess(
                process_code=r.process_code,
                process_name=process_names.get(r.process_code, r.process_code),
                is_outsourced=r.is_outsourced,
                started_at=r.started_at,
                ended_at=r.ended_at,
                vendor_name=partner_names.get(r.vendor_id) if r.vendor_id else None,
            )
            for r in process_rows
        ],
        inspections=[
            TraceInspection(
                inspection_type=i.inspection_type,
                inspection_name=inspection_names.get(i.inspection_type, i.inspection_type),
                result=i.result,
                inspected_at=i.inspected_at,
                inspector=i.inspector,
                details=i.details,
            )
            for i in inspections
        ],
        materials=[
            TraceMaterial(
                lot_no=lot.lot_no,
                received_on=lot.received_on,
                supplier_name=supplier_name,
                material_grade=lot.material_grade,
                spec=lot.spec,
                mill_cert_no=lot.mill_cert_no,
                latest_inspection=latest.get(lot.id),
                other_order_count=others.get(lot.id, 0),
            )
            for lot, supplier_name in lots
        ],
        claims=[
            TraceClaim(
                claim_no=c.claim_no,
                received_on=c.received_on,
                claim_type=c.claim_type,
                claim_type_name=profile.claim_types.get(c.claim_type, c.claim_type),
                description=c.description,
                cause_process_name=(
                    process_names.get(c.cause_process_code, c.cause_process_code)
                    if c.cause_process_code
                    else None
                ),
                status=c.status,
            )
            for c in claims
        ],
    )
