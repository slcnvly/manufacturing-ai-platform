"""공통 미들웨어: 요청 ID 생성, CSRF 방어(사용자 정의 헤더 + Origin 검사)."""

import logging
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from app.config import Settings

logger = logging.getLogger(__name__)

STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CSRF_HEADER = "X-CSRF-Protection"
REQUEST_ID_HEADER = "X-Request-ID"
CSRF_REJECTED_DETAIL = "요청이 거부되었습니다."

CallNext = Callable[[Request], Awaitable[Response]]


def install_middlewares(app: FastAPI, settings: Settings) -> None:
    allowed_origins = settings.allowed_origin_set

    @app.middleware("http")
    async def csrf_protection(request: Request, call_next: CallNext) -> Response:
        # 로그인을 포함한 모든 상태 변경 요청에 적용한다. CORS는 열지 않는다.
        if request.method in STATE_CHANGING_METHODS:
            if request.headers.get(CSRF_HEADER) != "1":
                logger.warning("csrf rejected: missing header")
                return JSONResponse(status_code=403, content={"detail": CSRF_REJECTED_DETAIL})
            origin = request.headers.get("origin")
            # Origin이 없으면(일부 비브라우저 클라이언트) 헤더 검사만 적용한다.
            if origin is not None and origin not in allowed_origins:
                logger.warning("csrf rejected: origin not allowed")
                return JSONResponse(status_code=403, content={"detail": CSRF_REJECTED_DETAIL})
        return await call_next(request)

    # 나중에 등록한 미들웨어가 바깥쪽에서 실행된다. 요청 ID는 CSRF 거부 응답에도 붙는다.
    @app.middleware("http")
    async def request_id(request: Request, call_next: CallNext) -> Response:
        # 클라이언트가 보낸 X-Request-ID는 무시하고 항상 서버가 생성한다.
        generated = uuid.uuid4().hex
        request.state.request_id = generated
        response = await call_next(request)
        response.headers[REQUEST_ID_HEADER] = generated
        return response
