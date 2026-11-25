"""인증 테스트: 로그인·로그아웃·세션 만료·본인 비밀번호 변경 (ADM-01, ADM-02).

시간 관련 테스트는 실제로 기다리지 않고
DB의 last_seen_at, absolute_expires_at을 과거로 바꿔 검증한다.
"""

import hashlib
import logging
import unicodedata
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.auth import LOGIN_FAILED_DETAIL
from app.auth_deps import SESSION_COOKIE_NAME
from app.config import get_settings
from tests.helpers import (
    CSRF,
    TEST_PASSWORD,
    audit_rows,
    audit_text,
    create_user,
    execute,
    login,
    login_ok,
)

ClientFactory = Callable[[], TestClient]


def _me_with_token(make_client: ClientFactory, token: str) -> int:
    other = make_client()
    other.cookies.set(SESSION_COOKIE_NAME, token)
    status_code: int = other.get("/auth/me").status_code
    return status_code


# --- 로그인 ---


def test_login_success_sets_secure_session_cookie(client: TestClient, test_engine: Engine) -> None:
    create_user(test_engine, "alice", role="estimator")

    response = login(client, "alice")

    assert response.status_code == 200
    body = response.json()
    assert body["login_id"] == "alice"
    assert body["role"] == "estimator"
    assert body["data_kind"] == get_settings().data_kind
    assert "password_hash" not in response.text
    cookie = response.headers["set-cookie"]
    hours = get_settings().session_absolute_timeout_hours
    for part in ("HttpOnly", "SameSite=lax", "Path=/", f"Max-Age={hours * 3600}"):
        assert part in cookie
    assert client.get("/auth/me").status_code == 200
    assert len(audit_rows(test_engine, "auth.login_succeeded")) == 1


def test_wrong_password_and_unknown_id_give_identical_response(
    client: TestClient, test_engine: Engine
) -> None:
    create_user(test_engine, "alice")

    wrong_password = login(client, "alice", "Wrong-Passphrase-000")
    unknown_id = login(client, "nobody", "Wrong-Passphrase-000")

    assert wrong_password.status_code == unknown_id.status_code == 401
    assert wrong_password.json() == unknown_id.json() == {"detail": LOGIN_FAILED_DETAIL}
    assert SESSION_COOKIE_NAME not in client.cookies


def test_inactive_user_login_rejected_with_same_message(
    client: TestClient, test_engine: Engine
) -> None:
    create_user(test_engine, "bob", is_active=False)

    response = login(client, "bob")

    assert response.status_code == 401
    assert response.json() == {"detail": LOGIN_FAILED_DETAIL}
    [row] = audit_rows(test_engine, "auth.login_failed")
    assert row["after"] == {"reason": "inactive_user"}


def test_login_failure_audit_has_no_input_password_or_unknown_id(
    client: TestClient, test_engine: Engine
) -> None:
    create_user(test_engine, "alice")

    login(client, "alice", "Typed-Wrong-Secret-123")
    login(client, "Misplaced-Secret-Value-456", "Typed-Wrong-Secret-789")

    rows = audit_rows(test_engine, "auth.login_failed")
    assert [r["after"]["reason"] for r in rows] == ["invalid_password", "unknown_login_id"]
    assert rows[1]["target_id"] is None
    dumped = audit_text(test_engine)
    for forbidden in ("Typed-Wrong-Secret", "Misplaced-Secret-Value", "argon2"):
        assert forbidden not in dumped


def test_validation_error_does_not_echo_password(client: TestClient) -> None:
    response = client.post("/auth/login", json={"password": "Echo-Me-Secret-999"}, headers=CSRF)

    assert response.status_code == 422
    assert "Echo-Me-Secret-999" not in response.text


def test_login_revokes_session_sent_with_request(client: TestClient, test_engine: Engine) -> None:
    create_user(test_engine, "alice")
    first = login_ok(client, "alice")

    second = login_ok(client, "alice")

    assert first != second
    with test_engine.connect() as connection:
        revoked = connection.execute(
            text("SELECT revoked_at IS NOT NULL FROM sessions WHERE token_hash = :h"),
            {"h": hashlib.sha256(first.encode()).hexdigest()},
        ).scalar_one()
    assert revoked


# --- 세션 저장과 만료 ---


def test_raw_token_is_not_stored_in_database(client: TestClient, test_engine: Engine) -> None:
    create_user(test_engine, "alice")
    token = login_ok(client, "alice")

    with test_engine.connect() as connection:
        rows = connection.execute(text("SELECT s::text, token_hash FROM sessions s")).all()
    assert len(rows) == 1
    assert token not in rows[0][0]
    assert rows[0][1] == hashlib.sha256(token.encode()).hexdigest()


def test_logout_then_token_reuse_rejected(
    client: TestClient, make_client: ClientFactory, test_engine: Engine
) -> None:
    create_user(test_engine, "alice")
    token = login_ok(client, "alice")

    assert client.post("/auth/logout", headers=CSRF).status_code == 204

    assert _me_with_token(make_client, token) == 401
    assert len(audit_rows(test_engine, "auth.logout")) == 1


def test_idle_timeout_expires_session(client: TestClient, test_engine: Engine) -> None:
    create_user(test_engine, "alice")
    login_ok(client, "alice")
    idle = get_settings().session_idle_timeout_minutes

    execute(
        test_engine, f"UPDATE sessions SET last_seen_at = now() - interval '{idle - 1} minutes'"
    )
    assert client.get("/auth/me").status_code == 200

    execute(
        test_engine, f"UPDATE sessions SET last_seen_at = now() - interval '{idle + 1} minutes'"
    )
    assert client.get("/auth/me").status_code == 401


def test_absolute_timeout_expires_even_when_active(client: TestClient, test_engine: Engine) -> None:
    create_user(test_engine, "alice")
    login_ok(client, "alice")

    # 방금 활동했더라도(last_seen_at = now) 절대 만료가 지나면 거부된다.
    execute(
        test_engine,
        "UPDATE sessions SET last_seen_at = now(),"
        " absolute_expires_at = now() - interval '1 second'",
    )
    assert client.get("/auth/me").status_code == 401


def test_absolute_expiry_is_login_time_plus_setting(
    client: TestClient, test_engine: Engine
) -> None:
    create_user(test_engine, "alice")
    login_ok(client, "alice")
    hours = get_settings().session_absolute_timeout_hours

    with test_engine.connect() as connection:
        diff_hours = connection.execute(
            text("SELECT EXTRACT(EPOCH FROM absolute_expires_at - created_at) / 3600 FROM sessions")
        ).scalar_one()
    assert float(diff_hours) == hours


def test_last_seen_updated_only_after_one_minute(client: TestClient, test_engine: Engine) -> None:
    create_user(test_engine, "alice")
    login_ok(client, "alice")

    def last_seen_age_seconds() -> float:
        with test_engine.connect() as connection:
            return float(
                connection.execute(
                    text("SELECT EXTRACT(EPOCH FROM now() - last_seen_at) FROM sessions")
                ).scalar_one()
            )

    execute(test_engine, "UPDATE sessions SET last_seen_at = now() - interval '30 seconds'")
    client.get("/auth/me")
    assert last_seen_age_seconds() >= 30

    execute(test_engine, "UPDATE sessions SET last_seen_at = now() - interval '2 minutes'")
    client.get("/auth/me")
    assert last_seen_age_seconds() < 10


# --- 비밀번호 변경 필요 상태 ---


def test_must_change_password_blocks_other_apis(client: TestClient, test_engine: Engine) -> None:
    create_user(test_engine, "admin1", role="admin", must_change_password=True)
    login_ok(client, "admin1")

    me = client.get("/auth/me")
    assert me.status_code == 200
    assert me.json()["must_change_password"] is True

    blocked = client.get("/admin/users")
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "password_change_required"

    changed = client.post(
        "/auth/password",
        json={"current_password": TEST_PASSWORD, "new_password": "Brand-New-Passphrase-01"},
        headers=CSRF,
    )
    assert changed.status_code == 204
    assert client.get("/admin/users").status_code == 200
    assert client.post("/auth/logout", headers=CSRF).status_code == 204


# --- 본인 비밀번호 변경 ---


def test_change_password_rejects_wrong_current_password(
    client: TestClient, test_engine: Engine
) -> None:
    create_user(test_engine, "alice")
    login_ok(client, "alice")

    response = client.post(
        "/auth/password",
        json={"current_password": "Not-The-Current-001", "new_password": "Brand-New-Passphrase-01"},
        headers=CSRF,
    )

    assert response.status_code == 400
    assert login(client, "alice").status_code == 200  # 기존 비밀번호 그대로


def test_change_password_revokes_other_sessions_keeps_current(
    make_client: ClientFactory, test_engine: Engine
) -> None:
    create_user(test_engine, "alice", must_change_password=True)
    current, other = make_client(), make_client()
    login_ok(current, "alice")
    login_ok(other, "alice")

    response = current.post(
        "/auth/password",
        json={"current_password": TEST_PASSWORD, "new_password": "Brand-New-Passphrase-01"},
        headers=CSRF,
    )

    assert response.status_code == 204
    assert current.get("/auth/me").status_code == 200
    assert current.get("/auth/me").json()["must_change_password"] is False
    assert other.get("/auth/me").status_code == 401
    [row] = audit_rows(test_engine, "auth.password_changed")
    assert row["before"]["must_change_password"] is True
    assert row["after"]["must_change_password"] is False
    assert "argon2" not in audit_text(test_engine)
    assert login(make_client(), "alice", "Brand-New-Passphrase-01").status_code == 200


@pytest.mark.parametrize(
    ("length", "expected"),
    # 최소 10자(2026-11-25 사용자 결정, 그전에는 15자), 최대 128자
    [(9, 400), (10, 204), (128, 204), (129, 400)],
)
def test_password_length_policy(
    client: TestClient, test_engine: Engine, length: int, expected: int
) -> None:
    create_user(test_engine, "alice")
    login_ok(client, "alice")

    response = client.post(
        "/auth/password",
        json={"current_password": TEST_PASSWORD, "new_password": "a" * length},
        headers=CSRF,
    )

    assert response.status_code == expected


# --- NFKC 정규화 ---

HANGUL_PASSWORD = "가나다라마바사아자차카타파하한글"  # 15음절


def test_hangul_password_nfc_and_nfd_are_same(
    make_client: ClientFactory, test_engine: Engine
) -> None:
    nfc = unicodedata.normalize("NFC", HANGUL_PASSWORD)
    nfd = unicodedata.normalize("NFD", HANGUL_PASSWORD)
    assert nfc != nfd

    create_user(test_engine, "alice", password=nfc)
    assert login(make_client(), "alice", nfd).status_code == 200

    # 조합형으로 바꾼 비밀번호를 완성형으로 로그인
    client = make_client()
    login_ok(client, "alice", nfc)
    changed = client.post(
        "/auth/password",
        json={"current_password": nfd, "new_password": nfd + "끝"},
        headers=CSRF,
    )
    assert changed.status_code == 204
    assert login(make_client(), "alice", nfc + "끝").status_code == 200


def test_length_is_counted_after_normalization(client: TestClient, test_engine: Engine) -> None:
    create_user(test_engine, "alice")
    login_ok(client, "alice")
    # 조합형 14음절은 코드포인트가 28개 이상이지만 정규화하면 14자이므로 거부된다.
    # 조합형으로는 10자를 넘지만 정규화하면 9자다(최소 10자에 못 미친다)
    nfd_14 = unicodedata.normalize("NFD", HANGUL_PASSWORD[:9])
    assert len(nfd_14) > 10

    response = client.post(
        "/auth/password",
        json={"current_password": TEST_PASSWORD, "new_password": nfd_14},
        headers=CSRF,
    )

    assert response.status_code == 400


# --- 로그에 비밀값이 남지 않음 ---


def test_password_and_token_not_in_logs(
    client: TestClient, test_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    create_user(test_engine, "alice")

    login(client, "alice", "Wrong-Log-Secret-777")
    token = login_ok(client, "alice")
    client.post(
        "/auth/password",
        json={"current_password": TEST_PASSWORD, "new_password": "Logged-New-Secret-888"},
        headers=CSRF,
    )
    client.post("/auth/logout", headers=CSRF)

    for forbidden in (
        TEST_PASSWORD,
        "Wrong-Log-Secret-777",
        "Logged-New-Secret-888",
        token,
        hashlib.sha256(token.encode()).hexdigest(),
        "argon2",
    ):
        assert forbidden not in caplog.text


# --- 로그인 화면의 환경 표시 ---


def test_adm04_environment_is_public_and_comes_from_company_profile(client: TestClient) -> None:
    """로그인 전에도 회사 표시 이름과 데이터 종류를 받는다. 이름은 회사 프로필 값이다 (ADM-04)."""
    from app.company import installed_companies, load_profile
    from tests.order_helpers import override_settings

    names = set()
    for company in installed_companies():
        with override_settings(company=company, data_kind="synthetic"):
            response = client.get("/auth/environment")
        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"company_name", "data_kind"}
        expected_name = load_profile(company).display_name
        assert body == {"company_name": expected_name, "data_kind": "synthetic"}
        names.add(body["company_name"])
    assert len(names) == len(installed_companies()) >= 2


def test_adm04_environment_changes_nothing_and_me_still_needs_login(client: TestClient) -> None:
    """공개 경로는 환경 표시뿐이다. 로그인 없이 내 정보는 여전히 401 (ADM-04)."""
    assert client.get("/auth/environment").status_code == 200
    assert client.get("/auth/me").status_code == 401
    assert client.post("/auth/environment", headers=CSRF).status_code == 405


def test_adm04_environment_schema_has_only_two_values() -> None:
    """공개 승인 범위(사용자 2026-11-22)는 회사 이름·데이터 종류 두 값뿐이다 (ADM-04)."""
    from app.auth import EnvironmentResponse
    from app.main import app

    assert set(EnvironmentResponse.model_fields) == {"company_name", "data_kind"}
    schema = app.openapi()["paths"]["/auth/environment"]
    assert set(schema) == {"get"}
    assert schema["get"].get("parameters", []) == []
