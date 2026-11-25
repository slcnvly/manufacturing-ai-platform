"""사용자 관리 API 테스트 (ADM-01) + 감사 로그 기록 (ADM-02)."""

import unicodedata
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.admin_users import SELF_PROTECTION_DETAIL
from app.audit import USER_SNAPSHOT_FIELDS
from tests.helpers import CSRF, TEST_PASSWORD, audit_rows, audit_text, create_user, login, login_ok

ClientFactory = Callable[[], TestClient]
NEW_USER = {
    "login_id": "carol",
    "display_name": "캐롤",
    "role": "production",
    "password": "Initial-Temp-Passphrase-1",
}


@pytest.fixture
def admin(client: TestClient, test_engine: Engine) -> TestClient:
    create_user(test_engine, "admin1", role="admin")
    login_ok(client, "admin1")
    return client


def _active_admin_count(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(
            connection.execute(
                text("SELECT count(*) FROM users WHERE role = 'admin' AND is_active")
            ).scalar_one()
        )


# --- 생성 ---


def test_create_user_records_audit_without_password(admin: TestClient, test_engine: Engine) -> None:
    response = admin.post("/admin/users", json=NEW_USER, headers=CSRF)

    assert response.status_code == 201
    body = response.json()
    assert body["login_id"] == "carol"
    assert body["must_change_password"] is True
    assert "password_hash" not in body
    assert "password" not in body
    [row] = audit_rows(test_engine, "user.created")
    assert row["actor_user_id"] == 1
    assert row["target_id"] == str(body["id"])
    assert row["before"] is None
    assert set(row["after"]) == set(USER_SNAPSHOT_FIELDS)
    dumped = audit_text(test_engine)
    assert "password_hash" not in dumped
    assert "argon2" not in dumped
    assert NEW_USER["password"] not in dumped


def test_created_user_must_change_password_on_first_login(
    admin: TestClient, make_client: ClientFactory, test_engine: Engine
) -> None:
    admin.post("/admin/users", json=NEW_USER, headers=CSRF)
    carol = make_client()

    login_ok(carol, "carol", NEW_USER["password"])

    assert carol.get("/auth/me").json()["must_change_password"] is True


def test_create_user_rejects_duplicate_unknown_role_short_password_bad_id(
    admin: TestClient,
) -> None:
    assert admin.post("/admin/users", json=NEW_USER, headers=CSRF).status_code == 201
    assert admin.post("/admin/users", json=NEW_USER, headers=CSRF).status_code == 409
    assert (
        admin.post(
            "/admin/users", json={**NEW_USER, "login_id": "dave", "role": "boss"}, headers=CSRF
        ).status_code
        == 400
    )
    assert (
        admin.post(
            "/admin/users",
            json={**NEW_USER, "login_id": "dave", "password": "x" * 9},
            headers=CSRF,
        ).status_code
        == 400
    )
    assert (
        admin.post(
            "/admin/users", json={**NEW_USER, "login_id": "Bad Id!"}, headers=CSRF
        ).status_code
        == 422
    )


def test_list_users_has_no_password_hash(admin: TestClient) -> None:
    response = admin.get("/admin/users")

    assert response.status_code == 200
    assert [u["login_id"] for u in response.json()] == ["admin1"]
    assert "password_hash" not in response.text
    assert "argon2" not in response.text


def test_list_roles(admin: TestClient) -> None:
    codes = [r["code"] for r in admin.get("/admin/roles").json()]
    assert codes == ["admin", "estimator", "production", "logistics", "viewer"]


# --- 수정 ---


def test_role_change_is_audited(admin: TestClient, test_engine: Engine) -> None:
    user_id = create_user(test_engine, "bob", role="viewer")

    response = admin.patch(f"/admin/users/{user_id}", json={"role": "logistics"}, headers=CSRF)

    assert response.status_code == 200
    assert response.json()["role"] == "logistics"
    [row] = audit_rows(test_engine, "user.role_changed")
    assert row["before"]["role"] == "viewer"
    assert row["after"]["role"] == "logistics"


def test_display_name_change_is_audited_as_update(admin: TestClient, test_engine: Engine) -> None:
    user_id = create_user(test_engine, "bob")

    admin.patch(f"/admin/users/{user_id}", json={"display_name": "  밥  "}, headers=CSRF)

    [row] = audit_rows(test_engine, "user.updated")
    assert row["after"]["display_name"] == "밥"


def test_patch_rejects_explicit_null_and_unknown_user(admin: TestClient) -> None:
    assert admin.patch("/admin/users/1", json={"role": None}, headers=CSRF).status_code == 422
    assert admin.patch("/admin/users/999", json={"role": "viewer"}, headers=CSRF).status_code == 404


def test_deactivation_rejects_existing_session_immediately(
    admin: TestClient, make_client: ClientFactory, test_engine: Engine
) -> None:
    user_id = create_user(test_engine, "bob")
    bob = make_client()
    login_ok(bob, "bob")
    assert bob.get("/auth/me").status_code == 200

    response = admin.patch(f"/admin/users/{user_id}", json={"is_active": False}, headers=CSRF)

    assert response.status_code == 200
    assert bob.get("/auth/me").status_code == 401
    assert login(make_client(), "bob").status_code == 401
    [row] = audit_rows(test_engine, "user.deactivated")
    assert row["before"]["is_active"] is True
    assert row["after"]["is_active"] is False


def test_self_deactivation_and_self_demotion_rejected(
    admin: TestClient, test_engine: Engine
) -> None:
    for change in ({"is_active": False}, {"role": "viewer"}):
        response = admin.patch("/admin/users/1", json=change, headers=CSRF)
        assert response.status_code == 400
        assert response.json() == {"detail": SELF_PROTECTION_DETAIL}
    assert _active_admin_count(test_engine) == 1
    assert audit_rows(test_engine, "user.deactivated") == []
    assert audit_rows(test_engine, "user.role_changed") == []


def test_last_active_admin_cannot_be_removed(admin: TestClient, test_engine: Engine) -> None:
    """유일한 활성 admin은 자기 자신이므로 비활성화·강등 모두 거부되고 admin 1명이 유지된다."""
    assert _active_admin_count(test_engine) == 1
    assert admin.patch("/admin/users/1", json={"is_active": False}, headers=CSRF).status_code == 400
    assert admin.patch("/admin/users/1", json={"role": "viewer"}, headers=CSRF).status_code == 400
    assert _active_admin_count(test_engine) == 1


def test_other_admin_can_be_demoted_while_one_remains(
    admin: TestClient, test_engine: Engine
) -> None:
    other_id = create_user(test_engine, "admin2", role="admin")

    response = admin.patch(f"/admin/users/{other_id}", json={"role": "viewer"}, headers=CSRF)

    assert response.status_code == 200
    assert _active_admin_count(test_engine) == 1


# --- 관리자 비밀번호 재설정 ---


def test_admin_reset_password_revokes_sessions_and_requires_change(
    admin: TestClient, make_client: ClientFactory, test_engine: Engine
) -> None:
    target_id = create_user(test_engine, "admin2", role="admin")
    target = make_client()
    login_ok(target, "admin2")

    response = admin.post(
        f"/admin/users/{target_id}/reset-password",
        json={"new_password": "Temporary-Reset-Pass-01"},
        headers=CSRF,
    )

    assert response.status_code == 204
    assert target.get("/auth/me").status_code == 401
    assert login(make_client(), "admin2", TEST_PASSWORD).status_code == 401

    relogged = make_client()
    login_ok(relogged, "admin2", "Temporary-Reset-Pass-01")
    blocked = relogged.get("/admin/users")
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "password_change_required"

    [row] = audit_rows(test_engine, "user.password_reset")
    assert row["after"]["must_change_password"] is True
    dumped = audit_text(test_engine)
    assert "Temporary-Reset-Pass-01" not in dumped
    assert "argon2" not in dumped


def test_admin_cannot_reset_own_password_or_use_short_password(
    admin: TestClient, test_engine: Engine
) -> None:
    target_id = create_user(test_engine, "bob")

    own = admin.post(
        "/admin/users/1/reset-password",
        json={"new_password": "Temporary-Reset-Pass-01"},
        headers=CSRF,
    )
    short = admin.post(
        f"/admin/users/{target_id}/reset-password", json={"new_password": "x" * 9}, headers=CSRF
    )

    assert own.status_code == 400
    assert short.status_code == 400
    assert audit_rows(test_engine, "user.password_reset") == []


# --- NFKC 정규화: 관리자 생성·재설정 ---

HANGUL_PASSWORD = "가나다라마바사아자차카타파하한글"  # 15음절


def test_hangul_password_admin_create_and_reset_nfc_nfd(
    admin: TestClient, make_client: ClientFactory, test_engine: Engine
) -> None:
    nfc = unicodedata.normalize("NFC", HANGUL_PASSWORD)
    nfd = unicodedata.normalize("NFD", HANGUL_PASSWORD)

    # 생성: 조합형으로 설정 → 완성형으로 로그인
    created = admin.post("/admin/users", json={**NEW_USER, "password": nfd}, headers=CSRF)
    assert created.status_code == 201
    assert login(make_client(), "carol", nfc).status_code == 200

    # 재설정: 완성형으로 설정 → 조합형으로 로그인
    reset = admin.post(
        f"/admin/users/{created.json()['id']}/reset-password",
        json={"new_password": nfc + "끝"},
        headers=CSRF,
    )
    assert reset.status_code == 204
    assert (
        login(make_client(), "carol", unicodedata.normalize("NFD", nfc + "끝")).status_code == 200
    )


def test_admin_create_counts_length_after_normalization(admin: TestClient) -> None:
    # 조합형으로는 10자를 넘지만 정규화하면 9자다(최소 10자에 못 미친다)
    nfd_14 = unicodedata.normalize("NFD", HANGUL_PASSWORD[:9])
    assert len(nfd_14) > 10

    response = admin.post("/admin/users", json={**NEW_USER, "password": nfd_14}, headers=CSRF)

    assert response.status_code == 400
