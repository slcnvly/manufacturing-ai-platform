"""품질 집계(읽기 전용): 검사 종류별 합격·불합격, 첫 검사 합격률, 클레임 발생률.

품질현황 분석(DSH-02)과 품질 KPI 조회(KPI-02)가 같은 계산을 쓴다. 금액은 다루지 않는다.

계산 규칙 [가정] (decisions-for-pm.md 30번):
- 불량률(%) = 불합격 검사 건수 ÷ 검사 건수. 재검사도 1건으로 센다. 검사가 0건이면 값 없음.
- 첫 검사 합격률(%) = 그 종류의 첫 검사에서 합격한 대상 수 ÷ 그 종류의 검사를 받은 대상 수.
  대상은 원자재 LOT 또는 제작 건이다. 받은 대상이 0이면 값 없음.
- 클레임 발생률(%) = 클레임이 1건 이상 있는 출하 ÷ 출하 완료. 출하 완료가 0건이면 값 없음.
- 기간을 주면 검사는 검사 시각, 클레임은 접수일, 출하는 출하 완료 시각의 날짜(업무 시간대)로 거른다.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.company import CompanyProfile
from app.models import Claim, Inspection, Shipment
from app.trace import local_date

RATE_STEP = Decimal("0.1")


def percent(part: int, total: int) -> Decimal | None:
    """분모가 0이면 None(0%로 치지 않는다)."""
    if total == 0:
        return None
    return (Decimal(part) * 100 / total).quantize(RATE_STEP, ROUND_HALF_UP)


@dataclass(frozen=True)
class InspectionStat:
    code: str
    name: str
    target: str
    required_for_shipment: bool
    inspection_count: int
    fail_count: int
    fail_rate: Decimal | None
    target_count: int
    first_pass_count: int
    first_pass_rate: Decimal | None


@dataclass(frozen=True)
class ClaimStat:
    shipped_count: int
    claim_count: int
    claimed_shipment_count: int
    claim_rate: Decimal | None


def _between(column: Any, date_from: date | None, date_to: date | None) -> list[Any]:
    conditions: list[Any] = []
    if date_from is not None:
        conditions.append(column >= date_from)
    if date_to is not None:
        conditions.append(column <= date_to)
    return conditions


def inspection_stats(
    db: Session,
    profile: CompanyProfile,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[InspectionStat]:
    rows = db.execute(
        select(
            Inspection.inspection_type,
            func.coalesce(Inspection.material_lot_id, -Inspection.production_order_id),
            Inspection.result,
        )
        .where(*_between(local_date(Inspection.inspected_at), date_from, date_to))
        .order_by(Inspection.inspected_at, Inspection.id)
    ).all()
    by_type: dict[str, list[tuple[int, str]]] = {}
    for kind, target_id, result in rows:
        by_type.setdefault(kind, []).append((target_id, result))
    stats = []
    known: Sequence[tuple[str, str, str, bool]] = [
        (t.code, t.name, t.target, t.required_for_shipment) for t in profile.inspection_types
    ]
    # 회사 프로필에 없는 종류 코드로 들어온 검사도 숨기지 않는다
    extra = [
        (code, code, "", False) for code in sorted(by_type) if code not in {k[0] for k in known}
    ]
    for code, name, target, required in [*known, *extra]:
        items = by_type.get(code, [])
        first: dict[int, str] = {}
        for target_id, result in items:
            first.setdefault(target_id, result)
        fails = sum(1 for _t, result in items if result == "fail")
        passed_first = sum(1 for result in first.values() if result == "pass")
        stats.append(
            InspectionStat(
                code=code,
                name=name,
                target=target,
                required_for_shipment=required,
                inspection_count=len(items),
                fail_count=fails,
                fail_rate=percent(fails, len(items)),
                target_count=len(first),
                first_pass_count=passed_first,
                first_pass_rate=percent(passed_first, len(first)),
            )
        )
    return stats


def claim_stat(
    db: Session, date_from: date | None = None, date_to: date | None = None
) -> ClaimStat:
    shipped = (
        db.scalar(
            select(func.count())
            .select_from(Shipment)
            .where(
                Shipment.shipped_at.is_not(None),
                *_between(local_date(Shipment.shipped_at), date_from, date_to),
            )
        )
        or 0
    )
    claims = db.execute(
        select(func.count(), func.count(func.distinct(Claim.shipment_id))).where(
            *_between(Claim.received_on, date_from, date_to)
        )
    ).one()
    return ClaimStat(
        shipped_count=shipped,
        claim_count=claims[0],
        claimed_shipment_count=claims[1],
        claim_rate=percent(claims[1], shipped),
    )
