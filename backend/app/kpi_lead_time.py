"""리드타임 KPI 계산 (KPI-01). 읽기 전용, 금액 없음.

정의(시작·끝 시각, 기준값·목표값)는 회사 프로필의 lead_time_kpis에서 받는다.

시각 이름:
- order_confirmed      = 제작 건의 수주 확정 시각
- work_order_confirmed = 제작 건의 작업지시 확정 시각
- packed               = 마지막 공정(회사 프로필의 포장 공정)의 종료 시각
- shipped              = 출하 완료 시각

계산 규칙 [가정]:
- 후보 = 끝 시각이 있거나 출하가 완료된 제작 건(출하했는데 끝 시각이 없는 건을 놓치지 않으려고).
- 시작·끝 가운데 하나라도 없으면 평균에서 빼고 "시각 누락" 건수로 센다(0시간으로 치지 않는다).
- 끝이 시작보다 앞서면 평균에서 빼고 "시각 순서 오류" 건수로 센다.
  수주 확정일이 납기보다 늦은 건도 날짜 순서가 맞지 않으므로 수주부터 재는 KPI에서는 뺀다.
- 평균 = Σ(끝 − 시작) ÷ 대상 건수. 시간 단위, 화면 표시용으로 소수 첫째 자리까지 반올림한다.
- 기간을 주면 끝 시각(없으면 출하 완료 시각)의 날짜(업무 시간대)로 거른다.
- 납기 준수 = 출하 완료일(업무 시간대) ≤ 납기일. 납기일이 없는 출하는 판단에서 뺀다.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.company import CompanyProfile, LeadTimeKpi, final_process_code
from app.kpi_targets import effective
from app.models import ProcessResult, ProductionOrder
from app.trace import TIME_ZONE, completed_shipments, local_date

HOUR_STEP = Decimal("0.1")
RATE_STEP = Decimal("0.1")


@dataclass(frozen=True)
class OrderTimes:
    order_confirmed: datetime | None
    work_order_confirmed: datetime | None
    packed: datetime | None
    shipped: datetime | None
    packed_on: date | None
    shipped_on: date | None
    due_date: date | None

    def at(self, name: str) -> datetime | None:
        value: datetime | None = getattr(self, name)
        return value


@dataclass(frozen=True)
class MonthlyLeadTime:
    month: str  # YYYY-MM (끝 시각 기준)
    count: int
    average_hours: Decimal


@dataclass(frozen=True)
class LeadTimeResult:
    code: str
    name: str
    definition: str
    baseline_hours: Decimal | None
    target_hours: Decimal | None
    # 대상 건수(평균에 넣은 건). 0이면 average_hours는 None
    count: int
    average_hours: Decimal | None
    excluded_missing: int
    excluded_invalid: int
    monthly: list[MonthlyLeadTime]


@dataclass(frozen=True)
class MonthlyDelivery:
    month: str  # YYYY-MM (출하 완료일 기준)
    judged_count: int
    on_time_rate: Decimal


@dataclass(frozen=True)
class DeliveryResult:
    shipped_count: int
    on_time_count: int
    late_count: int
    no_due_date_count: int
    # 납기 준수율(%) = 납기 안 ÷ (납기 안 + 납기 넘김). 판단한 건이 0이면 None
    on_time_rate: Decimal | None
    monthly: list[MonthlyDelivery]


def order_times(db: Session, profile: CompanyProfile) -> list[OrderTimes]:
    """제작 건마다 리드타임에 쓰는 시각. 출하·공정 실적이 없으면 그 칸은 None."""
    packing = (
        select(ProcessResult.production_order_id, ProcessResult.ended_at)
        .where(ProcessResult.process_code == final_process_code(profile))
        .subquery()
    )
    # 만드는 일 한 건의 출하 완료 시각(출하가 여럿이면 모두 끝난 때의 가장 늦은 시각, app/trace.py)
    shipped = completed_shipments()
    rows = db.execute(
        select(
            ProductionOrder.order_confirmed_at,
            ProductionOrder.work_order_confirmed_at,
            packing.c.ended_at,
            shipped.c.shipped_at,
            local_date(packing.c.ended_at),
            local_date(shipped.c.shipped_at),
            ProductionOrder.due_date,
        )
        .outerjoin(packing, packing.c.production_order_id == ProductionOrder.id)
        .outerjoin(shipped, and_(shipped.c.production_order_id == ProductionOrder.id))
    ).all()
    return [OrderTimes(*row) for row in rows]


def _hours(seconds: Decimal, count: int) -> Decimal:
    return (seconds / count / 3600).quantize(HOUR_STEP, ROUND_HALF_UP)


def _in_period(day: date | None, date_from: date | None, date_to: date | None) -> bool:
    if date_from is None and date_to is None:
        return True
    if day is None:
        return False
    return (date_from is None or day >= date_from) and (date_to is None or day <= date_to)


def _ordered_after_due(row: OrderTimes) -> bool:
    if row.order_confirmed is None or row.due_date is None:
        return False
    return row.order_confirmed.astimezone(ZoneInfo(TIME_ZONE)).date() > row.due_date


def lead_time(
    kpi: LeadTimeKpi,
    times: Sequence[OrderTimes],
    date_from: date | None = None,
    date_to: date | None = None,
) -> LeadTimeResult:
    total = Decimal(0)
    count = missing = invalid = 0
    by_month: dict[str, list[Decimal]] = defaultdict(list)
    for row in times:
        start, end = row.at(kpi.start), row.at(kpi.end)
        if end is None and row.shipped is None:
            continue  # 아직 끝나지 않은 건은 후보가 아니다
        day = (row.packed_on if kpi.end == "packed" else row.shipped_on) if end else None
        if not _in_period(day or row.shipped_on, date_from, date_to):
            continue
        if start is None or end is None:
            missing += 1
            continue
        if end < start or (kpi.start == "order_confirmed" and _ordered_after_due(row)):
            invalid += 1
            continue
        seconds = Decimal(int((end - start).total_seconds()))
        total += seconds
        count += 1
        if day is not None:
            by_month[f"{day:%Y-%m}"].append(seconds)
    return LeadTimeResult(
        code=kpi.code,
        name=kpi.name,
        definition=kpi.definition,
        baseline_hours=kpi.baseline_hours,
        target_hours=kpi.target_hours,
        count=count,
        average_hours=_hours(total, count) if count else None,
        excluded_missing=missing,
        excluded_invalid=invalid,
        monthly=[
            MonthlyLeadTime(month, len(values), _hours(sum(values, Decimal(0)), len(values)))
            for month, values in sorted(by_month.items())
        ],
    )


def delivery(
    times: Sequence[OrderTimes], date_from: date | None = None, date_to: date | None = None
) -> DeliveryResult:
    shipped = [
        r for r in times if r.shipped is not None and _in_period(r.shipped_on, date_from, date_to)
    ]
    judged = [
        (r.shipped_on, r.due_date)
        for r in shipped
        if r.due_date is not None and r.shipped_on is not None
    ]
    on_time = sum(1 for shipped_on, due_date in judged if shipped_on <= due_date)
    by_month: dict[str, list[bool]] = defaultdict(list)
    for shipped_on, due_date in judged:
        by_month[f"{shipped_on:%Y-%m}"].append(shipped_on <= due_date)

    def rate_of(good: int, total: int) -> Decimal:
        return (Decimal(good) * 100 / total).quantize(RATE_STEP, ROUND_HALF_UP)

    return DeliveryResult(
        shipped_count=len(shipped),
        on_time_count=on_time,
        late_count=len(judged) - on_time,
        no_due_date_count=len(shipped) - len(judged),
        on_time_rate=rate_of(on_time, len(judged)) if judged else None,
        monthly=[
            MonthlyDelivery(month, len(kept), rate_of(sum(kept), len(kept)))
            for month, kept in sorted(by_month.items())
        ],
    )


def lead_times(
    db: Session,
    profile: CompanyProfile,
    date_from: date | None = None,
    date_to: date | None = None,
) -> tuple[list[LeadTimeResult], DeliveryResult]:
    times = order_times(db, profile)
    # 기준값·목표값은 KPI 관리(KPI-03)에서 정한 값이 있으면 그 값, 없으면 회사 프로필의 기본값
    targets = effective(db, profile)
    results = [
        lead_time(
            replace(
                kpi,
                baseline_hours=targets[kpi.code].baseline,
                target_hours=targets[kpi.code].target,
            ),
            times,
            date_from,
            date_to,
        )
        for kpi in profile.lead_time_kpis
    ]
    return results, delivery(times, date_from, date_to)
