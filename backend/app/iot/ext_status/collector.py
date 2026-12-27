"""바깥 상태 서버 수집기(REQ-IOT, DSH-03, PRC-02).

  python -m app.iot.ext_status

한 바퀴(run_once):
  1. 라인마다 이력을 받는다. 받은 것이 없던 라인은 처음 한 번만 첫 수집 범위만큼 과거부터,
     그 뒤는 마지막 스냅샷 번호 다음부터. 받은 수가 상한과 같으면 같은 바퀴에서 이어 받는다.
  2. 받은 묶음마다 한 트랜잭션: 원본 저장 → 상태 행(equipment_telemetry) → 알람 구간 → 커서.
  3. 지금 상태를 한 번 읽어 커서 표의 current_* 를 갱신한다. 이력에 상태가 비어 오는 라인은
     이때 받은 상태와 시각으로 상태 행을 만든다(더 조회하지 않는다). 수집지연이거나 시각이 없거나
     모르는 상태면 만들지 않는다: 그 시간은 "기록 없음"으로 남는다.

- 수집기는 한 곳에서만 돈다(바깥 서버는 한 계정이 한 곳에서만 접속할 수 있다): 실행 환경의 이름
  (EXT_STATUS_PLACE)이 회사 프로필의 이름과 같을 때만 뜨고, 같은 DB에서 두 개가 돌지 않게
  PostgreSQL advisory lock을 잡는다. 조건이 맞지 않으면 바깥 서버에 한 번도 접속하지 않는다.
- 실제 서버의 값은 실제 자료다: 실제 서버 원본은 실제 자료를 두는 DB에만, 흉내 서버 원본은 가상
  데이터 환경의 DB에만 쓴다. 가상 데이터 환경에 설비 상태 전용 DB(store.py)가 있으면 수집기는
  그 DB(실제)만 쓰므로 실제 서버 원본만 돈다.
- 인증이 다시 로그인한 뒤에도 만료되거나 로그인이 거절되면 멈춘다(halted). 멈춘 상태는 사람이
  `python -m app.cli ext-status resume`으로만 푼다.
- 로그에는 라인 코드·건수·오류 낱말만 남긴다(토큰·계정·주소·예외 원문을 남기지 않는다).

[가정] 바깥 상태 HOLD(일시정지)는 상태 행에서 IDLE(대기)로 본다. 원본 표에는 받은 값 그대로 남긴다.
[가정] 원본이 "수집지연"이라고 한 스냅샷은 수신 없음으로 본다(EXT_STATUS_STALE_AS_GAP).
[가정] 다시 로그인은 한 바퀴에 한 번만 한다. 같은 바퀴에서 또 만료되면 멈춘다.
"""

import logging
import signal
import threading
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import partial
from types import FrameType
from typing import Any, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.company import CompanyProfile, ExtStatusLine, profile_for
from app.config import Settings, get_settings
from app.data_environment import DataEnvironmentMismatch, check_or_claim
from app.db import get_engine
from app.iot.ext_status.source import (
    PASSWORD_CONFLICT,
    AuthExpired,
    AuthRejected,
    CurrentLine,
    LineRejected,
    Snapshot,
    SourceConfigError,
    SourceUnavailable,
    StatusSource,
    build_source,
    password_conflict,
)
from app.iot.ext_status.store import status_engine, status_kind
from app.models import (
    EquipmentStatusBit,
    EquipmentTelemetry,
    ExtStatusAlarmEvent,
    ExtStatusCursor,
    ExtStatusSnapshot,
)

logger = logging.getLogger(__name__)

# 같은 DB에서 수집기가 두 개 돌지 않게 하는 advisory lock 번호(이 용도 전용 고정값)
COLLECTOR_LOCK_KEY = 7_310_005
# 상태 행의 message_id = uuid5(이 값, "<라인 코드>:<스냅샷 번호>"). 바꾸면 중복 제거가 깨진다.
TELEMETRY_NAMESPACE = uuid.UUID("6f1f3f0e-6f0b-5b57-9d0c-3d1d2a4c8e11")
MIN_POLL_SECONDS = 5
# 받은 상태 → 상태 행의 상태. 여기 없는 값은 상태 행을 만들지 않고 건수만 센다.
STATE_MAP = {"RUN": "RUN", "IDLE": "IDLE", "STOP": "STOP", "ALARM": "ALARM", "HOLD": "IDLE"}
MAX_PRODUCED_COUNT = 2_000_000_000
# 이력이 비어 있던 라인을 다시 물을 때 겹치는 시간 [가정: 두 서버의 시계 차이와 늦게 온 값을 넉넉히]
EMPTY_LINE_OVERLAP = timedelta(hours=1)

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_HALTED = 2

RESUME_HINT = "확인한 뒤 `python -m app.cli ext-status resume`으로 풀어 주세요."
# 멈춘 이유(고정 문구). 커서 표와 화면에 그대로 나온다.
HALT_REASONS = {
    "auth_expired": (
        "다시 로그인한 뒤에도 인증이 만료됐습니다. 다른 곳에서 같은 계정으로 접속했을 수 있습니다. "
        + RESUME_HINT
    ),
    "auth_rejected": (
        "바깥 상태 서버가 로그인을 받지 않았습니다(비밀번호 또는 권한). " + RESUME_HINT
    ),
}

REFUSE_DISABLED = "EXT_STATUS_ENABLED가 꺼져 있어 수집기를 띄우지 않습니다."
REFUSE_NO_MODULE = "이 회사에는 상태 원본 모듈이 없어 수집기를 띄우지 않습니다."
REFUSE_NO_LINES = "회사 프로필에 라인이 없어 수집기를 띄우지 않습니다."
REFUSE_PLACE = (
    "이 실행 환경(EXT_STATUS_PLACE)은 수집을 맡은 곳이 아닙니다. 수집기는 한 곳에서만 돕니다."
)
REFUSE_POLL = f"EXT_STATUS_POLL_SECONDS는 {MIN_POLL_SECONDS} 이상이어야 합니다."
REFUSE_PASSWORD = PASSWORD_CONFLICT
REFUSE_KIND = (
    "상태 원본의 종류와 데이터 환경(DATA_KIND)이 맞지 않습니다. "
    "실제 서버는 실제 데이터 환경에서만, 흉내 서버는 가상 데이터 환경에서만 수집합니다."
)
REFUSE_LOCKED = "이 DB에서 다른 수집기가 이미 돌고 있습니다."
REFUSE_HALTED = "수집기가 멈춘 상태입니다. " + RESUME_HINT


def startup_refusal(settings: Settings, profile: CompanyProfile) -> str | None:
    """설정만 보고 수집기를 띄워도 되는지 본다. 안 되면 고정 문구(접속 전에 본다)."""
    if not settings.ext_status_enabled:
        return REFUSE_DISABLED
    if not profile.ext_status_module:
        return REFUSE_NO_MODULE
    if not profile.ext_status_lines:
        return REFUSE_NO_LINES
    if not settings.ext_status_place or (
        settings.ext_status_place != profile.ext_status_collector_place
    ):
        return REFUSE_PLACE
    if settings.ext_status_poll_seconds < MIN_POLL_SECONDS:
        return REFUSE_POLL
    if password_conflict(settings):
        return REFUSE_PASSWORD
    return None


def kind_refusal(settings: Settings, source: StatusSource) -> str | None:
    """실제 서버 원본은 실제 데이터 환경에서만, 흉내 서버 원본은 가상 데이터 환경에서만."""
    wanted = "synthetic" if source.is_simulated else "real"
    return None if status_kind(settings) == wanted else REFUSE_KIND


@dataclass
class CollectorState:
    """바퀴 사이에 이어지는 것: 로그인돼 있는가(토큰은 원본 객체의 메모리에만 있다)."""

    logged_in: bool = False


@dataclass
class RoundResult:
    """한 바퀴의 결과. 건수와 고정 낱말만 담는다."""

    outcome: Literal["ok", "halted", "unavailable"] = "ok"
    # 새로 저장한 원본 스냅샷 / 새로 만든 상태 행
    snapshots: int = 0
    states: int = 0
    # 수집지연이라 상태 행을 만들지 않은 수 / 모르는 상태 값 / 값이 범위를 벗어난 수
    stale: int = 0
    unknown_state: int = 0
    invalid_values: int = 0
    # 건너뛴 라인: 라인 코드 → 오류 낱말
    line_errors: dict[str, str] = field(default_factory=dict)
    halt_code: str | None = None


class _Halt(Exception):
    """인증 문제로 멈춘다. code = HALT_REASONS의 키."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _Caller:
    """원본 호출을 감싼다: 필요하면 로그인, 만료면 한 바퀴에 한 번만 다시 로그인 뒤 한 번 재시도."""

    def __init__(self, source: StatusSource, state: CollectorState) -> None:
        self._source = source
        self._state = state
        self._relogins = 0

    def _login(self) -> None:
        try:
            self._source.login()
        except AuthRejected:
            raise _Halt("auth_rejected") from None
        except AuthExpired:
            raise _Halt("auth_expired") from None
        self._state.logged_in = True

    def call[T](self, request: Callable[[], T]) -> T:
        if not self._state.logged_in:
            self._login()
        try:
            return request()
        except AuthRejected:
            raise _Halt("auth_rejected") from None
        except AuthExpired:
            self._state.logged_in = False
            if self._relogins >= 1:
                raise _Halt("auth_expired") from None
            self._relogins += 1
        self._login()
        try:
            return request()
        except AuthExpired:
            self._state.logged_in = False
            raise _Halt("auth_expired") from None
        except AuthRejected:
            self._state.logged_in = False
            raise _Halt("auth_rejected") from None


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        # 원본 모듈이 약속을 어겼다(시간대 없는 시각). 추측해서 저장하지 않는다.
        raise ValueError("시간대가 없는 시각입니다.")
    return value.astimezone(UTC)


def _clip(value: str | None, length: int) -> str | None:
    return None if value is None else value[:length]


def _ensure_cursors(db: Session, profile: CompanyProfile) -> None:
    for line in profile.ext_status_lines:
        db.execute(
            insert(ExtStatusCursor)
            .values(line_code=line.line_code)
            .on_conflict_do_nothing(index_elements=["line_code"])
        )


def _line_codes(profile: CompanyProfile) -> list[str]:
    return [line.line_code for line in profile.ext_status_lines]


def _mark_error(engine: Engine, line_codes: Sequence[str], code: str) -> None:
    with Session(engine) as db, db.begin():
        db.execute(
            update(ExtStatusCursor)
            .where(ExtStatusCursor.line_code.in_(line_codes))
            .values(last_error_code=code, last_error_at=func.now())
        )


def _mark_halted(engine: Engine, profile: CompanyProfile, code: str) -> None:
    with Session(engine) as db, db.begin():
        db.execute(
            update(ExtStatusCursor)
            .where(ExtStatusCursor.line_code.in_(_line_codes(profile)))
            .values(
                halted=True,
                halt_reason=HALT_REASONS[code],
                last_error_code=code,
                last_error_at=func.now(),
            )
        )


def _mark_success(db: Session, line_code: str, last_snapshot_id: int | None = None) -> None:
    values: dict[str, Any] = {
        "last_success_at": func.now(),
        "last_error_code": None,
        "last_error_at": None,
    }
    if last_snapshot_id is not None:
        values["last_snapshot_id"] = last_snapshot_id
    db.execute(
        update(ExtStatusCursor).where(ExtStatusCursor.line_code == line_code).values(**values)
    )


def _snapshot_row(settings: Settings, snap: Snapshot) -> dict[str, Any]:
    return {
        "line_code": snap.line_code,
        "snapshot_id": snap.snapshot_id,
        "collected_at": _utc(snap.collected_at),
        "elapsed_seconds": snap.elapsed_seconds,
        "stale": snap.stale,
        "line_state": snap.line_state[:16],
        "last_alarm_code": _clip(snap.last_alarm_code, 64),
        "status_word": None if snap.status_word is None else Decimal(snap.status_word),
        "words": dict(snap.words),
        "job_no": _clip(snap.job_no, 64),
        "coil_code": _clip(snap.coil_code, 64),
        "items": [dict(item) for item in snap.items],
        "data_source": status_kind(settings),
    }


def _message_id(line_code: str, snapshot_id: int) -> str:
    return str(uuid.uuid5(TELEMETRY_NAMESPACE, f"{line_code}:{snapshot_id}"))


def _telemetry_row(
    settings: Settings, line: ExtStatusLine, snap: Snapshot, result: RoundResult
) -> dict[str, Any] | None:
    """상태 행 하나. 모르는 상태 값이거나 수량이 범위를 벗어나면 만들지 않고 건수만 센다."""
    state = STATE_MAP.get(snap.line_state.strip().upper())
    if state is None:
        result.unknown_state += 1
        return None
    produced = 0 if snap.produced_count is None else snap.produced_count
    if not 0 <= produced <= MAX_PRODUCED_COUNT or snap.snapshot_id < 0:
        result.invalid_values += 1
        return None
    return {
        "message_id": _message_id(snap.line_code, snap.snapshot_id),
        "equipment_code": line.equipment_code,
        "seq": snap.snapshot_id,
        "equipment_time": _utc(snap.collected_at),
        "state": state,
        "job_no": _clip(snap.job_no, 64),
        "job_started_at": None if snap.job_started_at is None else _utc(snap.job_started_at),
        "job_ended_at": None if snap.job_ended_at is None else _utc(snap.job_ended_at),
        "produced_count": produced,
        # 상태 행의 측정값 묶음은 숫자(JSON)로 둔다(있던 수집 길과 같은 모양)
        "signals": {key: float(value) for key, value in snap.signals.items()} or None,
        "data_source": status_kind(settings),
    }


def _update_alarms(
    db: Session, settings: Settings, line_code: str, snapshots: Sequence[Snapshot]
) -> None:
    """알람 비트의 구간을 연다(0→1)·닫는다(1→0). 그 라인의 비트표가 없으면 아무것도 하지 않는다.

    비트의 뜻은 스냅샷 날짜(바깥 서버 시간대) 이전의 가장 최근 적용 시작일 것을 쓴다.
    스냅샷에 그 워드가 없거나 16진 값이 아니면 그 비트는 건드리지 않는다.
    """
    bits = db.scalars(
        select(EquipmentStatusBit)
        .where(EquipmentStatusBit.line_code == line_code)
        .order_by(EquipmentStatusBit.effective_from)
    ).all()
    if not bits:
        return
    versions: dict[tuple[str, int], list[EquipmentStatusBit]] = {}
    for row in bits:
        versions.setdefault((row.word, row.bit), []).append(row)
    open_events = {
        (event.word, event.bit): event
        for event in db.scalars(
            select(ExtStatusAlarmEvent).where(
                ExtStatusAlarmEvent.line_code == line_code, ExtStatusAlarmEvent.ended_at.is_(None)
            )
        )
    }
    zone = ZoneInfo(settings.ext_status_time_zone)
    for snap in snapshots:
        at = _utc(snap.collected_at)
        day: date = at.astimezone(zone).date()
        for key, rows in versions.items():
            meaning = next((r for r in reversed(rows) if r.effective_from <= day), None)
            if meaning is None or not meaning.is_alarm:
                continue
            raw = snap.words.get(meaning.word)
            if raw is None:
                continue
            try:
                on = bool(int(str(raw), 16) & meaning.mask)
            except ValueError:
                continue
            event = open_events.get(key)
            if on and event is None:
                event = ExtStatusAlarmEvent(
                    line_code=line_code,
                    word=meaning.word,
                    bit=meaning.bit,
                    started_snapshot_id=snap.snapshot_id,
                    started_at=at,
                )
                db.add(event)
                open_events[key] = event
                db.flush()
            elif not on and event is not None:
                event.ended_snapshot_id = snap.snapshot_id
                event.ended_at = at
                del open_events[key]
                db.flush()


def store_batch(
    engine: Engine,
    settings: Settings,
    line: ExtStatusLine,
    batch: Sequence[Snapshot],
    result: RoundResult,
) -> int:
    """받은 묶음 하나를 한 트랜잭션으로 저장한다. 돌려주는 값: 묶음의 마지막 스냅샷 번호.

    원본(같은 번호는 건너뜀) → 상태 행 → 알람 구간 → 커서. 중간에 실패하면 넷 다 남지 않는다.
    """
    if any(snap.line_code != line.line_code for snap in batch):
        raise ValueError("다른 라인의 스냅샷이 섞여 있습니다.")
    ordered = sorted(batch, key=lambda snap: snap.snapshot_id)
    counts = RoundResult()
    with Session(engine) as db, db.begin():
        new_ids = set(
            db.scalars(
                insert(ExtStatusSnapshot)
                .on_conflict_do_nothing(index_elements=["line_code", "snapshot_id"])
                .returning(ExtStatusSnapshot.snapshot_id),
                [_snapshot_row(settings, snap) for snap in ordered],
            ).all()
        )
        fresh = [snap for snap in ordered if snap.snapshot_id in new_ids]
        usable = [s for s in fresh if not (s.stale and settings.ext_status_stale_as_gap)]
        counts.snapshots = len(fresh)
        counts.stale = len(fresh) - len(usable)
        rows = [
            row
            for snap in usable
            if (row := _telemetry_row(settings, line, snap, counts)) is not None
        ]
        if rows:
            counts.states = len(
                db.scalars(
                    insert(EquipmentTelemetry)
                    .on_conflict_do_nothing(index_elements=["message_id"])
                    .returning(EquipmentTelemetry.id),
                    rows,
                ).all()
            )
        _update_alarms(db, settings, line.line_code, usable)
        last_id = ordered[-1].snapshot_id
        _mark_success(db, line.line_code, last_id)
    # 트랜잭션이 끝난 뒤에만 바퀴의 건수에 더한다
    result.snapshots += counts.snapshots
    result.states += counts.states
    result.stale += counts.stale
    result.unknown_state += counts.unknown_state
    result.invalid_values += counts.invalid_values
    return last_id


def _collect_line(
    engine: Engine,
    caller: _Caller,
    source: StatusSource,
    settings: Settings,
    line: ExtStatusLine,
    now: datetime,
    result: RoundResult,
) -> None:
    with Session(engine) as db:
        after, asked_at = db.execute(
            select(ExtStatusCursor.last_snapshot_id, ExtStatusCursor.last_success_at).where(
                ExtStatusCursor.line_code == line.line_code
            )
        ).one()
    # 받은 것이 없던 라인만 첫 수집 범위만큼 과거부터 받는다. 한 번 물어 비어 있던 라인은 그때보다
    # 조금 앞부터만 다시 묻는다(값이 오지 않는 라인 때문에 바퀴마다 긴 기간을 묻지 않게)
    start = None
    if after is None:
        start = now - timedelta(minutes=settings.ext_status_first_window_minutes)
        if asked_at is not None:
            start = max(start, asked_at - EMPTY_LINE_OVERLAP)
    limit = settings.ext_status_history_max
    for _ in range(settings.ext_status_catchup_rounds):
        batch = caller.call(
            partial(source.history, line.line_code, after=after, start=start, limit=limit)
        )
        if not batch:
            break
        last_id = store_batch(engine, settings, line, batch, result)
        after = last_id if after is None else max(after, last_id)
        start = None
        if len(batch) < limit:
            break
    with Session(engine) as db, db.begin():
        _mark_success(db, line.line_code)


def _store_current_state(
    db: Session, settings: Settings, equipment_code: str, snap: CurrentLine, collected_at: datetime
) -> int:
    """지금 상태를 상태 행으로 남긴다(이력에 상태가 비어 오는 라인만). 돌려주는 값: 만든 행 수.

    같은 스냅샷 번호는 한 번만 저장한다(이력에서 만드는 행과 같은 message_id). 이력에 상태가 오는
    라인은 이력이 측정값까지 갖고 있으므로 여기서 만들지 않는다.
    """
    state = STATE_MAP.get(snap.line_state.strip().upper())
    if state is None:
        return 0
    latest = db.scalar(
        select(ExtStatusSnapshot.line_state)
        .where(ExtStatusSnapshot.line_code == snap.line_code)
        .order_by(ExtStatusSnapshot.snapshot_id.desc())
        .limit(1)
    )
    # 받은 이력이 없으면(또는 이번 바퀴에 저장하지 못했으면) 상태가 비어 오는 라인인지 알 수 없다
    if latest is None or latest.strip():
        return 0
    snapshot_id = snap.snapshot_id
    if snapshot_id is None:
        # 지금 상태에 번호가 없는 원본: 같은 시각의 받은 스냅샷에서 찾는다
        snapshot_id = db.scalar(
            select(func.max(ExtStatusSnapshot.snapshot_id)).where(
                ExtStatusSnapshot.line_code == snap.line_code,
                ExtStatusSnapshot.collected_at == collected_at,
            )
        )
    if snapshot_id is None or snapshot_id < 0:
        return 0
    made = db.scalars(
        insert(EquipmentTelemetry)
        .values(
            message_id=_message_id(snap.line_code, snapshot_id),
            equipment_code=equipment_code,
            seq=snapshot_id,
            equipment_time=collected_at,
            state=state,
            # 지금 상태 조회에서는 상태와 시각만 쓴다(수량은 비울 수 없는 칸이라 0)
            produced_count=0,
            data_source=status_kind(settings),
        )
        .on_conflict_do_nothing(index_elements=["message_id"])
        .returning(EquipmentTelemetry.id)
    ).all()
    return len(made)


def _update_current(
    engine: Engine, settings: Settings, profile: CompanyProfile, lines: Sequence[CurrentLine]
) -> int:
    """커서의 지금 상태를 갱신한다. 돌려주는 값: 지금 상태로 만든 상태 행 수."""
    known = {line.line_code: line.equipment_code for line in profile.ext_status_lines}
    states = 0
    with Session(engine) as db, db.begin():
        for snap in lines:
            if snap.line_code not in known:
                continue
            try:
                collected_at = None if snap.collected_at is None else _utc(snap.collected_at)
            except ValueError:
                # 시간대 없는 시각: 그 라인의 지금 상태를 갱신하지 않는다(오래되면 통신 끊김)
                logger.warning("라인 %s 지금 상태 건너뜀(시각 형식).", snap.line_code)
                continue
            values: dict[str, Any] = {
                "current_state": snap.line_state[:16],
                # 수집 시각이 비어 있으면 언제 값인지 알 수 없다: 지금 값으로 보여 주지 않는다
                "current_stale": snap.stale or collected_at is None,
                "current_collected_at": collected_at,
                "current_checked_at": func.now(),
            }
            if snap.line_name is not None:
                values["line_name"] = snap.line_name[:100]
            db.execute(
                update(ExtStatusCursor)
                .where(ExtStatusCursor.line_code == snap.line_code)
                .values(**values)
            )
            if collected_at is not None and not snap.stale:
                states += _store_current_state(
                    db, settings, known[snap.line_code], snap, collected_at
                )
    return states


def run_once(
    engine: Engine,
    source: StatusSource,
    settings: Settings,
    profile: CompanyProfile,
    now: datetime,
    state: CollectorState,
) -> RoundResult:
    """수집 한 바퀴. 멈춘 상태(halted)면 원본에 접속하지 않고 바로 돌아온다."""
    result = RoundResult()
    with Session(engine) as db, db.begin():
        _ensure_cursors(db, profile)
        halted = db.scalar(
            select(func.count())
            .select_from(ExtStatusCursor)
            .where(ExtStatusCursor.line_code.in_(_line_codes(profile)), ExtStatusCursor.halted)
        )
    if halted:
        result.outcome = "halted"
        return result
    caller = _Caller(source, state)
    try:
        for line in profile.ext_status_lines:
            try:
                _collect_line(engine, caller, source, settings, line, now, result)
            except LineRejected as exc:
                result.line_errors[line.line_code] = exc.code
                _mark_error(engine, [line.line_code], exc.code)
            except (_Halt, SourceUnavailable):
                raise
            except Exception as exc:  # noqa: BLE001 (예외 원문에는 접속 정보·자료가 있을 수 있다)
                logger.error("라인 %s 저장 실패(%s).", line.line_code, type(exc).__name__)
                result.line_errors[line.line_code] = "internal"
                _mark_error(engine, [line.line_code], "internal")
        result.states += _update_current(engine, settings, profile, caller.call(source.current))
    except _Halt as halt:
        _mark_halted(engine, profile, halt.code)
        result.outcome = "halted"
        result.halt_code = halt.code
    except SourceUnavailable as exc:
        _mark_error(engine, _line_codes(profile), exc.code)
        result.outcome = "unavailable"
    return result


def resume(db: Session) -> int:
    """멈춘 상태를 푼다. 돌려주는 값: 푼 라인 수. commit은 호출한 쪽이 한다."""
    rows = db.execute(
        update(ExtStatusCursor)
        .where(ExtStatusCursor.halted)
        .values(halted=False, halt_reason=None)
        .returning(ExtStatusCursor.id)
    ).all()
    return len(rows)


def _log_round(result: RoundResult) -> None:
    logger.info(
        "수집 한 바퀴: 결과 %s, 원본 %d, 상태 행 %d, 수집지연 %d, 모르는 상태 %d, 범위 밖 %d",
        result.outcome,
        result.snapshots,
        result.states,
        result.stale,
        result.unknown_state,
        result.invalid_values,
    )
    for line_code, code in result.line_errors.items():
        logger.warning("라인 %s 건너뜀(%s).", line_code, code)


def _loop(
    engine: Engine,
    source: StatusSource,
    settings: Settings,
    profile: CompanyProfile,
    stop: threading.Event,
) -> int:
    state = CollectorState()
    code = EXIT_OK
    try:
        while not stop.is_set():
            try:
                result = run_once(engine, source, settings, profile, datetime.now(UTC), state)
            except Exception as exc:  # noqa: BLE001 (예외 원문에는 접속 정보가 있을 수 있다)
                logger.error("수집 한 바퀴 실패(%s). 다시 시도합니다.", type(exc).__name__)
                stop.wait(settings.ext_status_retry_seconds)
                continue
            _log_round(result)
            if result.outcome == "halted":
                logger.error(HALT_REASONS[result.halt_code] if result.halt_code else REFUSE_HALTED)
                code = EXIT_HALTED
                break
            stop.wait(
                settings.ext_status_retry_seconds
                if result.outcome == "unavailable"
                else settings.ext_status_poll_seconds
            )
    finally:
        if state.logged_in:
            try:
                source.logout()
            except Exception as exc:  # noqa: BLE001
                logger.warning("로그아웃 실패(%s).", type(exc).__name__)
    return code


def serve(engine: Engine, settings: Settings, stop: threading.Event) -> int:
    """기동 조건을 보고 수집 루프를 돈다. 조건이 맞지 않으면 접속 없이 0이 아닌 코드로 끝난다."""
    profile = profile_for(settings)
    refusal = startup_refusal(settings, profile)
    if refusal is not None:
        logger.error(refusal)
        return EXIT_REFUSED
    try:
        source = build_source(settings)
    except SourceConfigError as exc:
        logger.error("%s", exc)
        return EXIT_REFUSED
    assert source is not None
    refusal = kind_refusal(settings, source)
    if refusal is not None:
        logger.error(refusal)
        return EXIT_REFUSED
    try:
        logger.info(check_or_claim(engine, settings.company, status_kind(settings)))
    except DataEnvironmentMismatch as exc:
        logger.error("%s", exc)
        return EXIT_REFUSED
    # 세션 단위 advisory lock: 이 연결을 쥐고 있는 동안 같은 DB의 다른 수집기는 뜨지 못한다.
    with engine.connect() as lock_connection:
        locked = lock_connection.scalar(select(func.pg_try_advisory_lock(COLLECTOR_LOCK_KEY)))
        lock_connection.commit()
        if not locked:
            logger.error(REFUSE_LOCKED)
            return EXIT_REFUSED
        try:
            logger.info("바깥 상태 수집기 시작: 라인 %d개", len(profile.ext_status_lines))
            return _loop(engine, source, settings, profile, stop)
        finally:
            try:
                lock_connection.execute(select(func.pg_advisory_unlock(COLLECTOR_LOCK_KEY)))
                lock_connection.commit()
            except Exception as exc:  # noqa: BLE001
                # 연결이 끊겼으면 잠금도 이미 풀렸다
                logger.warning("잠금 해제 실패(%s).", type(exc).__name__)
                lock_connection.invalidate()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stop = threading.Event()

    def request_stop(_signum: int = 0, _frame: FrameType | None = None) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    settings = get_settings()
    # 전용 DB를 쓰는 환경이면 수집기는 그 DB만 쓴다(지금 DB에는 접속하지 않는다)
    return serve(status_engine(settings, get_engine()), settings, stop)
