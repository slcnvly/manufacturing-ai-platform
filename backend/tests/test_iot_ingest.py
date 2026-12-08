"""설비 메시지 저장·집계·조회 API 테스트 (KD-IOT-01, DSH-03, PRC-02). 브로커 없이 DB만 쓴다."""

from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app import permissions
from app.config import get_settings
from app.data_environment import DATA_SOURCE_TABLES
from app.iot.ingest import REASONS, store
from tests.helpers import create_user, execute, login_ok
from tests.iot_helpers import BASE_TIME, payload
from tests.order_helpers import override_settings

MakeClient = Callable[[], TestClient]


def _topic(equipment_code: str = "LASER-01") -> str:
    return f"{get_settings().iot_prefix}/equipment/{equipment_code}/telemetry"


def _rows(engine: Engine, sql: str) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(text(sql)).mappings()]


def _client(make_client: MakeClient, engine: Engine, role: str = "admin") -> TestClient:
    create_user(engine, f"{role}-iot", role=role)
    client = make_client()
    login_ok(client, f"{role}-iot")
    return client


def test_store_valid_message_once(test_engine: Engine) -> None:
    """KD-IOT-01: 형식에 맞는 메시지는 저장하고, 같은 고유 번호가 다시 오면 한 번만 저장한다."""
    settings = get_settings()
    body = payload(seq=7, state="ALARM", produced_count=3)

    assert store(test_engine, settings, _topic(), body) == "stored"
    assert store(test_engine, settings, _topic(), body) == "duplicate"
    assert store(test_engine, settings, _topic(), body) == "duplicate"

    [row] = _rows(test_engine, "SELECT * FROM equipment_telemetry")
    assert (row["equipment_code"], row["seq"], row["state"]) == ("LASER-01", 7, "ALARM")
    assert row["produced_count"] == 3 and row["job_no"] == "JOB-1"
    assert row["equipment_time"] == BASE_TIME + timedelta(seconds=7)
    assert row["data_source"] == "synthetic" and row["received_at"] is not None
    assert _rows(test_engine, "SELECT * FROM iot_rejected_messages") == []
    assert "equipment_telemetry" in DATA_SOURCE_TABLES


@pytest.mark.parametrize(
    ("topic_code", "body", "reason"),
    [
        ("LASER-01", b"{not json", "not_json"),
        ("LASER-01", b"\xff\xfe\x00", "not_json"),
        ("LASER-01", payload(state="BROKEN"), "schema"),
        ("LASER-01", payload(message_id="not-a-uuid"), "schema"),
        ("LASER-01", payload(message_id=...), "schema"),
        ("LASER-01", payload(seq=-1), "schema"),
        ("LASER-01", payload(produced_count="3"), "schema"),
        ("LASER-01", payload(equipment_time="2026-11-22T00:00:00"), "schema"),  # 시간대 없음
        ("LASER-01", payload(equipment_time=1763769600), "schema"),
        ("LASER-01", payload(extra_field=1), "schema"),
        ("LASER-01", payload(v=2), "schema"),
        ("LASER-02", payload("LASER-01"), "equipment_mismatch"),
        ("LASER-01", payload(data_kind="real"), "data_kind_mismatch"),
        ("LASER-01", payload(job_no="x" * 5000), "too_large"),
    ],
)
def test_malformed_message_is_recorded_not_dropped(
    test_engine: Engine, topic_code: str, body: bytes, reason: str
) -> None:
    """KD-IOT-01 실패 경로: 형식이 틀린 메시지는 저장하지 않고 사유와 함께 따로 기록한다."""
    assert reason in REASONS
    assert store(test_engine, get_settings(), _topic(topic_code), body) == "rejected"

    assert _rows(test_engine, "SELECT * FROM equipment_telemetry") == []
    [row] = _rows(test_engine, "SELECT * FROM iot_rejected_messages")
    assert row["reason"] == reason and row["topic"] == _topic(topic_code)
    assert row["payload_bytes"] == len(body)
    assert len(row["payload"]) <= get_settings().iot_rejected_payload_max_chars


def test_other_prefix_topic_is_rejected(test_engine: Engine) -> None:
    """KD-IOT-01 실패 경로: 이 환경의 접두어가 아닌 주제나 다른 모양의 주제는 저장하지 않는다."""
    settings = get_settings()
    for topic in (
        "other/equipment/LASER-01/telemetry",
        f"{settings.iot_prefix}/equipment/LASER-01/command",
        f"{settings.iot_prefix}/equipment/a/b/telemetry",
    ):
        assert store(test_engine, settings, topic, payload()) == "rejected"
    reasons = {r["reason"] for r in _rows(test_engine, "SELECT reason FROM iot_rejected_messages")}
    assert reasons == {"topic"}
    with override_settings(iot_topic_prefix="plant-a") as changed:
        assert changed.iot_prefix == "plant-a"
        topic = "plant-a/equipment/LASER-01/telemetry"
        assert store(test_engine, changed, topic, payload()) == "stored"
        assert store(test_engine, changed, _topic(), payload()) == "rejected"


def test_real_environment_refuses_simulator_messages(test_engine: Engine) -> None:
    """KD-IOT-01: 데이터 종류가 다른 메시지는 섞지 않는다(실제 환경에 가상 메시지, 그 반대)."""
    with override_settings(data_kind="real") as settings:
        assert store(test_engine, settings, _topic(), payload(data_kind="synthetic")) == "rejected"
        assert _rows(test_engine, "SELECT * FROM equipment_telemetry") == []


def _feed(engine: Engine, samples: list[tuple[int, str, int]], *, reverse: bool = False) -> None:
    """(설비 시각 초, 상태, 생산 수량) 목록을 저장한다. reverse면 도착 순서를 뒤집는다."""
    settings = get_settings()
    bodies = [
        payload(
            seq=n,
            at=BASE_TIME + timedelta(seconds=second),
            state=state,
            produced_count=count,
            job_no="JOB-9",
            job_ended_at=None,
        )
        for n, (second, state, count) in enumerate(samples, start=1)
    ]
    for body in reversed(bodies) if reverse else bodies:
        assert store(engine, settings, _topic(), body) == "stored"
    # 집계 창이 DB 시각 기준이므로 설비 시각을 지금 근처로 옮긴다(간격은 그대로).
    execute(
        engine,
        "UPDATE equipment_telemetry SET equipment_time = equipment_time + "
        "(now() - interval '100 seconds' - :base)",
        base=BASE_TIME,
    )


SAMPLES = [(0, "IDLE", 0), (10, "RUN", 0), (30, "ALARM", 1), (40, "RUN", 1), (60, "IDLE", 2)]


@pytest.mark.parametrize("reverse", [False, True])
def test_status_uses_equipment_time_order_not_arrival_order(
    make_client: MakeClient, test_engine: Engine, reverse: bool
) -> None:
    """DSH-03: 도착 순서가 뒤바뀌어도 설비 시각 순서로 지금 상태·가동률·알람 횟수를 계산한다."""
    _feed(test_engine, SAMPLES, reverse=reverse)
    client = _client(make_client, test_engine)

    page = client.get("/dsh/equipment-status", params={"window_minutes": 60}).json()

    assert page["data_kind"] == "synthetic" and page["window_minutes"] == 60
    [status] = page["equipment"]
    assert status["equipment_code"] == "LASER-01"
    assert (status["state"], status["state_label"]) == (
        "IDLE",
        "대기",
    )  # 설비 시각이 가장 늦은 표본
    assert status["produced_count"] == 2 and status["job_no"] == "JOB-9"
    assert status["state_seconds"] == {"RUN": 40, "IDLE": 10, "STOP": 0, "ALARM": 10}
    assert status["observed_seconds"] == 60 and status["no_data_seconds"] == 0
    assert Decimal(status["availability_percent"]) == Decimal("66.7")
    assert status["alarm_count"] == 1 and status["sample_count"] == 5
    assert status["stale"] is False


def test_long_gap_is_no_data_and_stale_warning(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """DSH-03: 표본 사이가 길면 "수신 없음"으로 빼고, 마지막 수신이 오래되면 수신 끊김 경고."""
    _feed(test_engine, [(0, "RUN", 0), (10, "RUN", 1), (90, "RUN", 2), (95, "IDLE", 3)])
    client = _client(make_client, test_engine)

    [status] = client.get("/dsh/equipment-status").json()["equipment"]
    assert status["state_seconds"]["RUN"] == 15  # 0→10, 90→95. 10→90(80초)은 수신 없음
    assert status["no_data_seconds"] == 80 and status["observed_seconds"] == 15
    assert Decimal(status["availability_percent"]) == Decimal("100.0")
    assert status["stale"] is False

    execute(
        test_engine, "UPDATE equipment_telemetry SET received_at = now() - interval '31 seconds'"
    )
    [status] = client.get("/dsh/equipment-status").json()["equipment"]
    assert status["stale"] is True and status["seconds_since_received"] >= 31
    with override_settings(iot_stale_after_seconds=3600):
        [status] = client.get("/dsh/equipment-status").json()["equipment"]
        assert status["stale"] is False


def test_status_empty_and_out_of_window(make_client: MakeClient, test_engine: Engine) -> None:
    """DSH-03: 데이터가 없으면 빈 목록. 창 밖 표본만 있으면 가동률은 값 없음(0%로 보이지 않게)."""
    client = _client(make_client, test_engine)
    assert client.get("/dsh/equipment-status").json()["equipment"] == []

    _feed(test_engine, [(0, "RUN", 0), (10, "RUN", 1)])
    execute(
        test_engine,
        "UPDATE equipment_telemetry SET equipment_time = equipment_time - interval '3 hours'",
    )
    [status] = client.get("/dsh/equipment-status", params={"window_minutes": 60}).json()[
        "equipment"
    ]
    assert status["availability_percent"] is None and status["observed_seconds"] == 0
    assert status["state"] == "RUN"  # 지금 상태는 창과 관계없이 마지막 표본
    for bad in (0, 1441, "abc"):
        response = client.get("/dsh/equipment-status", params={"window_minutes": bad})
        assert response.status_code == 422


def test_process_data_jobs_samples_and_rejected(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """PRC-02: 작업별 시작·종료·수량, 최근 표본, 형식 오류 건수를 보여준다(본문은 주지 않는다)."""
    settings = get_settings()
    start = BASE_TIME
    end = BASE_TIME + timedelta(seconds=50)

    def iso(value: datetime) -> str:
        return value.isoformat().replace("+00:00", "Z")

    for seq, second, state, count, ended in [
        (1, 0, "RUN", 0, None),
        (2, 20, "ALARM", 1, None),
        (3, 50, "IDLE", 3, iso(end)),
    ]:
        body = payload(
            seq=seq,
            at=BASE_TIME + timedelta(seconds=second),
            state=state,
            produced_count=count,
            job_no="JOB-A",
            job_started_at=iso(start),
            job_ended_at=ended,
        )
        assert store(test_engine, settings, _topic(), body) == "stored"
    other = payload("PRESS-02", seq=1, job_no=None, job_started_at=None)
    assert store(test_engine, settings, _topic("PRESS-02"), other) == "stored"
    assert store(test_engine, settings, _topic(), b"secret-looking-payload") == "rejected"
    client = _client(make_client, test_engine)

    page = client.get("/prc/process-data").json()

    [job] = page["jobs"]
    assert (job["equipment_code"], job["job_no"]) == ("LASER-01", "JOB-A")
    assert job["produced_count"] == 3 and job["duration_seconds"] == 50
    assert job["alarm_samples"] == 1 and job["ended_at"] is not None
    assert [s["seq"] for s in page["samples"] if s["equipment_code"] == "LASER-01"] == [3, 2, 1]
    assert {s["data_source"] for s in page["samples"]} == {"synthetic"}
    assert page["rejected_total"] == 1
    [rejected] = page["rejected"]
    assert rejected["reason"] == "not_json" and rejected["reason_label"] == REASONS["not_json"]
    assert (
        "payload" not in rejected and "secret-looking" not in client.get("/prc/process-data").text
    )

    only = client.get("/prc/process-data", params={"equipment_code": "PRESS-02"}).json()
    assert only["jobs"] == [] and [s["equipment_code"] for s in only["samples"]] == ["PRESS-02"]
    for params in ({"equipment_code": "a/b"}, {"sample_limit": 0}, {"job_limit": 201}):
        assert client.get("/prc/process-data", params=params).status_code == 422


@pytest.mark.parametrize(
    ("path", "menu"), [("/dsh/equipment-status", "DSH"), ("/prc/process-data", "PRC")]
)
def test_monitoring_requires_login_and_menu_permission(
    make_client: MakeClient,
    test_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    menu: str,
) -> None:
    """DSH-03·PRC-02 실패 경로: 로그인 안 함 401, 메뉴 권한 없는 역할 403, 쓰기 메서드 없음 405."""
    assert make_client().get(path).status_code == 401
    viewer = _client(make_client, test_engine, "viewer")
    assert viewer.get(path).status_code == 200
    assert viewer.post(path, headers={"X-CSRF-Protection": "1"}).status_code == 405
    other = "PRC" if menu == "DSH" else "DSH"
    monkeypatch.setitem(permissions.PERMISSIONS, "viewer", {other: "read"})
    assert viewer.get(path).status_code == 403
