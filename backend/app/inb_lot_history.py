"""원자재 이력조회 API (INB-02). 읽기 전용.

원자재 LOT 번호 하나로 입고 → 입고검사 → 사용한 제작 건 → 출하(제품 LOT) → 클레임 건수를 보여준다.
품질 문제가 생긴 LOT의 영향 범위(제작 건·출하·고객사 수)를 함께 돌려준다.
단가는 돌려주지 않는다(입고관리 화면에서만, 권한 있는 역할에게). 권한: INB 읽기.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.company import profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.permissions import require_permission
from app.trace import lot_history

router = APIRouter(prefix="/inb", tags=["inb"])

Reader = Annotated[CurrentUser, Depends(require_permission("INB", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

LOT_NOT_FOUND_DETAIL = "원자재 LOT을 찾을 수 없습니다."


class LotInfo(BaseModel):
    lot_no: str
    received_on: date
    supplier_name: str
    material_grade: str
    spec: str
    weight_kg: Decimal
    mill_cert_no: str | None
    data_source: str


class InspectionOut(BaseModel):
    inspection_type: str
    inspection_name: str
    result: str
    inspected_at: datetime
    inspector: str | None
    details: str | None


class UsedOrderOut(BaseModel):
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


class Impact(BaseModel):
    """이 LOT의 영향 범위."""

    order_count: int
    shipped_count: int
    not_shipped_count: int
    customer_count: int
    claim_count: int


class LotHistoryOut(BaseModel):
    data_kind: DataKind
    lot: LotInfo
    # 가장 최근 검사 결과. 검사 기록이 없으면 null
    latest_inspection: str | None
    inspections: list[InspectionOut]
    orders: list[UsedOrderOut]
    impact: Impact


@router.get("/lot-history")
def get_lot_history(
    _: Reader,
    db: Db,
    settings: AppSettings,
    lot_no: Annotated[str, Query(min_length=1, max_length=50)],
) -> LotHistoryOut:
    history = lot_history(db, lot_no.strip())
    if history is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, LOT_NOT_FOUND_DETAIL)
    names = {t.code: t.name for t in profile_for(settings).inspection_types}
    lot = history.lot
    shipped = [o for o in history.orders if o.shipped_at is not None]
    return LotHistoryOut(
        data_kind=settings.data_kind,
        lot=LotInfo(
            lot_no=lot.lot_no,
            received_on=lot.received_on,
            supplier_name=history.supplier_name,
            material_grade=lot.material_grade,
            spec=lot.spec,
            weight_kg=lot.weight_kg,
            mill_cert_no=lot.mill_cert_no,
            data_source=lot.data_source,
        ),
        latest_inspection=history.inspections[-1].result if history.inspections else None,
        inspections=[
            InspectionOut(
                inspection_type=i.inspection_type,
                inspection_name=names.get(i.inspection_type, i.inspection_type),
                result=i.result,
                inspected_at=i.inspected_at,
                inspector=i.inspector,
                details=i.details,
            )
            for i in history.inspections
        ],
        orders=[UsedOrderOut(**o.__dict__) for o in history.orders],
        impact=Impact(
            order_count=len({o.order_no for o in history.orders}),
            shipped_count=len(shipped),
            not_shipped_count=len({o.order_no for o in history.orders if o.shipped_at is None}),
            customer_count=len({o.customer_name for o in history.orders}),
            claim_count=sum(o.claim_count for o in history.orders),
        ),
    )
