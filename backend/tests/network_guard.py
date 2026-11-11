"""테스트 중 외부 네트워크 접속 차단 (AGT-01).

테스트와 CI는 OpenAI를 네트워크로 부르지 않는다. HTTP 라이브러리 mocking이 아니라 Python
socket 수준에서 막는다(OpenAI SDK의 HTTP 계층은 httpx2라 httpx용 mocking이 적용되지 않을 수 있다).

- 이름 조회(getaddrinfo)는 테스트 DB 호스트와 localhost만 허용한다.
- TCP/UDP 연결(connect)은 모두 막는다. Unix 소켓만 허용한다.
- 테스트 DB 연결은 psycopg의 libpq(C 라이브러리)가 하므로 Python socket 차단의 영향을 받지 않는다.
"""

import socket
from collections.abc import Callable, Iterable
from typing import Any


class NetworkBlockedError(OSError):
    """테스트 중 외부 네트워크 접속 시도."""


# 차단한 시도 횟수(차단 장치가 실제로 동작했는지 테스트가 확인한다)
blocked_attempts: list[str] = []

_installed = False


def install(allowed_hosts: Iterable[str]) -> None:
    global _installed
    if _installed:
        return
    allowed = {h for h in allowed_hosts if h} | {"localhost", "127.0.0.1", "::1"}
    original_getaddrinfo: Callable[..., Any] = socket.getaddrinfo
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex

    def guarded_getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        name = host.decode() if isinstance(host, bytes) else host
        if name is not None and name not in allowed:
            blocked_attempts.append(f"getaddrinfo:{name}")
            raise NetworkBlockedError(f"테스트 중 외부 이름 조회 차단: {name}")
        return original_getaddrinfo(host, *args, **kwargs)

    def _check(sock: socket.socket, address: Any) -> None:
        if sock.family == socket.AF_UNIX:
            return
        blocked_attempts.append(f"connect:{address!r}")
        raise NetworkBlockedError(f"테스트 중 네트워크 연결 차단: {address!r}")

    def guarded_connect(self: socket.socket, address: Any) -> None:
        _check(self, address)
        original_connect(self, address)

    def guarded_connect_ex(self: socket.socket, address: Any) -> int:
        _check(self, address)
        return original_connect_ex(self, address)

    socket.getaddrinfo = guarded_getaddrinfo
    socket.socket.connect = guarded_connect  # type: ignore[method-assign,assignment]
    socket.socket.connect_ex = guarded_connect_ex  # type: ignore[method-assign,assignment]
    _installed = True
