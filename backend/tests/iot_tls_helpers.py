"""설비 수집 브로커의 암호화(TLS) 수신 테스트용 도우미 (KD-IOT-01).

테스트가 만든 자체 서명 인증서로 실제 mosquitto를 띄운다(가상 값, 이 컴퓨터 밖으로 나가지 않는다).
테스트 자체는 tests/test_iot_pipeline.py에 있다(이 컴퓨터 안 연결 허용은 그 파일에서만 켠다).
"""

import shutil
import socket
import subprocess
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from app.iot.broker_config import TlsListener, generate, username
from app.iot.mqtt import MqttSettings
from tests.iot_helpers import free_port, wait_until

TLS_PREFIX = "tlsco"


def make_certificate(directory: Path, name: str) -> tuple[Path, Path]:
    """자체 서명 인증서와 개인 키(127.0.0.1용, 하루짜리)."""
    cert, key = directory / f"{name}.crt", directory / f"{name}.key"
    subprocess.run(  # noqa: S603 (고정 인자)
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=127.0.0.1",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
    )
    return cert, key


@dataclass(frozen=True)
class TlsBroker:
    plain_port: int
    tls_port: int
    password_files: dict[str, Path]
    cert: Path

    def settings(self, port: int, **changes: Any) -> MqttSettings:
        user = username(TLS_PREFIX, "edge")
        base = MqttSettings(
            host="127.0.0.1",
            port=port,
            username=user,
            password_file=str(self.password_files[user]),
            client_id=f"{user}-{uuid.uuid4().hex[:8]}",
            keepalive=5,
        )
        return replace(base, **changes)


@contextmanager
def tls_broker(directory: Path) -> Iterator[TlsBroker]:
    """평문 포트와 암호화 포트를 함께 여는 브로커를 띄운다(끝나면 내린다)."""
    binary = shutil.which("mosquitto") or "/usr/sbin/mosquitto"
    cert, key = make_certificate(directory, "broker")
    plain_port, tls_port = free_port(), free_port()
    files = generate(
        directory,
        [TLS_PREFIX],
        port=plain_port,
        data_dir=None,
        max_queued_messages=1000,
        tls=TlsListener(tls_port, str(cert), str(key)),
    )
    process = subprocess.Popen(  # noqa: S603 (고정 실행 파일과 테스트가 만든 설정)
        [binary, "-c", str(directory / "broker" / "mosquitto.conf")],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    def listening() -> bool:
        with socket.socket() as sock:
            sock.settimeout(0.2)
            return sock.connect_ex(("127.0.0.1", tls_port)) == 0

    try:
        assert wait_until(listening), "브로커가 뜨지 않았습니다."
        yield TlsBroker(plain_port, tls_port, files, cert)
    finally:
        process.terminate()
        process.wait(timeout=10)
