"""KPI 목록과 기준값·목표값 (KPI-03). 리드타임(KPI-01)·품질(KPI-02) 화면이 함께 쓴다.

- KPI 목록은 회사 프로필에서 만든다: 리드타임 KPI(시간), 검사 종류별 불량률·첫 검사 합격률(%),
  클레임 발생률(%), 납기 준수율(%). 코드에 회사별 값은 없다.
- 기준값·목표값은 kpi_targets 표의 가장 최근 줄. 줄이 없으면 회사 프로필의 기본값(리드타임만 있다).
  값이 없으면 "정하지 않음"이다(0으로 보지 않는다).
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.company import CompanyProfile
from app.models import KpiTarget, User

Unit = Literal["hours", "percent"]
Direction = Literal["lower", "higher"]  # 낮을수록 좋다 / 높을수록 좋다

CLAIM_RATE = "claim_rate"
ON_TIME_RATE = "on_time_rate"


def fail_rate_code(inspection_type: str) -> str:
    return f"fail_rate.{inspection_type}"


def first_pass_rate_code(inspection_type: str) -> str:
    return f"first_pass_rate.{inspection_type}"


@dataclass(frozen=True)
class KpiDefinition:
    code: str
    name: str
    group: Literal["lead_time", "quality", "delivery"]
    unit: Unit
    direction: Direction
    default_baseline: Decimal | None = None
    default_target: Decimal | None = None


@dataclass(frozen=True)
class KpiValue:
    baseline: Decimal | None
    target: Decimal | None
    # None이면 회사 설정의 기본값을 쓰고 있다(화면에서 정한 적이 없다)
    set_at: datetime | None = None
    set_by: str | None = None
    note: str | None = None


def catalog(profile: CompanyProfile) -> list[KpiDefinition]:
    items = [
        KpiDefinition(
            k.code, k.name, "lead_time", "hours", "lower", k.baseline_hours, k.target_hours
        )
        for k in profile.lead_time_kpis
    ]
    for kind in profile.inspection_types:
        items.append(
            KpiDefinition(
                fail_rate_code(kind.code), f"{kind.name} 불량률", "quality", "percent", "lower"
            )
        )
        items.append(
            KpiDefinition(
                first_pass_rate_code(kind.code),
                f"{kind.name} 첫 검사 합격률",
                "quality",
                "percent",
                "higher",
            )
        )
    items.append(KpiDefinition(CLAIM_RATE, "클레임 발생률", "quality", "percent", "lower"))
    items.append(KpiDefinition(ON_TIME_RATE, "납기 준수율", "delivery", "percent", "higher"))
    return items


def effective(db: Session, profile: CompanyProfile) -> dict[str, KpiValue]:
    """KPI 코드 → 지금 쓰는 기준값·목표값."""
    values = {d.code: KpiValue(d.default_baseline, d.default_target) for d in catalog(profile)}
    rows = db.execute(
        select(KpiTarget, User.display_name)
        .outerjoin(User, User.id == KpiTarget.created_by)
        .order_by(KpiTarget.id)
    ).all()
    for row, user_name in rows:
        if row.kpi_code in values:
            values[row.kpi_code] = KpiValue(
                row.baseline_value, row.target_value, row.created_at, user_name, row.note
            )
    return values
