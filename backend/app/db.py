"""DB 엔진 생성과 FastAPI dependency.

엔진을 만들어도 DB에 바로 접속하지 않는다(SQLAlchemy는 첫 쿼리 때 접속한다).
그래서 DB가 꺼져 있어도 애플리케이션 import와 시작은 성공한다.
"""

from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from app.config import get_settings

# DB가 응답하지 않을 때 요청이 오래 멈추지 않도록 접속 대기 시간을 짧게 둔다(초).
CONNECT_TIMEOUT_SECONDS = 3


def create_db_engine(database_url: str) -> Engine:
    return create_engine(
        database_url,
        # 풀에서 꺼낸 연결이 DB 재시작 등으로 끊어져 있으면 사용 전에 감지해 새 연결로 바꾼다.
        pool_pre_ping=True,
        # SQL 로그는 끈다.
        echo=False,
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    )


@lru_cache
def get_engine() -> Engine:
    """FastAPI dependency. 테스트에서는 app.dependency_overrides로 교체한다."""
    return create_db_engine(get_settings().database_url.get_secret_value())


def get_db(engine: Annotated[Engine, Depends(get_engine)]) -> Iterator[Session]:
    """요청마다 ORM 세션 하나. commit은 각 엔드포인트가 명시적으로 한다(미commit 변경은 버려짐)."""
    with Session(engine) as session:
        yield session
