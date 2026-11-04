"""GET /health 테스트 (실제 PostgreSQL 사용)."""

import logging
import socket
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, make_url, text

from app.db import create_db_engine, get_engine
from app.main import app

# 실패 경로 테스트용 접속 정보. 실제로 접속할 수 없는 주소이며 비밀값이 아니다.
UNREACHABLE_USER = "probeuser"
UNREACHABLE_PASSWORD = "Unreachable9Pw4Test"
UNREACHABLE_HOST = "127.0.0.1"


@pytest.fixture
def unreachable_port() -> int:
    """127.0.0.1에서 아무도 쓰지 않는 포트 번호를 하나 얻는다."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
    return port


@pytest.fixture
def unreachable_url(unreachable_port: int) -> str:
    return (
        f"postgresql+psycopg://{UNREACHABLE_USER}:{UNREACHABLE_PASSWORD}"
        f"@{UNREACHABLE_HOST}:{unreachable_port}/unreachable_test"
    )


@pytest.fixture
def unreachable_client(unreachable_url: str) -> Iterator[TestClient]:
    """사용하지 않는 포트를 가리키는 '실제' 엔진을 주입한다(mock이 아니라 실제 연결 실패)."""
    engine = create_db_engine(unreachable_url)
    app.dependency_overrides[get_engine] = lambda: engine
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def test_health_ok(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_health_returns_503_when_database_unreachable(unreachable_client: TestClient) -> None:
    response = unreachable_client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "unavailable"}


def test_health_failure_body_has_no_sensitive_info(
    unreachable_client: TestClient, unreachable_port: int
) -> None:
    body = unreachable_client.get("/health").text

    for forbidden in (
        UNREACHABLE_PASSWORD,
        UNREACHABLE_USER,
        UNREACHABLE_HOST,
        str(unreachable_port),
        "Traceback",
    ):
        assert forbidden not in body


def test_health_failure_log_has_no_password_or_url(
    unreachable_client: TestClient, unreachable_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)

    unreachable_client.get("/health")

    assert "database health check failed: OperationalError" in caplog.text
    assert UNREACHABLE_PASSWORD not in caplog.text
    assert unreachable_url not in caplog.text
    assert "Traceback" not in caplog.text


def test_connected_database_is_test_database(test_database_url: str, test_engine: Engine) -> None:
    expected_name = make_url(test_database_url).database
    assert expected_name is not None and expected_name.endswith("_test")

    # 테스트가 사용하는 엔진
    with test_engine.connect() as connection:
        assert connection.execute(text("SELECT current_database()")).scalar_one() == expected_name

    # override 없이 애플리케이션 설정(DATABASE_URL)으로 만든 엔진도 테스트 DB를 가리켜야 한다.
    app_engine = get_engine()
    with app_engine.connect() as connection:
        assert connection.execute(text("SELECT current_database()")).scalar_one() == expected_name
