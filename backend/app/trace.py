"""LOT 추적 조회(읽기 전용): 원자재 LOT → 사용한 제작 건 → 출하·클레임 (INB-02, SHP-02).

금액(단가)은 다루지 않는다. 공정·검사 종류의 이름은 회사 프로필에서 받는다(표에는 코드만 있다).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Subquery, exists, func, or_, select
from sqlalchemy.orm import Session

from app.company import CompanyProfile, InspectionType
from app.models import (
    CadFeature,
    CadFile,
    Claim,
    Customer,
    Inspection,
    InspectionRequirement,
    MaterialLot,
    MaterialUsage,
    ProcessResult,
    ProductionOrder,
    QuoteDocument,
    Shipment,
)

# 날짜로 판단하는 것(납기 준수, 번호의 날짜)은 이 시간대의 날짜로 본다(Agent 도구와 같은 값)
TIME_ZONE = "Asia/Seoul"


def local_date(column: Any) -> Any:
    """시각 열(또는 now())을 업무 시간대의 날짜로."""
    return func.date(func.timezone(TIME_ZONE, column))


def order_finished(final_process: str | None) -> Any:
    """제작 건이 끝났는가(ProductionOrder에 거는 조건). 모든 화면이 이 조건 하나를 쓴다.

    끝남 = 마지막 공정의 종료 시각이 있거나, 출하가 있고 모두 나간 것. 마지막 공정의 시각을 적지
    않고 나간 건이 있어서, 공정만 보면 이미 나간 건이 "납기 지남"으로 세어진다.
    공정이 없는 회사(final_process가 빈 값)는 출하만 본다.
    """
    return or_(
        # 바깥 조회가 공정 실적을 함께 읽어도 안쪽은 따로 찾는다(바깥의 제작 건에만 이어진다)
        exists()
        .where(
            ProcessResult.production_order_id == ProductionOrder.id,
            ProcessResult.process_code == (final_process or ""),
            ProcessResult.ended_at.is_not(None),
        )
        .correlate(ProductionOrder),
        ProductionOrder.id.in_(select(completed_shipments().c.production_order_id)),
    )


def shipment_checks(profile: CompanyProfile) -> list[InspectionType]:
    """출하 전에 볼 검사 종류: 늘 필요한 것과, 건마다 적용 여부를 정하는 것(inspection_gaps용)."""
    return [t for t in profile.inspection_types if t.required_for_shipment or t.applies_by_order]


def inspection_decisions(db: Session, order_id: int) -> dict[str, bool]:
    """이 건에서 정한 검사 적용 여부(검사 종류 코드 → 적용하는가). 정하지 않은 종류는 없다."""
    return {
        kind: applicable
        for kind, applicable in db.execute(
            select(
                InspectionRequirement.inspection_type, InspectionRequirement.is_applicable
            ).where(InspectionRequirement.production_order_id == order_id)
        )
    }


def inspection_gaps(
    db: Session, order_id: int, checks: Sequence[InspectionType]
) -> list[InspectionType]:
    """출하에 필요한 검사 가운데 가장 최근 결과가 합격이 아닌 것(검사 기록이 없는 것 포함).

    건마다 적용 여부를 정하는 종류(applies_by_order)는 정한 값을 따른다: 적용이면 필요하고,
    해당 없음이면 묻지 않는다. 정하지 않았으면 회사 기본값(required_for_shipment)이다.
    """
    decided = inspection_decisions(db, order_id) if any(t.applies_by_order for t in checks) else {}
    required = [
        t
        for t in checks
        if (
            decided.get(t.code, t.required_for_shipment)
            if t.applies_by_order
            else t.required_for_shipment
        )
    ]
    latest: dict[str, str] = {}
    for kind, result in db.execute(
        select(Inspection.inspection_type, Inspection.result)
        .where(Inspection.production_order_id == order_id)
        .order_by(Inspection.inspected_at, Inspection.id)
    ):
        latest[kind] = result
    return [t for t in required if latest.get(t.code) != "pass"]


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


def order_target_no(many_work_orders: bool, order_no: str, work_order_no: str | None) -> str:
    """만드는 일 한 건을 가리키는 번호(검사 대상 등).

    수주 1건 = 1건인 회사는 수주번호 그대로다. 수주 1건에 여러 건을 만드는 회사는 수주번호만으로는
    구분되지 않으므로 작업지시번호(없으면 수주번호)를 쓴다.
    """
    return (work_order_no or order_no) if many_work_orders else order_no


def completed_shipments() -> Subquery:
    """만드는 일 한 건의 출하 완료 시각(열: production_order_id, shipped_at).

    [가정] 그 건에 등록된 출하(제품 LOT)가 모두 출하 완료일 때만 완료로 보고, 시각은 가장 늦은
    출하 완료 시각이다. 출하가 1건이면 그 출하의 완료 시각 그대로다(수주 1건 = 출하 1건인 회사).
    출하 예정만 등록된 LOT이 하나라도 남아 있으면 그 건은 아직 출하 전이다.
    """
    return (
        select(
            Shipment.production_order_id,
            func.max(Shipment.shipped_at).label("shipped_at"),
        )
        .group_by(Shipment.production_order_id)
        .having(func.bool_and(Shipment.shipped_at.is_not(None)))
        .subquery()
    )


@dataclass(frozen=True)
class LinkedDocuments:
    """제작 건에 적힌 도면번호·견적번호로 찾은 도면 파일과 견적서(없으면 None)."""

    drawing_file_id: int | None
    drawing_file_name: str | None
    quote_document_id: int | None
    quote_cost_status: str | None
    quote_total_amount: Decimal | None


def linked_documents(db: Session, order: ProductionOrder) -> LinkedDocuments:
    """견적번호가 같은 견적서와 그 도면. 견적서가 없으면 도면번호(Feature 값)가 같은 도면을 찾는다.

    번호가 정확히 같은 것만 잇는다. 금액은 호출한 쪽이 권한을 보고 걸러야 한다.
    """
    quote = None
    if order.quote_no:
        quote = db.scalars(
            select(QuoteDocument).where(QuoteDocument.quote_no == order.quote_no)
        ).one_or_none()
    file_id = quote.file_id if quote is not None else None
    if file_id is None and order.drawing_no:
        file_id = db.scalar(
            select(CadFeature.file_id)
            .where(CadFeature.name == "drawing_no", CadFeature.value_text == order.drawing_no)
            .order_by(CadFeature.file_id.desc())
            .limit(1)
        )
    file_name = None
    if file_id is not None:
        file_name = db.scalar(select(CadFile.file_name).where(CadFile.id == file_id))
    return LinkedDocuments(
        drawing_file_id=file_id,
        drawing_file_name=file_name,
        quote_document_id=quote.id if quote is not None else None,
        quote_cost_status=quote.cost_status if quote is not None else None,
        quote_total_amount=quote.total_amount if quote is not None else None,
    )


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
