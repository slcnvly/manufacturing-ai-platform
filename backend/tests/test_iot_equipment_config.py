"""회사 설비 구성대로 수집하는 경로와 회사 분리 (REQ-IOT, DSH-03, PRC-02).

가상 설비(OPC-UA, 설비마다 주기와 측정값) → 수집기 → MQTT → 수집 서비스 → DB.
설비·주기·신호는 회사 프로필의 설비 구성에서 온다(회사 이름을 테스트에 적지 않는다).
브로커는 실제 mosquitto를 띄운다. 데이터는 모두 synthetic(가상)이다.
"""

import asyncio
import json
from datetime import timedelta
from itertools import permutations
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt
import pytest
from sqlalchemy import Engine, text

from app.company import collected_equipment, installed_companies, load_profile
from app.config import get_settings
from app.iot.broker_config import username
from app.iot.contract import (
    EquipmentConfig,
    Telemetry,
    equipment_spec_json,
    parse_equipment_spec,
    telemetry_filter,
    telemetry_topic,
)
from app.iot.edge_collector import OpcReader, Outbox, Reading, equipment_from_env
from app.iot.ingest import store
from simulator.company_modules import company_module
from simulator.plc import NAMESPACE_URI, PlcPlant
from tests.conftest import TEST_COMPANY
from tests.iot_helpers import BASE_TIME, Broker, connect, free_port, payload, wait_until
from tests.order_helpers import override_settings

SEED = 20261129


def real_companies() -> list[str]:
    return [code for code in installed_companies() if code != TEST_COMPANY]


def companies_with_equipment() -> list[str]:
    """설비 구성과 가상 설비 구성(simulator/<회사>/plc.py)이 모두 있는 회사."""
    return [
        code
        for code in real_companies()
        if collected_equipment(load_profile(code)) and company_module(code, "plc") is not None
    ]


def _rows(engine: Engine, sql: str) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(text(sql)).mappings()]


# ---------------------------------------------------------------- 메시지 형식과 저장


def test_signals_are_stored_and_absent_signals_stay_null(test_engine: Engine) -> None:
    """PRC-02: 측정값 묶음은 그대로 저장하고, 측정값이 없는 메시지는 NULL로 남는다."""
    settings = get_settings()
    topic = telemetry_topic(settings.iot_prefix, "EQ-01")
    with_signals = payload("EQ-01", seq=1, signals={"speed": 31.5, "run_seconds": 12})
    without = payload("EQ-01", seq=2)
    assert store(test_engine, settings, topic, with_signals) == "stored"
    assert store(test_engine, settings, topic, without) == "stored"
    rows = _rows(
        test_engine,
        "SELECT seq, signals, signals IS NULL AS is_sql_null FROM equipment_telemetry ORDER BY seq",
    )
    assert rows == [
        {"seq": 1, "signals": {"speed": 31.5, "run_seconds": 12.0}, "is_sql_null": False},
        # 측정값이 없으면 JSON null이 아니라 SQL NULL이다
        {"seq": 2, "signals": None, "is_sql_null": True},
    ]


@pytest.mark.parametrize(
    "signals",
    [
        [1, 2],
        "speed=1",
        {"Bad Key": 1.0},
        {"speed": "31.5"},
        {"speed": True},
        {"speed": float("nan")},
        {"speed": float("inf")},
        {f"s{i}": 1.0 for i in range(33)},
    ],
)
def test_malformed_signals_are_rejected_not_stored(test_engine: Engine, signals: Any) -> None:
    """PRC-02 실패 경로: 이름·값이 틀린 측정값 묶음은 저장하지 않고 거부로 남긴다."""
    settings = get_settings()
    topic = telemetry_topic(settings.iot_prefix, "EQ-01")
    assert store(test_engine, settings, topic, payload("EQ-01", signals=signals)) == "rejected"
    assert _rows(test_engine, "SELECT 1 FROM equipment_telemetry") == []
    reasons = _rows(test_engine, "SELECT reason FROM iot_rejected_messages")
    assert [r["reason"] for r in reasons] == ["schema"]


def test_message_without_signals_keeps_its_shape(tmp_path: Path) -> None:
    """측정값을 읽지 않는 설비의 메시지에는 signals 항목이 없다(이전 형식 그대로)."""
    reading = Reading("EQ-01", BASE_TIME, "RUN", "JOB-1", BASE_TIME, None, 3)
    outbox = Outbox(tmp_path / "outbox.sqlite3")
    try:
        outbox.put("p/equipment/EQ-01/telemetry", reading, "synthetic")
        head = outbox.head()
        assert head is not None and "signals" not in json.loads(head.payload)
    finally:
        outbox.close()
    with_signals = Telemetry("EQ-01", 1, BASE_TIME, "RUN", None, None, None, 0, "synthetic", "", {})
    assert json.loads(with_signals.to_json())["signals"] == {}
    with pytest.raises(ValueError, match="신호 이름"):
        Telemetry(
            "EQ-01", 1, BASE_TIME, "RUN", None, None, None, 0, "synthetic", "", {"X Y": 1.0}
        ).to_json()


# ---------------------------------------------------------------- 설비 구성


def test_equipment_spec_json_round_trip_and_bad_input() -> None:
    """설비 구성 JSON은 왕복해도 같고, 형식이 틀리면 받지 않는다."""
    equipment = [
        EquipmentConfig("EQ-01", 0.5, ("speed", "pressure")),
        EquipmentConfig("EQ-02", None, ()),
    ]
    assert parse_equipment_spec(equipment_spec_json(equipment)) == equipment
    for bad in (
        "[]",
        '{"EQ 01": {}}',
        '{"EQ-01": {"poll_seconds": 0}}',
        '{"EQ-01": {"poll_seconds": "1"}}',
        '{"EQ-01": {"signals": "speed"}}',
        '{"EQ-01": {"signals": ["Bad Key"]}}',
    ):
        with pytest.raises(ValueError):  # noqa: PT011 (형식 오류 문구는 여러 가지다)
            parse_equipment_spec(bad)


@pytest.mark.parametrize("code", real_companies())
def test_collected_equipment_follows_company_profile(code: str) -> None:
    """REQ-IOT: 수집기가 읽는 설비·주기·신호는 회사 프로필의 설비 구성이다."""
    profile = load_profile(code)
    equipment = collected_equipment(profile)
    periodic = [e for e in profile.equipment if e.period_seconds is not None and e.signal_keys]
    assert [e.code for e in equipment] == [e.code for e in periodic]
    for config, spec in zip(equipment, periodic, strict=True):
        assert config.poll_seconds == float(spec.period_seconds or 0) > 0
        assert config.signals == spec.signal_keys
        assert len(spec.signal_keys) == len(spec.signals)  # 신호 이름과 화면의 말이 짝이 맞는다
    env = {"EDGE_COMPANY": code, "EDGE_EQUIPMENT_CODES": "FALLBACK-01"}
    expected = equipment or [EquipmentConfig("FALLBACK-01")]
    assert equipment_from_env(env) == expected


def test_equipment_from_env_priority_and_failure() -> None:
    """설비 구성 JSON이 가장 먼저이고, 아무것도 없으면 시작하지 않는다."""
    spec = equipment_spec_json([EquipmentConfig("EQ-09", 2.0, ("rpm",))])
    env = {"EDGE_EQUIPMENT_SPEC": spec, "EDGE_COMPANY": TEST_COMPANY, "EDGE_EQUIPMENT_CODES": "A"}
    assert equipment_from_env(env) == [EquipmentConfig("EQ-09", 2.0, ("rpm",))]
    assert equipment_from_env({"EDGE_EQUIPMENT_CODES": "A, B"}) == [
        EquipmentConfig("A"),
        EquipmentConfig("B"),
    ]
    with pytest.raises(SystemExit):
        equipment_from_env({})


# ---------------------------------------------------------------- 가상 설비 → 수집기 → DB
# OPC-UA 서버와 브로커를 이 컴퓨터 안에 띄우는 확인 두 가지는 본문만 여기에 두고, 테스트는
# test_iot_pipeline.py에서 부른다(이 컴퓨터 안 연결 허용은 그 파일에서만 켠다).


def check_plant_to_database(code: str, test_engine: Engine, tmp_path: Path) -> None:
    """회사 설비 구성의 가상 설비를 수집기가 읽어 측정값과 함께 DB에 들어가는지 본다."""
    module: Any = company_module(code, "plc")
    sims = module.build_equipment(SEED)
    assert sims == module.build_equipment(SEED)  # 고정 시드
    configs = collected_equipment(load_profile(code))
    assert [(s.code, s.tick_seconds) for s in sims] == [(c.code, c.poll_seconds) for c in configs]
    assert {s.tick_seconds for s in sims} == {float(e.poll_seconds or 0) for e in configs}
    rounds = 6

    async def scenario() -> dict[str, list[Reading]]:
        plant = PlcPlant(sims, host="127.0.0.1", port=free_port())
        await plant.start()
        readings: dict[str, list[Reading]] = {c.code: [] for c in configs}
        try:
            readers = [
                OpcReader(plant.endpoint, NAMESPACE_URI, c.code, signals=c.signals) for c in configs
            ]
            for reader in readers:
                await reader.connect()
            for n in range(1, rounds + 1):
                for config, reader in zip(configs, readers, strict=True):
                    at = BASE_TIME + timedelta(seconds=n * (config.poll_seconds or 1))
                    await plant.step(config.code, at)
                    readings[config.code].append(await reader.read())
            for reader in readers:
                await reader.disconnect()
        finally:
            await plant.stop()
        return readings

    readings = asyncio.run(scenario())
    outbox = Outbox(tmp_path / "outbox.sqlite3")
    with override_settings(company=code) as settings:
        prefix = settings.iot_prefix
        try:
            for config in configs:
                own = readings[config.code]
                assert len(own) == rounds
                assert all(set(r.signals or {}) == set(config.signals) for r in own)
                # 설비 시각의 간격 = 그 설비의 수집 주기
                gaps = {
                    (b.equipment_time - a.equipment_time).total_seconds()
                    for a, b in zip(own, own[1:], strict=False)
                }
                assert gaps == {config.poll_seconds}
                for reading in own:
                    outbox.put(telemetry_topic(prefix, config.code), reading, "synthetic")
            while (pending := outbox.head()) is not None:
                outcome = store(test_engine, settings, pending.topic, pending.payload.encode())
                assert outcome == "stored"
                outbox.ack(pending.seq)
        finally:
            outbox.close()
    stored = _rows(
        test_engine,
        "SELECT equipment_code, count(*) AS n, bool_and(signals IS NOT NULL) AS has_signals"
        " FROM equipment_telemetry GROUP BY equipment_code",
    )
    assert {r["equipment_code"]: (r["n"], r["has_signals"]) for r in stored} == {
        c.code: (rounds, True) for c in configs
    }
    one = _rows(test_engine, "SELECT signals FROM equipment_telemetry ORDER BY id LIMIT 1")[0]
    assert set(one["signals"]) == set(configs[0].signals)


def test_at_least_one_company_has_collected_equipment() -> None:
    """설비 구성과 가상 설비 구성이 있는 회사가 있다(위 테스트가 빈 목록으로 지나가지 않게)."""
    assert companies_with_equipment()


# ---------------------------------------------------------------- 회사 분리


def test_companies_have_separate_topics_accounts_and_equipment() -> None:
    """회사 분리: 주제 접두어·브로커 계정·설비 코드가 회사끼리 겹치지 않는다."""
    codes = real_companies()
    assert len(codes) >= 2
    prefixes: dict[str, str] = {}
    for code in codes:
        with override_settings(company=code) as settings:
            prefixes[code] = settings.iot_prefix
    assert len(set(prefixes.values())) == len(codes)
    accounts = [username(p, role) for p in prefixes.values() for role in ("edge", "ingest")]
    assert len(set(accounts)) == len(accounts)
    for a, b in permutations(codes, 2):
        # 한 회사의 주제가 다른 회사 주제 아래에 있지 않다
        assert not prefixes[a].startswith(prefixes[b])
        mine = {e.code for e in load_profile(a).equipment}
        theirs = {e.code for e in load_profile(b).equipment}
        assert not mine & theirs


def check_company_credentials_are_separate(tmp_path: Path) -> None:
    """한 회사의 계정으로 다른 회사의 주제를 구독·발행할 수 없는지 본다(실제 브로커).

    설치된 실제 회사 모두를 한 브로커에 올려 놓고 모든 짝을 확인한다. 비밀번호도 회사마다 다르다.
    """
    codes = real_companies()
    prefixes: dict[str, str] = {}
    for code in codes:
        with override_settings(company=code) as settings:
            prefixes[code] = settings.iot_prefix
    broker = Broker(tmp_path / "broker", list(prefixes.values()))
    passwords = {name: path.read_text() for name, path in broker.password_files.items()}
    assert len(set(passwords.values())) == len(passwords) == 2 * len(codes)
    broker.start()
    clients: list[mqtt.Client] = []
    try:
        received: dict[str, list[str]] = {}
        edges: dict[str, mqtt.Client] = {}
        for code, prefix in prefixes.items():
            ingest, _ = connect(broker.settings(prefix, "ingest"))
            edge, _ = connect(broker.settings(prefix, "edge"))
            clients += [ingest, edge]
            edges[code] = edge
            got: list[str] = []
            received[code] = got
            ingest.on_message = lambda _c, _u, message, got=got: got.append(message.topic)
        assert all(wait_until(c.is_connected, timeout=5) for c in clients)
        ingests = dict(zip(codes, clients[0::2], strict=True))
        for code, ingest in ingests.items():
            # 자기 주제뿐 아니라 다른 회사의 주제와 전체(#)까지 구독을 시도한다
            for prefix in prefixes.values():
                ingest.subscribe(telemetry_filter(prefix), qos=1)
                ingest.subscribe(f"{prefix}/#", qos=1)
            ingest.subscribe("#", qos=1)
            assert code in received
        wait_until(lambda: False, timeout=0.5)
        topics = {code: telemetry_topic(prefix, "EQ-01") for code, prefix in prefixes.items()}
        for code, edge in edges.items():
            edge.publish(topics[code], payload("EQ-01"), qos=1).wait_for_publish(5)  # 자기 주제
            for other in codes:
                if other != code:  # 다른 회사 주제에 발행 시도 → 전달되지 않아야 한다
                    edge.publish(topics[other], payload("EQ-01"), qos=1).wait_for_publish(5)
        assert wait_until(lambda: all(len(got) >= 1 for got in received.values()))
        wait_until(lambda: False, timeout=1.0)  # 잘못 전달되는 것이 있으면 도착할 시간을 준다
        for code in codes:
            # 자기 수집기가 자기 주제에 보낸 1건만 받는다(다른 회사 것은 하나도 없다)
            assert received[code] == [topics[code]], code
    finally:
        for client in clients:
            client.loop_stop()
            client.disconnect()
        broker.stop()
