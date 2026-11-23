"""제작 건 등록·작업지시 확정 API 테스트 (PRC-01). 데이터는 모두 synthetic(가상)이다.

수주는 가상 수주 엑셀(simulator.orders)을 업로드·확정해서 만든다.
"""

import re
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from simulator.orders import case_normal
from tests.helpers import CSRF, audit_rows
from tests.order_helpers import (
    admin_client,
    confirm,
    count,
    role_client,
    seed_master,
    upload_ok,
)
from tests.trace_helpers import NOW, scalar

MakeClient = Callable[[], TestClient]


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat()


def seed_sales_orders(client: TestClient, engine: Engine) -> str:
    """가상 수주를 확정하고 수주번호 하나를 돌려준다."""
    seed_master(engine)
    batch = upload_ok(client, case_normal())
    assert confirm(client, batch["id"]).status_code == 200
    order_no: str = scalar(engine, "SELECT min(order_no) FROM sales_orders")
    return order_no


def test_prc01_create_order_from_sales_order_and_confirm_work_order(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """확정 수주에서 제작 건을 만들고 작업지시 확정 시각을 기록한다 (PRC-01)."""
    client = admin_client(make_client, test_engine)
    order_no = seed_sales_orders(client, test_engine)
    lines = scalar(test_engine, "SELECT count(*) FROM sales_orders WHERE order_no = :n", n=order_no)
    candidates = client.get("/prc/order-candidates").json()
    assert order_no in [c["order_no"] for c in candidates]
    candidate = next(c for c in candidates if c["order_no"] == order_no)
    assert candidate["line_count"] == lines and candidate["data_source"] == "synthetic"

    made = client.post(
        "/prc/orders", json={"order_no": order_no, "order_confirmed_at": iso(10)}, headers=CSRF
    )
    assert made.status_code == 201, made.text
    body = made.json()
    assert body["order_no"] == order_no and body["customer_name"] == candidate["customer_name"]
    assert body["product_name"].startswith(candidate["first_item_name"])
    assert body["due_date"] == candidate["due_date"]
    assert body["work_order_no"] is None and body["work_order_confirmed_at"] is None
    assert body["data_source"] == "synthetic"
    assert order_no not in [c["order_no"] for c in client.get("/prc/order-candidates").json()]
    # 공정실적관리 목록에 "시작 전"으로 나온다
    listed = client.get("/prc/orders", params={"q": order_no}).json()["items"]
    assert [(r["order_no"], r["state"]) for r in listed] == [(order_no, "not_started")]

    url = f"/prc/orders/{body['id']}/work-order"
    confirmed = client.post(url, json={"confirmed_at": iso(5)}, headers=CSRF)
    assert confirmed.status_code == 200, confirmed.text
    work_order_no = confirmed.json()["work_order_no"]
    assert re.fullmatch(r"WO-\d{6}-001", work_order_no)
    assert confirmed.json()["work_order_confirmed_at"] is not None
    # 다시 보내면 시각만 고친다(번호는 그대로). 같은 값이면 기록하지 않는다
    again = client.post(url, json={"confirmed_at": iso(4), "work_order_no": "X-1"}, headers=CSRF)
    assert again.status_code == 200 and again.json()["work_order_no"] == work_order_no
    assert client.post(url, json={"confirmed_at": iso(4)}, headers=CSRF).status_code == 200
    created = audit_rows(test_engine, "production_order.created")
    assert len(created) == 1 and created[0]["after"]["order_no"] == order_no
    logs = audit_rows(test_engine, "production_order.work_order_confirmed")
    assert len(logs) == 2
    assert logs[0]["before"]["work_order_confirmed_at"] is None
    assert logs[1]["before"]["work_order_no"] == work_order_no


def test_prc01_order_rejects_invalid_input_without_saving(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """없는 수주번호·중복·미래 시각·수주 확정보다 앞선 작업지시 확정은 거부한다 (PRC-01)."""
    client = admin_client(make_client, test_engine)
    order_no = seed_sales_orders(client, test_engine)
    ok = client.post(
        "/prc/orders", json={"order_no": order_no, "order_confirmed_at": iso(10)}, headers=CSRF
    )
    assert ok.status_code == 201
    cases: list[tuple[dict[str, Any], int]] = [
        ({"order_no": order_no, "order_confirmed_at": iso(10)}, 409),
        ({"order_no": "NO-SUCH", "order_confirmed_at": iso(10)}, 422),
        ({"order_no": order_no}, 422),
        ({"order_no": order_no, "order_confirmed_at": "2026-11-01T09:00:00"}, 422),
        ({"order_no": order_no, "order_confirmed_at": iso(10), "unknown": 1}, 422),
        ({}, 422),
    ]
    for payload, expected in cases:
        response = client.post("/prc/orders", json=payload, headers=CSRF)
        assert response.status_code == expected, (payload, response.text)
    other = scalar(test_engine, "SELECT max(order_no) FROM sales_orders")
    future = client.post(
        "/prc/orders", json={"order_no": other, "order_confirmed_at": iso(-1)}, headers=CSRF
    )
    assert future.status_code == 422
    assert count(test_engine, "production_orders") == 1

    url = f"/prc/orders/{ok.json()['id']}/work-order"
    for payload, expected in (
        ({"confirmed_at": iso(11)}, 422),  # 수주 확정보다 앞
        ({"confirmed_at": iso(-1)}, 422),
        ({"confirmed_at": "2026-11-01T09:00:00"}, 422),
        ({"confirmed_at": iso(5), "work_order_no": "A B"}, 422),
        ({}, 422),
    ):
        response = client.post(url, json=payload, headers=CSRF)
        assert response.status_code == expected, (payload, response.text)
    missing = client.post(
        "/prc/orders/999999/work-order", json={"confirmed_at": iso(5)}, headers=CSRF
    )
    assert missing.status_code == 404
    assert scalar(test_engine, "SELECT work_order_confirmed_at FROM production_orders") is None
    assert audit_rows(test_engine, "production_order.work_order_confirmed") == []


def test_prc01_order_permissions(make_client: MakeClient, test_engine: Engine) -> None:
    """제작 건 등록·작업지시 확정은 생산·품질과 관리자만 (PRC-01)."""
    admin = admin_client(make_client, test_engine)
    order_no = seed_sales_orders(admin, test_engine)
    payload = {"order_no": order_no, "order_confirmed_at": iso(10)}
    anonymous = make_client()
    assert anonymous.get("/prc/order-candidates").status_code == 401
    assert anonymous.post("/prc/orders", json=payload, headers=CSRF).status_code == 401
    assert admin.post("/prc/orders", json=payload).status_code == 403  # CSRF 헤더 없음
    for login_id, role in (("viewer1", "viewer"), ("logi1", "logistics"), ("est1", "estimator")):
        reader = role_client(make_client, test_engine, login_id, role)
        assert reader.get("/prc/order-candidates").status_code == 200
        assert reader.post("/prc/orders", json=payload, headers=CSRF).status_code == 403
    production = role_client(make_client, test_engine, "prod1", "production")
    made = production.post("/prc/orders", json=payload, headers=CSRF)
    assert made.status_code == 201
    url = f"/prc/orders/{made.json()['id']}/work-order"
    assert reader.post(url, json={"confirmed_at": iso(5)}, headers=CSRF).status_code == 403
    assert production.post(url, json={"confirmed_at": iso(5)}, headers=CSRF).status_code == 200
    assert count(test_engine, "production_orders") == 1
