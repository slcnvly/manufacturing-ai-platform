"""현장 단위 회사의 견적 → 작업지시 길과 "지금 처리할 것" (QTE-03, PRC-01, HUB-02).

부재 목록 → 구역 × 규격 건. 공통 방식(견적 한 건 = 작업지시 한 건)은 tests/test_flow.py가 본다.
"""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.companies.onetouch.test_qte_site_api import _company, _customers, _masters, _post
from tests.companies.onetouch.test_qte_site_quote_api import _confirmed_list, _lines, _site
from tests.flow_helpers import finish_estimate as _finish
from tests.flow_helpers import make_estimate as _make
from tests.helpers import CSRF
from tests.order_helpers import admin_client, override_settings, role_client
from tests.test_flow import _work

MakeClient = Callable[[], TestClient]


@pytest.fixture
def site_company() -> Iterator[None]:
    with override_settings(company=_company(True)):
        yield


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
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, first)
    draft = _post(client, f"/qte/sites/{site['id']}/member-lists", _lines())
    made = _make(client, "member_list", draft["id"], quote_date="2026-04-07")
    bolt = next(s for s in made["sections"] if s["key"] == "bolts")["lines"][0]["line_key"]
    done = _finish(client, made, {(bolt, "quantity"): "100", ("transport:1", "price"): "300000"})
    assert done.status_code == 200, done.text
    estimate_id = done.json()["id"]
    blocked = _work(client, estimate_id)
    assert blocked.status_code == 409 and "부재 목록" in blocked.json()["detail"]
    # 막히기 전에 알린다: 자료 고르기, 견적, 할 일, 서류 묶음이 같은 안내와 주소를 준다
    step = {
        "message": "부재 목록을 먼저 확정해 주세요",
        "link": f"/qte-02?site={site['id']}",
        "action": "부재 목록 확정하기",
    }
    assert made["first_step"] == step

    def source() -> Any:
        params = {"source_type": "member_list"}
        return client.get("/qte/estimate-sources", params=params).json()["items"][0]

    assert source()["first_step"] == step
    assert client.get("/flow/todos").json()["work_orders_to_make"][0]["first_step"] == step
    chain = client.get(f"/flow/estimates/{estimate_id}/chain").json()
    assert chain["first_step"] == step and chain["next_step"] == "부재 목록 확정하기"
    # 첫 화면의 할 일도 같은 순서: 부재 목록 확정이 맨 앞이고, 작업지시 줄도 그 화면으로 간다
    sections = client.get("/flow/home").json()["sections"]
    filled = [s["key"] for s in sections if s["total"]]
    assert filled[0] == "members_open"
    todo = next(s for s in sections if s["key"] == "work_todo")["rows"][0]
    assert todo["link"] == step["link"] and todo["action"] == step["action"]
    # 확정하면 안내가 사라지고 작업지시를 만들 수 있다
    confirm = client.post(f"/qte/member-lists/{draft['id']}/confirm", headers=CSRF)
    assert confirm.status_code == 200, confirm.text
    assert source()["first_step"] is None
    assert client.get(f"/qte/estimates/{estimate_id}").json()["first_step"] is None
    assert _work(client, estimate_id).status_code == 201


def test_board_sites_move_through_steps(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """지금 처리할 것(현장 단위): 도면 → 부재 목록 → 견적 → 작업지시 → 생산·출하로 단계가 바뀐다."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, first)

    def state() -> tuple[str, str]:
        board = client.get("/flow/board").json()
        assert board["kind"] == "sites"
        (item,) = board["items"]
        assert item["no"] == site["site_no"]
        return item["state"], item["next_step"]

    assert state() == ("drawing", "도면 올리기")
    draft = _post(client, f"/qte/sites/{site['id']}/member-lists", _lines())
    assert state() == ("members", "부재 목록 확인·확정")
    confirmed = client.post(f"/qte/member-lists/{draft['id']}/confirm", headers=CSRF)
    assert confirmed.status_code == 200
    assert state() == ("estimate", "견적 작성·확정")
    made = _make(client, "member_list", draft["id"], quote_date="2026-04-07")
    bolt = next(s for s in made["sections"] if s["key"] == "bolts")["lines"][0]["line_key"]
    done = _finish(client, made, {(bolt, "quantity"): "100", ("transport:1", "price"): "300000"})
    assert done.status_code == 200, done.text
    assert state() == ("work", "작업지시 만들기")
    assert _work(client, done.json()["id"]).status_code == 201
    assert state() == ("produce", "공정 실적 넣기")
    # 현장 창에 보이는 사실: 견적 합계, 견적 확정일, 부재 줄 수
    (item,) = client.get("/flow/board").json()["items"]
    facts = {f["label"]: f["value"] for f in item["facts"]}
    assert set(facts) == {"견적 합계", "견적 확정일", "부재 줄 수"}
    assert (
        facts["견적 합계"].endswith("원") and facts["부재 줄 수"] == f"{len(_lines()['lines'])}줄"
    )
    assert item["can_act"] is True


def test_board_sites_by_role(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """HUB-02·PRC-01: 첫 화면의 현장 목록은 역할의 단계만, 금액은 볼 수 있는 역할에게만.

    실패 경로: 권한 없는 다음 할 일에는 단추를 주지 않는다(can_act = False).
    """
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, first)
    draft = _post(client, f"/qte/sites/{site['id']}/member-lists", _lines())
    assert client.post(f"/qte/member-lists/{draft['id']}/confirm", headers=CSRF).status_code == 200
    made = _make(client, "member_list", draft["id"], quote_date="2026-04-07")
    bolt = next(s for s in made["sections"] if s["key"] == "bolts")["lines"][0]["line_key"]
    done = _finish(client, made, {(bolt, "quantity"): "100", ("transport:1", "price"): "300000"})
    assert done.status_code == 200, done.text  # 단계 = 작업지시 만들기

    def home(login_id: str, role: str) -> dict[str, Any]:
        other = role_client(make_client, test_engine, login_id, role)
        board: dict[str, Any] = other.get("/flow/board", params={"scope": "home"}).json()
        return board

    production = home("prod1", "production")
    assert [s["code"] for s in production["states"]] == ["work", "produce"]
    (item,) = production["items"]
    assert (item["state"], item["can_act"]) == ("work", True)
    # 생산 담당은 금액을 볼 수 있는 역할이다: 견적 합계가 있다
    assert "견적 합계" in {f["label"] for f in item["facts"]}
    # 영업·견적: 도면·부재 목록·견적 단계만. 작업지시 단계의 현장은 첫 화면에 없다
    estimator = home("est1", "estimator")
    assert [s["code"] for s in estimator["states"]] == ["drawing", "members", "estimate"]
    assert estimator["items"] == []
    # 입고·출하: 생산·출하 단계만
    logistics = home("logi1", "logistics")
    assert [s["code"] for s in logistics["states"]] == ["produce"] and logistics["items"] == []
    # 조회: 모두 보되 단추가 없다
    (seen,) = home("view1", "viewer")["items"]
    assert (seen["state"], seen["can_act"]) == ("work", False)
    # 조회는 금액을 보지 못한다: 견적 합계는 없고 확정일·부재 줄 수만 있다
    assert {f["label"] for f in seen["facts"]} == {"견적 확정일", "부재 줄 수"}
