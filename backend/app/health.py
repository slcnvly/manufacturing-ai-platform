"""GET /health: DB에 SELECT 1을 실행해 상태를 알려준다."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import Engine, text

from app.db import get_engine

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/health")
def health(engine: Annotated[Engine, Depends(get_engine)]) -> JSONResponse:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        # 예외 원문(str(exc))에는 호스트, 사용자명 등이 들어 있을 수 있으므로
        # 클래스 이름과 고정 문구만 기록한다. 스택 트레이스도 남기지 않는다.
        logger.error("database health check failed: %s", type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={"status": "error", "database": "unavailable"},
        )
    return JSONResponse(status_code=200, content={"status": "ok", "database": "ok"})
