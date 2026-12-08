"""확정한 견적 → 작업지시 → 출하로 이어지는 길 (QTE-03, PRC-01, SHP-01).

- 공통 방식(견적 한 건 = 작업지시 한 건)은 테스트 전용 회사의 견적 도구로 본다.
- 현장 단위 회사의 방식(부재 목록 → 구역 × 규격 건)은 회사 프로필의 성질로 고른 회사로 본다.
"""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, override_settings, role_client
from tests.test_estimate import _cell, _create, _edit
from tests.test_estimate_companies import _finish, _make
from tests.test_qte_site_api import _company, _customers, _masters
from tests.test_qte_site_quote_api import _confirmed_list, _site

MakeClient = Callable[[], TestClient]


@pytest.fixture
def site_company() -> Iterator[None]:
    with override_settings(company=_company(True)):
        yield


WHEN = {"order_confirmed_at": "2026-04-08T09:00:00+09:00", "due_date": "2026-05-01"}


def _work(client: TestClient, estimate_id: int, **more: Any) -> Any:
    return client.post(
        f"/flow/estimates/{estimate_id}/work-orders", json={**WHEN, **more}, headers=CSRF
    )


def _customer(test_engine: Engine, name: str = "가상 거래처") -> None:
    execute(
        test_engine,
        "INSERT INTO customers (customer_code, customer_name, data_source) "
        "VALUES ('FLOW-C1', :name, 'synthetic')",
        name=name,
    )


def _confirmed(client: TestClient, price: str, customer_name: str) -> dict[str, Any]:
    """받는 곳을 적고 값을 채워 확정한 견적(테스트 전용 회사의 견적 도구)."""
    made = _create(client)
    url = f"/qte/estimates/{made['id']}"
    head = client.patch(url, json={"customer_name": customer_name}, headers=CSRF)
    assert head.status_code == 200, head.text
    assert _edit(client, made, _cell(made, "item:1", "unit_price"), value=price).status_code == 200
    fee = _cell(made, "transport", "fee")
    assert client.post(f"{url}/values/{fee['id']}/zero-ok", headers=CSRF).status_code == 200
    assert client.post(f"{url}/accept-estimated", headers=CSRF).status_code == 200
    done = client.post(f"{url}/confirm", headers=CSRF)
    assert done.status_code == 200, done.text
    result: dict[str, Any] = done.json()
    return result


def test_flow_confirmed_estimate_becomes_todo_then_work_order(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03·PRC-01: 확정한 견적은 생산 담당의 할 일에 뜨고, 작업지시를 만들면 할 일에서 빠진다."""
    client = admin_client(make_client, test_engine)
    _customer(test_engine)
    draft = _create(client)
    assert client.get("/flow/todos").json()["work_orders_to_make"] == []
    done = _confirmed(client, "1000", customer_name="가상 거래처")
    production = role_client(make_client, test_engine, "prod1", "production")
    todos = production.get("/flow/todos").json()
    assert todos["can_make_work_orders"] is True
    assert [t["estimate_id"] for t in todos["work_orders_to_make"]] == [done["id"]]
    chain = production.get(f"/flow/estimates/{done['id']}/chain").json()
    assert chain["next_step"] == "작업지시 만들기" and chain["work_orders"] == []
    assert "total_amount" not in chain["estimate"]

    made = _work(production, done["id"])
    assert made.status_code == 201, made.text
    body = made.json()
    (order,) = body["work_orders"]
    assert order["order_no"] == done["estimate_no"] and order["work_order_no"]
    assert order["due_date"] == "2026-05-01" and body["next_step"] == "생산·출하 등록"
    assert production.get("/flow/todos").json()["work_orders_to_make"] == []
    assert audit_rows(test_engine, "estimate.work_orders_created")
    # 실패 경로: 두 번 만들 수 없고, 작성 중인 견적으로는 만들 수 없다
    assert _work(production, done["id"]).status_code == 409
    assert _work(production, draft["id"]).status_code == 409
    assert _work(production, 999999).status_code == 404


def test_flow_failures(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03·PRC-01: 만들 권한이 없는 역할 403, 받는 곳이 거래처가 아니면 409, 앞날 시각 422."""
    client = admin_client(make_client, test_engine)
    done = _confirmed(client, "1000", customer_name="기준정보에 없는 곳")
    estimator = role_client(make_client, test_engine, "est1", "estimator")
    assert _work(estimator, done["id"]).status_code == 403
    todos = estimator.get("/flow/todos").json()
    assert todos == {"work_orders_to_make": [], "can_make_work_orders": False}
    # 견적 담당도 그 건의 서류는 본다(단추는 권한 있는 사람에게만)
    chain = estimator.get(f"/flow/estimates/{done['id']}/chain")
    assert chain.status_code == 200 and chain.json()["can_make_work_orders"] is False
    no_customer = _work(client, done["id"])
    assert no_customer.status_code == 409 and "받는 곳" in no_customer.json()["detail"]
    future = _work(client, done["id"], order_confirmed_at="2999-01-01T00:00:00+09:00")
    assert future.status_code == 422
    assert client.get("/flow/estimates/999999/chain").status_code == 404


def test_flow_site_estimate_makes_zone_spec_orders(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03·PRC-01: 현장 견적은 부재 목록을 구역 × 규격으로 묶은 작업지시 건이 된다."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, first)
    list_id = _confirmed_list(client, site["id"])
    made = _make(client, "member_list", list_id, quote_date="2026-04-07")
    bolt = next(s for s in made["sections"] if s["key"] == "bolts")["lines"][0]["line_key"]
    done = _finish(client, made, {(bolt, "quantity"): "100", ("transport:1", "price"): "300000"})
    assert done.status_code == 200, done.text
    estimate_id = done.json()["id"]
    assert [t["estimate_id"] for t in client.get("/flow/todos").json()["work_orders_to_make"]] == [
        estimate_id
    ]
    result = _work(client, estimate_id, planned_ship_date="2026-04-28")
    assert result.status_code == 201, result.text
    orders = result.json()["work_orders"]
    assert len(orders) == 2 and {o["order_no"] for o in orders} == {site["site_no"]}
    assert all(o["site_id"] == site["id"] and o["planned_ship_date"] for o in orders)
    # 현장의 작업지시 화면에도 같은 건이 보이고, 견적이 개정됐다는 알림은 없다
    site_orders = client.get(f"/prc/sites/{site['id']}/work-orders").json()
    assert len(site_orders["items"]) == 2 and site_orders["quote_revised"] is False
    assert sum(len(o["lines"]) for o in site_orders["items"]) == 2
    assert client.get("/flow/todos").json()["work_orders_to_make"] == []
    # 실패 경로: 같은 현장에 두 번 만들 수 없다
    assert _work(client, estimate_id).status_code == 409


def test_flow_site_estimate_needs_confirmed_member_list(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03·PRC-01 실패 경로: 부재 목록이 확정 전이면 작업지시를 만들 수 없다(409)."""
    from tests.test_qte_site_api import _post
    from tests.test_qte_site_quote_api import _lines

    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, first)
    draft = _post(client, f"/qte/sites/{site['id']}/member-lists", _lines())
    made = _make(client, "member_list", draft["id"], quote_date="2026-04-07")
    bolt = next(s for s in made["sections"] if s["key"] == "bolts")["lines"][0]["line_key"]
    done = _finish(client, made, {(bolt, "quantity"): "100", ("transport:1", "price"): "300000"})
    assert done.status_code == 200, done.text
    blocked = _work(client, done.json()["id"])
    assert blocked.status_code == 409 and "부재 목록" in blocked.json()["detail"]
