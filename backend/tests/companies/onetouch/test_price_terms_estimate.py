"""회신을 반영한 견적 테스트 (QTE-02, QTE-03). 등급·단가·두께·금액은 모두 지어낸 값이다.

- 정상 경로: 등급 단가와 두께 규칙으로 견적이 채워짐, 운반비 기준표에서 고르기·가감·상차도,
  네고 줄과 네고 전 합계, 견적서 엑셀에는 이유와 넣은 사람이 없음,
  단가가 바뀌어도 확정한 견적은 그대로.
- 실패 경로: 협의 거래처는 지난 견적이 있어도 추천하지 않음, 이유 없는 네고·가감은 확정 409,
  생산 담당은 단가와 견적을 볼 수 없음 403.
"""

import io
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import Engine

from app.companies.onetouch.estimate import NEED_ADJUST_REASON, NEED_NEGO_REASON
from app.company import load_profile
from tests.companies.onetouch.test_qte_site_api import (
    _customers,
    _post,
    _spec,
    site_company,
)
from tests.companies.onetouch.test_qte_site_quote_api import _site
from tests.flow_helpers import finish_estimate, lines_of, make_estimate, summary_of
from tests.helpers import CSRF
from tests.order_helpers import admin_client, role_client
from tests.test_estimate import _cell, _edit

__all__ = ["site_company"]
MakeClient = Callable[[], TestClient]
D = Decimal


def _save(client: TestClient, path: str, **body: Any) -> None:
    _post(client, f"/qte/{path}", body, 200)


def _ready(client: TestClient, customer: str, **term: Any) -> int:
    """도면 2.1T, 견적 2.3T인 규격 둘과 등급 단가, 타공·무타공 부재 두 줄이 있는 확정 목록."""
    _post(client, "/qte/member-specs", _spec("시험C-2.1", "2.1", "4.5"))
    _post(client, "/qte/member-specs", _spec("시험C-2.3", "2.3", "5.0"))
    _save(client, "thickness-rules", drawing_thickness="2.1", quote_thickness="2.3")
    for punched, price in ((True, "1700"), (False, "1600")):
        _save(
            client,
            "grade-rates",
            grade="시험",
            shape="c_channel",
            is_punched=punched,
            valid_from="2026-01-01",
            price_per_kg=price,
        )
    _save(client, "price-terms", customer_code=customer, valid_from="2026-01-01", **term)
    site = _site(client, customer)
    lines = [
        {
            "zone": "1동",
            "name": f"부재{number}",
            "spec_code": "시험C-2.1",
            "length_mm": "2000",
            "quantity": "10",
            "is_punched": punched,
        }
        for number, punched in enumerate((True, False), start=1)
    ]
    made = _post(client, f"/qte/sites/{site['id']}/member-lists", {"lines": lines})
    list_id: int = made["id"]
    _post(client, f"/qte/member-lists/{list_id}/confirm", {}, 200)
    return list_id


def _quote(client: TestClient, list_id: int, **more: Any) -> dict[str, Any]:
    made: dict[str, Any] = make_estimate(
        client, "member_list", list_id, quote_date="2026-04-07", **more
    )
    return made


def test_qte03_grade_thickness_transport_and_nego(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03: 등급 단가·견적 두께로 채우고, 운반비와 네고를 이유와 함께 남긴다."""
    client = admin_client(make_client, test_engine)
    customer, _ = _customers(client, test_engine)
    list_id = _ready(client, customer, method="grade", grade="시험")
    _save(
        client,
        "transport-rates",
        vehicle="5톤",
        region="가지역",
        valid_from="2026-01-01",
        amount="200000",
    )
    made = _quote(client, list_id)
    one, two = (line["line_key"] for line in lines_of(made, "members"))
    spec = _cell(made, one, "spec")
    assert (spec["text_value"], spec["state"], spec["origin"]) == ("시험C-2.3", "sure", "standard")
    assert "2.1T → 견적 2.3T" in spec["reason"]
    prices = [_cell(made, key, "unit_price") for key in (one, two)]
    assert [D(p["value"]) for p in prices] == [D(1700), D(1600)]
    assert {(p["state"], p["origin"]) for p in prices} == {("sure", "standard")}
    # 중량 = 5.0 kg/m × 2 m × 10 = 100 kg
    assert D(made["total_amount"]) == 170000 + 160000

    url = f"/qte/estimates/{made['id']}"
    options = client.get(f"{url}/presets", params={"section": "transport"}).json()["items"]
    assert [(o["label"], D(o["amount"])) for o in options] == [
        ("가지역 5톤", D(200000)),
        ("운반비 별도(상차도)", D(0)),
    ]
    body = {"section": "transport", "preset": options[0]["key"]}
    picked = client.post(f"{url}/lines", json=body, headers=CSRF).json()
    # 아직 확인하지 않은 처음의 운반비 줄은 고른 줄로 바뀐다
    (truck,) = (line["line_key"] for line in lines_of(picked, "transport"))
    cheaper = _edit(client, picked, _cell(picked, truck, "adjust"), value="-30000").json()
    assert summary_of(cheaper)["transport"] == 170000
    assert NEED_ADJUST_REASON in cheaper["blockers"]
    _edit(client, cheaper, _cell(cheaper, truck, "reason"), text_value="짧은 거리")

    cut = client.post(f"{url}/lines", json={"section": "deduction"}, headers=CSRF).json()
    (nego,) = (line["line_key"] for line in lines_of(cut, "deduction"))
    cut = _edit(client, cut, _cell(cut, nego, "price"), value="10000").json()
    assert NEED_ADJUST_REASON not in cut["blockers"] and NEED_NEGO_REASON in cut["blockers"]
    assert lines_of(cut, "deduction")[0]["writer"]
    blocked = client.post(f"{url}/confirm", headers=CSRF)
    assert blocked.status_code == 409 and NEED_NEGO_REASON in blocked.json()["detail"]
    _edit(client, cut, _cell(cut, nego, "reason"), text_value="단골 거래")

    done = finish_estimate(client, made, {})
    assert done.status_code == 200, done.text
    summary = summary_of(done.json())
    assert [summary[k] for k in ("before", "deduction", "total")] == [
        D(500000),
        D(-10000),
        D(490000),
    ]
    sheet = load_workbook(io.BytesIO(client.get(f"{url}/document.xlsx").content)).active
    assert sheet is not None
    shown = [value for row in sheet.iter_rows(values_only=True) for value in row if value]
    assert "가지역 5톤" in shown and "네고" in shown
    assert not {"짧은 거리", "단골 거래", "넣은 사람", "가감 이유"} & set(shown)

    # 단가가 바뀌어도 확정한 견적은 그대로다. 새 견적은 새 단가를 쓴다
    _save(
        client,
        "grade-rates",
        grade="시험",
        shape="c_channel",
        is_punched=True,
        valid_from="2026-04-01",
        price_per_kg="1900",
    )
    assert D(client.get(url).json()["total_amount"]) == 490000
    newer = _quote(client, list_id)
    assert D(_cell(newer, one, "unit_price")["value"]) == D(1900)


def test_qte03_negotiated_customer_is_never_guessed(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03 실패 경로: 협의 거래처는 지난 견적·일반 단가가 있어도 늘 비워 두고 사람이 넣는다."""
    client = admin_client(make_client, test_engine)
    customer, _ = _customers(client, test_engine)
    list_id = _ready(client, customer, method="negotiate")
    general = {
        "spec_code": "시험C-2.3",
        "valid_from": "2026-01-01",
        "material_cost_per_kg": "1000",
        "processing_cost_per_kg": "300",
    }
    _post(client, "/qte/weight-rates", general)
    first = _quote(client, list_id)
    keys = [line["line_key"] for line in lines_of(first, "members")]
    filled = {(key, "unit_price"): "1500" for key in keys}
    transport = lines_of(first, "transport")[0]["line_key"]
    done = finish_estimate(client, first, {**filled, (transport, "price"): "100000"})
    assert done.status_code == 200, done.text

    again = _quote(client, list_id)
    for key in keys:
        cell = _cell(again, key, "unit_price")
        assert (cell["state"], cell["value"]) == ("missing", None)
        assert "협의" in cell["reason"]


def test_prc01_new_revision_after_new_estimate(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """PRC-01: 견적을 새 판으로 내면 작업지시서도 새 판이 된다. 견적서에서만 고친 수량은 알린다."""
    client = admin_client(make_client, test_engine)
    customer, _ = _customers(client, test_engine)
    list_id = _ready(client, customer, method="grade", grade="시험")
    first = _quote(client, list_id)
    transport = (lines_of(first, "transport")[0]["line_key"], "price")
    assert finish_estimate(client, first, {transport: "100000"}).status_code == 200
    body = {"order_confirmed_at": "2026-04-08T09:00:00+09:00"}
    made = _post(client, f"/flow/estimates/{first['id']}/work-orders", body)
    site = made["work_orders"][0]["site_id"]
    url = f"/prc/sites/{site}/work-orders"
    assert not client.get(f"{url}/revision").json()["needed"]

    # 새 판: 견적서에서 수량만 고쳤다(부재 목록은 그대로)
    second = _post(client, f"/qte/estimates/{first['id']}/revise", {})
    key = lines_of(second, "members")[0]["line_key"]
    assert finish_estimate(client, second, {(key, "quantity"): "12"}).status_code == 200
    plan = client.get(f"{url}/revision").json()
    assert plan["needed"] and plan["final"].endswith("-2판")
    assert [step["kind"] for step in plan["steps"]] == ["same"]
    assert len(plan["warnings"]) == 1 and "1줄" in plan["warnings"][0]
    done = client.post(f"{url}/revision", json={"final": plan["final"]}, headers=CSRF)
    assert done.status_code == 200, done.text
    assert not done.json()["quote_revised"]
    # 줄이 그대로면 판도 그대로다
    assert [o["revision"] for o in done.json()["items"]] == [1]


def test_qte03_prices_only_for_owner_and_estimator(
    make_client: MakeClient,
    test_engine: Engine,
    site_company: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """QTE-03, ADM-02 실패 경로: 생산 담당은 단가·운반비·견적을 못 보고 견적 담당은 본다."""
    # 금액 권한은 요청 설정이 아니라 실행 환경의 회사 프로필로 정해진다
    profile = load_profile("onetouch")
    monkeypatch.setattr("app.company.profile_for", lambda _settings: profile)
    production = role_client(make_client, test_engine, "production1", "production")
    estimator = role_client(make_client, test_engine, "estimator1", "estimator")
    for path in ("grade-rates", "price-terms", "transport-rates", "estimates"):
        assert production.get(f"/qte/{path}").status_code == 403
        assert estimator.get(f"/qte/{path}").status_code == 200
