"""MQTT 연결 설정과 클라이언트 생성(KD-IOT-01). 수집기와 수집 서비스가 함께 쓴다.

비밀번호는 파일에서 읽는다(환경변수·로그·오류 문구에 값을 넣지 않는다).
AWS 등으로 옮길 때 바꾸는 것은 이 설정값뿐이다(주소, 포트, 계정, TLS).
"""

import os
from dataclasses import dataclass
from pathlib import Path

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion


@dataclass(frozen=True)
class MqttSettings:
    host: str
    port: int
    username: str
    password_file: str
    client_id: str
    tls: bool = False
    ca_file: str = ""
    keepalive: int = 20

    @classmethod
    def from_env(cls, *, default_client_id: str) -> "MqttSettings":
        return cls(
            host=os.environ.get("MQTT_HOST", "mqtt"),
            port=int(os.environ.get("MQTT_PORT", "1883")),
            username=os.environ.get("MQTT_USERNAME", ""),
            password_file=os.environ.get("MQTT_PASSWORD_FILE", ""),
            client_id=os.environ.get("MQTT_CLIENT_ID", default_client_id),
            tls=os.environ.get("MQTT_TLS", "false").lower() == "true",
            ca_file=os.environ.get("MQTT_CA_FILE", ""),
        )


def new_client(settings: MqttSettings, *, persistent_session: bool) -> mqtt.Client:
    """연결 전 상태의 클라이언트.

    persistent_session이면 끊긴 동안의 QoS 1 메시지를 브로커가 보관하고, 받은 메시지는 직접 ack한다.
    """
    client = mqtt.Client(
        CallbackAPIVersion.VERSION2,
        client_id=settings.client_id,
        clean_session=not persistent_session,
        protocol=mqtt.MQTTv311,
        manual_ack=persistent_session,
    )
    if settings.username:
        password = (
            Path(settings.password_file).read_text(encoding="utf-8").strip()
            if settings.password_file
            else None
        )
        client.username_pw_set(settings.username, password)
    if settings.tls:
        client.tls_set(ca_certs=settings.ca_file or None)
    client.reconnect_delay_set(min_delay=1, max_delay=10)
    return client
