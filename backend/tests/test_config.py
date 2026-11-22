"""설정 코드 기본값 테스트 (ADM-01).

개발·테스트 컨테이너는 .env.example 값(API_DOCS_ENABLED=true,
SESSION_COOKIE_SECURE=false)을 받으므로, 환경변수를 지운 상태에서
코드 기본값이 안전한 쪽(문서 비공개, Secure 쿠키)인지 따로 확인한다.
"""

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app, public_paths

DOCS_PATHS = ("/docs", "/redoc", "/openapi.json")


@pytest.fixture
def default_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    for name in ("API_DOCS_ENABLED", "SESSION_COOKIE_SECURE"):
        monkeypatch.delenv(name, raising=False)
    return Settings()


def test_code_defaults_are_safe(default_settings: Settings) -> None:
    assert default_settings.api_docs_enabled is False
    assert default_settings.session_cookie_secure is True


def test_docs_are_404_and_not_public_with_code_default(default_settings: Settings) -> None:
    assert public_paths(default_settings) == {"/health", "/auth/login", "/auth/environment"}
    with TestClient(create_app(default_settings)) as client:
        for path in DOCS_PATHS:
            assert client.get(path).status_code == 404, path


def test_env_value_true_enables_docs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_DOCS_ENABLED", "true")
    settings = Settings()
    assert settings.api_docs_enabled is True
    with TestClient(create_app(settings)) as client:
        for path in DOCS_PATHS:
            assert client.get(path).status_code == 200, path
