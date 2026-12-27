"""설비 상태 원본의 보관 기간 정리(REQ-IOT). 주기 실행이 하루에 한 번 돌린다(app/scheduler.py).

보관 기간(EXT_STATUS_RETENTION_DAYS)이 지난 것만 다음 순서로 한 트랜잭션에서 한다:
  1. 라인마다 1분을 한 행으로 줄여 ext_status_minutes에 남긴다(이미 있는 분은 그대로 둔다).
  2. 원본(ext_status_snapshots)과 측정값(equipment_telemetry)에서 1의 요약에 들어간 것만 지운다.
     상태가 바뀐 줄(바로 앞과 상태가 다른 줄, 라인의 첫 줄)은 두 표 모두에 남긴다.
요약과 알람 구간은 지우지 않는다. 요약에 들어가지 않은 원본은 지우지 않는다.

- 설비 상태 전용 DB(store.py)에서만 지운다. 전용 DB를 쓰지 않는 환경이면 아무것도 하지 않고,
  접속한 DB의 이름이나 표식이 전용 DB의 것이 아니면 멈춘다(지금 DB의 자료를 지우지 않게).
- 하루에 한 번인지는 전용 DB의 감사 로그로 본다(다시 떠도 같은 날에는 또 돌지 않는다).
"""

import logging
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, cast
from zoneinfo import ZoneInfo

from sqlalchemy import CursorResult, Engine, func, select, text
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.company import profile_for
from app.config import Settings
from app.iot.ext_status.store import STATUS_KIND, split_name, status_engine
from app.models import AuditLog, SystemEnvironment

logger = logging.getLogger(__name__)

AUDIT_ACTION = "cli.ext_status_pruned"
NOT_STATUS_DATABASE = (
    "설비 상태 전용 DB가 아니어서 지우지 않았습니다. EXT_STATUS_DB_NAME과 DB 표식을 확인해 주세요."
)

# 라인 코드 ↔ 설비 코드(회사 프로필). 측정값 표에는 설비 코드만 있다.
_LINES = (
    "lines(line_code, equipment_code) AS ("
    " SELECT * FROM unnest(CAST(:line_codes AS text[]), CAST(:equipment_codes AS text[])))"
)

SUMMARIZE = f"""
WITH {_LINES},
src AS (
  SELECT s.line_code, date_trunc('minute', s.collected_at) AS minute_at, s.snapshot_id, s.stale,
         -- 이력에 상태가 비어 온 스냅샷: 지금 상태로 남긴 상태 행이 있으면 그 상태를 쓴다
         -- (그 행의 수량은 받은 값이 아니므로 쓰지 않는다)
         COALESCE(NULLIF(btrim(s.line_state), ''), t.state, '') AS line_state,
         s.job_no, s.coil_code, s.data_source,
         CASE WHEN btrim(s.line_state) <> '' THEN t.produced_count END AS produced_count,
         t.signals
    FROM ext_status_snapshots s
    LEFT JOIN lines l ON l.line_code = s.line_code
    LEFT JOIN equipment_telemetry t
      ON t.equipment_code = l.equipment_code AND t.equipment_time = s.collected_at
     AND t.seq = s.snapshot_id
   WHERE s.collected_at < :cutoff
     AND NOT EXISTS (SELECT 1 FROM ext_status_minutes m
                      WHERE m.line_code = s.line_code
                        AND m.minute_at = date_trunc('minute', s.collected_at))
),
states AS (
  SELECT line_code, minute_at, jsonb_object_agg(line_state, n) AS state_counts
    FROM (SELECT line_code, minute_at, line_state, count(*) AS n
            FROM src WHERE NOT stale GROUP BY 1, 2, 3) c
   GROUP BY 1, 2
),
measured AS (
  SELECT line_code, minute_at,
         jsonb_object_agg(key, jsonb_build_object('min', lo, 'max', hi, 'sum', total, 'count', n))
           AS signals
    FROM (SELECT src.line_code, src.minute_at, e.key, min(e.value::numeric) AS lo,
                 max(e.value::numeric) AS hi, sum(e.value::numeric) AS total, count(*) AS n
            FROM src CROSS JOIN LATERAL jsonb_each_text(src.signals) e
           GROUP BY 1, 2, 3) v
   GROUP BY 1, 2
)
INSERT INTO ext_status_minutes (line_code, minute_at, first_snapshot_id, last_snapshot_id,
  sample_count, stale_count, state_counts, produced_min, produced_max, signals, job_no, coil_code,
  data_source)
SELECT src.line_code, src.minute_at, min(src.snapshot_id), max(src.snapshot_id), count(*),
       count(*) FILTER (WHERE src.stale), COALESCE(states.state_counts, '{{}}'::jsonb),
       min(src.produced_count), max(src.produced_count), measured.signals,
       (array_agg(src.job_no ORDER BY src.snapshot_id DESC)
         FILTER (WHERE src.job_no IS NOT NULL))[1],
       (array_agg(src.coil_code ORDER BY src.snapshot_id DESC)
         FILTER (WHERE src.coil_code IS NOT NULL))[1],
       min(src.data_source)
  FROM src
  LEFT JOIN states ON states.line_code = src.line_code AND states.minute_at = src.minute_at
  LEFT JOIN measured ON measured.line_code = src.line_code AND measured.minute_at = src.minute_at
 GROUP BY src.line_code, src.minute_at, states.state_counts, measured.signals
ON CONFLICT (line_code, minute_at) DO NOTHING
"""

DELETE_SNAPSHOTS = """
DELETE FROM ext_status_snapshots d
 USING (SELECT id, line_code, snapshot_id, line_state,
               date_trunc('minute', collected_at) AS minute_at,
               lag(line_state) OVER (PARTITION BY line_code ORDER BY snapshot_id) AS previous
          FROM ext_status_snapshots WHERE collected_at < :cutoff) s,
       ext_status_minutes m
 WHERE d.id = s.id AND s.previous = s.line_state
   AND m.line_code = s.line_code AND m.minute_at = s.minute_at
   AND s.snapshot_id BETWEEN m.first_snapshot_id AND m.last_snapshot_id
"""

DELETE_TELEMETRY = f"""
WITH {_LINES}
DELETE FROM equipment_telemetry d
 USING (SELECT t.id, l.line_code, t.seq, t.state,
               date_trunc('minute', t.equipment_time) AS minute_at,
               lag(t.state) OVER (PARTITION BY l.line_code ORDER BY t.seq) AS previous
          FROM equipment_telemetry t JOIN lines l ON l.equipment_code = t.equipment_code
         WHERE t.equipment_time < :cutoff) s,
       ext_status_minutes m
 WHERE d.id = s.id AND s.previous = s.state
   AND m.line_code = s.line_code AND m.minute_at = s.minute_at
   AND s.seq BETWEEN m.first_snapshot_id AND m.last_snapshot_id
"""


class NotStatusDatabase(Exception):
    """사용자에게 보여줄 고정 문구."""


@dataclass(frozen=True)
class PruneResult:
    # 새로 만든 분 단위 요약 / 지운 원본 / 지운 측정값
    minutes: int
    snapshots: int
    telemetry: int


def _require_status_database(db: Session, settings: Settings) -> None:
    """접속한 DB가 설비 상태 전용 DB(이름, 회사 표식, real)인지 본다. 아니면 멈춘다."""
    name = split_name(settings)
    marker = db.get(SystemEnvironment, 1)
    if (
        name is None
        or db.scalar(select(func.current_database())) != name
        or marker is None
        or (marker.company, marker.data_kind) != (settings.company, STATUS_KIND)
    ):
        raise NotStatusDatabase(NOT_STATUS_DATABASE)


def prune(db: Session, settings: Settings) -> PruneResult:
    """요약을 만든 뒤 그 요약에 들어간 원본만 지운다(감사 로그). commit은 호출한 쪽이 한다."""
    _require_status_database(db, settings)
    lines = profile_for(settings).ext_status_lines
    # 분 경계에 맞춘다: 한 분의 일부만 요약하고 지우는 일이 없게
    cutoff: datetime = db.execute(
        text("SELECT date_trunc('minute', now() - make_interval(days => :days))"),
        {"days": settings.ext_status_retention_days},
    ).scalar_one()
    values: dict[str, Any] = {
        "cutoff": cutoff,
        "line_codes": [line.line_code for line in lines],
        "equipment_codes": [line.equipment_code for line in lines],
    }

    def run(statement: str) -> int:
        return cast(CursorResult[Any], db.execute(text(statement), values)).rowcount

    result = PruneResult(
        minutes=run(SUMMARIZE),
        snapshots=run(DELETE_SNAPSHOTS),
        telemetry=run(DELETE_TELEMETRY),
    )
    record_audit(
        db,
        AuditContext.for_cli(),
        action=AUDIT_ACTION,
        target_type="ext_status_snapshots",
        after={**asdict(result), "retention_days": settings.ext_status_retention_days},
    )
    return result


def _done_today(db: Session, settings: Settings) -> bool:
    now, last = db.execute(
        select(
            func.now(),
            select(func.max(AuditLog.occurred_at))
            .where(AuditLog.action == AUDIT_ACTION)
            .scalar_subquery(),
        )
    ).one()
    zone = ZoneInfo(settings.ext_status_time_zone)
    return last is not None and last.astimezone(zone).date() == now.astimezone(zone).date()


def prune_daily(main_engine: Engine, settings: Settings) -> PruneResult | None:
    """오늘 아직 돌지 않았으면 한 번 정리한다. 전용 DB를 쓰지 않거나 오늘 이미 돌았으면 None."""
    if split_name(settings) is None:
        return None
    with Session(status_engine(settings, main_engine)) as db:
        _require_status_database(db, settings)
        if _done_today(db, settings):
            return None
        result = prune(db, settings)
        db.commit()
    logger.info(
        "설비 상태 보관 기간 정리: 분 단위 요약 %d, 지운 원본 %d, 지운 측정값 %d",
        result.minutes,
        result.snapshots,
        result.telemetry,
    )
    return result
