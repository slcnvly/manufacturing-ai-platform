"""주문 한 건의 단계와 다음 할 일, 엑셀로 올린 수주와 작업지시의 이음 (QTE-01~03, HUB-01, PRC-01).

값은 모두 지어낸 것이다.
"""

from collections.abc import Callable, Iterator
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from simulator.onetouch import demo_files, site_cad
from simulator.orders import ITEMS, workbook_bytes
from tests.companies.onetouch.test_qte_site_api import _company, _customers, _masters
from tests.companies.onetouch.test_qte_site_quote_api import _confirmed_list, _site
from tests.flow_helpers import finish_estimate, make_estimate
from tests.order_helpers import admin_client, confirm, override_settings, role_client, upload_ok
from tests.test_flow import _work

MakeClient = Callable[[], TestClient]
SITE = "가상 현장 하나"


@pytest.fixture
def site_company() -> Iterator[None]:
    with override_settings(company=_company(True)):
        yield


def _sales(client: TestClient, order_no: str, customer: str, remarks: str | None) -> None:
    row = [order_no, 1, date(2026, 4, 7), customer, ITEMS[0][0], 5, ITEMS[0][2], None]
    row += [date(2026, 5, 1), "T-101", None, remarks]
    batch = upload_ok(client, workbook_bytes([row]), file_name=f"{order_no}.xlsx")
    done = confirm(client, batch["id"])
    assert done.status_code == 200, done.text


def _estimate(client: TestClient, list_id: int) -> int:
    made = make_estimate(client, "member_list", list_id, quote_date="2026-04-07")
    bolt = next(s for s in made["sections"] if s["key"] == "bolts")["lines"][0]["line_key"]
    filled = {(bolt, "quantity"): "100", ("transport:1", "price"): "300000"}
    done = finish_estimate(client, made, filled)
    assert done.status_code == 200, done.text
    return int(done.json()["id"])


def test_flow_case_leads_from_members_to_work_orders(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """PRC-01·HUB-01: 단계마다 다음 할 일이 하나 나오고, 올린 수주의 번호로 작업지시가 생긴다."""
    client = admin_client(make_client, test_engine)
    first, second = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, first, SITE)

    def case(**params: Any) -> Any:
        response = client.get("/flow/case", params=params or {"site": site["id"]})
        assert response.status_code == 200, response.text
        return response.json()

    def state() -> tuple[str, str | None]:
        body = case()
        assert [s["label"] for s in body["steps"]] == (
            ["도면", "부재 목록", "견적", "수주", "작업지시", "생산", "검사", "출하"]
        )
        now = [s["key"] for s in body["steps"] if s["state"] == "now"]
        assert len(now) == 1
        return now[0], body["next"] and body["next"]["label"]

    assert state() == ("drawing", "도면 올리기")
    # 부재 목록을 손으로 넣어 확정했으면 도면을 다시 요구하지 않는다
    list_id = _confirmed_list(client, site["id"])
    assert state() == ("estimate", "견적 만들기")
    estimate_id = _estimate(client, list_id)
    assert state() == ("sales", "수주 엑셀 올리기")
    assert case(estimate=estimate_id)["site_id"] == site["id"]

    # 다른 거래처의 수주는 고를 수 없다. 비고가 현장 이름과 같은 수주는 저절로 이어진다
    _sales(client, "SO-T-OTHER", second, SITE)
    assert state() == ("sales", "수주 엑셀 올리기")
    _sales(client, "SO-T-1", first, SITE)
    assert state() == ("work", "작업지시 만들기")
    (sales,) = case()["sales_orders"]
    assert (sales["order_no"], sales["linked"]) == ("SO-T-1", True)

    # 실패 경로: 없는 수주와 다른 거래처의 수주로는 만들 수 없고, 아무것도 생기지 않는다
    for wrong in ("SO-T-NONE", "SO-T-OTHER"):
        assert _work(client, estimate_id, sales_order_no=wrong).status_code == 409
    assert state() == ("work", "작업지시 만들기")

    made = _work(client, estimate_id, sales_order_no="SO-T-1", due_date=None)
    assert made.status_code == 201, made.text
    orders = made.json()["work_orders"]
    assert {o["order_no"] for o in orders} == {"SO-T-1"} and all(
        o["work_order_no"] and o["due_date"] == "2026-05-01" for o in orders
    )
    assert state() == ("produce", "원자재(코일) 입고")
    assert case(order="SO-T-1")["site_id"] == site["id"]
    # 이미 작업지시가 있는 수주는 다른 현장이 쓸 수 없다
    other = _site(client, first, "가상 현장 둘")
    again = _estimate(client, _confirmed_list(client, other["id"]))
    assert _work(client, again, sales_order_no="SO-T-1").status_code == 409


def test_flow_case_roles_and_unknown_numbers(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """PRC-01 실패 경로: 없는 번호는 404, 할 수 없는 역할에는 단추를 주지 않는다. 금액은 없다."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, first, SITE)
    _estimate(client, _confirmed_list(client, site["id"]))
    for params in ({"site": 999999}, {}):
        assert client.get("/flow/case", params=params).status_code == 404
    # 목록 화면의 찾는 말: 이어진 현장이 없는 것은 오류가 아니다
    unknown = client.get("/flow/case", params={"order": "없는 번호"})
    assert unknown.status_code == 200 and unknown.json() is None
    viewer = role_client(make_client, test_engine, "view1", "viewer")
    seen = viewer.get("/flow/case", params={"site": site["id"]})
    assert seen.status_code == 200 and seen.json()["next"]["can_act"] is False
    assert "amount" not in seen.text and "price" not in seen.text


def test_demo_files_agree_with_each_other() -> None:
    """QTE-01·HUB-01: 시연 파일 세 벌의 도면과 수주의 수량이 같고, 번호와 도면은 서로 다르다."""
    sets = (demo_files.EXAMPLE, *demo_files.SETS)
    for field in ("site", "order_no", "drawing_no", "coil_lot", "members"):
        assert len({getattr(s, field) for s in sets}) == len(sets), field
    for demo in sets:
        assert 5 <= len(demo.members) <= 8
        assert {m.spec for m in demo.members} == {site_cad.CHANNEL, site_cad.TUBE}
        # 코일 하나(2,000kg)로 두 품목을 모두 만들 수 있다
        weight = demo.weight_kg(site_cad.CHANNEL) + demo.weight_kg(site_cad.TUBE)
        assert weight < int(demo_files.COIL_KG)
        assert demo_files.drawing_bytes(demo) and demo_files.order_bytes(demo)
