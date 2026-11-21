"""설비 수집 테스트 도우미(KD-IOT-01): 실제 mosquitto 브로커를 테스트마다 띄운다.

브로커 설정·계정·권한 파일은 운영과 같은 코드(app.iot.broker_config.generate)로 만든다.
"""

import json
import shutil
import socket
import subprocess
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt

from app.iot.broker_config import generate, username
from app.iot.mqtt import MqttSettings, new_client

BASE_TIME = datetime(2026, 11, 22, 0, 0, 0, tzinfo=UTC)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_until(condition: Callable[[], bool], timeout: float = 15.0, step: float = 0.05) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(step)
    return condition()


class Broker:
    """테스트용 mosquitto. stop() 뒤 start()로 같은 포트·같은 보관 폴더로 다시 띄울 수 있다."""

    def __init__(self, directory: Path, prefixes: list[str]) -> None:
        binary = shutil.which("mosquitto") or "/usr/sbin/mosquitto"
        assert Path(binary).exists(), "mosquitto가 없습니다(backend 이미지를 다시 빌드하세요)."
        self._binary = binary
        self.port = free_port()
        self.directory = directory
        data_dir = directory / "data"
        data_dir.mkdir(parents=True)
        self.password_files = generate(
            directory, prefixes, port=self.port, data_dir=str(data_dir), max_queued_messages=10_000
        )
        self._process: subprocess.Popen[bytes] | None = None

    def start(self) -> None:
        self._process = subprocess.Popen(  # noqa: S603 (고정 실행 파일과 테스트가 만든 설정)
            [self._binary, "-c", str(self.directory / "broker" / "mosquitto.conf")],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        assert wait_until(self._listening), "브로커가 뜨지 않았습니다."

    def _listening(self) -> bool:
        with socket.socket() as sock:
            sock.settimeout(0.2)
            return sock.connect_ex(("127.0.0.1", self.port)) == 0

    def stop(self) -> None:
        if self._process is not None:
            self._process.terminate()
            self._process.wait(timeout=10)
            self._process = None

    def settings(self, prefix: str, role: str, client_id: str | None = None) -> MqttSettings:
        user = username(prefix, role)
        return MqttSettings(
            host="127.0.0.1",
            port=self.port,
            username=user,
            password_file=str(self.password_files[user]),
            client_id=client_id or f"{user}-{uuid.uuid4().hex[:8]}",
            keepalive=5,
        )


def connect(settings: MqttSettings, *, persistent: bool = False) -> tuple[mqtt.Client, list[Any]]:
    """연결을 시도하고 (클라이언트, CONNACK 사유 코드 목록)을 돌려준다."""
    client = new_client(settings, persistent_session=persistent)
    codes: list[Any] = []
    client.on_connect = lambda _c, _u, _f, reason, _p: codes.append(reason)
    client.connect_async(settings.host, settings.port, settings.keepalive)
    client.loop_start()
    wait_until(lambda: bool(codes), timeout=5)
    return client, codes


def payload(
    equipment_code: str = "LASER-01",
    *,
    seq: int = 1,
    at: datetime | None = None,
    state: str = "RUN",
    data_kind: str = "synthetic",
    **override: Any,
) -> bytes:
    """형식에 맞는 본문. override로 항목을 바꾸거나(값 None은 그대로 null) 지운다(값 ...)."""
    at = at or BASE_TIME + timedelta(seconds=seq)
    body: dict[str, Any] = {
        "v": 1,
        "message_id": str(uuid.uuid4()),
        "equipment_code": equipment_code,
        "seq": seq,
        "equipment_time": at.isoformat().replace("+00:00", "Z"),
        "state": state,
        "job_no": "JOB-1",
        "job_started_at": BASE_TIME.isoformat().replace("+00:00", "Z"),
        "job_ended_at": None,
        "produced_count": 0,
        "data_kind": data_kind,
    }
    for key, value in override.items():
        if value is ...:
            body.pop(key, None)
        else:
            body[key] = value
    return json.dumps(body).encode()
