"""출하현황 분석 API (DSH-04). 읽기 전용 집계.

출하 완료·출하 예정·납기 준수와, 아직 출하하지 않은 제작 건 가운데 납기가 지났거나 가까운 건,
월별 출하 건수를 돌려준다.
- 납기 준수 = 출하 완료일(업무 시간대) ≤ 납기일. 납기일이 없는 출하는 판단에서 뺀다.
- "아직 출하하지 않은 건" = 출하 완료 시각이 없는 제작 건(출하 예정만 등록한 건 포함).
  납기까지 남은 날은 오늘(업무 시간대) 기준. 납기일이 없는 건은 건수만 돌려준다.
- "가까운 납기"의 기준 일수는 설정값 delivery_soon_days [가정: 7일].
권한: DSH 읽기. 금액·출하 수량은 다루지 않는다.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import business_settings
from app.auth_deps import CurrentUser
from app.company import final_process_code, profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import Customer, ProcessResult, ProductionOrder, Shipment
from app.permissions import require_permission
from app.quality_stats import percent
from app.trace import completed_shipments, local_date

router = APIRouter(prefix="/dsh", tags=["dsh"])

Reader = Annotated[CurrentUser, Depends(require_permission("DSH", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

LIST_LIMIT = 15


class MonthlyShipments(BaseModel):
    month: str
    shipped_count: int
    # 납기 비율을 숨기는 환경이면 null
    on_time_count: int | None
    late_count: int | None


class PendingOrder(BaseModel):
    # 만드는 일 한 건(수주 1건에 여러 건일 수 있어 수주번호만으로는 구분되지 않는다)
    order_id: int
    order_no: str
    work_order_no: str | None
    product_name: str
    customer_name: str
    due_date: date
    days_to_due: int
    planned_ship_date: date | None
    # 마지막 공정(포장)이 끝났는가. 공정 실적이 없으면 false
    packed: bool


class ShippingStatus(BaseModel):
    data_kind: DataKind
    today: date
    soon_days: int
    shipped_count: int
    # 거짓이면 납기를 지킨 비율을 숨기는 환경이다(아래 세 값과 월별 값이 null)
    delivery_rate_visible: bool
    on_time_count: int | None
    late_count: int | None
    no_due_date_shipped_count: int
    on_time_rate: Decimal | None
    # 출하 예정만 등록된 출하 수
    planned_count: int
    unshipped_order_count: int
    overdue_count: int
    due_soon_count: int
    no_due_date_unshipped_count: int
    monthly: list[MonthlyShipments]
    # 납기가 지났거나 soon_days 이내인 미출하 건(납기 이른 순)
    pending: list[PendingOrder]


@router.get("/shipping")
def get_shipping_status(_: Reader, db: Db, settings: AppSettings) -> ShippingStatus:
    return shipping_status(db, settings)


def shipping_status(
    db: Session, settings: Settings, *, soon_days: int | None = None, limit: int = LIST_LIMIT
) -> ShippingStatus:
    """출하 현황 집계. 화면(DSH-04)과 Agent의 납기 위험 도구가 같은 함수를 쓴다."""
    profile = profile_for(settings)
    # 기본 일수는 시스템 설정(ADM-04)에서 바꾼 값이 있으면 그 값, 없으면 환경변수의 값
    soon = (
        business_settings.int_value(db, settings, "delivery_soon_days")
        if soon_days is None
        else soon_days
    )
    visible = business_settings.delivery_rate_visible(db, settings)
    today: date = db.scalar(select(local_date(func.now())))  # type: ignore[assignment]
    shipped_rows = db.execute(
        select(local_date(Shipment.shipped_at), ProductionOrder.due_date)
        .join(ProductionOrder, ProductionOrder.id == Shipment.production_order_id)
        .where(Shipment.shipped_at.is_not(None))
    ).all()
    months: dict[str, list[int]] = {}
    on_time = late = no_due = 0
    for shipped_on, due in shipped_rows:
        bucket = months.setdefault(f"{shipped_on:%Y-%m}", [0, 0, 0])
        bucket[0] += 1
        if due is None:
            no_due += 1
        elif shipped_on <= due:
            on_time += 1
            bucket[1] += 1
        else:
            late += 1
            bucket[2] += 1
    planned_count = (
        db.scalar(select(func.count()).select_from(Shipment).where(Shipment.shipped_at.is_(None)))
        or 0
    )
    shipped_ids = select(completed_shipments().c.production_order_id)
    packed_ids = set(
        db.scalars(
            select(ProcessResult.production_order_id).where(
                ProcessResult.process_code == final_process_code(profile),
                ProcessResult.ended_at.is_not(None),
            )
        )
    )
    plans = dict(
        db.execute(
            select(Shipment.production_order_id, Shipment.planned_ship_date).where(
                Shipment.shipped_at.is_(None)
            )
        ).all()
    )
    unshipped = db.execute(
        select(ProductionOrder, Customer.customer_name)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .where(ProductionOrder.id.not_in(shipped_ids))
    ).all()
    overdue = due_soon = unshipped_no_due = 0
    pending: list[PendingOrder] = []
    for order, customer_name in unshipped:
        if order.due_date is None:
            unshipped_no_due += 1
            continue
        days = (order.due_date - today).days
        if days < 0:
            overdue += 1
        elif days <= soon:
            due_soon += 1
        else:
            continue
        pending.append(
            PendingOrder(
                order_id=order.id,
                order_no=order.order_no,
                work_order_no=order.work_order_no,
                product_name=order.product_name,
                customer_name=customer_name,
                due_date=order.due_date,
                days_to_due=days,
                planned_ship_date=plans.get(order.id),
                packed=order.id in packed_ids,
            )
        )
    pending.sort(key=lambda p: (p.days_to_due, p.order_no))
    return ShippingStatus(
        data_kind=settings.data_kind,
        today=today,
        soon_days=soon,
        shipped_count=len(shipped_rows),
        delivery_rate_visible=visible,
        on_time_count=on_time if visible else None,
        late_count=late if visible else None,
        no_due_date_shipped_count=no_due,
        on_time_rate=percent(on_time, on_time + late) if visible else None,
        planned_count=planned_count,
        unshipped_order_count=len(unshipped),
        overdue_count=overdue,
        due_soon_count=due_soon,
        no_due_date_unshipped_count=unshipped_no_due,
        monthly=[
            MonthlyShipments(
                month=m,
                shipped_count=v[0],
                on_time_count=v[1] if visible else None,
                late_count=v[2] if visible else None,
            )
            for m, v in sorted(months.items())
        ],
        pending=pending[:limit],
    )
