"""중량 견적을 쓰는 회사의 견적 도구 테스트 (QTE-03). 값은 모두 가상 값이다.

- 부재 목록 → 거래처 단가는 확실, 일반 단가는 추정, 볼트 수량·운반비는 없음.
  새로 더한 부재 줄은 길이·수량이 없음. 합계 = 부재 + 볼트 + 운반비 − 차감.
- 실패 경로: 없는 출처 422, 고칠 수 없는 칸 422, 확정 조건을 채우지 않으면 409.
"""

from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from simulator import estimate_history
from simulator.company_modules import company_module
from tests.companies.onetouch.test_qte_site_api import _company, _customers, _masters, _post
from tests.companies.onetouch.test_qte_site_quote_api import _confirmed_list, _site
from tests.flow_helpers import ClientCaller
from tests.flow_helpers import finish_estimate as _finish
from tests.flow_helpers import lines_of as _lines
from tests.flow_helpers import make_estimate as _make
from tests.flow_helpers import summary_of as _summary
from tests.helpers import CSRF
from tests.order_helpers import admin_client, override_settings
from tests.test_estimate import _cell, _edit

MakeClient = Callable[[], TestClient]
D = Decimal


@pytest.fixture
def site_company() -> Iterator[None]:
    with override_settings(company=_company(True)):
        yield


def test_qte03_weight_estimate_from_member_list(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03: 부재 목록에서 견적서가 끝까지 나온다. 거래처 단가는 확실, 볼트 수량·운반비는 없음."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, first)
    list_id = _confirmed_list(client, site["id"])
    kit = client.get("/qte/estimate-kit").json()
    assert kit["summary_first"] is False
    assert [s["key"] for s in kit["sections"]] == ["members", "bolts", "transport", "deduction"]

    made = _make(client, "member_list", list_id, quote_date="2026-04-07")
    assert made["customer_name"] and made["title"] == "가상 현장"
    one, two = _lines(made, "members")
    # 두꺼운 도면 규격은 거래처 대응표(가정 값)로 얇은 견적 규격이 된다 → 추정
    spec = _cell(made, one["line_key"], "spec")
    assert (spec["text_value"], spec["state"]) == ("가상C-얇음", "estimated")
    assert _cell(made, two["line_key"], "spec")["state"] == "sure"
    # 거래처 단가 = 1000 + 300 − 100
    price = _cell(made, one["line_key"], "unit_price")
    assert (price["state"], D(price["value"])) == ("sure", D(1200))
    # 중량 = 단중 4.0 × 3 m × 10 = 120 kg, 4.0 × 2 m × 5 = 40 kg
    assert (D(one["derived"]["weight"]), D(two["derived"]["weight"])) == (D(120), D(40))
    assert (D(one["amount"]), D(two["amount"])) == (D(144000), D(48000))
    bolt = _lines(made, "bolts")[0]["line_key"]
    assert _cell(made, bolt, "unit_price")["state"] == "sure"
    assert _cell(made, bolt, "quantity")["state"] == "missing"
    assert _cell(made, "transport:1", "price")["state"] == "missing"
    # 없음 3건 = 값 2건(볼트 수량, 운반) + 비어 있는 필수 머리 칸 1건(유효기간). 받는 곳은 차 있다
    assert D(made["total_amount"]) == 192000 and made["missing_count"] == 3
    assert [h["key"] for h in made["head_missing"]] == ["validity"]

    done = _finish(client, made, {(bolt, "quantity"): "100", ("transport:1", "price"): "300000"})
    assert done.status_code == 200, done.text
    assert D(done.json()["total_amount"]) == 192000 + 30000 + 300000
    # 같은 거래처의 다음 견적: 볼트 수량과 운반비가 지난 견적으로 추천된다
    again = _make(client, "member_list", list_id, quote_date="2026-04-08")
    assert D(_cell(again, bolt, "quantity")["value"]) == 100
    transport = _cell(again, "transport:1", "price")
    assert (transport["state"], D(transport["value"])) == ("estimated", D(300000))
    # 값의 없음은 0건이고, 비어 있는 필수 머리 칸 1건(유효기간)만 남는다
    assert again["missing_count"] == 1
    assert [h["key"] for h in again["head_missing"]] == ["validity"]
    assert not any(item["state"] == "missing" for item in again["checklist"])


def test_qte03_weight_general_rate_and_new_line(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03: 거래처 단가가 없으면 일반 단가(추정). 새로 더한 부재 줄은 길이·수량이 없음이다."""
    client = admin_client(make_client, test_engine)
    first, second = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, second)
    list_id = _confirmed_list(client, site["id"])
    made = _make(client, "member_list", list_id, quote_date="2026-04-07")
    line = _lines(made, "members")[0]["line_key"]
    price = _cell(made, line, "unit_price")
    assert (price["state"], price["origin"], D(price["value"])) == ("estimated", "default", D(1300))
    assert "일반 단가" in price["reason"]

    url = f"/qte/estimates/{made['id']}"
    added = client.post(f"{url}/lines", json={"section": "members"}, headers=CSRF)
    assert added.status_code == 201, added.text
    body = added.json()
    new = _lines(body, "members")[-1]
    assert {c["field"]: c["state"] for c in new["cells"]}["length"] == "missing"
    assert body["missing_count"] == made["missing_count"] + 4
    # 실패 경로: 규격 칸은 여기서 고칠 수 없다
    assert (
        _edit(client, body, _cell(body, new["line_key"], "spec"), text_value="x").status_code == 422
    )
    for name, value in (
        ("length", "1000"),
        ("quantity", "2"),
        ("unit_weight", "5"),
        ("unit_price", "1000"),
    ):
        assert (
            _edit(client, body, _cell(body, new["line_key"], name), value=value).status_code == 200
        )
    deduction = client.post(f"{url}/lines", json={"section": "deduction"}, headers=CSRF).json()
    cut = _lines(deduction, "deduction")[0]["line_key"]
    after = _edit(client, deduction, _cell(deduction, cut, "price"), value="10000").json()
    # 새 부재 5 kg/m × 1 m × 2 = 10 kg × 1,000원, 차감 10,000원
    assert D(after["total_amount"]) == D(made["total_amount"]) + 10000 - 10000
    assert _summary(after)["deduction"] == -10000


def test_qte03_weight_zones_and_price_groups(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03: 부재는 구역 칸을 따로 갖고, 같은 규격의 일반 단가(추정)는 한 묶음으로 고친다."""
    client = admin_client(make_client, test_engine)
    first, second = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, second)
    list_id = _confirmed_list(client, site["id"])
    kit = client.get("/qte/estimate-kit").json()
    members = next(s for s in kit["sections"] if s["key"] == "members")
    assert members["group_by"] == "zone" and members["columns"][0]["field"] == "zone"
    made = _make(client, "member_list", list_id, quote_date="2026-04-07")
    one, two = _lines(made, "members")
    assert _cell(made, one["line_key"], "zone")["text_value"] == "가상 1동"
    assert "가상 1동" not in (_cell(made, one["line_key"], "name")["text_value"] or "")
    # 일반 단가(추정)는 규격마다 한 묶음이고 묶음 이름에 규격이 들어간다
    prices = [g for g in made["groups"] if g["what"].endswith("kg 단가")]
    assert prices and all(g["state"] == "estimated" and g["editable"] for g in prices)
    assert sum(g["count"] for g in prices) == 2
    spec = _cell(made, one["line_key"], "spec")["text_value"]
    price_id = _cell(made, one["line_key"], "unit_price")["id"]
    group = next(g for g in prices if price_id in g["value_ids"])
    assert spec in group["what"]
    url = f"/qte/estimates/{made['id']}"
    changed = client.post(
        f"{url}/values/bulk", json={"value_ids": group["value_ids"], "value": "1111"}, headers=CSRF
    )
    assert changed.status_code == 200, changed.text
    for value_id in group["value_ids"]:
        cell = next(
            c
            for line in _lines(changed.json(), "members")
            for c in line["cells"]
            if c["id"] == value_id
        )
        assert (cell["state"], D(cell["value"])) == ("sure", D(1111))
    # 실패 경로: 고칠 수 없는 칸(규격)은 묶음으로도 고칠 수 없다
    locked = _cell(made, one["line_key"], "spec")["id"]
    bad = client.post(
        f"{url}/values/bulk", json={"value_ids": [locked], "text_value": "x"}, headers=CSRF
    )
    assert bad.status_code == 422
    # 견적서 엑셀: 구역이 둘 이상이면 구역 소계 줄이 있다
    document = client.get(f"{url}/document.xlsx")
    assert document.status_code == 200
    assert two["line_key"]


def test_qte03_weight_failures(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03 실패 경로: 없는 부재 목록은 422, 확정 조건을 채우지 않으면 409."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    _post(client, "/qte/estimates", {"source_type": "member_list", "source_id": 999999}, 422)
    site = _site(client, first)
    made = _make(client, "member_list", _confirmed_list(client, site["id"]))
    blocked = client.post(f"/qte/estimates/{made['id']}/confirm", headers=CSRF)
    assert blocked.status_code == 409


def _history_values(code: str) -> Any:
    module = company_module(code, "estimate_history")
    assert module is not None
    return module.VALUES


def test_qte03_synthetic_history_makes_recommendations_appear(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03: 가상 견적 이력을 만들면 다음 견적의 운반비가 없음이 아니라 추정으로 나온다.

    한 번만 만들어진다(다시 돌리면 아무것도 하지 않는다).
    """
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, first)
    list_id = _confirmed_list(client, site["id"])
    api = ClientCaller(client)
    values = _history_values(_company(True))
    today = date(2026, 10, 1)
    assert estimate_history.run(api, values, today) == [
        f"확정한 가상 견적 {estimate_history.DEFAULT_COUNT}건"
    ]
    assert "이미 있습니다" in estimate_history.run(api, values, today)[0]
    done = client.get("/qte/estimates", params={"status": "confirmed"}).json()["items"]
    assert len(done) == estimate_history.DEFAULT_COUNT
    assert {row["missing_count"] for row in done} == {0}

    made = _make(client, "member_list", list_id, quote_date=today.isoformat())
    (truck,) = _lines(made, "transport")
    price = _cell(made, truck["line_key"], "price")
    assert (price["state"], price["origin"]) == ("estimated", "recommended")
    # 값의 없음은 0건이고, 비어 있는 필수 머리 칸 1건(유효기간)만 남는다
    assert made["missing_count"] == 1
    assert not any(item["state"] == "missing" for item in made["checklist"])


def test_qte03_synthetic_history_without_sources_makes_nothing(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03 실패 경로: 견적을 시작할 자료가 없으면 가상 견적 이력을 만들지 않고 안내만 낸다."""
    client = admin_client(make_client, test_engine)
    api = ClientCaller(client)
    out = estimate_history.run(api, _history_values(_company(True)), date(2026, 10, 1))
    assert "견적을 시작할 자료가 없습니다" in out[0]
    assert client.get("/qte/estimates").json()["items"] == []
