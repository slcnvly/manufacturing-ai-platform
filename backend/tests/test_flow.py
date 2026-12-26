"""확정한 견적 → 작업지시 → 출하로 이어지는 길 (QTE-03, PRC-01, SHP-01).

- 공통 방식(견적 한 건 = 작업지시 한 건)은 테스트 전용 회사의 견적 도구로 본다.
- 현장 단위 회사의 방식(부재 목록 → 구역 × 규격 건)은 그 회사의 테스트 폴더에서 본다.
"""

import importlib
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import profile_for
from app.config import get_settings
from app.estimate import FirstStep
from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, role_client
from tests.test_estimate import _cell, _create, _edit

MakeClient = Callable[[], TestClient]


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
    head = client.patch(
        url, json={"customer_name": customer_name, "validity": "견적일로부터 30일"}, headers=CSRF
    )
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


def test_flow_first_step_is_told_before_blocking(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QTE-03·PRC-01: 먼저 끝낼 일이 있으면 견적·할 일·서류 묶음·첫 화면이 그 안내와 주소를 준다."""
    client = admin_client(make_client, test_engine)
    _customer(test_engine)
    done = _confirmed(client, "1000", customer_name="가상 거래처")
    # 정상 경로: 먼저 할 일이 없으면 안내도 없다
    assert client.get(f"/qte/estimates/{done['id']}").json()["first_step"] is None
    assert client.get("/flow/todos").json()["work_orders_to_make"][0]["first_step"] is None

    path = profile_for(get_settings()).estimate_module
    assert path
    module = importlib.import_module(path)
    step = FirstStep("시험 목록을 먼저 확정해 주세요", "/qte-02?site=1", "시험 목록 확정")
    monkeypatch.setattr(module, "KIT", replace(module.KIT, first_step=lambda db, row: step))
    want = {"message": step.message, "link": step.link, "action": step.action}
    assert client.get(f"/qte/estimates/{done['id']}").json()["first_step"] == want
    assert client.get("/flow/todos").json()["work_orders_to_make"][0]["first_step"] == want
    chain = client.get(f"/flow/estimates/{done['id']}/chain").json()
    assert chain["first_step"] == want and chain["next_step"] == step.action
    home = {s["key"]: s for s in client.get("/flow/home").json()["sections"]}
    (row,) = home["work_todo"]["rows"]
    assert (row["action"], row["link"]) == (step.action, step.link)
    assert step.message in row["detail"]
    # 그 일을 할 수 없는 역할(견적 쓰기 권한 없음)에게는 가는 단추 대신 "보기"만 준다
    production = role_client(make_client, test_engine, "prod1", "production")
    home = {s["key"]: s for s in production.get("/flow/home").json()["sections"]}
    assert home["work_todo"]["rows"][0]["action"] == "보기"


def test_flow_case_is_only_for_site_companies(make_client: MakeClient, test_engine: Engine) -> None:
    """PRC-01 실패 경로: 현장 단위 구조가 없는 회사에는 여덟 단계가 없고(404), 로그인은 필수."""
    assert make_client().get("/flow/case", params={"site": 1}).status_code == 401
    client = admin_client(make_client, test_engine)
    _customer(test_engine)
    done = _confirmed(client, "1000", customer_name="가상 거래처")
    assert client.get("/flow/case", params={"estimate": done["id"]}).status_code == 404
    # 수주번호를 함께 보내도 공통 방식의 작업지시는 견적번호를 수주번호로 쓴다
    made = _work(client, done["id"], sales_order_no="SO-없는번호")
    assert made.status_code == 201
    assert made.json()["work_orders"][0]["order_no"] == done["estimate_no"]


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
