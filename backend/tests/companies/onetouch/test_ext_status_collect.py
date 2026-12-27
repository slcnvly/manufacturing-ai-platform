"""펀칭 라인 상태 수집 테스트 (REQ-IOT, DSH-03, PRC-02): 흉내 서버로 공통 수집기를 실제로 돌린다.

서버는 프로세스 안의 흉내 서버다(바깥 접속 없음). 시각은 테스트의 시계가 정한다: T0 + p틱에서
첫 라인의 흐름 위치가 p다(tests/companies/onetouch/ext_status_sim.py).
"""

import dataclasses
import logging
import threading
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.companies.onetouch.ext_status import (
    PATH_HISTORY,
    PATH_LOGIN,
    PATH_STATUS,
    HttpTransport,
    parse_base_url,
)
from app.company import ExtStatusLine
from app.iot.ext_status import collector
from app.iot.ext_status.collector import (
    EXIT_OK,
    EXIT_REFUSED,
    HALT_REASONS,
    TELEMETRY_NAMESPACE,
    CollectorState,
    serve,
)
from simulator.onetouch.status_server import LINES as SIM_LINES
from simulator.onetouch.status_server import MISSING, Account, StatusServer
from tests.companies.onetouch.ext_status_sim import (
    DEVICE_ID,
    LINE_1,
    LINE_2,
    LINE_3,
    LINE_4,
    LINE_EMPTY,
    LOGIN_ID,
    T0,
    TIME_ZONE,
    Clock,
    CountingTransport,
    load_bits,
    new_server,
    new_source,
    profile,
    run,
    sid,
    sim_settings,
)
from tests.ext_status_helpers import TEST_SECRET, count, cursor, rows

RAW = "ext_status_snapshots"
STATES = "equipment_telemetry"
ALARMS = "ext_status_alarm_events"
LOGIN = f"POST {PATH_LOGIN}"
LINES = (LINE_1, LINE_2, LINE_3, LINE_4)


def _ids(engine: Engine, line_code: str = LINE_1) -> list[int]:
    found = rows(
        engine,
        "SELECT snapshot_id FROM ext_status_snapshots WHERE line_code = :c ORDER BY snapshot_id",
        c=line_code,
    )
    return [int(r["snapshot_id"]) for r in found]


def _states(engine: Engine, equipment_code: str = "PUNCH-01") -> list[dict[str, Any]]:
    return rows(
        engine,
        "SELECT * FROM equipment_telemetry WHERE equipment_code = :c ORDER BY seq",
        c=equipment_code,
    )


def _span(server: StatusServer, line_code: str, first: int, last: int) -> list[int]:
    """T0에서 first틱 뒤부터 last틱 뒤까지의 스냅샷ID."""
    return list(range(sid(server, line_code, first), sid(server, line_code, last) + 1))


def test_five_second_snapshots_arrive_incrementally_without_gap_or_duplicate(
    test_engine: Engine,
) -> None:
    """REQ-IOT, PRC-02: 5초 간격 자료를 증분으로 빠짐없이·중복 없이 받는다. 시각은 UTC다."""
    clock = Clock()
    server = new_server(clock)
    source = new_source(server)
    state = CollectorState()
    first = run(test_engine, source, clock, state=state)
    # 처음에는 첫 수집 범위(1분)만큼: 5초 간격 13개 × 값이 오는 라인 4개(한 라인은 비어 있다)
    assert (first.outcome, first.snapshots, first.states, first.stale) == ("ok", 52, 52, 0)
    assert [q.get("시작") for q in server.history_queries] == ["2026-12-20T08:59:00"] * 5
    assert all("이후" not in q for q in server.history_queries)
    for step in (1, 2, 3):
        clock.at(step)
        again = run(test_engine, source, clock, state=state)
        assert (again.outcome, again.snapshots, again.states) == ("ok", 4, 4)
    # 그 뒤로는 마지막 스냅샷ID 다음부터만 묻는다
    later = [q for q in server.history_queries[5:] if q["라인"] != LINE_EMPTY]
    assert all("시작" not in q for q in later)
    assert later[-4]["이후"] == str(sid(server, LINE_1, 2))
    # 새 스냅샷이 없으면 아무것도 늘지 않는다
    assert run(test_engine, source, clock, state=state).snapshots == 0
    # 몇 바퀴를 쉬었다가 돌아도 그 사이 것을 모두 받는다
    clock.at(10)
    assert run(test_engine, source, clock, state=state).snapshots == 28
    for line_code in LINES:
        assert _ids(test_engine, line_code) == _span(server, line_code, -12, 10)
    assert count(test_engine, RAW) == 4 * 23 and count(test_engine, STATES) == 4 * 23
    assert count(test_engine, ALARMS) == 0  # 비트표가 없으면 알람 구간을 만들지 않는다
    # 로그인은 처음 한 번뿐이다(요청마다 로그인하지 않는다)
    assert server.requests.count(LOGIN) == 1
    # 상태 행: 설비 코드·순번·시각(UTC)·같은 스냅샷이면 언제나 같은 message_id
    states = _states(test_engine)
    assert [r["seq"] for r in states] == _span(server, LINE_1, -12, 10)
    at_t0 = next(r for r in states if r["seq"] == sid(server, LINE_1, 0))
    assert at_t0["equipment_time"] == T0 and at_t0["data_source"] == "synthetic"
    assert str(at_t0["message_id"]) == str(
        uuid.uuid5(TELEMETRY_NAMESPACE, f"{LINE_1}:{sid(server, LINE_1, 0)}")
    )
    assert at_t0["state"] == "IDLE" and at_t0["job_no"].startswith("VWO-1")
    [raw] = rows(
        test_engine,
        "SELECT * FROM ext_status_snapshots WHERE line_code = :c AND snapshot_id = :i",
        c=LINE_1,
        i=sid(server, LINE_1, 0),
    )
    # 서버 현지 시각 09:00:00 → UTC 00:00:00
    assert raw["collected_at"] == T0 and raw["data_source"] == "synthetic"
    assert raw["words"]["M003"] == "0002" and raw["items"][0]["파일명"].endswith(".csv")
    row = cursor(test_engine, LINE_1)
    assert row["last_snapshot_id"] == sid(server, LINE_1, 10) and row["halted"] is False
    assert (row["current_state"], row["current_stale"], row["line_name"]) == (
        "IDLE",
        False,
        "조관 1호기",
    )
    assert row["current_collected_at"] == clock.now and row["last_error_code"] is None


def test_first_run_takes_ten_days_in_parts_and_never_again(test_engine: Engine) -> None:
    """REQ-IOT: 처음 한 번만 보관된 10일치를 여러 번에 나눠 받는다(결정 C). 그 뒤는 증분이다."""
    clock = Clock()
    # 15분 간격의 흉내 서버: 10일 = 961개(양 끝 포함)
    server = new_server(clock, tick_seconds=900)
    source = new_source(server)
    state = CollectorState()
    # 첫 수집 범위를 30일로 줘도 서버에는 10일치만 있다
    settings = sim_settings(
        ext_status_first_window_minutes=43200,
        ext_status_history_max=300,
        ext_status_catchup_rounds=2,
    )
    first = run(test_engine, source, clock, settings, state)
    assert first.outcome == "ok"
    # 한 바퀴에 이어 받는 횟수의 상한(2번)까지만 받고 다음 바퀴로 넘긴다
    assert len(_ids(test_engine)) == 600
    mine = [q for q in server.history_queries if q["라인"] == LINE_1]
    assert mine[0] == {"라인": LINE_1, "최대": "300", "시작": "2026-11-20T09:00:00"}
    assert set(mine[1]) == {"라인", "최대", "이후"}
    settings = sim_settings(ext_status_first_window_minutes=43200, ext_status_history_max=300)
    second = run(test_engine, source, clock, settings, state)
    assert second.outcome == "ok"
    ids = _ids(test_engine)
    assert len(ids) == 961 and ids == list(range(ids[0], ids[0] + 961))
    assert ids[-1] == sid(server, LINE_1, 0)
    oldest = rows(
        test_engine,
        "SELECT min(collected_at) AS t FROM ext_status_snapshots WHERE line_code = :c",
        c=LINE_1,
    )[0]["t"]
    assert oldest == T0 - timedelta(days=10)
    # 받은 수가 최대와 같으면 바로 이어서, 모자라면 멈춘다: 300 + 61
    mine = [q for q in server.history_queries if q["라인"] == LINE_1][2:]
    assert len(mine) == 2 and all("시작" not in q for q in mine)
    # 다시 돌려도 과거를 또 받지 않는다
    before = count(test_engine, RAW)
    third = run(test_engine, source, clock, settings, state)
    assert third.snapshots == 0 and count(test_engine, RAW) == before
    assert "시작" not in server.history_queries[-1]
    assert server.requests.count(LOGIN) == 1


def test_one_401_logs_in_again_once_and_continues(test_engine: Engine) -> None:
    """REQ-IOT: 토큰이 만료돼 401이 한 번 오면 다시 로그인 한 번 뒤 같은 요청을 이어서 한다."""
    clock = Clock()
    server = new_server(clock)
    source = new_source(server)
    state = CollectorState()
    assert run(test_engine, source, clock, state=state).outcome == "ok"
    server.expire_tokens()
    clock.at(1)
    result = run(test_engine, source, clock, state=state)
    assert (result.outcome, result.snapshots) == ("ok", 4)
    assert server.requests.count(LOGIN) == 2
    assert _ids(test_engine) == _span(server, LINE_1, -12, 1)
    assert cursor(test_engine, LINE_1)["halted"] is False
    # 그 뒤로는 다시 로그인하지 않는다
    clock.at(2)
    assert run(test_engine, source, clock, state=state).outcome == "ok"
    assert server.requests.count(LOGIN) == 2


def test_login_elsewhere_keeps_returning_401_then_collector_halts(test_engine: Engine) -> None:
    """REQ-IOT 실패 경로: 다른 곳에서 같은 계정을 계속 쓰면 다시 로그인한 뒤에도 401 → 멈춘다."""
    clock = Clock()
    server = new_server(clock)
    transport = CountingTransport(server)
    source = new_source(server, transport=transport)
    transport.steal_after_login = True
    state = CollectorState()
    result = run(test_engine, source, clock, state=state)
    assert (result.outcome, result.halt_code) == ("halted", "auth_expired")
    # 로그인은 처음 한 번 + 다시 한 번뿐이다(반복하지 않는다)
    assert server.requests.count(LOGIN) == 2
    assert count(test_engine, RAW) == 0
    for line_code in LINES:
        row = cursor(test_engine, line_code)
        assert row["halted"] is True and row["halt_reason"] == HALT_REASONS["auth_expired"]
        assert row["last_error_code"] == "auth_expired" and row["last_snapshot_id"] is None
    # 멈춘 뒤에는 서버에 한 번도 가지 않는다
    seen = len(server.requests)
    clock.at(1)
    assert run(test_engine, source, clock, state=state).outcome == "halted"
    assert len(server.requests) == seen
    # 사람이 풀면(ext-status resume) 다시 돈다
    transport.steal_after_login = False
    with Session(test_engine) as db:
        assert collector.resume(db) == len(LINES) + 1
        db.commit()
    result = run(test_engine, source, clock, state=state)
    assert result.outcome == "ok" and _ids(test_engine) == _span(server, LINE_1, -11, 1)


def test_wrong_password_logs_in_once_and_halts(test_engine: Engine) -> None:
    """REQ-IOT 실패 경로: 비밀번호가 틀리면 로그인을 한 번만 하고 멈춘다(반복하지 않는다)."""
    clock = Clock()
    server = new_server(clock)
    source = new_source(server, sim_settings(ext_status_password="Wrong-Password-5512"))
    state = CollectorState()
    result = run(test_engine, source, clock, state=state)
    assert (result.outcome, result.halt_code) == ("halted", "auth_rejected")
    assert server.requests == [LOGIN]
    assert cursor(test_engine, LINE_3)["halt_reason"] == HALT_REASONS["auth_rejected"]
    for step in (1, 2):
        clock.at(step)
        assert run(test_engine, source, clock, state=state).outcome == "halted"
    assert server.requests == [LOGIN] and count(test_engine, RAW) == 0


def test_connection_failure_keeps_cursor_and_next_round_fills_the_gap(test_engine: Engine) -> None:
    """REQ-IOT 실패 경로: 연결 실패·5xx면 커서가 그대로이고, 다음 바퀴에 놓친 구간부터 받는다."""
    clock = Clock()
    server = new_server(clock)
    source = new_source(server)
    state = CollectorState()
    assert run(test_engine, source, clock, state=state).outcome == "ok"
    before = {line: cursor(test_engine, line)["last_snapshot_id"] for line in LINES}
    stored = count(test_engine, RAW)

    clock.at(2)
    server.inject(503, b"maintenance", path=PATH_HISTORY)
    failed = run(test_engine, source, clock, state=state)
    assert (failed.outcome, failed.snapshots) == ("unavailable", 0)
    assert count(test_engine, RAW) == stored
    for line_code in LINES:
        row = cursor(test_engine, line_code)
        assert row["last_snapshot_id"] == before[line_code]
        assert row["last_error_code"] == "unavailable" and row["halted"] is False

    # 서버에 닿지 못하는 경우(실제 전송, 테스트의 네트워크 차단이 막는다)도 같다
    clock.at(3)
    unreachable = new_source(
        server, transport=HttpTransport(parse_base_url("http://testserver:8080"))
    )
    failed = run(test_engine, unreachable, clock)
    assert failed.outcome == "unavailable" and count(test_engine, RAW) == stored

    clock.at(4)
    ok = run(test_engine, source, clock, state=state)
    assert (ok.outcome, ok.snapshots) == ("ok", 16)
    for line_code in LINES:
        assert _ids(test_engine, line_code) == _span(server, line_code, -12, 4)
        assert cursor(test_engine, line_code)["last_error_code"] is None
    assert server.requests.count(LOGIN) == 1


def test_stale_snapshots_stay_in_raw_only_and_gap_line_is_stale_now(test_engine: Engine) -> None:
    """REQ-IOT, DSH-03: 수집지연 스냅샷은 원본에만 남는다. 끊긴 라인의 지금 상태는 수집지연이다."""
    clock = Clock()
    clock.at(35)  # 넷째 라인은 T0+20틱부터 수집이 끊겨 있다(80초째)
    server = new_server(clock)
    stale_id = sid(server, LINE_1, 30)
    server.mark(
        LINE_1,
        [server.tick_at(server.now()) - 5],
        top={"수집지연": True, "경과_초": Decimal("45.5")},
    )
    source = new_source(server)
    result = run(test_engine, source, clock, sim_settings(ext_status_first_window_minutes=5))
    assert (result.outcome, result.stale) == ("ok", 1)
    assert _ids(test_engine) == _span(server, LINE_1, -25, 35)
    [raw] = rows(
        test_engine,
        "SELECT stale, elapsed_seconds, line_state FROM ext_status_snapshots"
        " WHERE line_code = :c AND snapshot_id = :i",
        c=LINE_1,
        i=stale_id,
    )
    assert raw == {"stale": True, "elapsed_seconds": 45, "line_state": "RUN"}
    seqs = [r["seq"] for r in _states(test_engine)]
    assert stale_id not in seqs and len(seqs) == 60
    # 끊긴 동안에는 이력에 스냅샷이 없다(받은 것은 끊기기 전까지)
    assert _ids(test_engine, LINE_4) == _span(server, LINE_4, -25, 19)
    gap = cursor(test_engine, LINE_4)
    assert (gap["current_stale"], gap["current_state"]) == (True, "RUN")
    assert gap["current_collected_at"] == T0 + timedelta(seconds=19 * 5)
    assert cursor(test_engine, LINE_1)["current_stale"] is False
    # 수집이 다시 이어지면 그 뒤 것부터 받는다(끊긴 구간은 비어 있다)
    clock.at(40)
    assert run(test_engine, source, clock).outcome == "ok"
    assert _ids(test_engine, LINE_4) == [
        *_span(server, LINE_4, -25, 19),
        *_span(server, LINE_4, 36, 40),
    ]
    assert cursor(test_engine, LINE_4)["current_stale"] is False


def test_hold_is_idle_in_state_rows_and_hold_in_raw(test_engine: Engine) -> None:
    """REQ-IOT: 일시정지(HOLD)는 상태 행에서 대기(IDLE)이고 원본에는 HOLD로 남는다(결정 F)."""
    clock = Clock()
    clock.at(6)  # 셋째 라인은 T0부터 일시정지다
    server = new_server(clock)
    assert run(test_engine, new_source(server), clock).outcome == "ok"
    raw = rows(
        test_engine,
        "SELECT line_state, words FROM ext_status_snapshots WHERE line_code = :c"
        " ORDER BY snapshot_id",
        c=LINE_3,
    )
    assert [r["line_state"] for r in raw] == ["RUN"] * 6 + ["HOLD"] * 7
    assert raw[-1]["words"]["M000"] == "0020"
    assert [r["state"] for r in _states(test_engine, "PUNCH-03")] == ["RUN"] * 6 + ["IDLE"] * 7
    assert cursor(test_engine, LINE_3)["current_state"] == "HOLD"


def test_alarm_bits_open_and_close_intervals(test_engine: Engine) -> None:
    """REQ-IOT, DSH-03: 알람 비트가 켜진 구간을 기록한다(결정 J). 켜져 있으면 끝이 비어 있다."""
    assert load_bits(test_engine) == 24
    clock = Clock()
    clock.at(185)  # 첫 라인은 T0+180틱부터 알람이다
    server = new_server(clock)
    source = new_source(server)
    state = CollectorState()
    # 15분 전부터 받는다(앞 바퀴의 알람 구간이 들어오지 않는 범위)
    settings = sim_settings(ext_status_first_window_minutes=15)

    def events() -> list[dict[str, Any]]:
        return rows(
            test_engine,
            "SELECT word, bit, started_snapshot_id, started_at, ended_snapshot_id, ended_at"
            " FROM ext_status_alarm_events WHERE line_code = :c ORDER BY started_snapshot_id",
            c=LINE_1,
        )

    assert run(test_engine, source, clock, settings, state).outcome == "ok"
    opened = events()
    assert [(e["word"], e["bit"], e["started_snapshot_id"]) for e in opened] == [
        ("M001", 2, sid(server, LINE_1, 180)),
        ("M002", 5, sid(server, LINE_1, 183)),
    ]
    assert all(e["ended_at"] is None and e["ended_snapshot_id"] is None for e in opened)
    assert opened[0]["started_at"] == T0 + timedelta(seconds=180 * 5)

    clock.at(200)
    assert run(test_engine, source, clock, settings, state).outcome == "ok"
    closed = events()
    assert [(e["word"], e["ended_snapshot_id"]) for e in closed] == [
        ("M001", sid(server, LINE_1, 192)),
        ("M002", sid(server, LINE_1, 189)),
    ]
    assert closed[0]["ended_at"] - closed[0]["started_at"] == timedelta(seconds=60)
    assert closed[1]["ended_at"] - closed[1]["started_at"] == timedelta(seconds=30)
    # 알람 상태의 상태 행은 12개(60초)
    assert [r["state"] for r in _states(test_engine)].count("ALARM") == 12
    # 다시 받아도 구간이 늘지 않는다
    assert run(test_engine, source, clock, settings, state).snapshots == 0
    assert len(events()) == 2


def test_unknown_line_is_skipped_and_other_lines_are_collected(test_engine: Engine) -> None:
    """REQ-IOT 실패 경로: 서버에 없는 라인(404)은 그 라인만 건너뛰고 기록한다."""
    clock = Clock()
    server = new_server(clock)
    base = profile()
    with_unknown = dataclasses.replace(
        base, ext_status_lines=(ExtStatusLine("없는라인", "PUNCH-99"), *base.ext_status_lines)
    )
    result = run(test_engine, new_source(server), clock, company_profile=with_unknown)
    assert result.outcome == "ok" and result.line_errors == {"없는라인": "line_rejected"}
    assert result.snapshots == 52 and len(_ids(test_engine)) == 13
    skipped = cursor(test_engine, "없는라인")
    assert skipped["last_error_code"] == "line_rejected" and skipped["last_snapshot_id"] is None
    assert skipped["halted"] is False and cursor(test_engine, LINE_1)["last_error_code"] is None
    assert count(test_engine, STATES) == 52


def test_lines_without_collected_time_or_bit_names_do_not_stop_the_round(
    test_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """REQ-IOT, DSH-03 실패 경로: 수집시각이 null인 두 라인이 있어도 멈추지 않는다.

    조관2호는 비트표에도 없다. 다른 라인의 비트표를 대신 쓰지 않는다.
    C형강3호는 이력이 있던 라인이 지금 상태에서만 수집시각이 빈 경우다.
    """
    clock = Clock()
    clock.at(70)
    server = new_server(clock)
    now_tick = server.tick_at(server.now())
    while not server._collected(server.line(LINE_4), now_tick):
        now_tick -= 1
    server.mark(LINE_4, [now_tick], top={"수집시각": None, "스냅샷ID": None})
    load_bits(test_engine)
    source = new_source(server)
    state = CollectorState()
    with caplog.at_level(logging.WARNING):
        for _ in range(2):
            result = run(test_engine, source, clock, state=state)
            assert (result.outcome, result.line_errors) == ("ok", {})
    for line_code in (LINE_EMPTY, LINE_4):
        row = cursor(test_engine, line_code)
        assert row["current_collected_at"] is None and row["current_checked_at"] is not None
        assert row["current_stale"] is True and row["last_error_code"] is None
        assert row["halted"] is False
    assert cursor(test_engine, LINE_EMPTY)["line_name"] == "조관 2호기"
    assert _ids(test_engine, LINE_EMPTY) == [] and _states(test_engine, "PUNCH-05") == []
    # 다른 라인은 그대로 받는다
    assert cursor(test_engine, LINE_1)["current_stale"] is False and _ids(test_engine)
    bits = rows(test_engine, "SELECT DISTINCT line_code FROM equipment_status_bits")
    assert LINE_EMPTY not in {r["line_code"] for r in bits}


def test_states_come_from_current_reply_when_history_has_none(
    test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DSH-03, REQ-IOT: 이력의 라인상태코드가 비어 오면 지금 상태의 코드와 시각을 쌓는다.

    2026-12-27 회사 서버에서 본 모양이다. 요청 수는 상태가 오는 때와 같다.
    """
    clock = Clock()
    clock.at(35)
    server = new_server(clock)
    source = new_source(server)
    asked: list[str] = []
    history, current = source.history, source.current

    def blank_history(line_code: str, **query: Any) -> Any:
        asked.append("history")
        return [dataclasses.replace(s, line_state="") for s in history(line_code, **query)]

    def counted_current() -> Any:
        asked.append("current")
        return current()

    monkeypatch.setattr(source, "history", blank_history)
    monkeypatch.setattr(source, "current", counted_current)
    state = CollectorState()
    for ticks in (35, 37):
        clock.at(ticks)
        assert run(test_engine, source, clock, state=state).outcome == "ok"
    assert asked == (["history"] * 5 + ["current"]) * 2
    saved = _states(test_engine, "PUNCH-01")
    assert [(r["seq"], r["state"], r["equipment_time"]) for r in saved] == [
        (sid(server, LINE_1, ticks), "RUN", clock.at(ticks)) for ticks in (35, 37)
    ]
    # 넷째 라인은 수집지연, 조관2호는 값이 온 적이 없다: 상태를 지어내지 않는다
    assert _states(test_engine, "PUNCH-04") == [] and _states(test_engine, "PUNCH-05") == []


def test_line_without_bit_names_gets_values_but_no_alarms(test_engine: Engine) -> None:
    """REQ-IOT 실패 경로: 비트표에 없는 라인에 값이 오기 시작하면 상태만 쌓고 알람은 없다."""
    clock = Clock()
    clock.at(190)
    lines = tuple(dataclasses.replace(line, received=True) for line in SIM_LINES)
    server = StatusServer(
        clock=clock, accounts={LOGIN_ID: Account(TEST_SECRET)}, time_zone=TIME_ZONE, lines=lines
    )
    load_bits(test_engine)
    settings = sim_settings(ext_status_first_window_minutes=20)
    result = run(test_engine, new_source(server), clock, settings)
    assert (result.outcome, result.line_errors) == ("ok", {})
    states = {r["state"] for r in _states(test_engine, "PUNCH-05")}
    # 이 구간에 알람 상태가 있었지만(라인 상태 글자) 비트의 뜻을 모르므로 알람 이력은 만들지 않는다
    assert {"RUN", "ALARM"} <= states
    alarmed = {r["line_code"] for r in rows(test_engine, f"SELECT line_code FROM {ALARMS}")}
    assert alarmed and LINE_EMPTY not in alarmed


def test_broken_envelope_is_unavailable_and_nothing_is_lost(test_engine: Engine) -> None:
    """REQ-IOT 실패 경로: 봉투가 깨진 응답은 연결 문제로 본다. 커서는 그대로다."""
    clock = Clock()
    server = new_server(clock)
    source = new_source(server)
    state = CollectorState()
    server.inject(200, b"<html>maintenance</html>", path=PATH_HISTORY)
    broken = run(test_engine, source, clock, state=state)
    assert broken.outcome == "unavailable" and count(test_engine, RAW) == 0
    assert cursor(test_engine, LINE_1)["last_error_code"] == "unavailable"
    # 지금 상태 조회만 깨진 경우: 이력은 이미 저장됐고(라인마다 한 트랜잭션) 중복 없이 이어진다
    server.inject(200, '{"성공": true, "데이터": "없음"}'.encode(), path=PATH_STATUS)
    partial = run(test_engine, source, clock, state=state)
    assert (partial.outcome, partial.snapshots) == ("unavailable", 52)
    assert cursor(test_engine, LINE_1)["current_state"] is None
    clock.at(1)
    ok = run(test_engine, source, clock, state=state)
    assert (ok.outcome, ok.snapshots) == ("ok", 4)
    assert _ids(test_engine) == _span(server, LINE_1, -12, 1)
    assert cursor(test_engine, LINE_1)["current_state"] == "IDLE"
    assert server.requests.count(LOGIN) == 1


def test_bad_cells_are_blank_and_bad_snapshots_are_skipped_with_a_count(
    test_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """REQ-IOT 실패 경로: 숫자·시각 형식이 틀린 칸은 비운다.

    꼭 있어야 할 칸(스냅샷ID·수집시각)이 틀린 스냅샷은 건너뛰고 건수만 로그에 남긴다.
    """
    clock = Clock()
    clock.at(70)  # 첫 라인: 운전 중
    server = new_server(clock)
    now_tick = server.tick_at(server.now())
    server.mark(
        LINE_1,
        [now_tick - 5],
        item={
            "제품수량": "많음",
            "생산속도_mpm": "빠름",
            "생산시작시간": "어제 아침",
            "M001_HEX": "ZZZZ",
            "상태워드": -1,
        },
        top={"경과_초": "모름"},
    )
    server.mark(LINE_1, [now_tick - 4], top={"수집시각": "모름"})
    server.mark(LINE_1, [now_tick - 3], top={"스냅샷ID": MISSING})
    source = new_source(server)
    with caplog.at_level(logging.WARNING):
        result = run(test_engine, source, clock)
    assert result.outcome == "ok" and result.invalid_values == 0
    assert _ids(test_engine) == [*_span(server, LINE_1, 58, 65), *_span(server, LINE_1, 68, 70)]
    assert "건너뛴 스냅샷 2건" in caplog.text and "모름" not in caplog.text
    odd = sid(server, LINE_1, 65)
    [raw] = rows(
        test_engine,
        "SELECT * FROM ext_status_snapshots WHERE line_code = :c AND snapshot_id = :i",
        c=LINE_1,
        i=odd,
    )
    assert raw["elapsed_seconds"] is None and raw["status_word"] is None
    assert set(raw["words"]) == {"M000", "M002", "M003"}
    # 원본 줄에는 받은 값이 그대로 남는다
    assert raw["items"][0]["제품수량"] == "많음" and raw["items"][0]["M001_HEX"] == "ZZZZ"
    state_row = next(r for r in _states(test_engine) if r["seq"] == odd)
    assert state_row["produced_count"] == 0 and state_row["job_started_at"] is None
    assert "speed_mpm" not in state_row["signals"] and state_row["signals"]["length_mm"] == 2400
    assert state_row["state"] == "RUN"
    # 건너뛴 스냅샷을 다시 묻지 않는다(커서는 마지막으로 받은 번호다)
    assert cursor(test_engine, LINE_1)["last_snapshot_id"] == sid(server, LINE_1, 70)
    assert run(test_engine, source, clock).snapshots == 0


def test_secrets_never_reach_logs_cursors_or_results(
    test_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """REQ-IOT 실패 경로: 주소·계정·비밀번호·기기 이름·토큰이 로그와 커서 표·결과에 남지 않는다."""
    caplog.set_level(logging.DEBUG)
    clock = Clock()
    server = new_server(clock)
    transport = CountingTransport(server)
    source = new_source(server, transport=transport)
    state = CollectorState()
    results = [run(test_engine, source, clock, state=state)]
    tokens = set(server._tokens)
    # 본문에 비밀값이 든 오류 응답, 깨진 응답, 연결 실패, 없는 라인, 다른 곳 로그인, 틀린 비밀번호
    clock.at(1)
    server.inject(500, f'{{"오류": "{TEST_SECRET} {LOGIN_ID}"}}'.encode(), path=PATH_HISTORY)
    results.append(run(test_engine, source, clock, state=state))
    server.inject(200, f"<html>{TEST_SECRET}</html>".encode(), path=PATH_STATUS)
    results.append(run(test_engine, source, clock, state=state))
    unreachable = new_source(
        server, transport=HttpTransport(parse_base_url("http://testserver:8080/secret-path"))
    )
    results.append(run(test_engine, unreachable, clock))
    base = profile()
    odd_profile = dataclasses.replace(
        base, ext_status_lines=(*base.ext_status_lines, ExtStatusLine("없는라인", "PUNCH-99"))
    )
    results.append(run(test_engine, source, clock, state=state, company_profile=odd_profile))
    server.mark(LINE_1, [server.tick_at(server.now()) + 1], top={"수집시각": TEST_SECRET})
    clock.at(2)
    results.append(run(test_engine, source, clock, state=state))
    transport.steal_after_login = True
    server.expire_tokens()
    clock.at(3)
    results.append(run(test_engine, source, clock, state=state))
    tokens |= set(server._tokens)
    assert results[-1].outcome == "halted"
    with Session(test_engine) as db:
        collector.resume(db)
        db.commit()
    wrong = new_source(server, sim_settings(ext_status_password="Wrong-Password-5512"))
    results.append(run(test_engine, wrong, clock))
    assert [r.outcome for r in results] == [
        "ok",
        "unavailable",
        "unavailable",
        "unavailable",
        "ok",
        "ok",
        "halted",
        "halted",
    ]
    for result in results:
        collector._log_round(result)
    stored = str(rows(test_engine, "SELECT * FROM ext_status_cursors"))
    text = caplog.text + stored + repr(results) + repr(source) + repr(wrong) + repr(unreachable)
    assert "수집 한 바퀴" in caplog.text and "건너뛴 스냅샷 1건" in caplog.text
    for secret in (
        TEST_SECRET,
        LOGIN_ID,
        DEVICE_ID,
        "Wrong-Password-5512",
        "testserver",
        "secret-path",
        "Bearer",
        *tokens,
    ):
        assert secret not in text
    assert tokens


class _OneRound(threading.Event):
    """한 바퀴 뒤에 멈추는 신호(기다리라는 순간 끝낸다)."""

    def wait(self, timeout: float | None = None) -> bool:
        self.set()
        return True


def test_collector_process_runs_with_the_company_module(test_engine: Engine) -> None:
    """REQ-IOT: 수집기 전체 경로(기동 검사 → 회사 원본 모듈 → 한 바퀴)가 흉내 주소로 돈다.

    맡은 곳이 아니거나 꺼져 있으면 뜨지 않고 아무것도 받지 않는다.
    """
    for refused in (
        sim_settings(ext_status_place="dev-pc"),
        sim_settings(ext_status_enabled=False),
        sim_settings(ext_status_poll_seconds=4),
        sim_settings(ext_status_base_url=""),
        sim_settings(data_kind="real"),
    ):
        assert serve(test_engine, refused, _OneRound()) == EXIT_REFUSED
    assert count(test_engine, RAW) == 0 and count(test_engine, "ext_status_cursors") == 0
    assert serve(test_engine, sim_settings(), _OneRound()) == EXIT_OK
    # 지금 시각 기준 최근 1분(5초 간격: 12개 또는 13개).
    # 넷째 라인은 끊긴 구간에 걸릴 수 있어 빼고 본다
    for line_code in (LINE_1, LINE_2, LINE_3):
        assert len(_ids(test_engine, line_code)) in (12, 13)
        assert cursor(test_engine, line_code)["current_state"] in ("RUN", "IDLE", "HOLD", "ALARM")
    assert count(test_engine, STATES) >= 36
    assert {r["data_source"] for r in rows(test_engine, "SELECT data_source FROM " + RAW)} == {
        "synthetic"
    }
