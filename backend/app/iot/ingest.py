"""수집 서비스(KD-IOT-01): MQTT를 구독해 DB에 저장한다.

  python -m app.iot.ingest

- 같은 메시지가 두 번 와도 한 번만 저장한다(message_id 고유 제약 + ON CONFLICT DO NOTHING).
- 형식이 틀린 메시지는 버리지 않고 iot_rejected_messages에 사유와 함께 남긴다.
- 브로커에는 고정 client_id의 유지 세션으로 붙는다. 이 서비스가 멈춰 있는 동안의 메시지는
  브로커가 보관했다가 다시 붙으면 준다. DB에 저장한 뒤에만 받았다고 확인(ack)한다.
- 설정된 데이터 종류와 다른 메시지(예: 실제 DB에 시뮬레이터 메시지)는 저장하지 않고 거부로 남긴다.
"""

import json
import logging
import queue
import signal
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime
from types import FrameType
from typing import Any, Literal

import paho.mqtt.client as mqtt
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import Engine
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.data_environment import DataEnvironmentMismatch, check_or_claim
from app.db import get_engine
from app.iot.contract import check_signals, equipment_of, telemetry_filter
from app.iot.mqtt import MqttSettings, new_client
from app.models import EquipmentTelemetry, IotRejectedMessage

logger = logging.getLogger(__name__)

# 거부 사유(고정 코드 → 화면 문구)
REASONS = {
    "topic": "주제 형식이 올바르지 않습니다.",
    "too_large": "본문이 크기 상한을 넘었습니다.",
    "not_json": "본문이 JSON이 아닙니다.",
    "schema": "필수 항목이 없거나 값의 형식이 올바르지 않습니다.",
    "equipment_mismatch": "주제의 설비 코드와 본문의 설비 코드가 다릅니다.",
    "data_kind_mismatch": "이 환경의 데이터 종류와 다른 메시지입니다.",
}

Outcome = Literal["stored", "duplicate", "rejected"]
RETRY_SECONDS = 2.0


class TelemetryIn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    v: Literal[1]
    message_id: str
    equipment_code: str = Field(min_length=1, max_length=64)
    seq: int = Field(ge=0)
    equipment_time: datetime
    state: Literal["RUN", "IDLE", "STOP", "ALARM"]
    job_no: str | None = Field(default=None, max_length=64)
    job_started_at: datetime | None = None
    job_ended_at: datetime | None = None
    produced_count: int = Field(ge=0, le=2_000_000_000)
    data_kind: Literal["synthetic", "real"]
    # 측정값 묶음(선택). 이름 형식·개수·유한한 숫자인지 본다(app/iot/contract.py)
    signals: dict[str, float] | None = None

    @field_validator("signals", mode="before")
    @classmethod
    def _signals(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("signals는 객체여야 합니다.")
        return check_signals(value)

    @field_validator("message_id")
    @classmethod
    def _uuid(cls, value: str) -> str:
        return str(uuid.UUID(value))

    @field_validator("equipment_time", "job_started_at", "job_ended_at", mode="before")
    @classmethod
    def _aware_time(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("시각은 ISO 8601 문자열이어야 합니다.")
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("시각에 시간대가 없습니다.")
        return parsed


@dataclass(frozen=True)
class Rejection:
    reason: str


def parse(settings: Settings, topic: str, payload: bytes) -> TelemetryIn | Rejection:
    equipment_code = equipment_of(settings.iot_prefix, topic)
    if equipment_code is None:
        return Rejection("topic")
    if len(payload) > settings.iot_payload_max_bytes:
        return Rejection("too_large")
    try:
        body = json.loads(payload)
    except (ValueError, UnicodeDecodeError):
        return Rejection("not_json")
    try:
        message = TelemetryIn.model_validate(body)
    except ValidationError:
        return Rejection("schema")
    if message.equipment_code != equipment_code:
        return Rejection("equipment_mismatch")
    if message.data_kind != settings.data_kind:
        return Rejection("data_kind_mismatch")
    return message


def store(engine: Engine, settings: Settings, topic: str, payload: bytes) -> Outcome:
    """메시지 하나를 저장한다. 결과: stored / duplicate / rejected. DB 오류는 그대로 올린다."""
    parsed = parse(settings, topic, payload)
    with Session(engine) as db:
        if isinstance(parsed, Rejection):
            db.add(
                IotRejectedMessage(
                    topic=topic[:255],
                    reason=parsed.reason,
                    # NUL 문자는 PostgreSQL text에 넣을 수 없다.
                    payload=payload.decode("utf-8", errors="replace").replace("\x00", "�")[
                        : settings.iot_rejected_payload_max_chars
                    ],
                    payload_bytes=len(payload),
                )
            )
            db.commit()
            return "rejected"
        inserted = db.execute(
            insert(EquipmentTelemetry)
            .values(
                message_id=parsed.message_id,
                equipment_code=parsed.equipment_code,
                seq=parsed.seq,
                equipment_time=parsed.equipment_time,
                state=parsed.state,
                job_no=parsed.job_no,
                job_started_at=parsed.job_started_at,
                job_ended_at=parsed.job_ended_at,
                produced_count=parsed.produced_count,
                signals=parsed.signals,
                data_source=settings.data_kind,
            )
            .on_conflict_do_nothing(index_elements=["message_id"])
            .returning(EquipmentTelemetry.id)
        ).first()
        db.commit()
        return "stored" if inserted is not None else "duplicate"


class IngestService:
    """MQTT 구독 → 저장 → 확인(ack). 저장에 실패한 메시지는 확인하지 않고 다시 시도한다."""

    def __init__(self, engine: Engine, settings: Settings, mqtt_settings: MqttSettings) -> None:
        self._engine = engine
        self._settings = settings
        self._mqtt_settings = mqtt_settings
        self._client = new_client(mqtt_settings, persistent_session=True)
        self._client.on_connect = self._on_connect
        self._client.on_message = self._on_message
        self._queue: queue.Queue[mqtt.MQTTMessage] = queue.Queue()
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self.counts: dict[str, int] = {"stored": 0, "duplicate": 0, "rejected": 0}

    def _on_connect(self, client: mqtt.Client, *_: Any) -> None:
        # 연결될 때마다 구독한다(브로커가 세션을 잃었어도 다시 구독된다).
        client.subscribe(telemetry_filter(self._settings.iot_prefix), qos=1)

    def _on_message(self, _client: mqtt.Client, _userdata: Any, message: mqtt.MQTTMessage) -> None:
        self._queue.put(message)

    def _work(self) -> None:
        while not self._stop.is_set():
            try:
                message = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            while not self._stop.is_set():
                try:
                    outcome = store(
                        self._engine, self._settings, message.topic, bytes(message.payload)
                    )
                except Exception as exc:  # noqa: BLE001 (예외 원문에는 접속 정보가 있을 수 있다)
                    logger.error("저장 실패(%s). 다시 시도합니다.", type(exc).__name__)
                    self._stop.wait(RETRY_SECONDS)
                    continue
                self.counts[outcome] += 1
                if outcome == "rejected":
                    logger.warning("형식 오류 메시지를 따로 기록했습니다.")
                self._client.ack(message.mid, message.qos)
                break

    def start(self) -> None:
        self._worker = threading.Thread(target=self._work, name="iot-ingest", daemon=True)
        self._worker.start()
        self._client.connect_async(
            self._mqtt_settings.host, self._mqtt_settings.port, self._mqtt_settings.keepalive
        )
        self._client.loop_start()

    def stop(self) -> None:
        self._stop.set()
        if self._worker is not None:
            self._worker.join(timeout=10)
        self._client.loop_stop()
        self._client.disconnect()

    def wait(self) -> None:
        self._stop.wait()

    def request_stop(self, _signum: int = 0, _frame: FrameType | None = None) -> None:
        self._stop.set()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = get_settings()
    engine = get_engine()
    try:
        logger.info(check_or_claim(engine, settings.company, settings.data_kind))
    except DataEnvironmentMismatch as exc:
        logger.error("%s", exc)
        return 1
    service = IngestService(
        engine, settings, MqttSettings.from_env(default_client_id=f"{settings.iot_prefix}-ingest")
    )
    signal.signal(signal.SIGTERM, service.request_stop)
    signal.signal(signal.SIGINT, service.request_stop)
    service.start()
    logger.info("수집 서비스 시작: 주제 %s", telemetry_filter(settings.iot_prefix))
    service.wait()
    service.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
