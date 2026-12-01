"""설비 수집 경로 테스트 (KD-IOT-01): 가상 PLC → 수집기 → 실제 mosquitto → 수집 서비스 → DB.

브로커는 테스트마다 실제 mosquitto를 띄운다(설정·계정·권한 파일은 운영과 같은 코드로 만든다).
"""

import asyncio
import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from itertools import islice
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt
import pytest
from sqlalchemy import Engine, text

from app.config import get_settings
from app.iot.broker_config import TlsListener, acl_text, conf_text, generate, password_hash
from app.iot.contract import STATES, Telemetry, equipment_of, telemetry_filter, telemetry_topic
from app.iot.edge_collector import Forwarder, OpcReader, Outbox, Reading
from app.iot.ingest import IngestService
from simulator.plc import NAMESPACE_URI, PlcSimulator, timeline
from tests import network_guard
from tests import test_iot_equipment_config as equipment_config
from tests.iot_helpers import BASE_TIME, Broker, connect, free_port, payload, wait_until
from tests.iot_tls_helpers import make_certificate, tls_broker

OTHER = "other-co"  # 같은 브로커에 붙은 다른 회사(권한 분리 확인용)


def _prefix() -> str:
    return get_settings().iot_prefix


@pytest.fixture(autouse=True)
def _loopback_only() -> Iterator[None]:
    """이 파일의 테스트는 테스트 안에서 띄운 브로커·OPC-UA 서버(127.0.0.1)에만 붙는다."""
    with network_guard.allow_loopback():
        yield


def test_loopback_allowance_still_blocks_other_addresses() -> None:
    """테스트 안전장치: loopback 허용 중에도 다른 주소 연결과 외부 이름 조회는 막힌다."""
    import socket

    before = len(network_guard.blocked_attempts)
    with socket.socket() as sock, pytest.raises(network_guard.NetworkBlockedError):
        sock.connect(("192.0.2.1", 1883))
    with pytest.raises(network_guard.NetworkBlockedError):
        socket.getaddrinfo("broker.example.com", 1883)
    assert len(network_guard.blocked_attempts) == before + 2


@pytest.fixture
def broker(tmp_path: Path) -> Iterator[Broker]:
    instance = Broker(tmp_path / "broker", [_prefix(), OTHER])
    instance.start()
    yield instance
    instance.stop()


def _reading(n: int, state: str = "RUN") -> Reading:
    return Reading("LASER-01", BASE_TIME + timedelta(seconds=n), state, "JOB-1", BASE_TIME, None, n)


def _count(engine: Engine, sql: str = "SELECT count(*) FROM equipment_telemetry") -> int:
    with engine.connect() as connection:
        return int(connection.execute(text(sql)).scalar_one())


def _stored_seqs(engine: Engine) -> list[int]:
    with engine.connect() as connection:
        return list(
            connection.execute(text("SELECT seq FROM equipment_telemetry ORDER BY id")).scalars()
        )


class Pipeline:
    """수집기(Outbox + Forwarder)와 수집 서비스를 한 브로커에 붙인 것."""

    def __init__(self, broker: Broker, engine: Engine, tmp_path: Path) -> None:
        self.broker = broker
        self.engine = engine
        self.topic = telemetry_topic(_prefix(), "LASER-01")
        self.outbox = Outbox(tmp_path / "outbox.sqlite3")
        self.forwarder = Forwarder(self.outbox, broker.settings(_prefix(), "edge"))
        self.ingest: IngestService | None = None
        self.forwarder.start()

    def start_ingest(self) -> IngestService:
        self.ingest = IngestService(
            self.engine,
            get_settings(),
            self.broker.settings(_prefix(), "ingest", client_id=f"{_prefix()}-ingest"),
        )
        self.ingest.start()
        assert wait_until(lambda: self.ingest is not None and self.ingest._client.is_connected())
        return self.ingest

    def stop_ingest(self) -> None:
        assert self.ingest is not None
        self.ingest.stop()
        self.ingest = None

    def put(self, numbers: range) -> None:
        for n in numbers:
            self.outbox.put(self.topic, _reading(n), "synthetic")

    def close(self) -> None:
        self.forwarder.stop()
        if self.ingest is not None:
            self.ingest.stop()
        self.outbox.close()


@pytest.fixture
def pipeline(broker: Broker, test_engine: Engine, tmp_path: Path) -> Iterator[Pipeline]:
    instance = Pipeline(broker, test_engine, tmp_path)
    yield instance
    instance.close()


# ---------------------------------------------------------------- 가상 PLC


def test_timeline_is_reproducible_with_fixed_seed() -> None:
    """KD-IOT-01: 같은 시드면 같은 가동 이력, 다른 시드면 다른 이력. 값은 규칙 안에 있다."""
    first = list(islice(timeline(7), 400))
    assert first == list(islice(timeline(7), 400))
    assert first != list(islice(timeline(8), 400))
    assert {t.state for t in first} <= set(STATES) and {"RUN", "IDLE"} <= {t.state for t in first}
    assert [t.index for t in first] == list(range(400))
    by_job: dict[str, list[Any]] = {}
    for tick in first:
        if tick.job_no:
            by_job.setdefault(tick.job_no, []).append(tick)
    assert len(by_job) > 10
    for ticks in by_job.values():
        counts = [t.produced_count for t in ticks]
        assert counts == sorted(counts)  # 한 작업 안에서 생산 수량은 줄지 않는다
        assert len({t.job_started_tick for t in ticks}) == 1
        ended = [t.job_ended_tick for t in ticks if t.job_ended_tick is not None]
        assert all(e >= ticks[0].job_started_tick for e in ended)


def test_collector_reads_simulator_over_opcua() -> None:
    """KD-IOT-01: 수집기가 OPC-UA로 가상 PLC의 가동상태·작업 시각·수량을 읽는다.

    실패 경로: 없는 설비 코드는 연결 단계에서 오류.
    """

    async def scenario() -> tuple[list[Reading], list[Any]]:
        port = free_port()
        simulator = PlcSimulator(seed=7, equipment_code="LASER-01", host="127.0.0.1", port=port)
        await simulator.start()
        try:
            reader = OpcReader(simulator.endpoint, NAMESPACE_URI, "LASER-01")
            await reader.connect()
            readings, ticks = [await reader.read()], []
            for n in range(1, 30):
                ticks.append(await simulator.step(BASE_TIME + timedelta(seconds=n)))
                readings.append(await reader.read())
            await reader.disconnect()
            missing = OpcReader(simulator.endpoint, NAMESPACE_URI, "NO-SUCH")
            with pytest.raises(Exception):  # noqa: B017, PT011 (asyncua의 BadNoMatch)
                await missing.connect()
            await missing.disconnect()
            return readings, ticks
        finally:
            await simulator.stop()

    readings, ticks = asyncio.run(scenario())
    expected = list(islice(timeline(7), 30))
    assert [r.state for r in readings] == [t.state for t in expected]
    assert [r.produced_count for r in readings] == [t.produced_count for t in expected]
    assert [r.job_no for r in readings] == [t.job_no for t in expected]
    assert ticks == expected[1:]
    assert all(r.equipment_time.tzinfo is not None for r in readings)
    assert [r.equipment_time for r in readings[1:]] == [
        BASE_TIME + timedelta(seconds=n) for n in range(1, 30)
    ]
    started = [r for r in readings if r.job_started_at is not None]
    assert started and all(r.job_started_at <= r.equipment_time for r in started)  # type: ignore[operator]
    assert any(r.job_ended_at is not None for r in readings)


# ---------------------------------------------------------------- 수집기 로컬 보관함


def test_outbox_keeps_order_ids_and_survives_restart(tmp_path: Path) -> None:
    """KD-IOT-01: 보관함은 순서대로 꺼내고, 다시 열어도 남아 있으며 일련번호가 이어진다."""
    path = tmp_path / "outbox.sqlite3"
    outbox = Outbox(path)
    assert outbox.head() is None and outbox.pending() == 0
    seqs = [
        outbox.put("t/equipment/LASER-01/telemetry", _reading(n), "synthetic") for n in range(5)
    ]
    assert seqs == [1, 2, 3, 4, 5]
    head = outbox.head()
    assert head is not None and head.seq == 1
    body = json.loads(head.payload)
    assert body["seq"] == 1 and body["v"] == 1 and body["data_kind"] == "synthetic"
    assert body["equipment_time"].endswith("Z") and len(body["message_id"]) == 36
    assert outbox.head() == head  # 지우기 전에는 같은 메시지(같은 고유 번호)가 다시 나온다
    outbox.ack(1)
    outbox.ack(2)
    outbox.close()

    reopened = Outbox(path)
    assert reopened.pending() == 3
    again = reopened.head()
    assert again is not None and again.seq == 3
    assert reopened.put("t/equipment/LASER-01/telemetry", _reading(9), "synthetic") == 6
    for seq in (3, 4, 5, 6):
        reopened.ack(seq)
    assert reopened.put("t/equipment/LASER-01/telemetry", _reading(9), "synthetic") == 7
    reopened.close()
    with sqlite3.connect(path) as raw:
        assert raw.execute("SELECT count(*) FROM outbox").fetchone() == (1,)


def test_message_rejects_naive_time_and_bad_topic_levels() -> None:
    """KD-IOT-01 실패 경로: 시간대 없는 시각과 와일드카드가 든 주제 값은 보내기 전에 막는다."""
    naive = Telemetry(
        "LASER-01", 1, datetime(2026, 11, 22), "RUN", None, None, None, 0, "synthetic"
    )
    with pytest.raises(ValueError, match="시간대"):
        naive.to_json()
    for bad in ("", "a/b", "+", "#", "a b", "x" * 65):
        with pytest.raises(ValueError):
            telemetry_topic("plant", bad)
        with pytest.raises(ValueError):
            telemetry_filter(bad)
    assert equipment_of("plant", "plant/equipment/LASER-01/telemetry") == "LASER-01"
    assert equipment_of("plant", "plant2/equipment/LASER-01/telemetry") is None
    assert equipment_of("plant", "plant/equipment/+/telemetry") is None
    aware = Telemetry(
        "L", 1, datetime(2026, 11, 22, 9, tzinfo=UTC), "RUN", None, None, None, 0, "real"
    )
    assert json.loads(aware.to_json())["equipment_time"] == "2026-11-22T09:00:00Z"


# ---------------------------------------------------------------- 전체 흐름과 장애 복구


def test_normal_flow_stores_every_message_in_order(pipeline: Pipeline, test_engine: Engine) -> None:
    """KD-IOT-01 정상 흐름: 수집기가 쌓은 메시지가 브로커를 거쳐 순서대로 한 번씩 저장된다."""
    ingest = pipeline.start_ingest()
    pipeline.put(range(30))

    assert wait_until(lambda: _count(test_engine) == 30)
    assert _stored_seqs(test_engine) == list(range(1, 31))
    assert pipeline.outbox.pending() == 0 and pipeline.forwarder.sent == 30
    assert ingest.counts == {"stored": 30, "duplicate": 0, "rejected": 0}
    assert _count(test_engine, "SELECT count(DISTINCT message_id) FROM equipment_telemetry") == 30


def test_broker_outage_buffers_then_resends_without_loss_or_duplicates(
    pipeline: Pipeline, test_engine: Engine
) -> None:
    """KD-IOT-01: 브로커 중단 → 수집기 로컬에 쌓임 → 복구 후 순서대로 재전송. 유실 0건, 중복 0건."""
    pipeline.start_ingest()
    pipeline.put(range(10))
    assert wait_until(lambda: _count(test_engine) == 10)

    pipeline.broker.stop()
    pipeline.put(range(10, 50))  # 브로커가 없는 동안 40건
    assert not wait_until(
        lambda: pipeline.outbox.pending() < 40, timeout=2
    )  # 지워지지 않고 남아 있다
    assert _count(test_engine) == 10

    pipeline.broker.start()
    pipeline.put(range(50, 60))  # 복구 뒤에 온 것은 쌓인 것 뒤에 간다
    assert wait_until(lambda: _count(test_engine) == 60, timeout=40)
    assert pipeline.outbox.pending() == 0
    assert _stored_seqs(test_engine) == list(range(1, 61))  # 유실 없음, 순서 유지
    assert _count(test_engine, "SELECT count(DISTINCT message_id) FROM equipment_telemetry") == 60
    assert _count(test_engine, "SELECT count(*) FROM iot_rejected_messages") == 0


def test_ingest_outage_messages_are_delivered_after_recovery(
    pipeline: Pipeline, test_engine: Engine
) -> None:
    """KD-IOT-01: 수집 서비스 중단 → 브로커가 보관 → 복구 후 모두 저장(유실·중복 없음)."""
    pipeline.start_ingest()
    pipeline.put(range(5))
    assert wait_until(lambda: _count(test_engine) == 5)

    pipeline.stop_ingest()
    pipeline.put(range(5, 30))
    assert wait_until(lambda: pipeline.outbox.pending() == 0)  # 수집기는 브로커까지는 보냈다
    assert _count(test_engine) == 5

    pipeline.start_ingest()
    assert wait_until(lambda: _count(test_engine) == 30)
    assert _stored_seqs(test_engine) == list(range(1, 31))
    assert _count(test_engine, "SELECT count(DISTINCT message_id) FROM equipment_telemetry") == 30


def test_ingest_retries_when_database_is_down(
    pipeline: Pipeline, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """KD-IOT-01: DB 저장이 실패하면 받았다고 확인하지 않고 다시 시도한다(유실 없음)."""
    import app.iot.ingest as ingest_module

    real_store = ingest_module.store
    failures = {"left": 3}

    def flaky(*args: Any, **kwargs: Any) -> Any:
        if failures["left"]:
            failures["left"] -= 1
            raise ConnectionError("db down")
        return real_store(*args, **kwargs)

    monkeypatch.setattr(ingest_module, "store", flaky)
    monkeypatch.setattr(ingest_module, "RETRY_SECONDS", 0.05)
    pipeline.start_ingest()
    pipeline.put(range(8))

    assert wait_until(lambda: _count(test_engine) == 8)
    assert failures["left"] == 0 and _stored_seqs(test_engine) == list(range(1, 9))


def test_same_message_twice_and_malformed_message_over_broker(
    pipeline: Pipeline, broker: Broker, test_engine: Engine
) -> None:
    """KD-IOT-01: 같은 메시지가 두 번 와도 한 번만 저장하고, 형식이 틀린 메시지는 따로 기록한다."""
    ingest = pipeline.start_ingest()
    publisher, _ = connect(broker.settings(_prefix(), "edge"))
    body = payload(seq=1)
    for message in (body, body, b"{broken", body):
        publisher.publish(pipeline.topic, message, qos=1).wait_for_publish(5)

    assert wait_until(lambda: sum(ingest.counts.values()) == 4)
    assert ingest.counts == {"stored": 1, "duplicate": 2, "rejected": 1}
    assert _count(test_engine) == 1
    assert _count(test_engine, "SELECT count(*) FROM iot_rejected_messages") == 1
    publisher.loop_stop()
    publisher.disconnect()


# ---------------------------------------------------------------- 회사 분리(브로커 권한)


def _collect(client: mqtt.Client) -> list[str]:
    received: list[str] = []
    client.on_message = lambda _c, _u, message: received.append(message.topic)
    return received


def test_broker_denies_other_company_topics(broker: Broker) -> None:
    """KD-IOT-01 회사 분리: 다른 회사 계정은 이 회사 주제를 구독·발행할 수 없다.

    역할도 나뉜다: 수집기 계정은 쓰기만, 수집 서비스 계정은 읽기만.
    """
    mine, other = _prefix(), OTHER
    my_topic = telemetry_topic(mine, "LASER-01")
    other_topic = telemetry_topic(other, "LASER-01")
    my_ingest, _ = connect(broker.settings(mine, "ingest"))
    other_ingest, _ = connect(broker.settings(other, "ingest"))
    my_edge, _ = connect(broker.settings(mine, "edge"))
    other_edge, _ = connect(broker.settings(other, "edge"))
    clients = [my_ingest, other_ingest, my_edge, other_edge]
    assert all(wait_until(c.is_connected, timeout=5) for c in clients)
    mine_got, other_got = _collect(my_ingest), _collect(other_ingest)
    edge_got = _collect(my_edge)
    my_ingest.subscribe(telemetry_filter(mine), qos=1)
    for topic_filter in (telemetry_filter(other), telemetry_filter(mine), f"{mine}/#", "#"):
        other_ingest.subscribe(topic_filter, qos=1)  # 다른 회사가 이 회사 주제까지 구독을 시도
    my_edge.subscribe("#", qos=1)  # 쓰기 전용 계정의 구독 시도
    wait_until(lambda: False, timeout=0.5)

    def publish(client: mqtt.Client, topic: str) -> None:
        client.publish(topic, payload(), qos=1).wait_for_publish(5)

    publish(my_edge, my_topic)  # 정상
    publish(other_edge, other_topic)  # 다른 회사의 정상 발행
    publish(other_edge, my_topic)  # 다른 회사가 이 회사 주제에 발행 시도 → 전달되지 않아야 한다
    publish(my_ingest, my_topic)  # 읽기 전용 계정의 발행 시도 → 전달되지 않아야 한다
    publish(other_ingest, my_topic)

    assert wait_until(lambda: len(mine_got) >= 1 and len(other_got) >= 1)
    wait_until(lambda: False, timeout=1.0)  # 잘못 전달되는 것이 있으면 도착할 시간을 준다
    assert mine_got == [my_topic]  # 자기 수집기의 1건만
    assert other_got == [other_topic]  # 다른 회사는 자기 주제 1건만(이 회사 것은 못 받는다)
    assert edge_got == []
    for client in clients:
        client.loop_stop()
        client.disconnect()


def test_broker_refuses_anonymous_and_wrong_password(broker: Broker, tmp_path: Path) -> None:
    """KD-IOT-01 실패 경로: 익명 접속과 틀린 비밀번호는 연결이 거부된다."""
    good = broker.settings(_prefix(), "edge")
    wrong_file = tmp_path / "wrong.password"
    wrong_file.write_text("not-the-password\n", encoding="utf-8")
    cases = [
        good.__class__(**{**good.__dict__, "password_file": str(wrong_file)}),
        good.__class__(**{**good.__dict__, "username": "", "password_file": ""}),
        good.__class__(**{**good.__dict__, "username": "nobody"}),
    ]
    for settings in cases:
        client, codes = connect(settings)
        assert codes and codes[0].is_failure and not client.is_connected()
        client.loop_stop()
    client, codes = connect(good)
    assert codes and not codes[0].is_failure
    client.loop_stop()
    client.disconnect()


def test_broker_config_files(tmp_path: Path) -> None:
    """KD-IOT-01: 설정 파일에 비밀번호 평문이 없고, 다시 만들어도 비밀번호가 바뀌지 않는다."""
    files = generate(tmp_path, ["plant-a"], data_dir=None)
    secret = files["plant-a-edge"].read_text(encoding="utf-8").strip()
    passwd = (tmp_path / "broker" / "passwd").read_text(encoding="utf-8")
    conf = (tmp_path / "broker" / "mosquitto.conf").read_text(encoding="utf-8")
    assert sorted(files) == ["plant-a-edge", "plant-a-ingest"] and len(secret) >= 32
    assert secret not in passwd and "plant-a-edge:$7$101$" in passwd
    assert "allow_anonymous false" in conf and "acl_file" in conf and "persistence false" in conf
    assert files["plant-a-edge"].stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "secrets").stat().st_mode & 0o777 == 0o700
    assert acl_text(["plant-a"]).splitlines()[:5] == [
        "user plant-a-edge",
        "topic write plant-a/equipment/#",
        "",
        "user plant-a-ingest",
        "topic read plant-a/equipment/#",
    ]
    generate(tmp_path, ["plant-a"], data_dir=None)
    assert files["plant-a-edge"].read_text(encoding="utf-8").strip() == secret
    assert password_hash("x", salt=b"0" * 12) == password_hash("x", salt=b"0" * 12)
    assert password_hash("x", salt=b"0" * 12) != password_hash("y", salt=b"0" * 12)
    with pytest.raises(ValueError):
        generate(tmp_path, ["bad/prefix"])


def test_iot_broker_accepts_tls_clients_with_the_right_certificate(tmp_path: Path) -> None:
    """암호화 수신: 인증서를 믿는 클라이언트만 붙는다. 계정·비밀번호는 그대로 적용된다 (DSH-03)."""
    broker_dir = tmp_path / "tls"
    broker_dir.mkdir()
    with tls_broker(broker_dir) as tls:
        # 정상: 브로커 인증서를 믿는 TLS 클라이언트
        client, codes = connect(tls.settings(tls.tls_port, tls=True, ca_file=str(tls.cert)))
        try:
            assert codes and not codes[0].is_failure
        finally:
            client.loop_stop()
            client.disconnect()
        # 같은 서버 안의 평문 수신도 그대로 동작한다
        client, codes = connect(tls.settings(tls.plain_port))
        try:
            assert codes and not codes[0].is_failure
        finally:
            client.loop_stop()
            client.disconnect()
        # 실패: 암호화 포트에 평문으로 붙으면 연결되지 않는다
        client, codes = connect(tls.settings(tls.tls_port))
        client.loop_stop()
        assert codes == []
        # 실패: 다른 인증 기관만 믿는 클라이언트는 브로커 인증서를 받아들이지 않는다
        other_cert, _ = make_certificate(tmp_path, "other")
        client, codes = connect(tls.settings(tls.tls_port, tls=True, ca_file=str(other_cert)))
        client.loop_stop()
        assert codes == []
        # 실패: TLS로 붙어도 비밀번호가 틀리면 거부된다
        wrong = tmp_path / "wrong.password"
        wrong.write_text("not-the-password\n", encoding="utf-8")
        client, codes = connect(
            tls.settings(tls.tls_port, tls=True, ca_file=str(tls.cert), password_file=str(wrong))
        )
        client.loop_stop()
        assert codes and codes[0].is_failure


def test_iot_broker_conf_has_tls_listener_only_when_asked() -> None:
    """암호화 수신 설정은 요청할 때만 들어간다. TLS 1.2 이상만 받는다 (KD-IOT-01)."""
    plain = conf_text(port=1883, broker_dir="/iot/broker", data_dir=None, max_queued_messages=10)
    assert "certfile" not in plain and plain.count("listener ") == 1
    listener = TlsListener(8883, "/certs/fullchain.pem", "/certs/privkey.pem", "/certs/chain.pem")
    text_ = conf_text(
        port=1883, broker_dir="/iot/broker", data_dir=None, max_queued_messages=10, tls=listener
    )
    assert "listener 1883 0.0.0.0" in text_ and "listener 8883 0.0.0.0" in text_
    assert "certfile /certs/fullchain.pem" in text_ and "keyfile /certs/privkey.pem" in text_
    assert "cafile /certs/chain.pem" in text_ and "tls_version tlsv1.2" in text_
    assert "allow_anonymous false" in text_ and "per_listener_settings false" in text_


# ---------------------------------------------------------------- 회사 설비 구성(REQ-IOT)
# 본문은 tests/test_iot_equipment_config.py에 있다. OPC-UA 서버와 브로커를 이 컴퓨터 안에 띄우므로
# 이 컴퓨터 안 연결을 여는 이 파일에서 부른다.


@pytest.mark.parametrize("code", equipment_config.companies_with_equipment())
def test_plant_to_database_with_company_equipment(
    code: str, test_engine: Engine, tmp_path: Path
) -> None:
    """DSH-03·PRC-02: 회사 설비 구성의 가상 설비를 수집기가 읽어 측정값과 함께 DB에 들어간다."""
    equipment_config.check_plant_to_database(code, test_engine, tmp_path)


def test_one_company_credentials_cannot_use_another_company_topics(tmp_path: Path) -> None:
    """회사 분리(REQ-IOT): 한 회사의 계정으로 다른 회사의 주제를 구독·발행할 수 없다."""
    equipment_config.check_company_credentials_are_separate(tmp_path)
