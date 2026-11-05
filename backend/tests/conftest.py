"""pytest 공통 설정.

실행 순서(중요):
  1) pytest_configure: 테스트 DB 안전장치 검사 → DATABASE_URL을 TEST_DATABASE_URL로 덮어쓰기
     (테스트 모듈 수집과 app/alembic 모듈 import보다 먼저 실행된다)
  2) 세션 fixture: Alembic Python API로 테스트 DB를 head까지 migration
  3) 각 테스트: dependency override로 테스트 DB 엔진 주입
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

# 주의: app, alembic 모듈은 여기서 import하지 않는다.
# pytest_configure에서 DATABASE_URL을 덮어쓴 뒤 fixture 안에서 import한다.
from tests.safety import UnsafeTestDatabaseError, validate_test_database_url

BACKEND_DIR = Path(__file__).resolve().parents[1]

_validated_test_database_url: str | None = None


def pytest_configure(config: pytest.Config) -> None:
    global _validated_test_database_url
    try:
        url = validate_test_database_url(
            os.environ.get("TEST_DATABASE_URL"), os.environ.get("DATABASE_URL")
        )
    except UnsafeTestDatabaseError as exc:
        pytest.exit(f"테스트 DB 안전장치: {exc}", returncode=4)
    # 어떤 경로로 DATABASE_URL이 쓰이더라도 테스트 DB만 대상이 되도록 덮어쓴다.
    # 설정 객체(get_settings)는 lru_cache로 처음 호출될 때 만들어지므로, 이 시점 이후에 생성된다.
    os.environ["DATABASE_URL"] = url
    _validated_test_database_url = url


@pytest.fixture(scope="session")
def test_database_url() -> str:
    assert _validated_test_database_url is not None
    return _validated_test_database_url


@pytest.fixture(scope="session", autouse=True)
def migrated_test_database(test_database_url: str) -> None:
    from alembic import command
    from alembic.config import Config

    alembic_config = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_config.attributes["database_url"] = test_database_url
    alembic_config.attributes["configure_logger"] = False
    command.upgrade(alembic_config, "head")


@pytest.fixture(scope="session")
def test_engine(test_database_url: str, migrated_test_database: None) -> Iterator[Engine]:
    from app.db import create_db_engine

    engine = create_db_engine(test_database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def client(test_engine: Engine) -> Iterator[TestClient]:
    from app.db import get_engine
    from app.main import app

    app.dependency_overrides[get_engine] = lambda: test_engine
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
