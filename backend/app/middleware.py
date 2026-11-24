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
SERVER_ERROR_DETAIL = "서버 오류가 발생했습니다. 잠시 뒤 다시 시도해 주세요."


def install_error_handlers(app: FastAPI) -> None:
    """처리하지 못한 예외의 응답을 고정 문구로 한다(내부 정보·예외 원문을 내보내지 않는다).

    로그에는 예외 클래스 이름과 요청 ID만 남긴다(원문에는 민감 정보가 들어 있을 수 있다).
    """

    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None)
        logger.error("unhandled error: %s request_id=%s", type(exc).__name__, request_id)
        headers = {REQUEST_ID_HEADER: request_id} if request_id else None
        return JSONResponse(
            status_code=500, content={"detail": SERVER_ERROR_DETAIL}, headers=headers
        )

    app.add_exception_handler(Exception, unhandled)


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
