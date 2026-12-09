"""테스트 공통 도우미. 여기 있는 비밀번호는 테스트 DB 전용 고정값이며 비밀값이 아니다."""

import re
from decimal import Decimal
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


_NUMBER_TOKEN = re.compile(r"\d+(?:\.\d+)?")


def holds_number(value: Any, number: str | int | Decimal) -> bool:
    """JSON 값(dict·list·낱값) 안의 어느 칸에 이 숫자가 들어 있는가.

    전체 글자에서 숫자 글자를 찾으면 id·시각의 숫자와 우연히 겹친다("4200"이 시각의 마이크로초에
    들어 있는 경우 등). 그래서 칸의 값만 본다: 숫자 칸은 값이 같은지, 글자 칸은 그 안의 숫자 토막
    (자릿수 쉼표를 뺀 것)이 같은지. 칸 이름(key)은 보지 않는다.
    """
    target = Decimal(str(number))
    if isinstance(value, dict):
        return any(holds_number(v, number) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(holds_number(v, number) for v in value)
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value)) == target
    tokens = _NUMBER_TOKEN.findall(str(value).replace(",", ""))
    return any(Decimal(token) == target for token in tokens)


def audit_holds_number(engine: Engine, number: str | int | Decimal) -> bool:
    """감사 로그의 내용 칸(before, after)에 이 숫자가 남아 있는가(금액이 남지 않았는지 검사용)."""
    return any(holds_number([row["before"], row["after"]], number) for row in audit_rows(engine))


def audit_text(engine: Engine) -> str:
    """감사 로그 전체를 텍스트로(민감 값이 없는지 검사용)."""
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT a::text FROM audit_logs a")).scalars().all()
    return "\n".join(rows)


def execute(engine: Engine, sql: str, **params: Any) -> None:
    with engine.begin() as connection:
        connection.execute(text(sql), params)
