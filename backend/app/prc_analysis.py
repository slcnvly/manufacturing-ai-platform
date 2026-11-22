"""공정데이터 분석 API (PRC-05). 읽기 전용 집계: 공정별 소요 시간과 병목.

- 소요 시간 = 종료 − 시작. 시작·종료가 모두 있는 실적만 평균에 넣는다(없는 값을 0으로 치지 않는다).
  시작만 있는 줄은 "진행 중", 시작이 없는 줄은 "시각 누락"으로 따로 센다.
- 대기 시간 = 앞 공정 종료 → 이 공정 시작. 두 시각이 모두 있고 0 이상일 때만 평균에 넣는다.
- 기간을 주면 공정 종료 시각의 날짜(업무 시간대)로 거른다.
  진행 중·누락 건수는 기간과 무관한 지금 값이다.
- 병목 [가정]: 평균 소요 시간이 가장 긴 공정과, 지금 진행 중인 건이 가장 많은 공정을 각각 알려 준다.
  하나로 합쳐 판정하지 않는다. 수율·불량률·공정 조건(설비 값)과의 통합 분석은 자료가 없다.
- 시간은 표시용으로 소수 첫째 자리까지 반올림한다.
권한: PRC 읽기. 금액은 다루지 않는다.
"""

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.company import profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import ProcessResult
from app.permissions import require_permission
from app.quality_stats import percent
from app.trace import local_date

router = APIRouter(prefix="/prc", tags=["prc"])

Reader = Annotated[CurrentUser, Depends(require_permission("PRC", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

HOUR_STEP = Decimal("0.1")
PERIOD_DETAIL = "기간의 시작일이 종료일보다 뒤입니다."


class ProcessStat(BaseModel):
    process_code: str
    process_name: str
    is_outsourced: bool
    # 시작·종료가 모두 있는 실적 수. 0이면 시간 값은 모두 null
    measured_count: int
    average_hours: Decimal | None
    min_hours: Decimal | None
    max_hours: Decimal | None
    # 공정 평균 소요 시간의 합에서 이 공정이 차지하는 비율(%)
    share: Decimal | None
    waited_count: int
    average_wait_hours: Decimal | None
    running_count: int
    missing_time_count: int


class ProcessAnalysis(BaseModel):
    data_kind: DataKind
    date_from: date | None
    date_to: date | None
    processes: list[ProcessStat]
    total_average_hours: Decimal | None
    # 평균 소요 시간이 가장 긴 공정, 지금 진행 중인 건이 가장 많은 공정(없으면 null)
    longest_process_code: str | None
    most_running_process_code: str | None


def _hours(seconds: float) -> Decimal:
    return (Decimal(int(seconds)) / 3600).quantize(HOUR_STEP, ROUND_HALF_UP)


@router.get("/analysis")
def get_process_analysis(
    _: Reader,
    db: Db,
    settings: AppSettings,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
) -> ProcessAnalysis:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, PERIOD_DETAIL)
    profile = profile_for(settings)
    codes = [p.code for p in profile.standard_processes]
    previous = {code: codes[i - 1] for i, code in enumerate(codes) if i > 0}
    rows = db.execute(select(ProcessResult, local_date(ProcessResult.ended_at))).all()
    ended: dict[tuple[int, str], datetime] = {
        (r.production_order_id, r.process_code): r.ended_at
        for r, _day in rows
        if r.ended_at is not None
    }
    durations: dict[str, list[float]] = {c: [] for c in codes}
    waits: dict[str, list[float]] = {c: [] for c in codes}
    running = dict.fromkeys(codes, 0)
    missing = dict.fromkeys(codes, 0)
    for row, ended_on in rows:
        code = row.process_code
        if code not in durations:
            continue  # 회사 공정 목록에 없는 코드는 분석에 넣지 않는다
        if row.started_at is None:
            missing[code] += 1
            continue
        if row.ended_at is None:
            running[code] += 1
            continue
        in_period = (date_from is None or ended_on >= date_from) and (
            date_to is None or ended_on <= date_to
        )
        if not in_period:
            continue
        durations[code].append((row.ended_at - row.started_at).total_seconds())
        before = ended.get((row.production_order_id, previous.get(code, "")))
        if before is not None and row.started_at >= before:
            waits[code].append((row.started_at - before).total_seconds())
    averages = {c: sum(v) / len(v) for c, v in durations.items() if v}
    total = sum(averages.values())
    stats = []
    for process in profile.standard_processes:
        values = durations[process.code]
        waited = waits[process.code]
        average = averages.get(process.code)
        stats.append(
            ProcessStat(
                process_code=process.code,
                process_name=process.name,
                is_outsourced=process.outsourced,
                measured_count=len(values),
                average_hours=None if average is None else _hours(average),
                min_hours=_hours(min(values)) if values else None,
                max_hours=_hours(max(values)) if values else None,
                share=(
                    None if average is None or total <= 0 else percent(int(average), int(total))
                ),
                waited_count=len(waited),
                average_wait_hours=_hours(sum(waited) / len(waited)) if waited else None,
                running_count=running[process.code],
                missing_time_count=missing[process.code],
            )
        )
    longest = max(averages, key=lambda c: averages[c]) if averages else None
    busiest = max(running, key=lambda c: running[c]) if any(running.values()) else None
    return ProcessAnalysis(
        data_kind=settings.data_kind,
        date_from=date_from,
        date_to=date_to,
        processes=stats,
        total_average_hours=_hours(total) if averages else None,
        longest_process_code=longest,
        most_running_process_code=busiest,
    )
