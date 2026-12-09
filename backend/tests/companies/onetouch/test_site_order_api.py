"""현장의 작업지시 줄과 출하 줄 테스트 (PRC-01, SHP-01). 값은 모두 가상 값이다.

- 정상 경로: 최종 견적 → 작업지시 건(구역 × 견적 규격)과 줄, 계획 수량 = 줄 수량의 합,
  줄의 다발 번호·만들었음 고치기, 출하 줄 넣기·바꾸기.
- 실패 경로: 최종이 아닌 견적 409, 두 번 만들기 409, 앞날의 확정 시각 422, 권한 없는 역할 403,
  로그인 안 함 401, 현장 것이 아닌 출하 409, 없는 규격 422, 다른 구조의 회사 404.
"""

from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.companies.onetouch.test_qte_site_api import _company, _customers, _masters, _post
from tests.companies.onetouch.test_qte_site_quote_api import _site
from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, override_settings, role_client
from tests.trace_helpers import scalar

MakeClient = Callable[[], TestClient]
D = Decimal
WHEN = "2026-04-08T09:00:00+09:00"


@pytest.fixture
def site_company() -> Iterator[None]:
    with override_settings(company=_company(True)):
        yield


def _line(zone: str | None, name: str, spec: str, length: str, quantity: str) -> dict[str, Any]:
    return {
        "zone": zone,
        "name": name,
        "spec_code": spec,
        "length_mm": length,
        "quantity": quantity,
    }


def _final_quote(client: TestClient, first: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """가상 현장 하나: 구역 둘, 도면 규격 둘(두꺼운 것은 이 거래처에서 얇은 것으로 견적한다)."""
    _masters(client, first)
    site = _site(client, first)
    lines = [
        _line("가상 1동", "가", "가상C-두꺼움", "3000", "10"),
        _line("가상 1동", "나", "가상C-얇음", "2000", "5"),
        _line("가상 2동", "다", "가상C-두꺼움", "1500", "4"),
        _line("가상 1동", "라", "가상C-두꺼움", "2500", "6"),
    ]
    made = _post(client, f"/qte/sites/{site['id']}/member-lists", {"lines": lines})
    assert client.post(f"/qte/member-lists/{made['id']}/confirm", headers=CSRF).status_code == 200
    body = {"quote_date": "2026-04-07", "member_list_id": made["id"]}
    quote = _post(client, f"/qte/sites/{site['id']}/quotes", body)
    return site, quote


def _make(client: TestClient, quote_id: int, **body: Any) -> Any:
    payload = {"order_confirmed_at": WHEN, **body}
    return client.post(f"/prc/site-quotes/{quote_id}/work-orders", json=payload, headers=CSRF)


def test_prc01_final_quote_becomes_work_orders_by_zone_and_spec(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """PRC-01: 최종 견적의 부재 목록이 구역 × 견적 규격으로 묶여 작업지시 건과 줄이 된다."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    site, quote = _final_quote(client, first)
    assert _make(client, quote["id"]).status_code == 409  # 아직 최종이 아니다
    assert client.post(f"/qte/site-quotes/{quote['id']}/final", headers=CSRF).status_code == 200
    assert _make(client, quote["id"], order_confirmed_at="2999-01-01T00:00:00Z").status_code == 422
    made = _make(client, quote["id"], due_date="2026-05-01", planned_ship_date="2026-04-28")
    assert made.status_code == 201, made.text
    orders = made.json()["items"]
    # 두꺼운 도면 규격은 이 거래처의 대응표로 얇은 규격이 된다 → 1동은 한 건으로 묶인다
    assert [(o["work_order_seq"], o["zone"], o["spec_code"]) for o in orders] == [
        (1, "가상 1동", "가상C-얇음"),
        (2, "가상 2동", "가상C-얇음"),
    ]
    assert all(o["order_no"] == site["site_no"] for o in orders)
    assert [D(o["planned_quantity"]) for o in orders] == [D(21), D(4)]
    assert [line["name"] for line in orders[0]["lines"]] == ["가", "나", "라"]
    assert orders[0]["planned_ship_date"] == "2026-04-28" and orders[0]["due_date"] == "2026-05-01"
    assert _make(client, quote["id"]).status_code == 409  # 두 번 만들지 않는다
    listed_body = client.get(f"/prc/sites/{site['id']}/work-orders").json()
    listed = listed_body["items"]
    assert len(listed) == 2 and len(listed[1]["lines"]) == 1
    assert (listed_body["made_from_revision"], listed_body["final_revision"]) == (1, 1)
    assert listed_body["quote_revised"] is False
    (log,) = audit_rows(test_engine, "site_work_orders.created")
    assert log["after"]["work_order_count"] == 2 and log["after"]["line_count"] == 4
    # 줄의 다발 번호와 만들었음
    line_id = orders[0]["lines"][0]["id"]
    patch = {"bundle_no": " 가상-B1 ", "is_produced": True}
    done = client.patch(f"/prc/work-order-lines/{line_id}", json=patch, headers=CSRF)
    assert done.status_code == 200
    assert (done.json()["bundle_no"], done.json()["is_produced"]) == ("가상-B1", True)
    missing = client.patch("/prc/work-order-lines/999999", json=patch, headers=CSRF)
    assert missing.status_code == 404
    # 권한: 조회 역할은 만들거나 고칠 수 없다
    viewer = role_client(make_client, test_engine, "order.viewer", "viewer")
    denied = viewer.patch(f"/prc/work-order-lines/{line_id}", json=patch, headers=CSRF)
    assert denied.status_code == 403
    assert _make(viewer, quote["id"]).status_code == 403
    assert make_client().get(f"/prc/sites/{site['id']}/work-orders").status_code == 401


def test_prc01_revised_final_quote_only_warns(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """PRC-01: 작업지시를 만든 뒤 다른 판을 최종으로 표시하면 "개정됨"만 알린다.

    작업지시는 그대로 두고 다시 만들지 않는다(두 번 만들기는 409).
    """
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    site, quote = _final_quote(client, first)
    client.post(f"/qte/site-quotes/{quote['id']}/final", headers=CSRF)
    assert _make(client, quote["id"]).status_code == 201
    body = {"quote_date": "2026-04-20", "member_list_id": quote["member_list_id"]}
    second = _post(client, f"/qte/sites/{site['id']}/quotes", body)
    path = f"/prc/sites/{site['id']}/work-orders"
    assert client.get(path).json()["quote_revised"] is False  # 새 판이 있어도 최종이 아니면 그대로
    client.post(f"/qte/site-quotes/{second['id']}/final", headers=CSRF)
    revised = client.get(path).json()
    assert (revised["made_from_revision"], revised["final_revision"]) == (1, 2)
    assert revised["quote_revised"] is True and len(revised["items"]) == 2
    assert _make(client, second["id"]).status_code == 409


def test_prc01_person_chosen_quote_spec_is_used_in_quote_and_work_orders(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-02·PRC-01: 부재 줄에서 사람이 고른 견적 규격이 견적과 작업지시에 그대로 쓰인다.

    대응표가 있으면 그 값이 기본이고, 확정할 때 빈 줄은 기본값으로 채워진다.
    """
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, first)
    lines = [
        _line(None, "가", "가상C-두꺼움", "3000", "10"),
        {**_line(None, "나", "가상C-두꺼움", "2000", "5"), "quote_spec_code": "가상C-두꺼움"},
    ]
    made = _post(client, f"/qte/sites/{site['id']}/member-lists", {"lines": lines})
    first_line, second_line = made["lines"]
    # 첫 줄은 기본값(이 거래처의 대응표), 둘째 줄은 사람이 고른 값(도면 규격 그대로)
    assert (first_line["quote_spec_code"], first_line["quote_spec_saved"]) == ("가상C-얇음", False)
    assert (second_line["quote_spec_code"], second_line["quote_spec_saved"]) == (
        "가상C-두꺼움",
        True,
    )
    assert second_line["quote_spec_default"] == "가상C-얇음"
    bad = {"lines": [{**lines[1], "quote_spec_code": "없는규격"}]}
    assert client.put(f"/qte/member-lists/{made['id']}", json=bad, headers=CSRF).status_code == 422
    done = client.post(f"/qte/member-lists/{made['id']}/confirm", headers=CSRF).json()
    assert [x["quote_spec_saved"] for x in done["lines"]] == [True, True]
    body = {"quote_date": "2026-04-07", "member_list_id": made["id"]}
    quote = _post(client, f"/qte/sites/{site['id']}/quotes", body)
    assert [x["quote_spec_code"] for x in quote["lines"]] == ["가상C-얇음", "가상C-두꺼움"]
    client.post(f"/qte/site-quotes/{quote['id']}/final", headers=CSRF)
    orders = _make(client, quote["id"]).json()["items"]
    assert sorted(o["spec_code"] for o in orders) == ["가상C-두꺼움", "가상C-얇음"]


def test_shp01_shipment_lines_for_site_work_orders(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """SHP-01: 현장 작업지시에서 나온 출하에 출하 줄(송장)을 넣고 통째로 바꾼다."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _site_row, quote = _final_quote(client, first)
    client.post(f"/qte/site-quotes/{quote['id']}/final", headers=CSRF)
    order = _make(client, quote["id"]).json()["items"][0]
    # 출하 등록 화면의 조건(검사 합격 등)은 이 테스트의 범위가 아니다. 출하 행을 바로 넣는다
    execute(
        test_engine,
        "INSERT INTO shipments (shipment_no, product_lot_no, production_order_id) "
        "VALUES ('가상-SHP-1', '가상-LOT-1', :order_id)",
        order_id=order["id"],
    )
    shipment_id = scalar(test_engine, "SELECT id FROM shipments")
    path = f"/shp/shipments/{shipment_id}/lines"
    assert client.get(path).json() == {"items": []}
    lines = [
        {"name": "가", "spec_code": "가상C-얇음", "length_mm": "3000", "quantity": "10"},
        {"name": "나", "length_mm": "2000", "quantity": "5", "bundle_no": "가상-B1"},
    ]
    saved = client.put(path, json={"lines": lines}, headers=CSRF)
    assert saved.status_code == 200, saved.text
    assert [(x["line_no"], x["spec_code"], x["bundle_no"]) for x in saved.json()["items"]] == [
        (1, "가상C-얇음", None),
        (2, None, "가상-B1"),
    ]
    again = client.put(path, json={"lines": lines[:1]}, headers=CSRF)
    assert len(again.json()["items"]) == 1
    assert scalar(test_engine, "SELECT count(*) FROM shipment_lines") == 1
    wrong: tuple[dict[str, Any], ...] = (
        {"lines": []},
        {"lines": [{**lines[0], "spec_code": "없는규격"}]},
        {"lines": [{**lines[0], "quantity": "0"}]},
    )
    for bad in wrong:
        assert client.put(path, json=bad, headers=CSRF).status_code == 422
    assert scalar(test_engine, "SELECT count(*) FROM shipment_lines") == 1
    assert client.get("/shp/shipments/999999/lines").status_code == 404
    viewer = role_client(make_client, test_engine, "ship.viewer", "viewer")
    assert viewer.put(path, json={"lines": lines}, headers=CSRF).status_code == 403
    # 현장 것이 아닌 작업지시의 출하에는 넣을 수 없다
    execute(
        test_engine,
        "INSERT INTO production_orders (order_no, customer_id, product_name, data_source) "
        "SELECT '가상-수주', customer_id, '가상 제품', data_source FROM production_orders LIMIT 1",
    )
    plain = scalar(test_engine, "SELECT id FROM production_orders WHERE site_id IS NULL")
    execute(
        test_engine,
        "INSERT INTO shipments (shipment_no, product_lot_no, production_order_id) "
        "VALUES ('가상-SHP-2', '가상-LOT-2', :order_id)",
        order_id=plain,
    )
    other = scalar(test_engine, "SELECT id FROM shipments WHERE shipment_no = '가상-SHP-2'")
    refused = client.put(f"/shp/shipments/{other}/lines", json={"lines": lines}, headers=CSRF)
    assert refused.status_code == 409
    # 출하 목록은 출하마다 줄 수를 알려 준다(줄이 있는 출하만 화면에서 펼친다)
    listed = client.get("/shp/shipments").json()["items"]
    assert {s["shipment_no"]: s["line_count"] for s in listed} == {"가상-SHP-1": 1, "가상-SHP-2": 0}


def test_shp01_shipment_screen_follows_the_invoice(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """출하 화면의 칸 순서와 머리글은 받은 송장과 같다(날짜·납품처, 줄은 NO ~ 비고) (SHP-01)."""
    with override_settings(company="onetouch"):
        client = admin_client(make_client, test_engine)
        me = client.get("/auth/me").json()
    assert [title for _, title in me["shipment_columns"]][:5] == [
        "날짜",
        "납품처",
        "품명",
        "수량",
        "비고",
    ]
    assert [title for _, title in me["shipment_line_columns"]] == [
        "NO",
        "품명",
        "규격",
        "길이",
        "수량",
        "비고",
    ]


def test_site_order_api_is_404_for_company_with_another_structure(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """PRC-01·SHP-01 실패 경로: 이 구조를 쓰지 않는 회사에는 이 주소들이 없다."""
    client = admin_client(make_client, test_engine)
    with override_settings(company=_company(False)):
        assert client.get("/prc/sites/1/work-orders").status_code == 404
        assert _make(client, 1).status_code == 404
        assert client.get("/shp/shipments/1/lines").status_code == 404
        patch = {"is_produced": True}
        assert client.patch("/prc/work-order-lines/1", json=patch, headers=CSRF).status_code == 404
