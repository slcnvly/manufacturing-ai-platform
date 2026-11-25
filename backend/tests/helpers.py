"""테스트 공통 도우미. 여기 있는 비밀번호는 테스트 DB 전용 고정값이며 비밀값이 아니다."""

from typing import Any

from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.auth_deps import SESSION_COOKIE_NAME
from app.config import get_settings
from app.models import User
from app.security import hash_password

CSRF = {"X-CSRF-Protection": "1"}
TEST_PASSWORD = "Test-Only-Passphrase-01"  # 23자, 정책(10~128자) 충족


def create_user(
    engine: Engine,
    login_id: str,
    *,
    role: str = "viewer",
    password: str = TEST_PASSWORD,
    must_change_password: bool = False,
    is_active: bool = True,
) -> int:
    with Session(engine) as db:
        user = User(
            login_id=login_id,
            display_name=f"{login_id} 이름",
            password_hash=hash_password(password, get_settings()),
            role=role,
            must_change_password=must_change_password,
            is_active=is_active,
        )
        db.add(user)
        db.commit()
        return user.id


def login(client: TestClient, login_id: str, password: str = TEST_PASSWORD) -> Response:
    response: Response = client.post(
        "/auth/login", json={"login_id": login_id, "password": password}, headers=CSRF
    )
    return response


def login_ok(client: TestClient, login_id: str, password: str = TEST_PASSWORD) -> str:
    """로그인하고 세션 토큰 원문을 돌려준다."""
    response = login(client, login_id, password)
    assert response.status_code == 200, response.text
    token: str | None = client.cookies.get(SESSION_COOKIE_NAME)
    assert token
    return token


def audit_rows(engine: Engine, action: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM audit_logs"
    params: dict[str, Any] = {}
    if action is not None:
        sql += " WHERE action = :action"
        params["action"] = action
    with engine.connect() as connection:
        rows = connection.execute(text(sql + " ORDER BY id"), params).mappings().all()
    return [dict(r) for r in rows]


def audit_text(engine: Engine) -> str:
    """감사 로그 전체를 텍스트로(민감 값이 없는지 검사용)."""
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT a::text FROM audit_logs a")).scalars().all()
    return "\n".join(rows)


def execute(engine: Engine, sql: str, **params: Any) -> None:
    with engine.begin() as connection:
        connection.execute(text(sql), params)
