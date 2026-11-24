"""로그인 시도 제한, 접속 주소 판단, 오류 응답 테스트 (ADM-01, ADM-02)."""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.auth import LOGIN_FAILED_DETAIL
from app.config import get_settings
from app.login_guard import client_address
from app.main import app, create_app
from app.middleware import SERVER_ERROR_DETAIL
from tests.helpers import CSRF, TEST_PASSWORD, audit_rows, create_user, login, login_ok
from tests.order_helpers import override_settings

WRONG = "Wrong-Passphrase-000"
FAILED = {"detail": LOGIN_FAILED_DETAIL}


@pytest.fixture
def behind_proxy() -> Iterator[None]:
    """앞단 프록시 1개가 X-Forwarded-For에 접속 주소를 붙여 주는 구성."""
    app.state.trusted_proxy_hops = 1
    try:
        yield
    finally:
        app.state.trusted_proxy_hops = 0


def login_from(client: TestClient, login_id: str, password: str, forwarded: str) -> Any:
    return client.post(
        "/auth/login",
        json={"login_id": login_id, "password": password},
        headers={"X-CSRF-Protection": "1", "X-Forwarded-For": forwarded},
    )


def age_attempts(engine: Engine, minutes: int) -> None:
    """지금까지의 시도를 그만큼 옛날 일로 만든다(시간이 지난 상황)."""
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE login_attempts SET created_at = created_at - make_interval(mins => :m)"),
            {"m": minutes},
        )


def test_adm01_account_locks_after_failures_and_answers_the_same(
    client: TestClient, test_engine: Engine
) -> None:
    """계정별 5회 실패하면 잠긴다. 잠긴 동안은 맞는 비밀번호도 틀렸을 때와 같은 응답이다.

    요구사항 ADM-01.
    """
    create_user(test_engine, "alice")
    create_user(test_engine, "bob")
    for _ in range(4):
        assert login(client, "alice", WRONG).json() == FAILED
    # 4회까지는 잠기지 않는다: 맞는 비밀번호로 들어가고, 성공하면 실패 횟수가 다시 0부터다
    assert login(client, "alice").status_code == 200
    for _ in range(5):
        assert login(client, "alice", WRONG).status_code == 401
    locked = login(client, "alice")  # 맞는 비밀번호
    assert locked.status_code == 401 and locked.json() == FAILED
    assert "session" not in locked.headers.get("set-cookie", "")
    # 잠금은 감사 로그에만 남는다(사유 = 계정). 입력한 비밀번호는 어디에도 없다
    [row] = audit_rows(test_engine, "auth.login_locked")
    assert row["after"] == {"reason": "account"} and row["target_id"] is not None
    # 잠긴 동안의 시도는 실패로 더 세지 않는다(계속 두드려도 잠금이 늘어나지 않는다)
    for _ in range(3):
        assert login(client, "alice", WRONG).json() == FAILED
    with test_engine.connect() as connection:
        failures = connection.execute(
            text("SELECT count(*) FROM login_attempts WHERE NOT succeeded")
        ).scalar_one()
    assert failures == 9
    # 다른 계정은 잠기지 않는다
    assert login(client, "bob").status_code == 200
    # 잠금 시간이 지나면 풀린다
    age_attempts(test_engine, get_settings().login_lock_minutes + 1)
    assert login(client, "alice").status_code == 200


def test_adm01_lock_settings_are_configurable(client: TestClient, test_engine: Engine) -> None:
    """실패 횟수와 잠금 시간은 설정값이다 (ADM-01)."""
    create_user(test_engine, "alice")
    with override_settings(login_max_failures_per_account=2, login_lock_minutes=1):
        assert login(client, "alice", WRONG).status_code == 401
        assert login(client, "alice").status_code == 200  # 1회 실패로는 잠기지 않는다
        login(client, "alice", WRONG)
        login(client, "alice", WRONG)
        assert login(client, "alice").json() == FAILED
        age_attempts(test_engine, 2)
        assert login(client, "alice").status_code == 200


def test_adm01_address_lock_uses_only_the_proxy_supplied_address(
    client: TestClient, test_engine: Engine, behind_proxy: None
) -> None:
    """접속 주소별 잠금. 주소는 앞단 프록시가 붙인 값(맨 뒤)만 믿는다 (ADM-01)."""
    create_user(test_engine, "alice")
    attacker, office = "203.0.113.7", "198.51.100.20"
    with override_settings(login_max_failures_per_address=3):
        # 없는 아이디로 두드린다(계정 기준으로는 셀 수 없다). 앞쪽 값은 공격자가 지어낸 값이다
        for n in range(3):
            response = login_from(client, f"nobody{n}", WRONG, f"10.9.9.{n}, {attacker}")
            assert response.json() == FAILED
        # 같은 주소에서는 맞는 계정·비밀번호도 막힌다(지어낸 앞쪽 값을 바꿔도 소용없다)
        blocked = login_from(client, "alice", TEST_PASSWORD, f"1.2.3.4, {attacker}")
        assert blocked.status_code == 401 and blocked.json() == FAILED
        # 다른 주소에서는 들어간다. 앞쪽에 공격자 주소를 적어 보내도 그 사람이 잠기지 않는다
        assert (
            login_from(client, "alice", TEST_PASSWORD, f"{attacker}, {office}").status_code == 200
        )
    rows = audit_rows(test_engine, "auth.login_locked")
    assert [r["after"] for r in rows] == [{"reason": "address"}]
    assert str(rows[0]["client_ip"]) == attacker
    # 없는 아이디에 대한 시도는 계정 없이 주소로만 남는다(입력한 아이디를 저장하지 않는다)
    with test_engine.connect() as connection:
        kept = connection.execute(
            text("SELECT count(*) FROM login_attempts WHERE user_id IS NULL AND client_ip = :ip"),
            {"ip": attacker},
        ).scalar_one()
    assert kept == 3


def _lock(client: TestClient, login_id: str) -> None:
    for _ in range(get_settings().login_max_failures_per_account):
        assert login(client, login_id, WRONG).status_code == 401
    assert login(client, login_id).json() == FAILED  # 맞는 비밀번호도 막힌다


def test_adm01_admin_unlocks_locked_account(
    make_client: Callable[[], TestClient], test_engine: Engine
) -> None:
    """관리자가 잠긴 계정을 바로 푼다. 목록에 잠김이 보이고, 풀면 바로 로그인된다 (ADM-01, ADM-02).

    시도 기록은 지우지 않는다. 비밀번호와 세션은 그대로다. 푼 뒤의 실패는 다시 0부터 센다.
    """
    create_user(test_engine, "admin1", role="admin")
    alice_id = create_user(test_engine, "alice")
    create_user(test_engine, "bob")
    admin, visitor = make_client(), make_client()
    login_ok(admin, "admin1")
    _lock(visitor, "alice")

    listed = {u["login_id"]: u["login_locked"] for u in admin.get("/admin/users").json()}
    assert listed == {"admin1": False, "alice": True, "bob": False}

    response = admin.post(f"/admin/users/{alice_id}/unlock-login", headers=CSRF)
    assert response.status_code == 204
    [row] = audit_rows(test_engine, "user.login_unlocked")
    assert row["target_id"] == str(alice_id) and row["actor_user_id"] is not None
    assert row["after"] == {"failures": 5}
    assert not any(u["login_locked"] for u in admin.get("/admin/users").json())
    with test_engine.connect() as connection:
        kept = connection.execute(
            text("SELECT count(*) FROM login_attempts WHERE NOT succeeded")
        ).scalar_one()
    assert kept == 5  # 기록은 남아 있다

    # 푼 뒤의 실패는 0부터 다시 센다: 4회까지는 잠기지 않고, 5회째에 다시 잠긴다
    for _ in range(4):
        assert login(visitor, "alice", WRONG).status_code == 401
    assert login(visitor, "alice").status_code == 200
    _lock(visitor, "alice")


def test_adm01_unlock_rejections(
    make_client: Callable[[], TestClient], test_engine: Engine, behind_proxy: None
) -> None:
    """실패 경로: 잠기지 않은 계정·없는 계정·관리자가 아닌 사용자. 접속 주소 잠금은 풀리지 않는다.

    요구사항 ADM-01.
    """
    create_user(test_engine, "admin1", role="admin")
    alice_id = create_user(test_engine, "alice")
    create_user(test_engine, "viewer1")
    admin, viewer, visitor = make_client(), make_client(), make_client()
    login_ok(admin, "admin1")
    login_ok(viewer, "viewer1")

    assert admin.post(f"/admin/users/{alice_id}/unlock-login", headers=CSRF).status_code == 409
    assert admin.post("/admin/users/999999/unlock-login", headers=CSRF).status_code == 404
    assert viewer.post(f"/admin/users/{alice_id}/unlock-login", headers=CSRF).status_code == 403
    assert (
        make_client().post(f"/admin/users/{alice_id}/unlock-login", headers=CSRF).status_code == 401
    )
    assert audit_rows(test_engine, "user.login_unlocked") == []

    # 접속 주소가 잠긴 경우: 계정은 잠기지 않았으므로 풀 것이 없고, 그 주소에서는 계속 막힌다
    attacker = "203.0.113.7"
    with override_settings(login_max_failures_per_address=3):
        for n in range(3):
            login_from(visitor, f"nobody{n}", WRONG, attacker)
        assert login_from(visitor, "alice", TEST_PASSWORD, attacker).json() == FAILED
        assert admin.post(f"/admin/users/{alice_id}/unlock-login", headers=CSRF).status_code == 409
        assert login_from(visitor, "alice", TEST_PASSWORD, attacker).json() == FAILED


def _request(headers: list[tuple[bytes, bytes]], peer: str | None = "172.18.0.5") -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "headers": headers,
        "client": (peer, 40000) if peer else None,
    }
    return Request(scope)


def test_adm02_client_address_rules() -> None:
    """X-Forwarded-For는 믿을 프록시 수만큼 뒤에서 센 값만 쓴다. 0이면 헤더를 보지 않는다.

    요구사항 ADM-02.
    """
    forged = [(b"x-forwarded-for", b"9.9.9.9, 203.0.113.7, 10.0.0.2")]
    assert client_address(_request(forged), 0) == "172.18.0.5"  # 헤더 무시
    assert client_address(_request(forged), 1) == "10.0.0.2"  # 우리 프록시가 본 주소
    assert client_address(_request(forged), 2) == "203.0.113.7"  # 로드 밸런서가 본 주소
    # 헤더가 믿을 프록시 수보다 짧거나, 값이 주소가 아니면 직접 붙은 주소로 돌아간다
    assert client_address(_request([(b"x-forwarded-for", b"8.8.8.8")]), 2) == "172.18.0.5"
    assert client_address(_request([(b"x-forwarded-for", b"<script>, zzz")]), 1) == "172.18.0.5"
    assert client_address(_request([]), 1) == "172.18.0.5"
    # 같은 이름의 헤더가 두 번 오면 이어 붙인 것으로 본다
    twice = [(b"x-forwarded-for", b"9.9.9.9"), (b"x-forwarded-for", b"203.0.113.7")]
    assert client_address(_request(twice), 1) == "203.0.113.7"
    assert client_address(_request([], peer=None), 0) is None
    assert client_address(_request([(b"x-forwarded-for", b"2001:db8::1")]), 1) == "2001:db8::1"


def test_adm02_forwarded_header_is_ignored_without_trusted_proxy(
    client: TestClient, test_engine: Engine
) -> None:
    """기본값(프록시 0)에서는 클라이언트가 보낸 X-Forwarded-For가 감사 로그에 들어가지 않는다."""
    create_user(test_engine, "alice")
    login_from(client, "alice", WRONG, "203.0.113.99")
    [row] = audit_rows(test_engine, "auth.login_failed")
    assert str(row["client_ip"]) != "203.0.113.99"


def test_unhandled_error_response_has_no_internal_details(caplog: pytest.LogCaptureFixture) -> None:
    """처리하지 못한 예외: 고정 문구의 500, 예외 원문·경로·SQL은 응답과 로그에 없다 (ADM-02)."""
    broken: FastAPI = create_app(get_settings())

    @broken.get("/boom")
    def boom() -> None:
        raise RuntimeError("secret-connection-string postgresql://user:pw@host/db")

    with TestClient(broken, raise_server_exceptions=False) as failing:
        response = failing.get("/boom")
    assert response.status_code == 500
    assert response.json() == {"detail": SERVER_ERROR_DETAIL}
    assert response.headers["x-request-id"]
    assert "secret-connection-string" not in response.text
    assert "RuntimeError" in caplog.text and "secret-connection-string" not in caplog.text
    # API 문서는 기본으로 꺼져 있다
    with TestClient(create_app(get_settings().model_copy(update={"api_docs_enabled": False}))) as c:
        assert [c.get(p).status_code for p in ("/docs", "/redoc", "/openapi.json")] == [404] * 3
