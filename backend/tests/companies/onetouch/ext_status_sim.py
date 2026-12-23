"""펀칭 라인 상태 수집 테스트 도우미(REQ-IOT): 프로세스 안의 흉내 서버와 그 서버에 붙는 원본.

어떤 바깥 서버에도 접속하지 않는다. 계정·비밀번호·기기 이름은 지어낸 테스트 값이다.
T0은 흉내 서버의 한 바퀴(틱 240개)가 시작하는 시각이다: T0 + p틱에서 첫 라인의 흐름 위치가 p다
(둘째 라인은 p+60, 셋째는 p+120, 넷째는 p+180). 흐름은 simulator/onetouch/status_server.py.
"""

import tempfile
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import SecretStr
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.cli import import_status_bits
from app.companies.onetouch.ext_status import Reply, Transport
from app.company import CompanyProfile, load_profile
from app.config import Settings, get_settings
from app.iot.ext_status.collector import CollectorState, RoundResult, run_once
from simulator.onetouch.status_server import (
    TICK_SECONDS,
    Account,
    InProcessTransport,
    SimulatedLineStatusSource,
    StatusServer,
    bits_csv,
    simulated_source,
)
from tests import network_guard
from tests.ext_status_helpers import TEST_SECRET

COMPANY = "onetouch"
# 지어낸 테스트 계정(비밀값이 아니다). 로그·예외에 나오지 않는지 볼 때 쓴다.
LOGIN_ID = "sim-tester-4471"
DEVICE_ID = "TEST-DEVICE-83"
TIME_ZONE = "Asia/Seoul"
# 서버 현지 시각 2026-12-20 09:00:00 = UTC 00:00:00
T0 = datetime(2026, 12, 20, 0, 0, 0, tzinfo=UTC)
LINE_1, LINE_2, LINE_3, LINE_4 = "조관1호", "C형강1호", "C형강2호", "C형강3호"


class Clock:
    """테스트가 돌리는 시계."""

    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def at(self, ticks: int, tick_seconds: int = TICK_SECONDS) -> datetime:
        """T0에서 ticks틱 뒤로 맞춘다."""
        self.now = T0 + timedelta(seconds=ticks * tick_seconds)
        return self.now


def sim_settings(**changes: Any) -> Settings:
    """이 회사의 가상 데이터 환경에서 수집기가 뜰 수 있는 설정(주소는 프로세스 안의 흉내 서버)."""
    base: dict[str, Any] = {
        "company": COMPANY,
        "data_kind": "synthetic",
        "ext_status_enabled": True,
        "ext_status_place": "demo-server",
        "ext_status_base_url": "sim://local",
        "ext_status_login_id": LOGIN_ID,
        "ext_status_password": SecretStr(TEST_SECRET),
        "ext_status_password_file": "",
        "ext_status_device_id": DEVICE_ID,
        "ext_status_time_zone": TIME_ZONE,
        # 테스트는 짧은 범위만 받는다(10일치는 그 테스트가 따로 정한다)
        "ext_status_first_window_minutes": 1,
    }
    values = {**base, **changes}
    if isinstance(values["ext_status_password"], str):
        # model_copy는 값을 검사하지 않는다. 비밀번호 칸의 형(SecretStr)을 맞춘다
        values["ext_status_password"] = SecretStr(values["ext_status_password"])
    return get_settings().model_copy(update=values)


def profile() -> CompanyProfile:
    return load_profile(COMPANY)


def new_server(clock: Clock, tick_seconds: int = TICK_SECONDS) -> StatusServer:
    return StatusServer(
        clock=clock,
        accounts={LOGIN_ID: Account(TEST_SECRET)},
        time_zone=TIME_ZONE,
        tick_seconds=tick_seconds,
    )


def new_source(
    server: StatusServer, settings: Settings | None = None, transport: Transport | None = None
) -> SimulatedLineStatusSource:
    return simulated_source(settings or sim_settings(), transport or InProcessTransport(server))


def tick0(server: StatusServer) -> int:
    """T0의 틱 번호."""
    return server.tick_at(T0.astimezone(ZoneInfo(TIME_ZONE)).replace(tzinfo=None))


def sid(server: StatusServer, line_code: str, ticks_after_t0: int) -> int:
    """T0에서 그만큼 뒤 틱의 스냅샷ID."""
    return server.snapshot_id(line_code, tick0(server) + ticks_after_t0)


def run(
    engine: Engine,
    source: SimulatedLineStatusSource,
    clock: Clock,
    settings: Settings | None = None,
    state: CollectorState | None = None,
    company_profile: CompanyProfile | None = None,
) -> RoundResult:
    return run_once(
        engine,
        source,
        settings or sim_settings(),
        company_profile or profile(),
        clock.now,
        state or CollectorState(),
    )


def load_bits(engine: Engine) -> int:
    """지어낸 비트표를 공통 명령의 함수로 넣는다."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "bits.csv"
        path.write_text(bits_csv(), encoding="utf-8")
        with Session(engine) as db:
            return import_status_bits(db, str(path))


@contextmanager
def serving(server: ThreadingHTTPServer) -> Iterator[int]:
    """127.0.0.1의 HTTP 서버를 띄워 두고 포트를 준다. 이 블록 안에서만 이 컴퓨터 안 연결을 연다."""
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with network_guard.allow_loopback():
            yield int(server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


class CountingTransport:
    """흉내 서버로 넘기면서, 로그인이 성공할 때마다 할 일을 끼워 넣을 수 있는 전송."""

    def __init__(self, server: StatusServer) -> None:
        self._inner = InProcessTransport(server)
        self._server = server
        # 참이면 로그인이 성공하자마자 다른 곳에서 같은 계정으로 로그인한다
        self.steal_after_login = False

    def send(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, str] | None = None,
        body: bytes | None = None,
        token: str | None = None,
    ) -> Reply:
        reply = self._inner.send(method, path, query=query, body=body, token=token)
        if self.steal_after_login and path.endswith("/login") and reply.status == 200:
            self._server.login_elsewhere(LOGIN_ID)
        return reply
