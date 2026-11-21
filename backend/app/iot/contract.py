"""설비 메시지 형식과 주제 규칙(KD-IOT-01). 표준 라이브러리만 쓴다.

주제: <접두어>/equipment/<설비코드>/telemetry   (접두어 = 회사별 값, 설정으로 받는다)
본문(JSON, v = 1):
  message_id       메시지 고유 번호(UUID). 수집 서비스는 이 값으로 중복을 한 번만 저장한다
  equipment_code   설비 코드(주제의 설비 코드와 같아야 한다)
  seq              수집기가 붙이는 일련번호(수집기 로컬 저장소 기준, 다시 시작해도 이어진다)
  equipment_time   설비 시각(UTC, 시간대가 있는 ISO 8601)
  state            RUN(가동) / IDLE(대기) / STOP(정지) / ALARM(알람)
  job_no           작업 번호(없으면 null)
  job_started_at   작업 시작 시각(UTC, 없으면 null)
  job_ended_at     작업 종료 시각(UTC, 진행 중이면 null)
  produced_count   현재 작업의 생산 수량(누적)
  data_kind        synthetic(시뮬레이터) / real(실제 설비)
"""

import json
import re
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

SCHEMA_VERSION = 1
STATES = ("RUN", "IDLE", "STOP", "ALARM")
STATE_LABELS = {"RUN": "가동", "IDLE": "대기", "STOP": "정지", "ALARM": "알람"}
DATA_KINDS = ("synthetic", "real")

# 주제 한 단계에 쓸 수 있는 글자(와일드카드 +, #와 구분자 /를 막는다)
TOPIC_LEVEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def check_level(value: str, what: str) -> str:
    if not TOPIC_LEVEL.fullmatch(value):
        raise ValueError(f"{what} 형식이 올바르지 않습니다(영문·숫자·._-, 1~64자).")
    return value


def telemetry_topic(prefix: str, equipment_code: str) -> str:
    return (
        f"{check_level(prefix, '주제 접두어')}/equipment/"
        f"{check_level(equipment_code, '설비 코드')}/telemetry"
    )


def telemetry_filter(prefix: str) -> str:
    """수집 서비스가 구독하는 주제(이 접두어의 모든 설비)."""
    return f"{check_level(prefix, '주제 접두어')}/equipment/+/telemetry"


def equipment_of(prefix: str, topic: str) -> str | None:
    """주제에서 설비 코드를 꺼낸다. 이 접두어의 telemetry 주제가 아니면 None."""
    parts = topic.split("/")
    if len(parts) != 4 or parts[0] != prefix or parts[1] != "equipment" or parts[3] != "telemetry":
        return None
    return parts[2] if TOPIC_LEVEL.fullmatch(parts[2]) else None


def iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("시간대가 없는 시각은 보낼 수 없습니다.")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class Telemetry:
    equipment_code: str
    seq: int
    equipment_time: datetime
    state: str
    job_no: str | None
    job_started_at: datetime | None
    job_ended_at: datetime | None
    produced_count: int
    data_kind: str
    message_id: str = ""

    def to_json(self) -> str:
        body = asdict(self)
        body["v"] = SCHEMA_VERSION
        body["message_id"] = self.message_id or str(uuid.uuid4())
        for key in ("equipment_time", "job_started_at", "job_ended_at"):
            body[key] = None if body[key] is None else iso_utc(body[key])
        return json.dumps(body, ensure_ascii=False, separators=(",", ":"))
