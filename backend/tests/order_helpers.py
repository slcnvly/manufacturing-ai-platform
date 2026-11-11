"""수주 업로드 테스트 공통 도우미 (MST-03, HUB-01, HUB-02). 데이터는 모두 synthetic(가상)이다."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.main import app
from app.models import Customer, Item
from simulator.orders import CUSTOMERS, ITEMS
from tests.helpers import CSRF, create_user, login_ok

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def seed_master(engine: Engine, *, data_source: str = "synthetic") -> None:
    with Session(engine) as db:
        for code, name, unit in ITEMS:
            db.add(Item(item_code=code, item_name=name, default_unit=unit, data_source=data_source))
        for code, name in CUSTOMERS:
            db.add(Customer(customer_code=code, customer_name=name, data_source=data_source))
        db.commit()


def admin_client(make_client: Callable[[], TestClient], engine: Engine) -> TestClient:
    create_user(engine, "admin1", role="admin")
    client = make_client()
    login_ok(client, "admin1")
    return client


def role_client(
    make_client: Callable[[], TestClient], engine: Engine, login_id: str, role: str
) -> TestClient:
    create_user(engine, login_id, role=role)
    client = make_client()
    login_ok(client, login_id)
    return client


def upload(
    client: TestClient,
    content: bytes,
    *,
    file_name: str = "orders.xlsx",
    data_source: str = "synthetic",
    headers: dict[str, str] | None = None,
) -> Response:
    response: Response = client.post(
        "/hub/order-imports",
        files={"file": (file_name, content, XLSX_MIME)},
        data={"data_source": data_source},
        headers=CSRF if headers is None else headers,
    )
    return response


def upload_ok(client: TestClient, content: bytes, **kwargs: Any) -> dict[str, Any]:
    response = upload(client, content, **kwargs)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def confirm(client: TestClient, batch_id: int) -> Response:
    response: Response = client.post(f"/hub/order-imports/{batch_id}/confirm", headers=CSRF)
    return response


def rows(client: TestClient, batch_id: int, **params: Any) -> list[dict[str, Any]]:
    response = client.get(
        f"/hub/order-imports/{batch_id}/rows", params={"page_size": 200, **params}
    )
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


def error_messages(client: TestClient, batch_id: int) -> dict[int, list[tuple[str | None, str]]]:
    """엑셀 행 번호 → [(필드, 문구)]. 오류 행만."""
    return {
        r["row_number"]: [(e["field"], e["message"]) for e in r["errors"]]
        for r in rows(client, batch_id, errors_only=True)
    }


def count(engine: Engine, table: str) -> int:
    with engine.connect() as connection:
        value: int = connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
    return value


@contextmanager
def override_settings(**changes: Any) -> Iterator[Settings]:
    """요청 처리에 쓰는 설정값만 바꾼다(테스트가 끝나면 원래대로)."""
    settings = get_settings().model_copy(update=changes)
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        yield settings
    finally:
        app.dependency_overrides.pop(get_settings, None)
