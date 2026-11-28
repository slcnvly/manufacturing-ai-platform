"""현장 수집기(Edge Collector, KD-IOT-01): OPC-UA에서 읽어 MQTT로 보낸다.

  python -m app.iot.edge_collector

- 읽은 값은 먼저 로컬 SQLite(Outbox)에 쌓는다. 전송은 쌓인 순서대로 하나씩 하고,
  브로커가 받았다고 확인한(QoS 1 PUBACK) 뒤에만 지운다.
  → 브로커 연결이 끊기면 쌓였다가 복구 후 순서대로 다시 간다(유실 없음).
  → 확인을 받기 전에 끊기면 같은 메시지가 다시 갈 수 있다(수집 서비스가 고유 번호로 한 번만 저장).
- 메시지 고유 번호(UUID)와 일련번호는 Outbox에 넣을 때 정한다(다시 보내도 같은 번호).
- 이 모듈은 DB·웹 설정(app.config)을 쓰지 않는다. 현장 미니 PC에서 따로 돌 수 있어야 한다.

환경변수: OPCUA_URL, OPCUA_NAMESPACE_URI, EDGE_EQUIPMENT_CODES(쉼표), EDGE_TOPIC_PREFIX,
EDGE_DATA_KIND(synthetic/real), EDGE_POLL_SECONDS, EDGE_OUTBOX_PATH, MQTT_*(app/iot/mqtt.py).
"""

import asyncio
import logging
import os
import signal
import sqlite3
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import paho.mqtt.client as mqtt
from asyncua.client.client import Client
from asyncua.common.node import Node

from app.iot.contract import (
    DATA_KINDS,
    STATES,
    EquipmentConfig,
    Telemetry,
    check_level,
    check_signals,
    parse_equipment_spec,
    telemetry_topic,
)
from app.iot.mqtt import MqttSettings, new_client

logger = logging.getLogger(__name__)

PUBLISH_TIMEOUT_SECONDS = 5.0
RETRY_SECONDS = 1.0


@dataclass(frozen=True)
class Pending:
    seq: int
    topic: str
    payload: str


class Outbox:
    """보낼 메시지의 로컬 보관함(SQLite). 일련번호 순서로 꺼내고, 전송이 확인되면 지운다."""

    def __init__(self, path: str | Path) -> None:
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        # AUTOINCREMENT: 지운 번호를 다시 쓰지 않는다(다시 시작해도 일련번호가 이어진다).
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS outbox ("
            " seq INTEGER PRIMARY KEY AUTOINCREMENT,"
            " topic TEXT NOT NULL,"
            " payload TEXT NOT NULL)"
        )

    def put(self, topic: str, reading: "Reading", data_kind: str) -> int:
        """읽은 값 하나를 보관한다. 일련번호를 먼저 받아 본문에 넣는다."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                cursor = self._db.execute(
                    "INSERT INTO outbox (topic, payload) VALUES (?, '')", (topic,)
                )
                seq = int(cursor.lastrowid or 0)
                payload = Telemetry(
                    equipment_code=reading.equipment_code,
                    seq=seq,
                    equipment_time=reading.equipment_time,
                    state=reading.state,
                    job_no=reading.job_no,
                    job_started_at=reading.job_started_at,
                    job_ended_at=reading.job_ended_at,
                    produced_count=reading.produced_count,
                    data_kind=data_kind,
                    message_id=str(uuid.uuid4()),
                    signals=reading.signals,
                ).to_json()
                self._db.execute("UPDATE outbox SET payload = ? WHERE seq = ?", (payload, seq))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return seq

    def head(self) -> Pending | None:
        with self._lock:
            row = self._db.execute(
                "SELECT seq, topic, payload FROM outbox ORDER BY seq LIMIT 1"
            ).fetchone()
        return None if row is None else Pending(*row)

    def ack(self, seq: int) -> None:
        with self._lock:
            self._db.execute("DELETE FROM outbox WHERE seq = ?", (seq,))

    def pending(self) -> int:
        with self._lock:
            return int(self._db.execute("SELECT count(*) FROM outbox").fetchone()[0])

    def close(self) -> None:
        with self._lock:
            self._db.close()


class Forwarder:
    """Outbox의 메시지를 순서대로 하나씩 MQTT로 보낸다(QoS 1, 확인 뒤 삭제)."""

    def __init__(self, outbox: Outbox, settings: MqttSettings) -> None:
        self._outbox = outbox
        self._settings = settings
        self._client = new_client(settings, persistent_session=False)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.sent = 0

    def start(self) -> None:
        # connect_async + loop_start: 브로커가 아직 없어도 뜨고, 끊기면 알아서 다시 붙는다.
        self._client.connect_async(
            self._settings.host, self._settings.port, self._settings.keepalive
        )
        self._client.loop_start()
        self._thread = threading.Thread(target=self._run, name="edge-forwarder", daemon=True)
        self._thread.start()

    def send_next(self) -> bool:
        """맨 앞 메시지 하나를 보낸다. 브로커가 확인하면 지우고 True."""
        pending = self._outbox.head()
        if pending is None or not self._client.is_connected():
            return False
        info = self._client.publish(pending.topic, pending.payload, qos=1)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            return False
        try:
            info.wait_for_publish(timeout=PUBLISH_TIMEOUT_SECONDS)
        except (RuntimeError, ValueError):
            return False
        if not info.is_published():
            return False
        self._outbox.ack(pending.seq)
        self.sent += 1
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                progressed = self.send_next()
            except Exception as exc:  # noqa: BLE001 (예외 원문은 기록하지 않는다)
                logger.error("전송 실패(%s). 다시 시도합니다.", type(exc).__name__)
                progressed = False
            if not progressed:
                self._stop.wait(RETRY_SECONDS if self._outbox.pending() else 0.2)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=PUBLISH_TIMEOUT_SECONDS + 2)
        self._client.loop_stop()
        self._client.disconnect()


@dataclass(frozen=True)
class Reading:
    equipment_code: str
    equipment_time: datetime
    state: str
    job_no: str | None
    job_started_at: datetime | None
    job_ended_at: datetime | None
    produced_count: int
    # 측정값 묶음(설비 구성에 신호가 있을 때만)
    signals: dict[str, float] | None = None


def signal_node_name(key: str) -> str:
    """신호 이름 → OPC-UA 노드 이름(가상 설비와 수집기가 같은 규칙). 예: rpm → Sig_rpm"""
    return f"Sig_{key}"


def _time(value: object) -> datetime | None:
    if isinstance(value, datetime):
        parsed: datetime | None = value
    elif isinstance(value, str) and value:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        parsed = None
    if parsed is not None and parsed.tzinfo is None:
        raise ValueError("설비 시각에 시간대가 없습니다.")
    return parsed


class OpcReader:
    """OPC-UA 서버에서 설비 하나의 값을 읽는다. 노드 이름 대응은 node_names(설정)로 바꿀 수 있다."""

    DEFAULT_NODE_NAMES = {
        "state": "State",
        "job_no": "JobNo",
        "job_started_at": "JobStartedAt",
        "job_ended_at": "JobEndedAt",
        "produced_count": "ProducedCount",
        "equipment_time": "EquipmentTime",
    }

    def __init__(
        self,
        url: str,
        namespace_uri: str,
        equipment_code: str,
        node_names: dict[str, str] | None = None,
        signals: tuple[str, ...] = (),
    ) -> None:
        self.equipment_code = check_level(equipment_code, "설비 코드")
        self._client = Client(url=url, timeout=5)
        self._namespace_uri = namespace_uri
        self._names = {**self.DEFAULT_NODE_NAMES, **(node_names or {})}
        # 측정값 노드(설비 구성의 신호). 열쇠 앞에 "signal:"을 붙여 기본 노드와 구분한다
        self._signals = signals
        for key in signals:
            self._names[f"signal:{key}"] = signal_node_name(key)
        self._nodes: dict[str, Node] = {}

    async def connect(self) -> None:
        await self._client.connect()
        index = await self._client.get_namespace_index(self._namespace_uri)
        for key, name in self._names.items():
            self._nodes[key] = await self._client.nodes.objects.get_child(
                [f"{index}:{self.equipment_code}", f"{index}:{name}"]
            )

    async def read(self) -> Reading:
        keys = list(self._nodes)
        values = await self._client.read_values([self._nodes[key] for key in keys])
        raw = dict(zip(keys, values, strict=True))
        state = str(raw["state"])
        if state not in STATES:
            raise ValueError("알 수 없는 가동상태 값입니다.")
        equipment_time = _time(raw["equipment_time"])
        if equipment_time is None:
            raise ValueError("설비 시각이 비어 있습니다.")
        return Reading(
            equipment_code=self.equipment_code,
            equipment_time=equipment_time,
            state=state,
            job_no=str(raw["job_no"]) or None,
            job_started_at=_time(raw["job_started_at"]),
            job_ended_at=_time(raw["job_ended_at"]),
            produced_count=int(raw["produced_count"]),
            signals=(
                check_signals({key: raw[f"signal:{key}"] for key in self._signals})
                if self._signals
                else None
            ),
        )

    async def disconnect(self) -> None:
        try:
            await self._client.disconnect()
        except Exception as exc:  # noqa: BLE001
            logger.debug("OPC-UA 연결 종료 중 오류(%s)", type(exc).__name__)


async def collect(
    reader: OpcReader,
    outbox: Outbox,
    *,
    topic_prefix: str,
    data_kind: str,
    poll_seconds: float,
    stop: asyncio.Event,
) -> None:
    """설비 하나를 주기적으로 읽어 Outbox에 쌓는다. OPC-UA가 끊기면 다시 붙을 때까지 기다린다."""
    topic = telemetry_topic(topic_prefix, reader.equipment_code)
    connected = False
    while not stop.is_set():
        try:
            if not connected:
                await reader.connect()
                connected = True
                logger.info("OPC-UA 연결: 설비 %s", reader.equipment_code)
            outbox.put(topic, await reader.read(), data_kind)
        except Exception as exc:  # noqa: BLE001 (예외 원문에는 주소가 들어 있을 수 있다)
            logger.error(
                "설비 %s 읽기 실패(%s). 다시 연결합니다.",
                reader.equipment_code,
                type(exc).__name__,
            )
            if connected:
                await reader.disconnect()
            connected = False
        try:
            await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
        except TimeoutError:
            pass
    if connected:
        await reader.disconnect()


def equipment_from_env(env: Mapping[str, str]) -> list[EquipmentConfig]:
    """수집할 설비 구성. 우선순위:

    1) EDGE_EQUIPMENT_SPEC(JSON, app/iot/contract.py의 설비 구성 형식): 현장 미니 PC처럼 서버 코드
       없이 돌 때 쓴다.
    2) EDGE_COMPANY: 그 회사 프로필의 설비 구성(주기와 신호 이름이 있는 설비).
    3) EDGE_EQUIPMENT_CODES(쉼표): 설비 코드만(측정값 없이 가동 상태만 읽는다, 주기는 기본값).
    """
    spec = env.get("EDGE_EQUIPMENT_SPEC", "").strip()
    if spec:
        return parse_equipment_spec(spec)
    company = env.get("EDGE_COMPANY", "").strip()
    if company:
        from app.company import collected_equipment, load_profile

        equipment = collected_equipment(load_profile(company))
        if equipment:
            return equipment
    codes = [c.strip() for c in env.get("EDGE_EQUIPMENT_CODES", "").split(",") if c.strip()]
    if not codes:
        raise SystemExit(
            "수집할 설비가 없습니다(EDGE_EQUIPMENT_SPEC·EDGE_COMPANY·EDGE_EQUIPMENT_CODES)."
        )
    return [EquipmentConfig(code) for code in codes]


async def run() -> None:
    prefix = check_level(os.environ["EDGE_TOPIC_PREFIX"], "주제 접두어")
    data_kind = os.environ["EDGE_DATA_KIND"]
    if data_kind not in DATA_KINDS:
        raise SystemExit("EDGE_DATA_KIND는 synthetic 또는 real이어야 합니다.")
    default_poll = float(os.environ.get("EDGE_POLL_SECONDS", "2"))
    equipment = equipment_from_env(os.environ)
    outbox = Outbox(os.environ.get("EDGE_OUTBOX_PATH", "/iot/outbox/outbox.sqlite3"))
    forwarder = Forwarder(outbox, MqttSettings.from_env(default_client_id=f"{prefix}-edge"))
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    forwarder.start()
    logger.info("수집기 시작: 설비 %d대, 보관 중인 메시지 %d건", len(equipment), outbox.pending())
    readers = [
        (
            OpcReader(
                os.environ["OPCUA_URL"],
                os.environ["OPCUA_NAMESPACE_URI"],
                item.code,
                signals=item.signals,
            ),
            item.poll_seconds or default_poll,
        )
        for item in equipment
    ]
    try:
        await asyncio.gather(
            *(
                collect(
                    reader,
                    outbox,
                    topic_prefix=prefix,
                    data_kind=data_kind,
                    poll_seconds=poll_seconds,
                    stop=stop,
                )
                for reader, poll_seconds in readers
            )
        )
    finally:
        forwarder.stop()
        outbox.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    asyncio.run(run())
