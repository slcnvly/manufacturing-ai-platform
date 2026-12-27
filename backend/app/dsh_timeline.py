"""설비 화면의 핵심 숫자·한 줄 요약·상태 띠·생산속도 추이 API (DSH-03). 읽기 전용.

설비마다 최근 window_minutes분의 상태를 구간으로 나눠 준다(가동·대기·정지·알람·통신 끊김).
- 상태 행(equipment_telemetry)의 간격이 iot_gap_seconds보다 길면 그 사이는 "통신 끊김"이다.
  마지막 수신 뒤 iot_stale_after_seconds가 지났으면 거기서부터 지금까지도 통신 끊김이다.
- 바깥 상태 서버에서 읽는 라인은 상태 행이 없는 시간을 모두 "기록 없음"으로 준다(창의 시작부터
  첫 기록까지도). 왜 없는지(수집지연, 수집기 멈춤, 저장하기 전)를 짐작하지 않는다. 신호는 왔지만
  상태 기록이 하나도 없는 라인은 창 전체가 "기록 없음"이다.
- 그 밖의 설비는 창의 시작 전 상태를 모르면 비워 둔다. 한 번도 신호가 없던 설비는
  never_connected다.
- 생산속도 = 이름이 speed로 시작하는 측정값의 평균(창을 같은 길이로 나눈 칸마다). 없으면 빈 목록.
- 바깥 상태 서버에서 읽는 라인은 설비 상태 쪽 DB(app/iot/ext_status/store.py)에서 읽는다.
권한: DSH 읽기.
"""

import logging
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.company import EquipmentSpec, profile_for
from app.config import Settings, get_settings
from app.db import get_db
from app.dsh_ext_status import collection_switched_off
from app.iot.ext_status.store import get_status_db
from app.models import EquipmentTelemetry, ExtStatusCursor, ExtStatusSnapshot
from app.permissions import require_permission
from app.quality_stats import percent

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/dsh", tags=["dsh"])

Reader = Annotated[CurrentUser, Depends(require_permission("DSH", "read"))]
Db = Annotated[Session, Depends(get_db)]
StatusDb = Annotated[Session, Depends(get_status_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

DISCONNECTED = "DISCONNECTED"
NO_RECORD = "NO_RECORD"
NEVER = "NEVER"
# 관측 시간(가동률의 분모)에 넣지 않는 구간
NOT_OBSERVED = {DISCONNECTED, NO_RECORD}
STATE_NAMES = {
    "RUN": "가동",
    "IDLE": "대기",
    "STOP": "정지",
    "ALARM": "알람",
    DISCONNECTED: "통신 끊김",
    NO_RECORD: "기록 없음",
    NEVER: "신호 없음",
}
SPEED_BUCKETS = 48
SPEED_STEP = Decimal("0.1")
NO_EQUIPMENT_SUMMARY = "아직 신호를 받은 설비가 없습니다."

# 상태가 바뀌거나 간격이 벌어진 곳마다 새 구간. 구간의 끝 = 그 구간 마지막 행의 다음 행 시각
_SEGMENTS = text("""
WITH src AS (
  SELECT equipment_time AS at, seq, state,
         lag(equipment_time) OVER w AS before_at, lag(state) OVER w AS before_state,
         lead(equipment_time) OVER w AS after_at
    FROM equipment_telemetry
   WHERE equipment_code = :code AND equipment_time >= :since
  WINDOW w AS (ORDER BY equipment_time, seq)
), marked AS (
  SELECT *, sum(CASE WHEN before_at IS NULL OR before_state <> state
                       OR at - before_at > make_interval(secs => :gap)
                     THEN 1 ELSE 0 END) OVER (ORDER BY at, seq) AS island
    FROM src
)
SELECT state, min(at) AS started_at,
       max(CASE WHEN after_at - at <= make_interval(secs => :gap) THEN after_at ELSE at END)
         AS ended_at
  FROM marked GROUP BY island, state ORDER BY started_at, island
""")

_SPEEDS = text("""
SELECT floor(extract(epoch FROM equipment_time - :since) / :width)::int AS slot,
       avg((s.value #>> '{}')::numeric) AS speed
  FROM equipment_telemetry t
  CROSS JOIN LATERAL jsonb_each(t.signals) AS s(key, value)
 WHERE t.equipment_code = :code AND t.equipment_time >= :since
   AND jsonb_typeof(t.signals) = 'object'
   AND s.key LIKE 'speed%' AND jsonb_typeof(s.value) = 'number'
 GROUP BY 1 ORDER BY 1
""")


class Segment(BaseModel):
    state: str
    state_name: str
    started_at: datetime
    ended_at: datetime


class SpeedPoint(BaseModel):
    at: datetime
    speed: Decimal


class EquipmentLine(BaseModel):
    equipment_code: str
    name: str
    state: str
    state_name: str
    last_seen_at: datetime | None
    # 가동률(%) = 가동 ÷ (가동 + 대기 + 정지 + 알람). 통신이 끊긴 시간은 넣지 않는다
    availability_percent: Decimal | None
    alarm_count: int
    segments: list[Segment]
    speeds: list[SpeedPoint]


class EquipmentCharts(BaseModel):
    window_minutes: int
    started_at: datetime
    ended_at: datetime
    summary: str
    running_count: int
    alarm_count: int
    disconnected_count: int
    availability_percent: Decimal | None
    lines: list[EquipmentLine]
    # 한 번도 신호가 없던 설비(화면에서 접어 둔다)
    never_connected: list[str]


def _segments(
    db: Session, code: str, since: datetime, now: datetime, settings: Settings, missing: str
) -> list[Segment]:
    """상태 구간. missing = 상태 행이 없는 시간의 이름(DISCONNECTED 또는 NO_RECORD)."""
    found = db.execute(_SEGMENTS, {"code": code, "since": since, "gap": settings.iot_gap_seconds})
    result: list[Segment] = []

    def add(state: str, started: datetime, ended: datetime) -> None:
        if ended > started:
            result.append(
                Segment(
                    state=state, state_name=STATE_NAMES[state], started_at=started, ended_at=ended
                )
            )

    last_state, last_end = "", since
    for state, started, ended in found:
        # 창의 시작과 첫 기록 사이: 보통의 기록 간격보다 길 때만 "기록 없음"으로 적는다
        before_first = (
            missing == NO_RECORD and (started - last_end).total_seconds() > settings.iot_gap_seconds
        )
        if started > last_end and (last_state or before_first):
            add(missing, last_end, started)
        add(state, started, ended)
        last_state, last_end = state, ended
    if last_state:
        late = (now - last_end).total_seconds() > settings.iot_stale_after_seconds
        add(missing if late else last_state, last_end, now)
    elif missing == NO_RECORD:
        add(NO_RECORD, since, now)
    # 마지막 구간이 앞 구간과 같은 상태면 하나로 잇는다
    if len(result) > 1 and result[-1].state == result[-2].state:
        tail = result.pop()
        result[-1].ended_at = tail.ended_at
    return result


def _line(
    db: Session,
    settings: Settings,
    spec: EquipmentSpec,
    since: datetime,
    now: datetime,
    cursor: ExtStatusCursor | None = None,
    has_signal: bool = False,
    missing: str = DISCONNECTED,
) -> EquipmentLine:
    """설비 하나. cursor(수집기 상태)·has_signal(받은 값이 있는가)은 바깥 라인만 준다."""
    code = spec.code
    latest = db.execute(
        select(EquipmentTelemetry.state, EquipmentTelemetry.received_at)
        .where(EquipmentTelemetry.equipment_code == code)
        .order_by(EquipmentTelemetry.equipment_time.desc(), EquipmentTelemetry.seq.desc())
        .limit(1)
    ).one_or_none()
    if latest is None:
        state = NEVER
        if has_signal:
            lost = cursor is not None and (cursor.halted or cursor.current_stale)
            state = DISCONNECTED if lost else NO_RECORD
        return EquipmentLine(
            equipment_code=code,
            name=spec.name,
            state=state,
            state_name=STATE_NAMES[state],
            last_seen_at=cursor.current_collected_at if has_signal and cursor else None,
            availability_percent=None,
            alarm_count=0,
            segments=_segments(db, code, since, now, settings, missing) if has_signal else [],
            speeds=[],
        )
    segments = _segments(db, code, since, now, settings, missing)
    seconds: dict[str, int] = {}
    for s in segments:
        length = int((s.ended_at - s.started_at).total_seconds())
        seconds[s.state] = seconds.get(s.state, 0) + length
    observed = sum(n for state, n in seconds.items() if state not in NOT_OBSERVED)
    halted = cursor is not None and cursor.halted
    stale = halted or (now - latest.received_at).total_seconds() > settings.iot_stale_after_seconds
    state = DISCONNECTED if stale else latest.state
    width = max(1, int((now - since).total_seconds() // SPEED_BUCKETS))
    speeds = [
        SpeedPoint(
            at=since + timedelta(seconds=slot * width),
            speed=Decimal(value).quantize(SPEED_STEP, ROUND_HALF_UP),
        )
        for slot, value in db.execute(_SPEEDS, {"code": code, "since": since, "width": width})
    ]
    return EquipmentLine(
        equipment_code=code,
        name=spec.name,
        state=state,
        state_name=STATE_NAMES[state],
        last_seen_at=latest.received_at,
        availability_percent=percent(seconds.get("RUN", 0), observed),
        alarm_count=sum(1 for s in segments if s.state == "ALARM"),
        segments=segments,
        speeds=speeds,
    )


def _status_lines(
    status_db: Session,
    settings: Settings,
    specs: list[EquipmentSpec],
    since: datetime,
    now: datetime,
) -> list[EquipmentLine] | None:
    """바깥 상태 서버의 라인. 설비 상태 쪽 DB를 읽지 못하면 None."""
    line_of = {
        line.equipment_code: line.line_code for line in profile_for(settings).ext_status_lines
    }
    try:
        cursors = {c.line_code: c for c in status_db.scalars(select(ExtStatusCursor))}
        # 라인 카드와 같은 기준: 수집지연이 아닌 값을 한 번이라도 받은 라인
        with_signal = {
            code
            for code in line_of.values()
            if status_db.scalar(
                select(ExtStatusSnapshot.id)
                .where(ExtStatusSnapshot.line_code == code, ~ExtStatusSnapshot.stale)
                .limit(1)
            )
            is not None
        }
        return [
            _line(
                status_db,
                settings,
                spec,
                since,
                now,
                cursors.get(line_of[spec.code]),
                line_of[spec.code] in with_signal,
                NO_RECORD,
            )
            for spec in specs
        ]
    except SQLAlchemyError as exc:
        logger.warning("설비 상태 쪽 DB를 읽지 못했습니다(%s).", type(exc).__name__)
        status_db.rollback()
        return None


def equipment_charts(
    db: Session, status_db: Session, settings: Settings, window_minutes: int
) -> EquipmentCharts:
    now: datetime = db.scalar(select(func.now()))  # type: ignore[assignment]
    since = now - timedelta(minutes=window_minutes)
    profile = profile_for(settings)
    outside = {line.equipment_code for line in profile.ext_status_lines}
    known = {e.code: e for e in profile.equipment}
    # 프로필에 없는 설비 코드로 온 신호도 숨기지 않는다
    extra = [
        EquipmentSpec(code, code, "", (), "", None, "")
        for code in db.scalars(
            select(EquipmentTelemetry.equipment_code)
            .distinct()
            .order_by(EquipmentTelemetry.equipment_code)
        )
        if code not in known and code not in outside
    ]
    outside_specs = [
        known.get(line.equipment_code)
        or EquipmentSpec(line.equipment_code, line.line_code, "line_status", (), "", None, "")
        for line in profile.ext_status_lines
    ]
    lines: list[EquipmentLine] = []
    never: list[str] = []
    if collection_switched_off(settings):
        never += [spec.name for spec in outside_specs]
    else:
        read = _status_lines(status_db, settings, outside_specs, since, now)
        if read is None:
            never += [spec.name for spec in outside_specs]
        else:
            lines += read
    own = [e for e in profile.equipment if e.code not in outside and e.collected]
    lines += [_line(db, settings, spec, since, now) for spec in [*own, *extra]]
    never += [line.name for line in lines if line.state == NEVER]
    lines = [line for line in lines if line.state != NEVER]
    running = sum(1 for line in lines if line.state == "RUN")
    lost = sum(1 for line in lines if line.state == DISCONNECTED)
    alarms = sum(line.alarm_count for line in lines)
    rates = [line.availability_percent for line in lines if line.availability_percent is not None]
    average = (
        (sum(rates, Decimal(0)) / len(rates)).quantize(SPEED_STEP, ROUND_HALF_UP) if rates else None
    )
    if lines:
        parts = [f"신호가 온 설비 {len(lines)}대 가운데 {running}대가 가동 중입니다."]
        in_alarm = [line.name for line in lines if line.state == "ALARM"]
        if in_alarm:
            parts.append(f"지금 알람: {', '.join(in_alarm)}.")
        if lost:
            parts.append(f"{lost}대는 통신이 끊겼습니다.")
        summary = " ".join(parts)
    else:
        summary = NO_EQUIPMENT_SUMMARY
    return EquipmentCharts(
        window_minutes=window_minutes,
        started_at=since,
        ended_at=now,
        summary=summary,
        running_count=running,
        alarm_count=alarms,
        disconnected_count=lost,
        availability_percent=average,
        lines=lines,
        never_connected=never,
    )


@router.get("/equipment-charts")
def get_equipment_charts(
    _: Reader,
    db: Db,
    status_db: StatusDb,
    settings: AppSettings,
    window_minutes: Annotated[int, Query(ge=10, le=1440)] = 480,
) -> EquipmentCharts:
    return equipment_charts(db, status_db, settings, window_minutes)
