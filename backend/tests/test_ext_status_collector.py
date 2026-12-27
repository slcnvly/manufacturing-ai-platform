"""바깥 상태 서버 수집기 테스트 (REQ-IOT, DSH-03, PRC-02). 테스트 전용 회사의 가짜 원본으로 돈다."""

import logging
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, text

from app.config import Settings
from app.iot.ext_status import collector
from app.iot.ext_status.collector import (
    COLLECTOR_LOCK_KEY,
    EMPTY_LINE_OVERLAP,
    EXIT_HALTED,
    EXIT_OK,
    EXIT_REFUSED,
    HALT_REASONS,
    TELEMETRY_NAMESPACE,
    CollectorState,
    run_once,
    serve,
)
from app.iot.ext_status.source import (
    AuthExpired,
    AuthRejected,
    CurrentLine,
    LineRejected,
    SourceConfigError,
    SourceUnavailable,
    build_source,
    read_password,
    to_utc,
)
from tests.company_fixtures.testplant.ext_status_source import FAKE
from tests.ext_status_helpers import (
    BASE_TIME,
    NOW,
    TEST_SECRET,
    count,
    cursor,
    ext_settings,
    profile,
    put,
    rows,
    run,
    snap,
)
from tests.test_cli import _run as run_cli

RAW = "ext_status_snapshots"
STATES = "equipment_telemetry"


@pytest.fixture(autouse=True)
def fresh_fake() -> Iterator[None]:
    FAKE.reset()
    yield
    FAKE.reset()


class StopAfterOneRound(threading.Event):
    """한 바퀴 뒤 쉬려고 할 때 멈춤을 건다(루프를 한 바퀴만 돌린다)."""

    def wait(self, timeout: float | None = None) -> bool:
        self.set()
        return True


def _bit(engine: Engine, *, bit: int = 3, is_alarm: bool = True, day: str = "2026-01-01") -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO equipment_status_bits"
                " (line_code, word, bit, mask, code_name, description, is_alarm, effective_from)"
                " VALUES ('L1', 'W1', :bit, :mask, :name, '시험 알람', :alarm, :day)"
            ),
            {"bit": bit, "mask": 1 << bit, "name": f"A{bit}", "alarm": is_alarm, "day": day},
        )


def test_incremental_no_gap_no_duplicate(test_engine: Engine) -> None:
    """REQ-IOT: 증분으로 빠짐없이·중복 없이 받는다. 같은 바퀴를 두 번 돌려도 행 수가 같다."""
    put(snap("L1", 1), snap("L1", 2), snap("L1", 3), snap("L2", 10))
    first = run(test_engine)
    assert (first.outcome, first.snapshots, first.states) == ("ok", 4, 4)
    again = run(test_engine)
    assert (again.snapshots, again.states) == (0, 0)
    assert count(test_engine, RAW) == 4 and count(test_engine, STATES) == 4
    assert cursor(test_engine)["last_snapshot_id"] == 3
    assert FAKE.history_calls[-2]["after"] == 3 and FAKE.history_calls[-1]["after"] == 10

    put(snap("L1", 4), snap("L1", 5))
    run(test_engine)
    got = rows(test_engine, f"SELECT snapshot_id FROM {RAW} WHERE line_code = 'L1' ORDER BY 1")
    assert [r["snapshot_id"] for r in got] == [1, 2, 3, 4, 5]
    states = rows(test_engine, f"SELECT * FROM {STATES} WHERE equipment_code = 'PRESS-01'")
    assert sorted(r["seq"] for r in states) == [1, 2, 3, 4, 5]
    row = next(r for r in states if r["seq"] == 2)
    assert row["message_id"] == str(uuid.uuid5(TELEMETRY_NAMESPACE, "L1:2"))
    assert (row["state"], row["job_no"], row["produced_count"]) == ("RUN", "JOB-7", 2)
    assert row["signals"] == {"speed": 12.5} and row["data_source"] == "synthetic"
    assert row["equipment_time"] == BASE_TIME + timedelta(seconds=10)
    raw = rows(test_engine, f"SELECT * FROM {RAW} WHERE line_code = 'L1' AND snapshot_id = 2")[0]
    assert raw["status_word"] == 2**63 + 2 and raw["data_source"] == "synthetic"
    assert raw["items"][0]["prog"] == "part-a.nc" and raw["words"] == {"W1": "0000"}
    # 다른 라인의 상태 행은 그 라인의 설비 코드로 쌓인다
    assert rows(test_engine, f"SELECT equipment_code FROM {STATES} WHERE seq = 10") == [
        {"equipment_code": "PRESS-02"}
    ]


def test_catch_up_when_batch_is_full_and_round_limit(test_engine: Engine) -> None:
    """REQ-IOT: 받은 수가 상한과 같으면 같은 바퀴에서 이어 받고, 이어 받는 횟수에는 상한이 있다."""
    put(*(snap("L1", i) for i in range(1, 6)))
    run(test_engine, ext_settings(ext_status_history_max=2))
    assert count(test_engine, RAW) == 5
    l1_calls = [c for c in FAKE.history_calls if c["line_code"] == "L1"]
    assert [c["after"] for c in l1_calls] == [None, 2, 4] and l1_calls[0]["limit"] == 2

    with test_engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {RAW}, {STATES}, ext_status_cursors"))
    capped = ext_settings(ext_status_history_max=2, ext_status_catchup_rounds=2)
    run(test_engine, capped)
    assert count(test_engine, RAW) == 4 and cursor(test_engine)["last_snapshot_id"] == 4
    run(test_engine, capped)
    assert count(test_engine, RAW) == 5


def test_first_window_only_once(test_engine: Engine) -> None:
    """REQ-IOT: 받은 것이 없던 라인만 첫 수집 범위만큼 과거부터 받는다. 그 뒤는 번호 증분."""
    settings = ext_settings(ext_status_first_window_minutes=60)
    put(
        snap("L1", 1, at=NOW - timedelta(minutes=90)),
        snap("L1", 2, at=NOW - timedelta(minutes=30)),
    )
    run(test_engine, settings)
    first = FAKE.history_calls[0]
    assert first["after"] is None and first["start"] == NOW - timedelta(minutes=60)
    stored = rows(test_engine, f"SELECT snapshot_id FROM {RAW}")
    assert [r["snapshot_id"] for r in stored] == [2]

    FAKE.history_calls.clear()
    run(test_engine, settings)
    l1, l2 = FAKE.history_calls
    assert (l1["after"], l1["start"]) == (2, None)
    # 한 번 물어 비어 있던 라인은 첫 수집 범위 전체가 아니라 그때보다 조금 앞부터만 묻는다
    asked_at = cursor(test_engine, "L2")["last_success_at"]
    assert l2["after"] is None
    assert NOW - timedelta(minutes=60) < l2["start"] <= asked_at - EMPTY_LINE_OVERLAP


def test_empty_line_is_asked_again_from_last_try_and_starts_when_data_comes(
    test_engine: Engine,
) -> None:
    """REQ-IOT: 값이 오지 않는 라인은 긴 기간을 되풀이해 묻지 않고, 값이 오기 시작하면 받는다."""
    settings = ext_settings(ext_status_first_window_minutes=14400)
    now = datetime.now(UTC)
    first_window = now - timedelta(days=10)

    def round_at(at: datetime) -> None:
        run_once(test_engine, FAKE, settings, profile(), at, CollectorState())

    round_at(now)
    assert [c["start"] for c in FAKE.history_calls] == [first_window, first_window]
    FAKE.history_calls.clear()
    round_at(now)
    assert all(c["start"] > now - timedelta(hours=2) for c in FAKE.history_calls)
    # 오래 쉬었다 켜도 첫 수집 범위보다 더 과거는 묻지 않는다
    with test_engine.begin() as connection:
        connection.execute(
            text("UPDATE ext_status_cursors SET last_success_at = now() - interval '40 days'")
        )
    FAKE.history_calls.clear()
    round_at(now)
    assert [c["start"] for c in FAKE.history_calls] == [first_window, first_window]
    put(snap("L2", 7, at=now - timedelta(seconds=5)))
    round_at(now)
    assert cursor(test_engine, "L2")["last_snapshot_id"] == 7


def test_auth_expired_once_relogins_once(test_engine: Engine) -> None:
    """REQ-IOT: 인증 만료 한 번 → 다시 로그인 한 번 → 같은 요청이 성공한다."""
    put(snap("L1", 1))
    state = CollectorState()
    FAKE.fail("history", AuthExpired())
    result = run(test_engine, state=state)
    assert result.outcome == "ok" and count(test_engine, RAW) == 1
    assert FAKE.count("login") == 2 and state.logged_in
    assert cursor(test_engine)["halted"] is False

    # 다른 곳에서 로그인해 끊긴 경우도 같다(다음 바퀴에 다시 로그인 한 번)
    FAKE.kick()
    put(snap("L1", 2))
    assert run(test_engine, state=state).outcome == "ok"
    assert FAKE.count("login") == 3 and count(test_engine, RAW) == 2


def test_second_auth_expired_halts_until_resume(test_engine: Engine) -> None:
    """REQ-IOT: 다시 로그인한 뒤에도 만료면 멈춘다. 멈춘 동안 접속하지 않고, resume 뒤 다시 된다."""
    put(snap("L1", 1))
    FAKE.fail("history", AuthExpired(), AuthExpired())
    state = CollectorState()
    result = run(test_engine, state=state)
    assert (result.outcome, result.halt_code) == ("halted", "auth_expired")
    assert FAKE.count("login") == 2 and not state.logged_in
    for line_code in ("L1", "L2"):
        row = cursor(test_engine, line_code)
        assert row["halted"] is True and row["halt_reason"] == HALT_REASONS["auth_expired"]
        assert row["last_error_code"] == "auth_expired" and row["last_snapshot_id"] is None
    assert count(test_engine, RAW) == 0

    calls = list(FAKE.calls)
    assert run(test_engine).outcome == "halted"
    assert serve(test_engine, ext_settings(), threading.Event()) == EXIT_HALTED
    assert FAKE.calls == calls

    code, output = run_cli(test_engine, ["ext-status", "resume"])
    assert code == 0 and "풀었습니다" in output
    audit = rows(test_engine, "SELECT * FROM audit_logs WHERE action = 'cli.ext_status_resumed'")
    assert len(audit) == 1 and audit[0]["after"] == {"lines": 2}
    assert run(test_engine).outcome == "ok" and count(test_engine, RAW) == 1
    assert cursor(test_engine)["halt_reason"] is None


def test_resume_when_not_halted_is_an_error(test_engine: Engine) -> None:
    """REQ-IOT 실패 경로: 멈춘 상태가 아니면 resume은 오류이고 감사 로그가 없다."""
    code, output = run_cli(test_engine, ["ext-status", "resume"])
    assert code == 1 and "멈춘 상태가 아닙니다" in output
    assert count(test_engine, "audit_logs") == 0


def test_auth_rejected_does_not_repeat(test_engine: Engine) -> None:
    """REQ-IOT: 로그인이 거절되면 반복하지 않고 멈춘다(login 호출 1번)."""
    put(snap("L1", 1))
    FAKE.fail("login", AuthRejected())
    result = run(test_engine)
    assert (result.outcome, result.halt_code) == ("halted", "auth_rejected")
    assert FAKE.calls == ["login"]
    assert cursor(test_engine)["halt_reason"] == HALT_REASONS["auth_rejected"]
    assert run(test_engine).outcome == "halted" and FAKE.calls == ["login"]


def test_source_unavailable_keeps_cursor_and_continues(test_engine: Engine) -> None:
    """REQ-IOT: 연결 실패는 멈추지 않는다. 커서는 그대로이고 다음 바퀴에 이어진다."""
    put(snap("L1", 1))
    run(test_engine)
    put(snap("L1", 2))
    FAKE.fail("history", SourceUnavailable())
    result = run(test_engine)
    assert result.outcome == "unavailable"
    row = cursor(test_engine)
    assert (row["last_snapshot_id"], row["halted"], row["last_error_code"]) == (
        1,
        False,
        "unavailable",
    )
    assert run(test_engine).outcome == "ok"
    row = cursor(test_engine)
    assert row["last_snapshot_id"] == 2 and row["last_error_code"] is None
    assert count(test_engine, RAW) == 2


def test_line_rejected_skips_only_that_line(test_engine: Engine) -> None:
    """REQ-IOT: 한 라인의 요청이 거절되면 그 라인만 건너뛰고 기록한다."""
    put(snap("L1", 1), snap("L2", 5))
    FAKE.line_failures["L1"] = [LineRejected()]
    result = run(test_engine)
    assert result.outcome == "ok" and result.line_errors == {"L1": "line_rejected"}
    assert [r["line_code"] for r in rows(test_engine, f"SELECT line_code FROM {RAW}")] == ["L2"]
    assert cursor(test_engine, "L1")["last_error_code"] == "line_rejected"
    assert cursor(test_engine, "L2")["last_snapshot_id"] == 5
    assert run(test_engine).line_errors == {} and count(test_engine, RAW) == 2


def test_stale_snapshot_is_raw_only(test_engine: Engine) -> None:
    """REQ-IOT: 수집지연 스냅샷은 원본에만 남고 상태 행을 만들지 않는다(설정으로 바꿀 수 있다)."""
    put(snap("L1", 1, stale=True), snap("L1", 2))
    result = run(test_engine)
    assert (result.snapshots, result.states, result.stale) == (2, 1, 1)
    assert rows(test_engine, f"SELECT snapshot_id, stale FROM {RAW} ORDER BY 1") == [
        {"snapshot_id": 1, "stale": True},
        {"snapshot_id": 2, "stale": False},
    ]
    assert [r["seq"] for r in rows(test_engine, f"SELECT seq FROM {STATES}")] == [2]

    put(snap("L2", 1, stale=True, at=datetime.now(UTC)))
    run(test_engine, ext_settings(ext_status_stale_as_gap=False))
    assert count(test_engine, STATES) == 2


def test_hold_becomes_idle_and_unknown_state_is_counted(test_engine: Engine) -> None:
    """REQ-IOT: HOLD는 상태 행에서 IDLE, 원본에는 HOLD. 모르는 상태는 상태 행 없이 건수만."""
    put(snap("L1", 1, state="HOLD"), snap("L1", 2, state="WARMUP"), snap("L1", 3, state="alarm"))
    result = run(test_engine)
    assert (result.snapshots, result.states, result.unknown_state) == (3, 2, 1)
    raw = rows(test_engine, f"SELECT line_state FROM {RAW} ORDER BY snapshot_id")
    assert [r["line_state"] for r in raw] == ["HOLD", "WARMUP", "alarm"]
    states = rows(test_engine, f"SELECT seq, state FROM {STATES} ORDER BY seq")
    assert states == [{"seq": 1, "state": "IDLE"}, {"seq": 3, "state": "ALARM"}]
    assert cursor(test_engine)["last_snapshot_id"] == 3


def test_missing_and_out_of_range_count(test_engine: Engine) -> None:
    """REQ-IOT: 수량이 없으면 0, 범위를 벗어나면 상태 행을 만들지 않고 센다."""
    put(snap("L1", 1, produced_count=None), snap("L1", 2, produced_count=-1))
    result = run(test_engine)
    assert (result.states, result.invalid_values) == (1, 1)
    assert rows(test_engine, f"SELECT seq, produced_count FROM {STATES}") == [
        {"seq": 1, "produced_count": 0}
    ]


def test_batch_is_one_transaction(test_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """REQ-IOT: 원본·상태 행·커서가 한 트랜잭션이다. 중간에 실패하면 셋 다 남지 않는다."""
    _bit(test_engine)
    put(snap("L1", 1, words={"W1": "0008"}), snap("L2", 1))

    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("커서 갱신 실패")

    with monkeypatch.context() as patch:
        patch.setattr(collector, "_mark_success", broken)
        result = run(test_engine)
    assert result.line_errors == {"L1": "internal", "L2": "internal"}
    assert count(test_engine, RAW) == 0 and count(test_engine, STATES) == 0
    assert count(test_engine, "ext_status_alarm_events") == 0
    row = cursor(test_engine)
    assert row["last_snapshot_id"] is None and row["last_error_code"] == "internal"

    assert run(test_engine).line_errors == {}
    assert count(test_engine, RAW) == 2 and count(test_engine, STATES) == 2
    assert count(test_engine, "ext_status_alarm_events") == 1


def test_alarm_bit_interval_opens_and_closes(test_engine: Engine) -> None:
    """REQ-IOT: 알람 비트가 켜진 구간만 기록한다(0→1 열림, 1→0 닫힘). 알람 아닌 비트는 안 본다."""
    _bit(test_engine, bit=3)
    _bit(test_engine, bit=0, is_alarm=False)
    put(
        snap("L1", 1, words={"W1": "0001"}),
        snap("L1", 2, words={"W1": "0009"}),
        snap("L1", 3, words={"W1": "0008"}),
        snap("L1", 4, words={"W1": "0000"}),
    )
    run(test_engine)
    [event] = rows(test_engine, "SELECT * FROM ext_status_alarm_events")
    assert (event["line_code"], event["word"], event["bit"]) == ("L1", "W1", 3)
    assert (event["started_snapshot_id"], event["ended_snapshot_id"]) == (2, 4)
    assert event["ended_at"] - event["started_at"] == timedelta(seconds=10)

    # 다음 바퀴: 다시 켜지면 새 구간이 열리고, 켜진 채로 이어지면 구간은 하나다
    put(snap("L1", 5, words={"W1": "0008"}), snap("L1", 6, words={"W1": "0008"}))
    run(test_engine)
    put(snap("L1", 7, words={"W1": "zz"}), snap("L1", 8, words={}))
    run(test_engine)
    events = rows(test_engine, "SELECT * FROM ext_status_alarm_events ORDER BY id")
    assert len(events) == 2 and events[1]["started_snapshot_id"] == 5
    # 16진 값이 아니거나 워드가 없는 스냅샷은 구간을 건드리지 않는다
    assert events[1]["ended_at"] is None


def test_alarm_without_bit_table_or_before_effective_date(test_engine: Engine) -> None:
    """REQ-IOT: 비트표가 없으면 아무것도 하지 않는다. 적용 시작일 전의 스냅샷에도 쓰지 않는다."""
    put(snap("L1", 1, words={"W1": "FFFF"}))
    run(test_engine)
    assert count(test_engine, "ext_status_alarm_events") == 0

    _bit(test_engine, bit=3, day="2027-01-01")
    put(snap("L1", 2, words={"W1": "FFFF"}))
    run(test_engine)
    assert count(test_engine, "ext_status_alarm_events") == 0

    # 적용 시작일이 여러 개면 스냅샷 시각 이전의 가장 최근 것: 알람이 아니게 바뀐 뒤에는 열지 않는다
    _bit(test_engine, bit=5, is_alarm=True, day="2026-01-01")
    _bit(test_engine, bit=5, is_alarm=False, day="2026-12-01")
    put(snap("L1", 3, words={"W1": "0020"}))
    run(test_engine)
    assert count(test_engine, "ext_status_alarm_events") == 0


def test_current_state_is_kept_even_without_history(test_engine: Engine) -> None:
    """DSH-03: 이력이 비어 있어도 바퀴마다 지금 상태를 읽어 커서 표에 둔다."""
    at = datetime(2026, 12, 20, 9, 0, 0, tzinfo=timezone(timedelta(hours=9)))
    FAKE.current_snapshots = [
        snap("L1", 99, state="HOLD", stale=True, at=at, line_name="가짜 라인"),
        snap("L9", 1),
    ]
    assert run(test_engine).outcome == "ok"
    row = cursor(test_engine)
    assert (row["current_state"], row["current_stale"], row["line_name"]) == (
        "HOLD",
        True,
        "가짜 라인",
    )
    assert row["current_collected_at"] == at and row["current_checked_at"] is not None
    assert row["last_snapshot_id"] is None and row["last_success_at"] is not None
    assert cursor(test_engine, "L2")["current_checked_at"] is None
    assert count(test_engine, "ext_status_cursors") == 2


def _state_rows(engine: Engine) -> list[tuple[str, int, str]]:
    found = rows(engine, f"SELECT equipment_code, seq, state FROM {STATES} ORDER BY id")
    return [(r["equipment_code"], r["seq"], r["state"]) for r in found]


def test_current_state_becomes_history_when_snapshots_have_no_state(test_engine: Engine) -> None:
    """DSH-03, REQ-IOT: 이력에 상태가 비어 오면 지금 상태와 그 시각을 저장한다(조회 수는 그대로)."""
    put(snap("L1", 1, state=""), snap("L1", 2, state=""))
    FAKE.current_snapshots = [snap("L1", 2, state="IDLE")]
    first = run(test_engine)
    assert (first.outcome, first.snapshots, first.states) == ("ok", 2, 1)
    assert _state_rows(test_engine) == [("PRESS-01", 2, "IDLE")]
    [row] = rows(test_engine, f"SELECT equipment_time, signals, data_source FROM {STATES}")
    assert row == {
        "equipment_time": BASE_TIME + timedelta(seconds=10),
        "signals": None,
        "data_source": "synthetic",
    }
    # 받은 원본은 고치지 않는다
    assert {r["line_state"] for r in rows(test_engine, f"SELECT line_state FROM {RAW}")} == {""}
    # 바퀴마다 지금 상태 한 번, 이력은 라인마다 한 번(더 묻지 않는다)
    assert (FAKE.count("current"), FAKE.count("history")) == (1, 2)

    # 같은 값은 다시 저장하지 않고, 새 값은 이어서 저장한다. 번호가 없으면 시각으로 찾는다
    assert run(test_engine).states == 0
    put(snap("L1", 3, state=""))
    at = BASE_TIME + timedelta(seconds=15)
    FAKE.current_snapshots = [CurrentLine("L1", "run", stale=False, collected_at=at)]
    assert run(test_engine).states == 1
    assert _state_rows(test_engine) == [("PRESS-01", 2, "IDLE"), ("PRESS-01", 3, "RUN")]


def test_current_state_is_not_guessed_into_history(test_engine: Engine) -> None:
    """DSH-03 실패 경로: 수집지연·시각 없음·모르는 상태·찾을 수 없는 번호면 상태를 남기지 않는다."""
    put(snap("L1", 1, state=""), snap("L2", 1, state=""))
    late = BASE_TIME + timedelta(minutes=5)
    for current in (
        snap("L1", 1, state="IDLE", stale=True),
        CurrentLine("L1", "IDLE", stale=False, collected_at=None, snapshot_id=1),
        snap("L1", 1, state="WARMUP"),
        snap("L1", 1, state=""),
        CurrentLine("L1", "IDLE", stale=False, collected_at=late),
    ):
        FAKE.current_snapshots = [current]
        assert run(test_engine).outcome == "ok"
    assert count(test_engine, STATES) == 0

    # 이력에 상태가 오는 라인은 이력이 측정값까지 갖고 있다: 지금 상태로 먼저 만들지 않는다
    put(snap("L2", 2, state="RUN"))
    FAKE.current_snapshots = [snap("L2", 3, state="RUN")]
    run(test_engine)
    assert _state_rows(test_engine) == [("PRESS-02", 2, "RUN")]


def test_current_line_without_collected_time_does_not_stop_the_round(test_engine: Engine) -> None:
    """REQ-IOT 실패 경로: 수집 시각이 빈 라인은 "수신 없음"으로 적고, 다른 라인은 그대로 받는다."""
    put(snap("L1", 1, state="RUN"))
    FAKE.current_snapshots = [
        CurrentLine("L2", "RUN", stale=False, collected_at=None, line_name="값 없는 라인"),
        snap("L1", 1, state="RUN"),
    ]
    result = run(test_engine)
    assert (result.outcome, result.line_errors, result.snapshots) == ("ok", {}, 1)
    empty = cursor(test_engine, "L2")
    assert empty["current_collected_at"] is None and empty["current_checked_at"] is not None
    # 언제 값인지 모르므로 지금 값으로 보지 않는다(받은 상태 글자는 남긴다)
    assert (empty["current_state"], empty["current_stale"]) == ("RUN", True)
    assert empty["last_error_code"] is None and empty["halted"] is False
    assert cursor(test_engine, "L1")["current_stale"] is False


def test_line_without_bit_names_makes_no_alarm(test_engine: Engine) -> None:
    """REQ-IOT 실패 경로: 비트표가 없는 라인은 상태만 받는다. 다른 라인의 비트표를 쓰지 않는다."""
    _bit(test_engine, bit=5, is_alarm=True, day="2026-01-01")
    put(snap("L1", 1, words={"W1": "0020"}), snap("L2", 1, words={"W1": "0020"}))
    result = run(test_engine)
    assert (result.outcome, result.line_errors, result.states) == ("ok", {}, 2)
    assert rows(test_engine, "SELECT line_code FROM ext_status_alarm_events") == [
        {"line_code": "L1"}
    ]
    assert cursor(test_engine, "L2")["current_state"] == "RUN"


def test_times_are_stored_as_utc(test_engine: Engine) -> None:
    """REQ-IOT: 시각은 UTC로 저장한다. 시간대 없는 시각은 추측해서 저장하지 않는다."""
    seoul = timezone(timedelta(hours=9))
    local = datetime(2026, 12, 20, 9, 0, 5, tzinfo=seoul)
    put(snap("L1", 1, at=local, job_started_at=local))
    run(test_engine)
    raw = rows(test_engine, f"SELECT collected_at AT TIME ZONE 'UTC' AS at FROM {RAW}")[0]
    assert raw["at"] == datetime(2026, 12, 20, 0, 0, 5)
    state = rows(test_engine, f"SELECT equipment_time, job_started_at FROM {STATES}")[0]
    assert state["equipment_time"].astimezone(UTC) == datetime(2026, 12, 20, 0, 0, 5, tzinfo=UTC)
    assert state["job_started_at"] == local

    # 회사 모듈이 쓰는 변환: 시간대 없는 바깥 서버 시각 → 설정된 시간대의 시각 → UTC
    assert to_utc(datetime(2026, 12, 20, 9, 0, 5), "Asia/Seoul") == datetime(
        2026, 12, 20, 0, 0, 5, tzinfo=UTC
    )
    assert to_utc(local, "Asia/Seoul").tzinfo is UTC

    # 시간대 없는 시각을 준 스냅샷은 저장하지 않는다(이력도, 지금 상태도)
    put(snap("L1", 2, at=datetime(2026, 12, 20, 9, 0, 9)))
    result = run(test_engine)
    assert result.line_errors == {"L1": "internal"} and count(test_engine, RAW) == 1
    row = cursor(test_engine)
    assert row["last_snapshot_id"] == 1 and row["current_collected_at"] == local


# ---------------------------------------------------------------- 기동 조건


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"ext_status_enabled": False}, collector.REFUSE_DISABLED),
        ({"ext_status_poll_seconds": 4}, collector.REFUSE_POLL),
        (
            {
                "ext_status_password": SecretStr(TEST_SECRET),
                "ext_status_password_file": "/run/x",
            },
            collector.REFUSE_PASSWORD,
        ),
        ({"ext_status_place": "other-place"}, collector.REFUSE_PLACE),
        ({"ext_status_place": ""}, collector.REFUSE_PLACE),
        ({"data_kind": "real"}, collector.REFUSE_KIND),
        ({"company": "testco"}, collector.REFUSE_NO_MODULE),
    ],
)
def test_startup_is_refused_without_connecting(
    test_engine: Engine,
    caplog: pytest.LogCaptureFixture,
    changes: dict[str, Any],
    message: str,
) -> None:
    """REQ-IOT 실패 경로: 조건이 맞지 않으면 뜨지 않고, 원본에 한 번도 접속하지 않는다."""
    put(snap("L1", 1))
    with caplog.at_level(logging.INFO):
        code = serve(test_engine, ext_settings(**changes), threading.Event())
    assert code == EXIT_REFUSED
    assert message in caplog.text and TEST_SECRET not in caplog.text
    assert FAKE.calls == []
    assert count(test_engine, RAW) == 0 and count(test_engine, "ext_status_cursors") == 0


def test_real_source_is_refused_in_synthetic_environment(test_engine: Engine) -> None:
    """REQ-IOT 실패 경로: 실제 서버 원본은 가상 데이터 환경에서 뜨지 않는다(접속 없음)."""
    FAKE.is_simulated = False
    assert serve(test_engine, ext_settings(), threading.Event()) == EXIT_REFUSED
    assert FAKE.calls == []
    assert collector.kind_refusal(ext_settings(data_kind="real"), FAKE) is None


def test_second_collector_is_refused_by_advisory_lock(test_engine: Engine) -> None:
    """REQ-IOT: 같은 DB에서 수집기가 두 개 돌지 않는다(잠금을 못 잡으면 접속 없이 끝)."""
    # serve는 실제 시계로 돈다: 첫 수집 범위 안에 들도록 방금 값으로 둔다
    put(snap("L1", 1, at=datetime.now(UTC)))
    with test_engine.connect() as holder:
        holder.execute(text("SELECT pg_advisory_lock(:key)"), {"key": COLLECTOR_LOCK_KEY})
        holder.commit()
        try:
            assert serve(test_engine, ext_settings(), threading.Event()) == EXIT_REFUSED
            assert FAKE.calls == [] and count(test_engine, RAW) == 0
        finally:
            holder.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": COLLECTOR_LOCK_KEY})
            holder.commit()
    # 잠금이 풀리면 뜬다. 끝날 때 로그아웃하고 잠금을 푼다.
    assert serve(test_engine, ext_settings(), StopAfterOneRound()) == EXIT_OK
    assert FAKE.calls[0] == "login" and FAKE.calls[-1] == "logout"
    assert count(test_engine, RAW) == 1
    assert serve(test_engine, ext_settings(), StopAfterOneRound()) == EXIT_OK


def test_serve_stops_with_exit_code_when_halted(
    test_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """REQ-IOT: 루프는 멈춤이 걸리면 0이 아닌 코드로 끝나고, 로그에는 고정 문구만 남는다."""
    FAKE.fail("login", AuthRejected(TEST_SECRET))
    settings = ext_settings()
    with caplog.at_level(logging.INFO):
        assert serve(test_engine, settings, threading.Event()) == EXIT_HALTED
    assert HALT_REASONS["auth_rejected"] in caplog.text
    assert TEST_SECRET not in caplog.text
    assert FAKE.calls == ["login"]


# ---------------------------------------------------------------- 비밀번호


def test_password_never_appears_in_repr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """REQ-IOT: 비밀번호는 설정 repr에 나오지 않는다. 값과 파일은 둘 중 하나만 받는다."""
    monkeypatch.setenv("EXT_STATUS_PASSWORD", TEST_SECRET)
    settings = Settings()
    assert TEST_SECRET not in repr(settings) and TEST_SECRET not in str(settings.model_dump())
    assert read_password(settings) == TEST_SECRET

    secret_file = tmp_path / "password"
    secret_file.write_text(TEST_SECRET + "\n", encoding="utf-8")
    monkeypatch.delenv("EXT_STATUS_PASSWORD")
    monkeypatch.setenv("EXT_STATUS_PASSWORD_FILE", str(secret_file))
    assert read_password(Settings()) == TEST_SECRET

    monkeypatch.setenv("EXT_STATUS_PASSWORD", TEST_SECRET)
    with pytest.raises(SourceConfigError) as both:
        read_password(Settings())
    assert TEST_SECRET not in str(both.value)
    monkeypatch.delenv("EXT_STATUS_PASSWORD")
    monkeypatch.setenv("EXT_STATUS_PASSWORD_FILE", str(tmp_path / "missing"))
    with pytest.raises(SourceConfigError):
        read_password(Settings())


def test_settings_defaults_and_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    """REQ-IOT: 설정 기본값(꺼짐, 5초, 5000건, 처음 1일, 보관 14일)과 받는 수 상한의 범위."""
    for name in (
        "EXT_STATUS_ENABLED",
        "EXT_STATUS_POLL_SECONDS",
        "EXT_STATUS_HISTORY_MAX",
        "EXT_STATUS_FIRST_WINDOW_MINUTES",
        "EXT_STATUS_RETRY_SECONDS",
        "EXT_STATUS_CATCHUP_ROUNDS",
        "EXT_STATUS_RETENTION_DAYS",
        "EXT_STATUS_STALE_AS_GAP",
        "EXT_STATUS_PLACE",
        "EXT_STATUS_TIME_ZONE",
    ):
        monkeypatch.delenv(name, raising=False)
    settings = Settings()
    assert settings.ext_status_enabled is False and settings.ext_status_place == ""
    assert (settings.ext_status_poll_seconds, settings.ext_status_history_max) == (5, 5000)
    assert settings.ext_status_first_window_minutes == 1440
    assert (settings.ext_status_retry_seconds, settings.ext_status_catchup_rounds) == (30, 20)
    assert settings.ext_status_retention_days == 14 and settings.ext_status_stale_as_gap is True
    assert settings.ext_status_time_zone == "Asia/Seoul"
    monkeypatch.setenv("EXT_STATUS_HISTORY_MAX", "5001")
    with pytest.raises(ValueError, match="ext_status_history_max"):
        Settings()


def test_company_without_module_has_no_source() -> None:
    """REQ-IOT: 회사 프로필에 상태 원본 모듈이 없으면 원본이 없다."""
    assert build_source(ext_settings(company="testco")) is None
    assert build_source(ext_settings()) is FAKE
