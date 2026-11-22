"""LOT 추적 조회(읽기 전용): 원자재 LOT → 사용한 제작 건 → 출하·클레임 (INB-02, SHP-02).

금액(단가)은 다루지 않는다. 공정·검사 종류의 이름은 회사 프로필에서 받는다(표에는 코드만 있다).
"""

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Claim,
    Customer,
    Inspection,
    MaterialLot,
    MaterialUsage,
    ProductionOrder,
    Shipment,
)


@dataclass(frozen=True)
class InspectionRow:
    inspection_type: str
    result: str
    inspected_at: datetime
    inspector: str | None
    details: str | None


@dataclass(frozen=True)
class UsedOrder:
    """원자재 LOT을 쓴 제작 건 하나와 그 출하·클레임."""

    order_no: str
    work_order_no: str | None
    product_name: str
    customer_name: str
    due_date: date | None
    used_on: date | None
    shipment_no: str | None
    product_lot_no: str | None
    shipped_at: datetime | None
    claim_count: int


@dataclass(frozen=True)
class LotHistory:
    lot: MaterialLot
    supplier_name: str
    inspections: list[InspectionRow]
    orders: list[UsedOrder]


def lot_inspections(db: Session, lot_id: int) -> list[InspectionRow]:
    rows = db.scalars(
        select(Inspection)
        .where(Inspection.material_lot_id == lot_id)
        .order_by(Inspection.inspected_at, Inspection.id)
    )
    return [
        InspectionRow(r.inspection_type, r.result, r.inspected_at, r.inspector, r.details)
        for r in rows
    ]


def orders_using_lot(db: Session, lot_id: int) -> list[UsedOrder]:
    """이 LOT을 쓴 제작 건(수주번호 순). 출하가 없으면 출하 칸은 비어 있다."""
    claims = (
        select(Claim.shipment_id, func.count().label("claim_count"))
        .group_by(Claim.shipment_id)
        .subquery()
    )
    rows = db.execute(
        select(
            ProductionOrder.order_no,
            ProductionOrder.work_order_no,
            ProductionOrder.product_name,
            Customer.customer_name,
            ProductionOrder.due_date,
            MaterialUsage.used_on,
            Shipment.shipment_no,
            Shipment.product_lot_no,
            Shipment.shipped_at,
            func.coalesce(claims.c.claim_count, 0).label("claim_count"),
        )
        .join(MaterialUsage, MaterialUsage.production_order_id == ProductionOrder.id)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .outerjoin(Shipment, Shipment.production_order_id == ProductionOrder.id)
        .outerjoin(claims, claims.c.shipment_id == Shipment.id)
        .where(MaterialUsage.material_lot_id == lot_id)
        .order_by(ProductionOrder.order_no, Shipment.id)
    ).all()
    return [UsedOrder(*row) for row in rows]


def lot_history(db: Session, lot_no: str) -> LotHistory | None:
    lot = db.scalars(select(MaterialLot).where(MaterialLot.lot_no == lot_no)).one_or_none()
    if lot is None:
        return None
    supplier_name = db.scalar(select(Customer.customer_name).where(Customer.id == lot.supplier_id))
    return LotHistory(
        lot=lot,
        supplier_name=supplier_name or "",
        inspections=lot_inspections(db, lot.id),
        orders=orders_using_lot(db, lot.id),
    )
