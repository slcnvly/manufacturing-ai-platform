"""현황 화면의 핵심 숫자·한 줄 요약·그래프 자료 API (DSH-01, DSH-02, DSH-04). 읽기 전용.

기존 표(dsh_production·dsh_quality·dsh_shipping)는 그대로 두고 그래프가 쓰는 값만 센다.
- 기간은 오늘(업무 시간대)까지의 최근 days일이다. 진행 상태처럼 "지금"인 값은 기간과 무관하다.
- 한 줄 요약은 AI가 아니라 여기서 센 값으로 만든다. Agent의 현황 도구도 같은 함수를 쓴다.
- 자료가 없는 값은 0이 아니라 null이다(화면은 "자료 없음"으로 보인다).

계산 규칙 [가정]:
- 생산량 = 그날 마지막 공정을 마친 건의 수량. 현장 화면에서 적은 양품 수량이 있으면 그 값,
  없으면 계획 수량. 수량이 하나도 없으면 null이고 건수만 센다.
  공정 기록이 없이 출하만 있는 건은 넣지 않는다.
- 불량 유형 = 불합격 검사의 내용에서 첫 구분 기호(: ( , ·) 앞의 말. 비어 있으면 "유형 안 적음".
- 출하 중량(kg) = 출하 줄의 길이 × 수량 × 규격 단중의 합. 줄이 없으면, 그 수주번호의 출하가 하나이고
  확정 수주가 모두 kg 단위일 때 그 수량. 둘 다 아니면 모른다(null).
- 납기 차이(일) = 출하일 − 납기. 양수면 늦은 것. 숨기기로 정한 환경에서는 보내지 않는다.
- 날짜 확인 필요 = 수주일이 납기나 출하일보다 뒤인 건.
권한: DSH 읽기. 금액은 다루지 않는다.
"""

import re
from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from statistics import median
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import business_settings
from app.auth_deps import CurrentUser
from app.company import final_process_code, profile_for, term
from app.config import Settings, get_settings
from app.db import get_db
from app.dsh_quality import blocked_order_count
from app.kpi_targets import effective, fail_rate_code
from app.models import (
    Claim,
    Customer,
    FieldJob,
    Inspection,
    MaterialLot,
    MemberSpec,
    ProcessResult,
    ProductionOrder,
    SalesOrder,
    Shipment,
    ShipmentLine,
)
from app.permissions import require_permission
from app.quality_stats import percent
from app.trace import local_date, order_finished, order_target_no

router = APIRouter(prefix="/dsh", tags=["dsh"])

Reader = Annotated[CurrentUser, Depends(require_permission("DSH", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]
Days = Annotated[int, Query(ge=7, le=366)]

DEFAULT_DAYS = 30
ROW_LIMIT = 500
NO_TYPE = "유형 안 적음"
NO_DATA_SUMMARY = "이 기간의 자료가 없습니다."
KG = "kg"
DAY_STEP = Decimal("0.1")
_TYPE_END = re.compile(r"[:(,·]")

# 납기 차이의 구간: (코드, 이름, 최소, 최대). None = 끝이 없다
DELAY_BUCKETS: tuple[tuple[str, str, int | None, int | None], ...] = (
    ("early", "빠름", None, -1),
    ("on_day", "당일", 0, 0),
    ("late_3", "1~3일", 1, 3),
    ("late_7", "4~7일", 4, 7),
    ("late_14", "8~14일", 8, 14),
    ("late_30", "15~30일", 15, 30),
    ("late_more", "31일 이상", 31, None),
)


class Basis(BaseModel):
    """그래프 아래에 작게 적는 자료의 범위: 실제로 들어 있는 첫날·끝날과 건수."""

    date_from: date | None
    date_to: date | None
    count: int


# ---------------------------------------------------------------- 생산


class DailyOutput(BaseModel):
    day: date
    finished_count: int
    quantity: Decimal | None


class ProductionRow(BaseModel):
    order_id: int
    order_no: str
    work_order_no: str | None
    product_name: str
    customer_name: str
    status: str  # not_started / in_progress / completed
    due_date: date | None
    overdue: bool
    process_code: str | None
    process_name: str | None
    done_process_codes: list[str]
    finished_on: date | None
    quantity: Decimal | None


class ProcessCount(BaseModel):
    process_code: str
    process_name: str
    running_count: int
    done_count: int


class ProductionCharts(BaseModel):
    days: int
    date_from: date
    date_to: date
    summary: str
    not_started_count: int
    in_progress_count: int
    completed_count: int
    overdue_count: int
    finished_count: int
    finished_quantity: Decimal | None
    processes: list[ProcessCount]
    daily: list[DailyOutput]
    rows: list[ProductionRow]
    row_total: int
    basis: Basis


def _today(db: Session) -> date:
    today: date = db.scalar(select(local_date(func.now())))  # type: ignore[assignment]
    return today


def _span(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def _basis(days: list[date]) -> Basis:
    return Basis(
        date_from=min(days, default=None), date_to=max(days, default=None), count=len(days)
    )


def number_text(value: Decimal | int) -> str:
    """요약 문장에 쓰는 숫자: 천 단위 쉼표, 뒤의 0은 뗀다."""
    text = f"{Decimal(value):,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def production_charts(
    db: Session, settings: Settings, days: int = DEFAULT_DAYS
) -> ProductionCharts:
    profile = profile_for(settings)
    final = final_process_code(profile)
    names = {p.code: p.name for p in profile.standard_processes}
    position = {code: i for i, code in enumerate(names)}
    today = _today(db)
    first = today - timedelta(days=days - 1)
    orders = db.execute(
        select(ProductionOrder, Customer.customer_name, order_finished(final)).join(
            Customer, Customer.id == ProductionOrder.customer_id
        )
    ).all()
    results: dict[int, list[tuple[str, date | None, date | None]]] = defaultdict(list)
    for order_id, code, started, ended in db.execute(
        select(
            ProcessResult.production_order_id,
            ProcessResult.process_code,
            local_date(ProcessResult.started_at),
            local_date(ProcessResult.ended_at),
        )
    ):
        results[order_id].append((code, started, ended))
    good: dict[int, Decimal] = {
        order_id: quantity
        for order_id, quantity in db.execute(
            select(FieldJob.production_order_id, func.sum(FieldJob.good_qty))
            .where(
                FieldJob.process_code == (final or ""),
                FieldJob.closed_at.is_not(None),
                FieldJob.good_qty.is_not(None),
            )
            .group_by(FieldJob.production_order_id)
        )
        if quantity is not None
    }
    counts = {"not_started": 0, "in_progress": 0, "completed": 0}
    running, done = dict.fromkeys(names, 0), dict.fromkeys(names, 0)
    overdue = 0
    rows: list[ProductionRow] = []
    by_day: dict[date, list[Decimal | None]] = defaultdict(list)
    for order, customer_name, finished in orders:
        own = results.get(order.id, [])
        ended_codes = [code for code, _, ended in own if ended is not None]
        for code in ended_codes:
            if code in done:
                done[code] += 1
        finished_on = next((ended for code, _, ended in own if code == final), None)
        quantity = good.get(order.id, order.planned_quantity)
        state = "completed" if finished else "in_progress" if own else "not_started"
        counts[state] += 1
        current = None
        if state == "in_progress":
            active = [c for c, started, ended in own if started is not None and ended is None]
            current = max(active, key=lambda c: position.get(c, len(position)), default=None)
            if current in running:
                running[current] += 1
        late = state != "completed" and order.due_date is not None and order.due_date < today
        overdue += late
        if finished_on is not None and first <= finished_on <= today:
            by_day[finished_on].append(quantity)
        elif state == "completed":
            continue  # 기간 밖에 끝난 건은 목록에 넣지 않는다
        rows.append(
            ProductionRow(
                order_id=order.id,
                order_no=order.order_no,
                work_order_no=order.work_order_no,
                product_name=order.product_name,
                customer_name=customer_name,
                status=state,
                due_date=order.due_date,
                overdue=late,
                process_code=current,
                process_name=None if current is None else names.get(current, current),
                done_process_codes=ended_codes,
                finished_on=finished_on,
                quantity=quantity,
            )
        )
    order_of = {"in_progress": 0, "not_started": 1, "completed": 2}
    rows.sort(key=lambda r: (order_of[r.status], r.due_date or date.max, r.order_no))

    def total(values: list[Decimal | None]) -> Decimal | None:
        known = [v for v in values if v is not None]
        return sum(known, Decimal(0)) if known else None

    finished_values = [v for values in by_day.values() for v in values]
    quantity_total = total(finished_values)
    busiest = max(running.items(), key=lambda item: item[1], default=("", 0))
    unit = term(profile, "production_order")
    parts = []
    if finished_values:
        made = "" if quantity_total is None else f"(수량 {number_text(quantity_total)})"
        parts.append(f"최근 {days}일 동안 {len(finished_values)}건을 끝냈습니다{made}.")
    if counts["in_progress"]:
        where = (
            f" 가장 많은 공정은 {names[busiest[0]]}({busiest[1]}건)입니다." if busiest[1] else ""
        )
        parts.append(f"지금 {counts['in_progress']}건을 만들고 있습니다.{where}")
    if overdue:
        parts.append(f"납기가 지났는데 끝나지 않은 {unit}은 {overdue}건입니다.")
    ended_days = [ended for own in results.values() for _, _, ended in own if ended is not None]
    return ProductionCharts(
        days=days,
        date_from=first,
        date_to=today,
        summary=" ".join(parts) or NO_DATA_SUMMARY,
        not_started_count=counts["not_started"],
        in_progress_count=counts["in_progress"],
        completed_count=counts["completed"],
        overdue_count=overdue,
        finished_count=len(finished_values),
        finished_quantity=quantity_total,
        processes=[
            ProcessCount(
                process_code=code,
                process_name=name,
                running_count=running[code],
                done_count=done[code],
            )
            for code, name in names.items()
        ],
        daily=[
            DailyOutput(day=day, finished_count=len(by_day[day]), quantity=total(by_day[day]))
            for day in _span(first, today)
        ]
        if finished_values
        else [],
        rows=rows[:ROW_LIMIT],
        row_total=len(rows),
        basis=_basis([day for day in ended_days if first <= day <= today]),
    )


# ---------------------------------------------------------------- 품질


class RatePoint(BaseModel):
    """한 주(월요일부터)의 검사 건수와 불량률."""

    week_start: date
    inspection_count: int
    fail_count: int
    fail_rate: Decimal


class InspectionTrend(BaseModel):
    code: str
    name: str
    inspection_count: int
    fail_count: int
    fail_rate: Decimal | None
    target: Decimal | None
    points: list[RatePoint]


class DefectBucket(BaseModel):
    name: str
    count: int
    # 많은 순서로 더한 비율(%)
    cumulative_percent: Decimal


class FailRow(BaseModel):
    inspection_id: int
    inspected_on: date
    week_start: date
    inspection_code: str
    inspection_name: str
    target_no: str
    defect_type: str
    details: str | None


class QualityCharts(BaseModel):
    days: int
    date_from: date
    date_to: date
    summary: str
    inspection_count: int
    fail_count: int
    fail_rate: Decimal | None
    blocked_order_count: int
    open_claim_count: int
    inspections: list[InspectionTrend]
    defects: list[DefectBucket]
    rows: list[FailRow]
    basis: Basis


def defect_type(details: str | None) -> str:
    head = _TYPE_END.split((details or "").strip(), maxsplit=1)[0].strip()
    return head[:30] or NO_TYPE


def quality_charts(db: Session, settings: Settings, days: int = DEFAULT_DAYS) -> QualityCharts:
    profile = profile_for(settings)
    names = {t.code: t.name for t in profile.inspection_types}
    many = profile.work_orders_per_order == "many"
    today = _today(db)
    first = today - timedelta(days=days - 1)
    day = local_date(Inspection.inspected_at)
    found = db.execute(
        select(
            Inspection,
            day,
            MaterialLot.lot_no,
            ProductionOrder.order_no,
            ProductionOrder.work_order_no,
        )
        .outerjoin(MaterialLot, MaterialLot.id == Inspection.material_lot_id)
        .outerjoin(ProductionOrder, ProductionOrder.id == Inspection.production_order_id)
        .where(day >= first, day <= today)
        .order_by(Inspection.inspected_at.desc(), Inspection.id.desc())
    ).all()
    weeks: dict[str, dict[date, list[int]]] = {code: {} for code in names}
    types: dict[str, int] = defaultdict(int)
    rows: list[FailRow] = []
    for inspection, on, lot_no, order_no, work_order_no in found:
        week = on - timedelta(days=on.weekday())
        code = inspection.inspection_type
        bucket = weeks.setdefault(code, {}).setdefault(week, [0, 0])
        bucket[0] += 1
        if inspection.result != "fail":
            continue
        bucket[1] += 1
        kind = defect_type(inspection.details)
        types[kind] += 1
        rows.append(
            FailRow(
                inspection_id=inspection.id,
                inspected_on=on,
                week_start=week,
                inspection_code=code,
                inspection_name=names.get(code, code),
                target_no=lot_no or order_target_no(many, order_no or "", work_order_no),
                defect_type=kind,
                details=inspection.details,
            )
        )
    targets = effective(db, profile)
    trends = []
    for code, by_week in weeks.items():
        checked = sum(b[0] for b in by_week.values())
        failed = sum(b[1] for b in by_week.values())
        target = targets.get(fail_rate_code(code))
        trends.append(
            InspectionTrend(
                code=code,
                name=names.get(code, code),
                inspection_count=checked,
                fail_count=failed,
                fail_rate=percent(failed, checked),
                target=None if target is None else target.target,
                points=[
                    RatePoint(
                        week_start=week,
                        inspection_count=n,
                        fail_count=bad,
                        fail_rate=percent(bad, n) or Decimal(0),
                    )
                    for week, (n, bad) in sorted(by_week.items())
                ],
            )
        )
    defects, running = [], 0
    for name, count in sorted(types.items(), key=lambda item: (-item[1], item[0])):
        running += count
        defects.append(
            DefectBucket(
                name=name, count=count, cumulative_percent=percent(running, len(rows)) or Decimal(0)
            )
        )
    open_claims = (
        db.scalar(select(func.count()).select_from(Claim).where(Claim.status == "open")) or 0
    )
    blocked = blocked_order_count(db, profile)
    rate = percent(len(rows), len(found))
    parts = []
    if found:
        parts.append(
            f"최근 {days}일 동안 검사 {len(found)}건 가운데 {len(rows)}건이 불합격입니다"
            f"(불량률 {rate}%)."
        )
    named = [d for d in defects if d.name != NO_TYPE]
    if named:
        parts.append(f"가장 많은 불량은 {named[0].name}({named[0].count}건)입니다.")
    if blocked:
        parts.append(f"검사에 합격하지 못해 출하가 막힌 건은 {blocked}건입니다.")
    return QualityCharts(
        days=days,
        date_from=first,
        date_to=today,
        summary=" ".join(parts) or NO_DATA_SUMMARY,
        inspection_count=len(found),
        fail_count=len(rows),
        fail_rate=rate,
        blocked_order_count=blocked,
        open_claim_count=open_claims,
        inspections=trends,
        defects=defects,
        rows=rows[:ROW_LIMIT],
        basis=_basis([row[1] for row in found]),
    )


# ---------------------------------------------------------------- 출하


class DailyShipments(BaseModel):
    day: date
    shipped_count: int
    weight_kg: Decimal | None


class CustomerShipments(BaseModel):
    customer_name: str
    shipped_count: int
    weight_kg: Decimal | None


class DelayBucket(BaseModel):
    code: str
    name: str
    count: int


class ShippedRow(BaseModel):
    shipment_id: int
    shipment_no: str
    order_no: str
    work_order_no: str | None
    product_name: str
    customer_name: str
    due_date: date | None
    shipped_on: date
    weight_kg: Decimal | None
    # 숨기기로 정한 환경에서는 null
    delay_days: int | None
    delay_code: str | None
    date_check_needed: bool


class ShippingCharts(BaseModel):
    days: int
    date_from: date
    date_to: date
    summary: str
    shipped_count: int
    weight_kg: Decimal | None
    # 중량을 아는 출하 수(모르는 것은 합계에 넣지 않았다)
    weighed_count: int
    overdue_count: int
    due_soon_count: int
    soon_days: int
    # 거짓이면 납기를 지킨 비율과 납기 차이를 보이지 않기로 한 환경이다(아래 값은 모두 null·빈 목록)
    delivery_rate_visible: bool
    on_time_count: int | None
    judged_count: int | None
    on_time_rate: Decimal | None
    average_delay_days: Decimal | None
    median_delay_days: Decimal | None
    date_check_count: int
    daily: list[DailyShipments]
    customers: list[CustomerShipments]
    delays: list[DelayBucket]
    rows: list[ShippedRow]
    basis: Basis


def shipment_weights(db: Session, shipment_ids: list[int]) -> dict[int, Decimal]:
    """출하 id → 중량(kg). 모르는 출하는 들어 있지 않다(계산 규칙은 모듈 설명)."""
    weights: dict[int, Decimal] = {}
    lined: set[int] = set()
    for shipment_id, total, unknown in db.execute(
        select(
            ShipmentLine.shipment_id,
            func.sum(
                ShipmentLine.length_mm
                / 1000
                * ShipmentLine.quantity
                * MemberSpec.unit_weight_kg_per_m
            ),
            func.count().filter(MemberSpec.unit_weight_kg_per_m.is_(None)),
        )
        .outerjoin(MemberSpec, MemberSpec.id == ShipmentLine.spec_id)
        .where(ShipmentLine.shipment_id.in_(shipment_ids))
        .group_by(ShipmentLine.shipment_id)
    ):
        lined.add(shipment_id)
        if not unknown and total is not None:
            weights[shipment_id] = Decimal(total)
    single = (
        select(ProductionOrder.order_no, func.min(Shipment.id).label("shipment_id"))
        .join(Shipment, Shipment.production_order_id == ProductionOrder.id)
        .group_by(ProductionOrder.order_no)
        .having(func.count() == 1)
        .subquery()
    )
    for shipment_id, quantity in db.execute(
        select(single.c.shipment_id, func.sum(SalesOrder.quantity))
        .join(SalesOrder, SalesOrder.order_no == single.c.order_no)
        .where(single.c.shipment_id.in_(shipment_ids))
        .group_by(single.c.shipment_id)
        .having(func.bool_and(func.lower(SalesOrder.unit) == KG))
    ):
        if shipment_id not in lined:
            weights[shipment_id] = Decimal(quantity)
    return weights


def delay_code(delay: int) -> str:
    for code, _, low, high in DELAY_BUCKETS:
        if (low is None or delay >= low) and (high is None or delay <= high):
            return code
    raise AssertionError("납기 차이 구간에 빈틈이 있습니다.")  # pragma: no cover


def shipping_charts(db: Session, settings: Settings, days: int = DEFAULT_DAYS) -> ShippingCharts:
    # 납기 지남·임박은 기존 출하현황과 같은 계산을 쓴다(화면마다 숫자가 다르지 않게)
    from app.dsh_shipping import shipping_status

    visible = business_settings.delivery_rate_visible(db, settings)
    status = shipping_status(db, settings, limit=0)
    today = status.today
    first = today - timedelta(days=days - 1)
    shipped_day = local_date(Shipment.shipped_at)
    found: list[Any] = list(
        db.execute(
            select(
                Shipment.id,
                Shipment.shipment_no,
                shipped_day.label("shipped_on"),
                ProductionOrder.order_no,
                ProductionOrder.work_order_no,
                ProductionOrder.product_name,
                ProductionOrder.due_date,
                local_date(ProductionOrder.order_confirmed_at).label("ordered_on"),
                Customer.customer_name,
            )
            .join(ProductionOrder, ProductionOrder.id == Shipment.production_order_id)
            .join(Customer, Customer.id == ProductionOrder.customer_id)
            .where(shipped_day >= first, shipped_day <= today)
            .order_by(Shipment.shipped_at.desc(), Shipment.id.desc())
        ).all()
    )
    weights = shipment_weights(db, [r.id for r in found])
    by_day: dict[date, list[int]] = defaultdict(list)
    by_customer: dict[str, list[int]] = defaultdict(list)
    delays: list[int] = []
    buckets = dict.fromkeys([b[0] for b in DELAY_BUCKETS], 0)
    rows = []
    for r in found:
        by_day[r.shipped_on].append(r.id)
        by_customer[r.customer_name].append(r.id)
        delay = None if r.due_date is None or not visible else (r.shipped_on - r.due_date).days
        if delay is not None:
            delays.append(delay)
            buckets[delay_code(delay)] += 1
        rows.append(
            ShippedRow(
                shipment_id=r.id,
                shipment_no=r.shipment_no,
                order_no=r.order_no,
                work_order_no=r.work_order_no,
                product_name=r.product_name,
                customer_name=r.customer_name,
                due_date=r.due_date if visible else None,
                shipped_on=r.shipped_on,
                weight_kg=weights.get(r.id),
                delay_days=delay,
                delay_code=None if delay is None else delay_code(delay),
                date_check_needed=date_check_needed(r.ordered_on, r.due_date, r.shipped_on),
            )
        )

    def weight(ids: list[int]) -> Decimal | None:
        known = [weights[i] for i in ids if i in weights]
        return sum(known, Decimal(0)) if known else None

    customers = [
        CustomerShipments(customer_name=name, shipped_count=len(ids), weight_kg=weight(ids))
        for name, ids in by_customer.items()
    ]
    customers.sort(key=lambda c: (-(c.weight_kg or 0), -c.shipped_count, c.customer_name))
    total_weight = weight([r.id for r in found])
    on_time = sum(1 for d in delays if d <= 0)
    parts = []
    if found:
        heavy = "" if total_weight is None else f", {number_text(_round(total_weight))}kg"
        parts.append(f"최근 {days}일 동안 {len(found)}건{heavy}을 출하했습니다.")
        # 건수가 많은 곳과 중량이 많은 곳이 다를 수 있다. 무엇이 많은지 함께 적는다
        what = "건수가" if total_weight is None else "중량이"
        parts.append(f"{what} 가장 많은 거래처는 {customers[0].customer_name}입니다.")
    if delays:
        parts.append(f"납기를 지킨 출하는 {len(delays)}건 가운데 {on_time}건입니다.")
    if status.overdue_count:
        parts.append(f"납기가 지났는데 나가지 않은 건은 {status.overdue_count}건입니다.")
    return ShippingCharts(
        days=days,
        date_from=first,
        date_to=today,
        summary=" ".join(parts) or NO_DATA_SUMMARY,
        shipped_count=len(found),
        weight_kg=total_weight,
        weighed_count=len(weights),
        overdue_count=status.overdue_count,
        due_soon_count=status.due_soon_count,
        soon_days=status.soon_days,
        delivery_rate_visible=visible,
        on_time_count=on_time if visible else None,
        judged_count=len(delays) if visible else None,
        on_time_rate=percent(on_time, len(delays)) if visible else None,
        average_delay_days=(
            (Decimal(sum(delays)) / len(delays)).quantize(DAY_STEP, ROUND_HALF_UP)
            if delays
            else None
        ),
        median_delay_days=Decimal(str(median(delays))) if delays else None,
        date_check_count=sum(1 for r in rows if r.date_check_needed),
        daily=[
            DailyShipments(day=day, shipped_count=len(by_day[day]), weight_kg=weight(by_day[day]))
            for day in _span(first, today)
        ]
        if found
        else [],
        customers=customers,
        delays=[
            DelayBucket(code=code, name=name, count=buckets[code])
            for code, name, _, _ in DELAY_BUCKETS
        ]
        if delays
        else [],
        rows=rows[:ROW_LIMIT],
        basis=_basis([r.shipped_on for r in found]),
    )


def _round(value: Decimal) -> Decimal:
    return value.quantize(Decimal(1), ROUND_HALF_UP)


def date_check_needed(
    ordered_on: date | None, due_date: date | None, shipped_on: date | None
) -> bool:
    """수주일이 납기나 출하일보다 뒤인가(날짜 순서가 맞지 않아 사람이 확인할 건)."""
    if ordered_on is None:
        return False
    return any(day is not None and ordered_on > day for day in (due_date, shipped_on))


# ---------------------------------------------------------------- API


@router.get("/production-charts")
def get_production_charts(
    _: Reader, db: Db, settings: AppSettings, days: Days = DEFAULT_DAYS
) -> ProductionCharts:
    return production_charts(db, settings, days)


@router.get("/quality-charts")
def get_quality_charts(
    _: Reader, db: Db, settings: AppSettings, days: Days = DEFAULT_DAYS
) -> QualityCharts:
    return quality_charts(db, settings, days)


@router.get("/shipping-charts")
def get_shipping_charts(
    _: Reader, db: Db, settings: AppSettings, days: Days = DEFAULT_DAYS
) -> ShippingCharts:
    return shipping_charts(db, settings, days)
