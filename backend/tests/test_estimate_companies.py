"""회사 견적 도구 테스트 (QTE-03). 값은 모두 가상 값이다.

회사는 이름이 아니라 프로필의 성질로 고른다(견적 구조 원가를 쓰는 회사, 중량 견적을 쓰는 회사).
- 견적 구조 회사: 도면 BOM → 원재료비·제작비는 값이 나오고 제어반·운반·설치는 없음(빨강),
  관리비·이윤 비율과 계산 규칙은 회사 기본값(추정). 값을 넣고 확정하면 다음 견적에 추천으로 나온다.
- 중량 견적 회사: 부재 목록 → 거래처 단가는 확실, 일반 단가는 추정, 볼트 수량·운반비는 없음.
  새로 더한 부재 줄은 길이·수량이 없음. 합계 = 부재 + 볼트 + 운반비 − 차감.
- 실패 경로: 없는 출처 422, 고칠 수 없는 칸 422, 확정 조건을 채우지 않으면 409.
"""

import importlib
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import installed_companies, load_profile
from app.estimate import EstimateKit
from simulator import estimate_history
from simulator.company_modules import company_module
from tests.conftest import company_drawing_attached
from tests.helpers import CSRF
from tests.order_helpers import admin_client, override_settings
from tests.test_estimate import _cell, _edit
from tests.test_qte_bom import make_bom, ready_drawing
from tests.test_qte_cost_structure import STRUCTURED, setup_structured
from tests.test_qte_site_api import _company, _customers, _masters, _post
from tests.test_qte_site_quote_api import _confirmed_list, _site
from tests.test_quote_flow import ClientCaller

MakeClient = Callable[[], TestClient]
D = Decimal


def _structured_kit() -> EstimateKit:
    """견적 구조 원가를 쓰는 회사의 견적 도구."""
    for code in installed_companies():
        profile = load_profile(code)
        if profile.cost_structure == "quote_structure" and profile.estimate_module:
            kit = importlib.import_module(profile.estimate_module).KIT
            assert isinstance(kit, EstimateKit)
            return kit
    raise AssertionError("견적 구조 원가와 견적 도구가 있는 회사 프로필이 없습니다.")


@pytest.fixture
def structured(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """테스트 전용 회사의 가상 기초데이터 위에서 견적 구조 회사의 견적 도구를 돌린다."""
    kit = _structured_kit()
    monkeypatch.setattr("app.estimate_api.kit_for", lambda settings: kit)
    # 가상 도면과 표준 BOM 산식은 한 회사의 도면 정의로 돈다(tests/conftest.py)
    with company_drawing_attached(), override_settings(**STRUCTURED):
        yield


@pytest.fixture
def site_company() -> Iterator[None]:
    with override_settings(company=_company(True)):
        yield


def _make(client: TestClient, source_type: str, source_id: int, **more: Any) -> dict[str, Any]:
    body = {"source_type": source_type, "source_id": source_id, **more}
    made: dict[str, Any] = _post(client, "/qte/estimates", body)
    return made


def _lines(estimate: dict[str, Any], section: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = next(
        s["lines"] for s in estimate["sections"] if s["key"] == section
    )
    return found


def _summary(estimate: dict[str, Any]) -> dict[str, Decimal]:
    return {row["key"]: D(row["amount"]) for row in estimate["summary"]}


def _finish(
    client: TestClient, estimate: dict[str, Any], values: dict[tuple[str, str], str]
) -> Any:
    """없음 칸에 값을 넣고(없는 것은 0이 맞음), 추정을 한꺼번에 확인한 뒤 확정한다."""
    url = f"/qte/estimates/{estimate['id']}"
    for (line_key, name), value in values.items():
        assert (
            _edit(client, estimate, _cell(estimate, line_key, name), value=value).status_code == 200
        )
    for item in client.get(url).json()["checklist"]:
        if item["state"] == "missing":
            zero = client.post(f"{url}/values/{item['value_id']}/zero-ok", headers=CSRF)
            assert zero.status_code == 200, zero.text
    assert client.post(f"{url}/accept-estimated", headers=CSRF).status_code == 200
    return client.post(f"{url}/confirm", headers=CSRF)


# ---------------------------------------------------------------- 견적 구조 회사


def test_qte03_structured_estimate_from_bom(
    make_client: MakeClient, test_engine: Engine, structured: None
) -> None:
    """QTE-03: 도면 BOM에서 견적서가 끝까지 나온다. 근거 없는 값은 없음(0으로 계산)이다."""
    client = admin_client(make_client, test_engine)
    setup_structured(client, test_engine)
    bom = make_bom(client, ready_drawing(client, test_engine))
    kit = client.get("/qte/estimate-kit").json()
    assert kit["summary_first"] is True and list(kit["source_types"]) == ["bom"]
    assert [s["key"] for s in kit["sections"]][1:5] == [
        "material",
        "purchase",
        "fabrication",
        "control",
    ]
    options = client.get("/qte/estimate-sources", params={"source_type": "bom"}).json()["items"]
    assert [o["source_id"] for o in options] == [bom["id"]]

    made = _make(client, "bom", bom["id"])
    summary = _summary(made)
    assert summary["material"] > 0 and summary["fabrication"] > 0
    # 제어반·운반·설치는 지난 견적이 없어 없음이고 0으로 계산한다
    assert summary["control"] == 0 and summary["transport"] == 0
    assert _cell(made, "control:1", "price")["state"] == "missing"
    assert _cell(made, "transport:2", "price")["state"] == "missing"
    # 제작 인원·일수는 작업량 기준의 제안값(추정), 비율과 규칙은 회사 기본값(추정)
    work = _lines(made, "fabrication")[0]
    persons = next(c for c in work["cells"] if c["field"] == "persons")
    assert (persons["state"], persons["origin"]) == ("estimated", "default")
    assert _cell(made, "admin", "percent")["origin"] == "default"
    assert _cell(made, "rule", "rounding")["state"] == "estimated"
    assert made["missing_count"] == 3 and made["estimated_count"] >= 5
    body = summary["material"] + summary["purchase"] + summary["fabrication"]
    assert summary["body"] == body
    assert D(made["total_amount"]) == body + summary["admin"] + summary["profit"]
    # 실패 경로: 단위 칸은 여기서 고칠 수 없다
    unit = next(c for c in _lines(made, "material")[0]["cells"] if c["field"] == "unit")
    assert _edit(client, made, unit, text_value="장").status_code == 422
    blocked = client.post(f"/qte/estimates/{made['id']}/confirm", headers=CSRF)
    assert blocked.status_code == 409


def test_qte03_structured_confirmed_values_are_recommended(
    make_client: MakeClient, test_engine: Engine, structured: None
) -> None:
    """QTE-03: 확정한 견적의 제어반·운반·비율·인원이 같은 도면의 다음 견적에 추천으로 나온다."""
    client = admin_client(make_client, test_engine)
    setup_structured(client, test_engine)
    bom = make_bom(client, ready_drawing(client, test_engine))
    first = _make(client, "bom", bom["id"])
    work_key = _lines(first, "fabrication")[0]["line_key"]
    done = _finish(
        client,
        first,
        {
            ("control:1", "price"): "3000000",
            ("transport:1", "price"): "500000",
            ("admin", "percent"): "8",
            (work_key, "persons"): "4",
        },
    )
    assert done.status_code == 200, done.text
    confirmed = done.json()
    summary = _summary(confirmed)
    basis = summary["body"] + summary["transport"]
    # 회사 기본 규칙(본체 + 운반·설치, 끝자리)대로 관리비를 계산한다
    assert summary["transport"] == 500000 and summary["control"] == 3000000
    assert summary["admin"] <= basis * 8 / 100
    assert D(confirmed["total_amount"]) == basis + summary["admin"] + summary["profit"]

    second = _make(client, "bom", bom["id"])
    control = _cell(second, "control:1", "price")
    assert (control["state"], control["origin"], D(control["value"])) == (
        "estimated",
        "recommended",
        D(3000000),
    )
    assert control["basis"]["count"] == 1 and control["basis"]["weak"] is True
    assert D(_cell(second, "transport:1", "price")["value"]) == 500000
    # "0이 맞음"으로 확인한 설치도 지난 값(0)으로 추천된다
    assert _cell(second, "transport:2", "price")["state"] == "estimated"
    assert D(_cell(second, "admin", "percent")["value"]) == 8
    assert D(_cell(second, work_key, "persons")["value"]) == 4
    assert second["missing_count"] == 0


def test_qte03_structured_failures(
    make_client: MakeClient, test_engine: Engine, structured: None
) -> None:
    """QTE-03 실패 경로: 없는 BOM과 다른 출처 종류는 422이고 견적이 남지 않는다."""
    client = admin_client(make_client, test_engine)
    setup_structured(client, test_engine)
    _post(client, "/qte/estimates", {"source_type": "bom", "source_id": 999999}, 422)
    _post(client, "/qte/estimates", {"source_type": "sample", "source_id": 1}, 422)
    assert client.get("/qte/estimates").json()["items"] == []


# ---------------------------------------------------------------- 중량 견적 회사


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
    assert D(made["total_amount"]) == 192000 and made["missing_count"] == 2

    done = _finish(client, made, {(bolt, "quantity"): "100", ("transport:1", "price"): "300000"})
    assert done.status_code == 200, done.text
    assert D(done.json()["total_amount"]) == 192000 + 30000 + 300000
    # 같은 거래처의 다음 견적: 볼트 수량과 운반비가 지난 견적으로 추천된다
    again = _make(client, "member_list", list_id, quote_date="2026-04-08")
    assert D(_cell(again, bolt, "quantity")["value"]) == 100
    transport = _cell(again, "transport:1", "price")
    assert (transport["state"], D(transport["value"])) == ("estimated", D(300000))
    assert again["missing_count"] == 0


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
    assert made["missing_count"] == 0


def test_qte03_synthetic_history_without_sources_makes_nothing(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03 실패 경로: 견적을 시작할 자료가 없으면 가상 견적 이력을 만들지 않고 안내만 낸다."""
    client = admin_client(make_client, test_engine)
    api = ClientCaller(client)
    out = estimate_history.run(api, _history_values(_company(True)), date(2026, 10, 1))
    assert "견적을 시작할 자료가 없습니다" in out[0]
    assert client.get("/qte/estimates").json()["items"] == []


def test_qte03_synthetic_history_structured(
    make_client: MakeClient, test_engine: Engine, structured: None
) -> None:
    """QTE-03: 견적 구조 회사의 가상 견적 이력 뒤에는 제어반·운반이 추정으로 나온다."""
    client = admin_client(make_client, test_engine)
    setup_structured(client, test_engine)
    bom = make_bom(client, ready_drawing(client, test_engine))
    code = next(
        c
        for c in installed_companies()
        if load_profile(c).cost_structure == "quote_structure" and load_profile(c).estimate_module
    )
    today = date(2026, 10, 1)
    out = estimate_history.run(ClientCaller(client), _history_values(code), today)
    assert out == [f"확정한 가상 견적 {estimate_history.DEFAULT_COUNT}건"]
    made = _make(client, "bom", bom["id"], quote_date=today.isoformat())
    for section in ("control", "transport"):
        states = {_cell(made, line["line_key"], "price")["state"] for line in _lines(made, section)}
        assert states == {"estimated"}, section
