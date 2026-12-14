"""감사 로그 테스트 (ADM-02): 조회 API, 공통 기록 함수, 요청 ID."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit, strip_sensitive
from app.main import app
from tests.helpers import CSRF, audit_rows, create_user, execute, login, login_ok


@pytest.fixture
def admin(client: TestClient, test_engine: Engine) -> TestClient:
    create_user(test_engine, "admin1", role="admin")
    create_user(test_engine, "bob")
    login_ok(client, "admin1")
    return client


def test_list_filters_and_pagination(admin: TestClient, test_engine: Engine) -> None:
    login(admin, "bob", "Wrong-Passphrase-000")
    new_user = {
        "login_id": "carol",
        "display_name": "캐롤",
        "role": "viewer",
        "password": "Initial-Temp-Passphrase-1",
    }
    admin.post("/admin/users", json=new_user, headers=CSRF)
    # 기록 시각을 여기서 정한다(일어난 순서대로 하루씩 늦다). 요청 사이에 컴퓨터 시계가
    # 뒤로 보정되어도 "최신 먼저" 순서가 달라지지 않는다.
    in_order = ("auth.login_succeeded", "auth.login_failed", "user.created")
    for day, action in enumerate(in_order, start=1):
        execute(
            test_engine,
            "UPDATE audit_logs SET occurred_at = :at WHERE action = :action",
            at=f"2026-01-0{day}T00:00:00+00",
            action=action,
        )

    everything = admin.get("/admin/audit-logs").json()
    assert everything["total"] == 3
    newest_first = ["user.created", "auth.login_failed", "auth.login_succeeded"]
    assert [i["action"] for i in everything["items"]] == newest_first
    assert everything["items"][0]["actor_login_id"] == "admin1"

    by_action = admin.get("/admin/audit-logs", params={"action": "user.created"}).json()
    assert [i["action"] for i in by_action["items"]] == ["user.created"]

    by_actor = admin.get("/admin/audit-logs", params={"actor_user_id": 1}).json()
    assert by_actor["total"] == 2

    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert admin.get("/admin/audit-logs", params={"from": future}).json()["total"] == 0
    assert admin.get("/admin/audit-logs", params={"to": future}).json()["total"] == 3

    page = admin.get("/admin/audit-logs", params={"page": 2, "page_size": 1}).json()
    assert page["total"] == 3
    assert [i["action"] for i in page["items"]] == ["auth.login_failed"]


def test_invalid_query_rejected(admin: TestClient) -> None:
    assert admin.get("/admin/audit-logs", params={"page_size": 101}).status_code == 422
    assert admin.get("/admin/audit-logs", params={"page": 0}).status_code == 422
    # 시간대 없는 시각은 받지 않는다.
    assert admin.get("/admin/audit-logs", params={"from": "2026-01-01T00:00:00"}).status_code == 422


def test_audit_log_api_is_read_only() -> None:
    methods = {
        method
        for ctx in iter_route_contexts(app.routes)
        if isinstance(ctx.original_route, APIRoute)
        and (ctx.path or "").startswith("/admin/audit-logs")
        for method in ctx.methods or ()
    }
    assert methods == {"GET"}


def test_client_supplied_request_id_is_ignored(client: TestClient, test_engine: Engine) -> None:
    create_user(test_engine, "alice")

    response = client.post(
        "/auth/login",
        json={"login_id": "alice", "password": "Test-Only-Passphrase-01"},
        headers={**CSRF, "X-Request-ID": "client-chosen-id"},
    )

    [row] = audit_rows(test_engine, "auth.login_succeeded")
    assert row["request_id"] != "client-chosen-id"
    assert row["request_id"] == response.headers["X-Request-ID"]


def test_record_audit_commits_and_rolls_back_with_business_change(test_engine: Engine) -> None:
    ctx = AuditContext.for_cli()
    with Session(test_engine) as db:
        record_audit(db, ctx, action="test.rolled_back", target_type="test")
        db.rollback()
        record_audit(db, ctx, action="test.committed", target_type="test")
        db.commit()

    assert [r["action"] for r in audit_rows(test_engine)] == ["test.committed"]


def test_record_audit_strips_sensitive_keys(test_engine: Engine) -> None:
    with Session(test_engine) as db:
        record_audit(
            db,
            AuditContext.for_cli(),
            action="test.sensitive",
            target_type="test",
            after={"name": "ok", "password": "x", "nested": {"session_token": "y", "Hash": "z"}},
        )
        db.commit()

    [row] = audit_rows(test_engine)
    assert row["after"] == {"name": "ok", "nested": {}}


def test_strip_sensitive_handles_lists() -> None:
    assert strip_sensitive([{"password_hash": 1, "a": 2}]) == [{"a": 2}]


def test_strip_sensitive_keeps_password_status_fields() -> None:
    value = {"must_change_password": True, "password_changed_at": "t", "new_password": "x"}
    assert strip_sensitive(value) == {"must_change_password": True, "password_changed_at": "t"}
