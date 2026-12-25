"""가상 데이터 생성기가 화면과 같은 API를 부를 때 쓰는 공통 도구(회사와 무관).

- Caller: API를 부르는 것(실행 때는 Api, 테스트에서는 TestClient를 감싼 것).
- Api: 쿠키 세션으로 백엔드를 부르는 작은 클라이언트(표준 라이브러리만 쓴다).
- wait_for_job / process_queued_jobs: 올린 도면의 처리를 기다리거나 이 프로세스에서 바로 처리한다.
"""

import json
import os
import ssl
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any, Protocol
from urllib.parse import urlsplit

from sqlalchemy import Engine


class FlowError(Exception):
    """사용자에게 보여 줄 고정 문구(응답 본문·비밀번호를 넣지 않는다)."""


JOB_WAIT_SECONDS = 120.0
JOB_POLL_SECONDS = 1.0


class Caller(Protocol):
    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        files: dict[str, tuple[str, bytes, str]] | None = None,
        fields: dict[str, str] | None = None,
        allow: tuple[int, ...] = (),
    ) -> tuple[int, Any]: ...


class Api:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        # 배포용 구성의 세션 쿠키는 HTTPS 전용이다. 같은 컨테이너 안의 주소(루프백)로 부를 때만
        # http에서도 돌려보낸다(그 밖의 http 주소로는 보내지 않는다).
        loopback = urlsplit(self.base_url).hostname in ("127.0.0.1", "localhost", "::1")
        policy = DefaultCookiePolicy(
            secure_protocols=("http", "https", "wss") if loopback else ("https", "wss")
        )
        handlers: list[urllib.request.BaseHandler] = [
            urllib.request.HTTPCookieProcessor(CookieJar(policy))
        ]
        # 배포용 구성에서는 세션 쿠키가 HTTPS 전용이다. 자체 서명 인증서는 그 인증 기관 파일
        # (FLOW_CA_FILE)을 믿게 한다(검증을 끄지 않는다).
        ca_file = os.environ.get("FLOW_CA_FILE", "")
        if ca_file:
            context = ssl.create_default_context(cafile=ca_file)
            handlers.append(urllib.request.HTTPSHandler(context=context))
        self.opener = urllib.request.build_opener(*handlers)

    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        files: dict[str, tuple[str, bytes, str]] | None = None,
        fields: dict[str, str] | None = None,
        allow: tuple[int, ...] = (),
    ) -> tuple[int, Any]:
        headers = {"Accept": "application/json", "X-CSRF-Protection": "1"}
        data: bytes | None = None
        if files is not None:
            boundary = uuid.uuid4().hex
            parts: list[bytes] = []
            for name, value in (fields or {}).items():
                parts.append(
                    f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
                    f"{value}\r\n".encode()
                )
            for name, (file_name, content, mime) in files.items():
                parts.append(
                    f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
                    f'filename="{file_name}"\r\nContent-Type: {mime}\r\n\r\n'.encode()
                    + content
                    + b"\r\n"
                )
            parts.append(f"--{boundary}--\r\n".encode())
            data = b"".join(parts)
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(  # noqa: S310 (주소는 설정값의 http(s) 백엔드)
            self.base_url + path, data=data, headers=headers, method=method
        )
        try:
            with self.opener.open(request, timeout=120) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            if exc.code in allow:
                return exc.code, None
            raise FlowError(f"{method} {path} 가 {exc.code}로 실패했습니다.") from None


def wait_for_job(
    api: Caller,
    file_id: int,
    *,
    timeout: float = JOB_WAIT_SECONDS,
    poll: float = JOB_POLL_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> Any:
    """도면 처리가 끝난 상태(성공·실패)가 될 때까지 기다렸다가 도면 상세를 돌려준다."""
    waited = 0.0
    while True:
        _, detail = api.call("GET", f"/qte/cad-files/{file_id}")
        if detail["job_status"] not in ("queued", "running") or waited >= timeout:
            return detail
        sleep(poll)
        waited += poll


def process_queued_jobs(engine: Engine, settings: Any = None) -> None:
    """대기 중인 도면 처리 작업을 이 프로세스에서 바로 처리한다(worker가 먼저 집으면 그쪽이).

    settings를 주지 않으면 이 실행 환경의 설정을 쓴다.
    도면 처리기가 떠 있다고 알려 주면(CAD_WORKER_RUNNING=1, scripts/demo_reset.sh) 처리기에 맡긴다:
    글꼴이 처리기에만 있어 여기서 처리하면 미리보기의 한글이 네모로 그려진다.
    """
    if os.environ.get("CAD_WORKER_RUNNING") == "1":
        return

    from app.cad_processing import process_job
    from app.cad_worker import claim_next_job
    from app.config import get_settings

    while (job_id := claim_next_job(engine, "quote-flow")) is not None:
        process_job(engine, settings or get_settings(), job_id)
