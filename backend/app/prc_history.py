"""공정이력조회 API (PRC-04). 읽기 전용.

번호 하나로 제작 건의 공정 진행 이력을 찾는다: 수주번호·작업지시번호(제작 건 1건),
제품 LOT·출하번호(그 출하의 제작 건 1건), 원자재 LOT 번호(그 LOT을 쓴 제작 건 여러 건).
번호는 정확히 일치해야 한다(일부만 알면 /prc/number-candidates로 후보를 고른다).
공정 줄은 공정실적관리(PRC-01)와 같은 모양이고, 앞 공정이 끝난 뒤
이 공정을 시작할 때까지의 대기 시간을 더한다(두 시각이 모두 있을 때만, 없으면 null).
권한: PRC 읽기. 금액은 다루지 않는다.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import Claim, MaterialLot, MaterialUsage, ProductionOrder, Shipment
from app.permissions import require_permission
from app.prc_results import OrderProgress, ProcessOut, order_processes
from app.trace import linked_documents

router = APIRouter(prefix="/prc", tags=["prc"])

Reader = Annotated[CurrentUser, Depends(require_permission("PRC", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

NOT_FOUND_DETAIL = (
    "수주번호·작업지시번호·제품 LOT·출하번호·원자재 LOT 가운데 일치하는 것이 없습니다."
)
MAX_ORDERS = 50
CANDIDATES_PER_KIND = 5


class HistoryProcess(ProcessOut):
    # 앞 공정 종료 → 이 공정 시작까지(초). 두 시각이 모두 있을 때만, 첫 공정은 null
    wait_seconds: int | None


class OrderHistory(BaseModel):
    order: OrderProgress
    product_lot_no: str | None
    shipped_at: datetime | None
    claim_count: int
    # 제작 건에 적힌 도면번호·견적번호와, 번호가 같은 도면 파일·견적서(없으면 null). 금액은 없다
    drawing_no: str | None
    quote_no: str | None
    drawing_file_id: int | None
    quote_document_id: int | None
    processes: list[HistoryProcess]


class ProcessHistoryOut(BaseModel):
    data_kind: DataKind
    # order / work_order / product_lot / shipment / material_lot
    matched_by: str
    orders: list[OrderHistory]
    # 원자재 LOT으로 찾았을 때 50건을 넘으면 true
    truncated: bool


def _find(db: Session, key: str) -> tuple[str, list[ProductionOrder]]:
    # 수주번호: 수주 1건에 만드는 일이 여러 건이면 모두 보여 준다(순번 순)
    by_order = db.scalars(
        select(ProductionOrder)
        .where(ProductionOrder.order_no == key)
        .order_by(ProductionOrder.work_order_seq)
    ).all()
    if by_order:
        return "order", list(by_order)
    order = db.scalars(
        select(ProductionOrder).where(ProductionOrder.work_order_no == key)
    ).one_or_none()
    if order is not None:
        return "work_order", [order]
    for matched_by, column in (
        ("product_lot", Shipment.product_lot_no),
        ("shipment", Shipment.shipment_no),
    ):
        order = db.scalars(
            select(ProductionOrder)
            .join(Shipment, Shipment.production_order_id == ProductionOrder.id)
            .where(column == key)
        ).one_or_none()
        if order is not None:
            return matched_by, [order]
    orders = db.scalars(
        select(ProductionOrder)
        .join(MaterialUsage, MaterialUsage.production_order_id == ProductionOrder.id)
        .join(MaterialLot, MaterialLot.id == MaterialUsage.material_lot_id)
        .where(MaterialLot.lot_no == key)
        .order_by(ProductionOrder.order_no)
    ).all()
    return "material_lot", list(orders)


class NumberCandidate(BaseModel):
    # order(수주번호) / work_order(작업지시번호) / product_lot(제품 LOT) / shipment(출하번호) /
    # material_lot(원자재 LOT)
    kind: str
    number: str
    # 그 번호가 무엇의 번호인지 알아보게 하는 짧은 글(품명·고객사 또는 재질·규격)
    label: str


class NumberCandidates(BaseModel):
    items: list[NumberCandidate]


@router.get("/number-candidates")
def list_number_candidates(
    _: Reader,
    db: Db,
    settings: AppSettings,
    q: Annotated[str, Query(min_length=2, max_length=50)],
    material_lots: bool = True,
) -> NumberCandidates:
    """번호의 일부로 후보를 찾는다(PRC-04 공정이력조회, SHP-02 LOT추적관리).

    번호 전체를 기억하지 못해도 고를 수 있게, 일부가 들어간 번호를 종류마다 최대 5개씩 준다.
    material_lots=false면 원자재 LOT은 뺀다(LOT추적관리는 원자재 LOT으로 찾지 않는다).
    """
    like = f"%{q.strip()}%"
    kind = settings.data_kind
    items: list[NumberCandidate] = []
    seen: set[tuple[str, str]] = set()

    def add(name: str, number: str | None, label: str) -> None:
        if number and (name, number) not in seen:
            seen.add((name, number))
            items.append(NumberCandidate(kind=name, number=number, label=label))

    for name, column in (
        ("order", ProductionOrder.order_no),
        ("work_order", ProductionOrder.work_order_no),
    ):
        rows = db.execute(
            select(column, ProductionOrder.product_name)
            .where(column.ilike(like), ProductionOrder.data_source == kind)
            .distinct()
            .order_by(column)
            .limit(CANDIDATES_PER_KIND)
        ).all()
        for number, product_name in rows:
            add(name, number, product_name)
    for name, column in (
        ("product_lot", Shipment.product_lot_no),
        ("shipment", Shipment.shipment_no),
    ):
        rows = db.execute(
            select(column, ProductionOrder.product_name)
            .join(ProductionOrder, ProductionOrder.id == Shipment.production_order_id)
            .where(column.ilike(like), ProductionOrder.data_source == kind)
            .order_by(column)
            .limit(CANDIDATES_PER_KIND)
        ).all()
        for number, product_name in rows:
            add(name, number, product_name)
    if material_lots:
        lots = db.execute(
            select(MaterialLot.lot_no, MaterialLot.material_grade, MaterialLot.spec)
            .where(MaterialLot.lot_no.ilike(like), MaterialLot.data_source == kind)
            .order_by(MaterialLot.lot_no)
            .limit(CANDIDATES_PER_KIND)
        ).all()
        for lot_no, grade, spec in lots:
            add("material_lot", lot_no, f"{grade} {spec}")
    return NumberCandidates(items=items)


@router.get("/recent-numbers")
def list_recent_numbers(_: Reader, db: Db, settings: AppSettings) -> NumberCandidates:
    """최근에 만든 건의 수주번호(PRC-04 공정이력조회가 찾기 전에 기본으로 보여 준다).

    최근 것부터, 수주번호마다 한 줄. 건수는 번호 후보의 종류별 건수의 두 배까지다.
    """
    rows = db.execute(
        select(ProductionOrder.order_no, ProductionOrder.product_name, ProductionOrder.id)
        .where(ProductionOrder.data_source == settings.data_kind)
        .order_by(ProductionOrder.id.desc())
        .limit(CANDIDATES_PER_KIND * 20)
    ).all()
    items: dict[str, NumberCandidate] = {}
    for order_no, product_name, _id in rows:
        if order_no not in items and len(items) < CANDIDATES_PER_KIND * 2:
            items[order_no] = NumberCandidate(kind="order", number=order_no, label=product_name)
    return NumberCandidates(items=list(items.values()))


@router.get("/history")
def get_process_history(
    _: Reader,
    db: Db,
    settings: AppSettings,
    q: Annotated[str, Query(min_length=1, max_length=50)],
) -> ProcessHistoryOut:
    matched_by, orders = _find(db, q.strip())
    if not orders:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND_DETAIL)
    result = []
    for order in orders[:MAX_ORDERS]:
        detail = order_processes(db, order, settings)
        shipment = db.scalars(
            select(Shipment).where(Shipment.production_order_id == order.id).order_by(Shipment.id)
        ).first()
        claims = (
            db.scalar(
                select(func.count())
                .select_from(Claim)
                .join(Shipment, Shipment.id == Claim.shipment_id)
                .where(Shipment.production_order_id == order.id)
            )
            or 0
        )
        linked = linked_documents(db, order)
        processes: list[HistoryProcess] = []
        previous_end: datetime | None = None
        for index, row in enumerate(detail.processes):
            wait = None
            if index > 0 and previous_end is not None and row.started_at is not None:
                wait = int((row.started_at - previous_end).total_seconds())
            processes.append(HistoryProcess(**row.model_dump(), wait_seconds=wait))
            previous_end = row.ended_at
        result.append(
            OrderHistory(
                order=detail.order,
                product_lot_no=shipment.product_lot_no if shipment else None,
                shipped_at=shipment.shipped_at if shipment else None,
                claim_count=claims,
                drawing_no=order.drawing_no,
                quote_no=order.quote_no,
                drawing_file_id=linked.drawing_file_id,
                quote_document_id=linked.quote_document_id,
                processes=processes,
            )
        )
    return ProcessHistoryOut(
        data_kind=settings.data_kind,
        matched_by=matched_by,
        orders=result,
        truncated=len(orders) > MAX_ORDERS,
    )
