"""공급처 품질분석 API (INB-04). 읽기 전용 집계.

공급처별 입고 LOT 수, 입고검사 불합격률, 납품 기간, 그 공급처 자재를 쓴 제작 건의 클레임 건수.
- 불합격률(%) = 가장 최근 검사 결과가 불합격인 LOT ÷ 검사받은 LOT [가정].
  검사받은 LOT이 0이면 값 없음(검사 전인 LOT은 분모에 넣지 않고 건수를 따로 돌려준다).
- 클레임 연결 = 그 공급처의 LOT을 쓴 제작 건에 접수된 클레임 수(참고값).
  원인이 그 자재라는 뜻은 아니다.
- 납품 이력(LOT 목록)은 입고관리(INB-01)의 목록을 공급처 이름으로 검색해서 본다.
- 기간을 주면 입고일로 거른다. 단가·금액은 돌려주지 않는다. "위험 공급처" 자동 판정은 하지 않는다.
권한: INB 읽기.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import Claim, Customer, Inspection, MaterialLot, MaterialUsage, Shipment
from app.permissions import require_permission
from app.quality_stats import percent

router = APIRouter(prefix="/inb", tags=["inb"])

Reader = Annotated[CurrentUser, Depends(require_permission("INB", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

PERIOD_DETAIL = "기간의 시작일이 종료일보다 뒤입니다."


class SupplierQuality(BaseModel):
    supplier_code: str
    supplier_name: str
    lot_count: int
    inspected_lot_count: int
    failed_lot_count: int
    uninspected_lot_count: int
    # 불합격률(%) = 불합격 LOT ÷ 검사받은 LOT. 검사받은 LOT이 0이면 null
    fail_rate: Decimal | None
    total_weight_kg: Decimal
    first_received_on: date
    last_received_on: date
    # 이 공급처의 LOT을 쓴 제작 건 수와 그 제작 건들의 클레임 수(참고값)
    used_order_count: int
    linked_claim_count: int


class SupplierQualityOut(BaseModel):
    data_kind: DataKind
    date_from: date | None
    date_to: date | None
    lot_count: int
    inspected_lot_count: int
    failed_lot_count: int
    fail_rate: Decimal | None
    suppliers: list[SupplierQuality]


@router.get("/supplier-quality")
def get_supplier_quality(
    _: Reader,
    db: Db,
    settings: AppSettings,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
) -> SupplierQualityOut:
    """공급처별 입고 품질(불합격률 높은 순, 같으면 LOT 많은 순). 기간은 입고일."""
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, PERIOD_DETAIL)
    conditions = []
    if date_from is not None:
        conditions.append(MaterialLot.received_on >= date_from)
    if date_to is not None:
        conditions.append(MaterialLot.received_on <= date_to)
    lots = db.execute(
        select(
            MaterialLot.id,
            MaterialLot.supplier_id,
            MaterialLot.received_on,
            MaterialLot.weight_kg,
            Customer.customer_code,
            Customer.customer_name,
        )
        .join(Customer, Customer.id == MaterialLot.supplier_id)
        .where(*conditions)
    ).all()
    lot_ids = [lot.id for lot in lots]
    latest: dict[int, str] = {}
    orders_by_lot: dict[int, set[int]] = {}
    claims_by_order: dict[int, int] = {}
    if lot_ids:
        for lot_id, result in db.execute(
            select(Inspection.material_lot_id, Inspection.result)
            .where(Inspection.material_lot_id.in_(lot_ids))
            .order_by(Inspection.inspected_at, Inspection.id)
        ):
            if lot_id is not None:
                latest[lot_id] = result
        for lot_id, order_id in db.execute(
            select(MaterialUsage.material_lot_id, MaterialUsage.production_order_id).where(
                MaterialUsage.material_lot_id.in_(lot_ids)
            )
        ):
            orders_by_lot.setdefault(lot_id, set()).add(order_id)
        claims_by_order = {
            order_id: n
            for order_id, n in db.execute(
                select(Shipment.production_order_id, func.count())
                .join(Claim, Claim.shipment_id == Shipment.id)
                .group_by(Shipment.production_order_id)
            )
        }
    groups: dict[int, list] = {}  # type: ignore[type-arg]
    for lot in lots:
        groups.setdefault(lot.supplier_id, []).append(lot)
    suppliers = []
    for rows in groups.values():
        inspected = [r for r in rows if r.id in latest]
        failed = [r for r in inspected if latest[r.id] == "fail"]
        used_orders: set[int] = set()
        for r in rows:
            used_orders |= orders_by_lot.get(r.id, set())
        suppliers.append(
            SupplierQuality(
                supplier_code=rows[0].customer_code,
                supplier_name=rows[0].customer_name,
                lot_count=len(rows),
                inspected_lot_count=len(inspected),
                failed_lot_count=len(failed),
                uninspected_lot_count=len(rows) - len(inspected),
                fail_rate=percent(len(failed), len(inspected)),
                total_weight_kg=sum((r.weight_kg for r in rows), Decimal(0)),
                first_received_on=min(r.received_on for r in rows),
                last_received_on=max(r.received_on for r in rows),
                used_order_count=len(used_orders),
                linked_claim_count=sum(claims_by_order.get(o, 0) for o in used_orders),
            )
        )
    suppliers.sort(
        key=lambda s: (
            -(s.fail_rate if s.fail_rate is not None else -1),
            -s.lot_count,
            s.supplier_code,
        )
    )
    inspected_total = sum(s.inspected_lot_count for s in suppliers)
    failed_total = sum(s.failed_lot_count for s in suppliers)
    return SupplierQualityOut(
        data_kind=settings.data_kind,
        date_from=date_from,
        date_to=date_to,
        lot_count=len(lots),
        inspected_lot_count=inspected_total,
        failed_lot_count=failed_total,
        fail_rate=percent(failed_total, inspected_total),
        suppliers=suppliers,
    )
