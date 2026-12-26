"""생산성 KPI 조회 API (KPI-01): 리드타임 KPI의 기준값·목표값·현재값과 납기 준수율. 읽기 전용.

계산 규칙은 app/kpi_lead_time.py. 대상 건수와 시각 누락으로 빠진 건수를 함께 돌려준다.
권한: KPI 읽기. 금액은 다루지 않는다.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import business_settings
from app.auth_deps import CurrentUser
from app.company import profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.kpi_lead_time import DeliveryResult, LeadTimeResult, lead_times
from app.kpi_targets import ON_TIME_RATE, KpiValue, effective
from app.permissions import require_permission

router = APIRouter(prefix="/kpi", tags=["kpi"])

Reader = Annotated[CurrentUser, Depends(require_permission("KPI", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

PERIOD_DETAIL = "기간의 시작일이 종료일보다 뒤입니다."


class MonthlyOut(BaseModel):
    month: str
    count: int
    average_hours: Decimal


class LeadTimeOut(BaseModel):
    code: str
    name: str
    definition: str
    baseline_hours: Decimal | None
    target_hours: Decimal | None
    # 대상 건수(평균에 넣은 건). 0이면 average_hours는 null
    count: int
    average_hours: Decimal | None
    # 시각이 빠져 평균에서 뺀 건수, 끝이 시작보다 앞서 뺀 건수
    excluded_missing: int
    excluded_invalid: int
    monthly: list[MonthlyOut]


class MonthlyDeliveryOut(BaseModel):
    month: str
    judged_count: int
    on_time_rate: Decimal


class DeliveryOut(BaseModel):
    # 거짓이면 납기를 지킨 비율을 숨기는 환경이다(ADM-04). 건수·비율은 null, 월별은 빈 목록
    visible: bool
    shipped_count: int
    on_time_count: int | None
    late_count: int | None
    no_due_date_count: int
    on_time_rate: Decimal | None
    baseline: Decimal | None
    target: Decimal | None
    monthly: list[MonthlyDeliveryOut]


class LeadTimesOut(BaseModel):
    data_kind: DataKind
    date_from: date | None
    date_to: date | None
    lead_times: list[LeadTimeOut]
    delivery: DeliveryOut


def lead_time_out(result: LeadTimeResult) -> LeadTimeOut:
    return LeadTimeOut(
        code=result.code,
        name=result.name,
        definition=result.definition,
        baseline_hours=result.baseline_hours,
        target_hours=result.target_hours,
        count=result.count,
        average_hours=result.average_hours,
        excluded_missing=result.excluded_missing,
        excluded_invalid=result.excluded_invalid,
        monthly=[
            MonthlyOut(month=m.month, count=m.count, average_hours=m.average_hours)
            for m in result.monthly
        ],
    )


def delivery_out(result: DeliveryResult, goal: KpiValue, visible: bool) -> DeliveryOut:
    return DeliveryOut(
        visible=visible,
        shipped_count=result.shipped_count,
        on_time_count=result.on_time_count if visible else None,
        late_count=result.late_count if visible else None,
        no_due_date_count=result.no_due_date_count,
        on_time_rate=result.on_time_rate if visible else None,
        baseline=goal.baseline if visible else None,
        target=goal.target if visible else None,
        monthly=[
            MonthlyDeliveryOut(
                month=m.month, judged_count=m.judged_count, on_time_rate=m.on_time_rate
            )
            for m in result.monthly
        ]
        if visible
        else [],
    )


@router.get("/lead-times")
def get_lead_times(
    _: Reader,
    db: Db,
    settings: AppSettings,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
) -> LeadTimesOut:
    """리드타임 KPI와 납기 준수율. 기간은 끝 시각(없으면 출하 완료 시각)의 날짜로 거른다."""
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, PERIOD_DETAIL)
    profile = profile_for(settings)
    results, delivery = lead_times(db, profile, date_from, date_to)
    return LeadTimesOut(
        data_kind=settings.data_kind,
        date_from=date_from,
        date_to=date_to,
        lead_times=[lead_time_out(r) for r in results],
        delivery=delivery_out(
            delivery,
            effective(db, profile)[ON_TIME_RATE],
            business_settings.delivery_rate_visible(db, settings),
        ),
    )
