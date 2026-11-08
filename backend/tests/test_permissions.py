"""역할·권한표 테스트 (ADM-01)."""

from collections.abc import Iterator
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.auth_deps import CurrentUser
from app.config import get_settings
from app.db import get_engine
from app.main import create_app
from app.permissions import (
    ADMIN_ROLE,
    MENUS,
    PERMISSIONS,
    ROLES,
    has_permission,
    require_permission,
)
from tests.conftest import TEST_BASE_URL
from tests.helpers import create_user, login_ok

EXPECTED_MENUS = {"DSH", "INB", "QTE", "SHP", "PRC", "ADM", "MST", "HUB", "AGT", "KPI"}
EXPECTED_ROLES = {"admin", "estimator", "production", "logistics", "viewer"}


def test_permission_table_has_exact_menus_and_roles() -> None:
    assert set(MENUS) == EXPECTED_MENUS
    assert len(MENUS) == 10
    assert set(ROLES) == EXPECTED_ROLES
    assert set(PERMISSIONS) == EXPECTED_ROLES
    for role, grants in PERMISSIONS.items():
        assert set(grants) <= EXPECTED_MENUS, role
        assert set(grants.values()) <= {"read", "write"}, role


def test_admin_has_write_on_all_menus_and_only_admin_has_adm() -> None:
    assert all(has_permission(ADMIN_ROLE, m, "write") for m in MENUS)
    for role in EXPECTED_ROLES - {ADMIN_ROLE}:
        assert not has_permission(role, "ADM", "read"), role


def test_write_implies_read_but_read_does_not_imply_write() -> None:
    assert has_permission("estimator", "QTE", "read")
    assert has_permission("estimator", "QTE", "write")
    assert has_permission("viewer", "QTE", "read")
    assert not has_permission("viewer", "QTE", "write")
    assert not has_permission("logistics", "QTE", "read")
    assert not has_permission("unknown-role", "DSH", "read")


def test_require_permission_rejects_unknown_menu() -> None:
    with pytest.raises(ValueError):
        require_permission("XXX", "read")


@pytest.mark.parametrize("role", ["viewer", "estimator", "production", "logistics"])
def test_non_admin_gets_403_on_admin_apis(
    client: TestClient, test_engine: Engine, role: str
) -> None:
    create_user(test_engine, "user1", role=role)
    login_ok(client, "user1")

    for path in ("/admin/users", "/admin/audit-logs", "/admin/roles"):
        assert client.get(path).status_code == 403, path


def test_unauthenticated_gets_401(client: TestClient) -> None:
    assert client.get("/admin/users").status_code == 401
    assert client.get("/auth/me").status_code == 401


def test_me_returns_permissions_of_role(client: TestClient, test_engine: Engine) -> None:
    create_user(test_engine, "viewer1", role="viewer")
    login_ok(client, "viewer1")

    body = client.get("/auth/me").json()

    assert body["permissions"] == PERMISSIONS["viewer"]
    assert "ADM" not in body["permissions"]
    assert body["data_environment"] == get_settings().data_environment


def test_role_change_applies_to_existing_session(client: TestClient, test_engine: Engine) -> None:
    """역할은 세션에 저장하지 않고 매 요청 users에서 읽는다."""
    from tests.helpers import execute

    create_user(test_engine, "user1", role="admin")
    create_user(test_engine, "admin2", role="admin")
    login_ok(client, "user1")
    assert client.get("/admin/users").status_code == 200

    execute(test_engine, "UPDATE users SET role = 'viewer' WHERE login_id = 'user1'")

    assert client.get("/admin/users").status_code == 403


@pytest.fixture
def business_client(test_engine: Engine) -> Iterator[TestClient]:
    """require_permission을 쓰는 가상의 업무 API(QTE 쓰기)를 붙인 앱."""
    app: FastAPI = create_app()

    @app.post("/probe/qte")
    def probe(
        current: Annotated[CurrentUser, Depends(require_permission("QTE", "write"))],
    ) -> dict[str, str]:
        return {"role": current.user.role}

    app.dependency_overrides[get_engine] = lambda: test_engine
    with TestClient(app, base_url=TEST_BASE_URL) as test_client:
        yield test_client


@pytest.mark.parametrize(
    ("role", "expected"),
    [("estimator", 200), ("admin", 200), ("viewer", 403), ("logistics", 403)],
)
def test_require_permission_on_business_api(
    business_client: TestClient, test_engine: Engine, role: str, expected: int
) -> None:
    create_user(test_engine, "user1", role=role)
    login_ok(business_client, "user1")

    response = business_client.post("/probe/qte", headers={"X-CSRF-Protection": "1"})

    assert response.status_code == expected
