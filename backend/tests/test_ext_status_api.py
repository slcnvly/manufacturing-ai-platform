"""바깥 상태 서버의 라인 상태 조회 API 테스트 (DSH-03, REQ-IOT). 테스트 전용 회사의 가짜 원본."""

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine

from app.iot.ext_status.source import AuthExpired, CurrentLine
from tests.company_fixtures.testplant.ext_status_source import FAKE
from tests.ext_status_helpers import COMPANY, TEST_SECRET, ext_settings, put, run, snap
from tests.helpers import CSRF, execute
from tests.order_helpers import override_settings, role_client
from tests.trace_helpers import make_order

MakeClient = Callable[[], TestClient]
LINES = "/dsh/ext-status/lines"
ALARMS = "/dsh/ext-status/alarms"
CHARTS = "/dsh/equipment-charts"


@pytest.fixture(autouse=True)
def fresh_fake() -> Iterator[None]:
    FAKE.reset()
    yield
    FAKE.reset()


def _line(client: TestClient, line_code: str = "L1") -> dict[str, object]:
    body = client.get(LINES).json()
    found: dict[str, object] = next(x for x in body["lines"] if x["line_code"] == line_code)
    return found


def test_ext_status_api_is_404_without_module_and_needs_login(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """DSH-03 실패 경로: 상태 원본 모듈이 없는 회사에서는 404, 로그인이 없으면 401, 읽기 전용."""
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    # 기본 테스트 회사에는 이 기능이 없다
    for path in (LINES, ALARMS):
        assert viewer.get(path).status_code == 404
    assert viewer.get("/auth/me").json()["ext_status"] is False
    with override_settings(company=COMPANY):
        anonymous = make_client()
        for path in (LINES, ALARMS):
            assert anonymous.get(path).status_code == 401
            assert viewer.get(path).status_code == 200
            assert viewer.post(path, headers=CSRF).status_code == 405
        assert viewer.get("/auth/me").json()["ext_status"] is True
        assert viewer.get(ALARMS, params={"limit": 0}).status_code == 422


def test_lines_before_any_collection(make_client: MakeClient, test_engine: Engine) -> None:
    """DSH-03: 한 번도 수집하지 않았으면 라인은 프로필 순서로 나오고 상태는 unknown, 값은 null."""
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    with override_settings(company=COMPANY):
        body = viewer.get(LINES).json()
    assert [(x["line_code"], x["equipment_code"]) for x in body["lines"]] == [
        ("L1", "PRESS-01"),
        ("L2", "PRESS-02"),
    ]
    assert body["halted"] is False and body["halt_reason"] is None
    first = body["lines"][0]
    assert first["status"] == "unknown" and first["raw_state"] is None
    assert first["processing"] is False and first["collected_at"] is None
    assert first["last_success_at"] is None


def test_lines_show_latest_values_and_links(make_client: MakeClient, test_engine: Engine) -> None:
    """DSH-03: 가장 최근의 수집지연 아닌 스냅샷의 값, 작업지시·원자재 LOT은 글자로만 이어 본다."""
    order_id = make_order(test_engine, "VSO-T-0042", work_order_no="  Job-7 ")
    execute(
        test_engine,
        "INSERT INTO material_lots (lot_no, received_on, supplier_id, material_grade, spec,"
        " weight_kg, data_source) SELECT 'coil-9', current_date, customer_id, 'G', 'S', 10,"
        " 'synthetic' FROM production_orders WHERE id = :id",
        id=order_id,
    )
    put(
        snap("L1", 1, items=[{"prog": "old.nc", "len": 900, "qty": 1, "spd": 1}]),
        snap("L1", 2),
        snap("L1", 3, stale=True, items=[{"prog": "stale.nc"}], job_no=None),
        snap("L2", 1, job_no="NO-SUCH", coil_code=None, items=[]),
    )
    run(test_engine)
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    with override_settings(company=COMPANY):
        line = _line(viewer)
        other = _line(viewer, "L2")
    assert line["line_name"] == "시험 라인"
    assert (line["processing"], line["length_mm"], line["quantity"], line["speed"]) == (
        False,
        "1200",
        "30",
        "12.5",
    )
    assert (line["job_no"], line["order_no"], line["product_name"]) == (
        "JOB-7",
        "VSO-T-0042",
        "가상 탱크",
    )
    assert (line["coil_code"], line["material_lot_no"]) == ("COIL-9", "coil-9")
    assert str(line["collected_at"]).startswith("2026-12-20T00:00:10")
    # 지금 상태는 가장 최근 조회 결과(수집지연)다 → 통신 끊김. 받은 상태 원문은 그대로 보인다.
    assert line["status"] == "disconnected" and line["raw_state"] == "RUN"
    # 이어지는 작업지시·LOT이 없으면 번호만 보이고, 원본 줄이 없으면 값은 null
    assert (other["job_no"], other["order_no"], other["material_lot_no"]) == ("NO-SUCH", None, None)
    assert other["processing"] is False and other["status"] == "running"
    # 원자재 사용 기록을 자동으로 만들지 않는다
    with test_engine.connect() as connection:
        assert connection.exec_driver_sql("SELECT count(*) FROM material_usages").scalar() == 0


def test_line_status_running_idle_alarm_and_disconnected(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """DSH-03: 화면 상태. 수집지연·오래된 확인·멈춘 수집기는 통신 끊김(disconnected)이다."""
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    put(snap("L1", 1, state="RUN"), snap("L2", 1, state="HOLD"))
    run(test_engine)
    with override_settings(company=COMPANY):
        assert _line(viewer)["status"] == "running"
        hold = _line(viewer, "L2")
        assert (hold["status"], hold["raw_state"]) == ("idle", "HOLD")

        FAKE.current_snapshots = [snap("L1", 2, state="ALARM"), snap("L2", 2, state="WARMUP")]
        run(test_engine)
        assert _line(viewer)["status"] == "alarm" and _line(viewer, "L2")["status"] == "unknown"

        # 마지막 확인이 기준(iot_stale_after_seconds)보다 오래됐다
        execute(
            test_engine,
            "UPDATE ext_status_cursors SET current_checked_at = now() - interval '31 seconds'"
            " WHERE line_code = 'L1'",
        )
        assert _line(viewer)["status"] == "disconnected"
        assert _line(viewer, "L2")["status"] == "unknown"
    with override_settings(company=COMPANY, iot_stale_after_seconds=120):
        assert _line(viewer)["status"] == "alarm"

        # 원본이 지금 상태를 수집지연이라고 했다
        FAKE.current_snapshots = [snap("L1", 3, state="RUN", stale=True)]
        run(test_engine)
        assert _line(viewer)["status"] == "disconnected"


def test_line_without_collected_time_is_shown_as_disconnected(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """DSH-03 실패 경로: 수집 시각이 한 번도 없던 라인도 오류 없이 나온다(값은 비어 있다)."""
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    put(snap("L1", 1, state="RUN"))
    FAKE.current_snapshots = [
        snap("L1", 1, state="RUN"),
        CurrentLine("L2", "", stale=True, collected_at=None),
    ]
    run(test_engine)
    with override_settings(company=COMPANY):
        page = viewer.get(LINES)
        assert page.status_code == 200 and page.json()["connected"] is True
        line = _line(viewer, "L2")
        assert _line(viewer)["status"] == "running"
        assert viewer.get(ALARMS).status_code == 200
    assert (line["status"], line["collected_at"], line["halted"]) == ("disconnected", None, False)
    assert line["job_no"] is None and line["processing"] is False


def test_file_name_never_leaves_the_server(make_client: MakeClient, test_engine: Engine) -> None:
    """DSH-03: 파일 이름(현장 이름일 수 있다)은 응답에 없다. 가동 중일 때만 "가공 중"이다."""
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    put(snap("L1", 1, state="RUN"), snap("L2", 1, state="IDLE"))
    run(test_engine)
    with override_settings(company=COMPANY):
        replies = [viewer.get(path) for path in (LINES, ALARMS, CHARTS, "/dsh/equipment-status")]
        lines = replies[0].json()["lines"]
    assert all(r.status_code == 200 and "part-a" not in r.text for r in replies)
    assert all("file_name" not in line for line in lines)
    # 대기 중인 라인은 파일이 있어도 "가공 중"이 아니다
    assert [(line["status"], line["processing"]) for line in lines] == [
        ("running", True),
        ("idle", False),
    ]


def _charts(client: TestClient) -> dict[str, Any]:
    body: dict[str, Any] = client.get(CHARTS, params={"window_minutes": 60}).json()
    return body


def test_state_history_and_no_record(make_client: MakeClient, test_engine: Engine) -> None:
    """DSH-03: 지금 상태로 쌓은 이력이 띠에 나오고, 기록이 없는 시간은 모두 "기록 없음"이다."""
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    now = datetime.now(UTC)
    ago = [1200, 1190, 1180, 20, 10, 0]
    for number, seconds in enumerate(ago, start=1):
        shot = snap("L1", number, state="", at=now - timedelta(seconds=seconds))
        put(shot)
        FAKE.current_snapshots = [replace(shot, line_state="IDLE" if seconds else "RUN")]
        run(test_engine, now=now)
    with override_settings(company=COMPANY):
        body = _charts(viewer)
    [line] = body["lines"]
    assert [s["state_name"] for s in line["segments"]][:4] == [
        "기록 없음",
        "대기",
        "기록 없음",
        "대기",
    ]
    assert "DISCONNECTED" not in {s["state"] for s in line["segments"]}
    assert line["segments"][0]["started_at"] == body["started_at"]
    assert (line["state"], body["running_count"]) == ("RUN", 1)
    # 기록이 없는 약 59분은 가동률의 분모에 넣지 않는다(대기 약 40초)
    assert Decimal(line["availability_percent"]) < 50


def test_line_with_values_but_no_state_is_no_record(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """DSH-03 실패 경로: 값은 왔지만 상태를 받지 못한 라인은 추측하지 않고 "기록 없음"이다."""
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    put(snap("L1", 1, state=""), snap("L2", 1, state=""))
    FAKE.current_snapshots = [
        snap("L1", 1, state="IDLE", stale=True),
        snap("L2", 1, state=""),
    ]
    run(test_engine)
    with override_settings(company=COMPANY):
        body = _charts(viewer)
    assert [x["state_name"] for x in body["lines"]] == ["통신 끊김", "기록 없음"]
    for line in body["lines"]:
        assert [s["state"] for s in line["segments"]] == ["NO_RECORD"]
        assert line["availability_percent"] is None
    assert (body["running_count"], body["disconnected_count"]) == (0, 1)


def test_halted_collector_is_shown_without_secrets(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """DSH-03: 수집기가 멈추면 통신 끊김과 고정 문구 이유가 보인다. 응답에 비밀값이 없다."""
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    settings = ext_settings(ext_status_password=SecretStr(TEST_SECRET))
    put(snap("L1", 1))
    run(test_engine, settings)
    FAKE.fail("history", AuthExpired(TEST_SECRET), AuthExpired(TEST_SECRET))
    assert run(test_engine, settings).outcome == "halted"
    with override_settings(company=COMPANY, ext_status_password=SecretStr(TEST_SECRET)):
        response = viewer.get(LINES)
        me = viewer.get("/auth/me").text
    body = response.json()
    assert body["halted"] is True and "ext-status resume" in body["halt_reason"]
    line = body["lines"][0]
    assert line["status"] == "disconnected" and line["halted"] is True
    assert line["last_success_at"] is not None and line["length_mm"] == "1200"
    assert TEST_SECRET not in response.text and TEST_SECRET not in me


def test_alarm_history(make_client: MakeClient, test_engine: Engine) -> None:
    """DSH-03: 알람 구간 이력(최근 먼저)과 비트표의 이름·설명, 길이, 아직 켜져 있는지."""
    execute(
        test_engine,
        "INSERT INTO equipment_status_bits"
        " (line_code, word, bit, mask, code_name, description, is_alarm, effective_from)"
        " VALUES ('L1', 'W1', 3, 8, 'E_STOP', '비상 정지', true, '2026-01-01'),"
        " ('L2', 'W1', 0, 1, 'DOOR', '문 열림', true, '2026-01-01')",
    )
    put(
        snap("L1", 1, words={"W1": "0008"}),
        snap("L1", 2, words={"W1": "0008"}),
        snap("L1", 3, words={"W1": "0000"}),
        snap("L2", 1, words={"W1": "0001"}, at=snap("L1", 9).collected_at),
    )
    run(test_engine)
    # 비트표에서 지워진 비트의 구간도 이력에는 남는다(이름은 null)
    execute(
        test_engine,
        "INSERT INTO ext_status_alarm_events (line_code, word, bit, started_snapshot_id,"
        " started_at, ended_snapshot_id, ended_at) VALUES ('L1', 'W7', 2, 1,"
        " '2026-12-01T00:00:00Z', 2, '2026-12-01T00:01:00Z')",
    )
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    with override_settings(company=COMPANY):
        alarms = viewer.get(ALARMS).json()["alarms"]
        only = viewer.get(ALARMS, params={"line_code": "L1", "limit": 1}).json()["alarms"]
    assert [(a["line_code"], a["code_name"], a["active"]) for a in alarms] == [
        ("L2", "DOOR", True),
        ("L1", "E_STOP", False),
        ("L1", None, False),
    ]
    closed = alarms[1]
    assert closed["description"] == "비상 정지" and closed["duration_seconds"] == 10
    assert closed["ended_at"] is not None and (closed["word"], closed["bit"]) == ("W1", 3)
    assert alarms[0]["ended_at"] is None and alarms[0]["duration_seconds"] >= 0
    assert alarms[2]["duration_seconds"] == 60 and alarms[2]["description"] is None
    assert len(only) == 1 and only[0]["code_name"] == "E_STOP"
