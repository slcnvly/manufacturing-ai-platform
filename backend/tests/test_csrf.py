"""CSRF 방어 테스트: X-CSRF-Protection 헤더 + Origin 검사 (ADM-01)."""

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.config import get_settings
from tests.helpers import CSRF, create_user, login_ok

LOGIN_BODY = {"login_id": "nobody", "password": "Whatever-Passphrase-1"}


def _allowed_origin() -> str:
    return sorted(get_settings().allowed_origin_set)[0]


def test_post_without_header_rejected(client: TestClient) -> None:
    response = client.post("/auth/login", json=LOGIN_BODY)

    assert response.status_code == 403


def test_post_with_wrong_header_value_rejected(client: TestClient) -> None:
    response = client.post("/auth/login", json=LOGIN_BODY, headers={"X-CSRF-Protection": "0"})

    assert response.status_code == 403


def test_origin_mismatch_rejected(client: TestClient) -> None:
    response = client.post(
        "/auth/login", json=LOGIN_BODY, headers={**CSRF, "Origin": "http://evil.example"}
    )

    assert response.status_code == 403


def test_allowed_origin_with_header_passes(client: TestClient) -> None:
    response = client.post(
        "/auth/login", json=LOGIN_BODY, headers={**CSRF, "Origin": _allowed_origin()}
    )

    # CSRF 검사를 통과해 로그인 처리까지 갔다(없는 아이디라 401).
    assert response.status_code == 401


def test_no_origin_with_header_passes(client: TestClient) -> None:
    response = client.post("/auth/login", json=LOGIN_BODY, headers=CSRF)

    assert response.status_code == 401


def test_get_does_not_require_header(client: TestClient) -> None:
    assert client.get("/health").status_code == 200


def test_patch_and_logout_without_header_rejected(client: TestClient, test_engine: Engine) -> None:
    user_id = create_user(test_engine, "admin1", role="admin")
    login_ok(client, "admin1")

    assert client.patch(f"/admin/users/{user_id}", json={"display_name": "x"}).status_code == 403
    assert client.post("/auth/logout").status_code == 403
    # 거부된 요청은 아무것도 바꾸지 않았다.
    assert client.get("/auth/me").status_code == 200
