"""견적 구조 원가를 쓰는 회사의 견적 도구 테스트 (QTE-03). 값은 모두 가상 값이다.

- 도면 BOM → 원재료비·제작비는 값이 나오고 제어반·운반·설치는 없음(빨강),
  관리비·이윤 비율과 계산 규칙은 회사 기본값(추정). 값을 넣고 확정하면 다음 견적에 추천으로 나온다.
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
from tests.companies.kyungdong.test_qte_bom import make_bom, ready_drawing
from tests.companies.kyungdong.test_qte_cost_structure import STRUCTURED, setup_structured
from tests.conftest import company_drawing_attached
from tests.flow_helpers import ClientCaller, finish_estimate, lines_of, make_estimate, post
from tests.flow_helpers import summary_of as _summary
from tests.helpers import CSRF
from tests.order_helpers import admin_client, override_settings
from tests.test_estimate import _cell, _edit

MakeClient = Callable[[], TestClient]
D = Decimal
_make = make_estimate
_lines = lines_of
_finish = finish_estimate
_post = post


def _structured_company() -> str:
    """견적 구조 원가와 견적 도구가 있는 회사."""
    for code in installed_companies():
        profile = load_profile(code)
        if profile.cost_structure == "quote_structure" and profile.estimate_module:
            return code
    raise AssertionError("견적 구조 원가와 견적 도구가 있는 회사 프로필이 없습니다.")


def _structured_kit() -> EstimateKit:
    kit = importlib.import_module(load_profile(_structured_company()).estimate_module).KIT
    assert isinstance(kit, EstimateKit)
    return kit


@pytest.fixture
def structured(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """테스트 전용 회사의 가상 기초데이터 위에서 견적 구조 회사의 견적 도구를 돌린다."""
    kit = _structured_kit()
    monkeypatch.setattr("app.estimate_api.kit_for", lambda settings: kit)
    # 가상 도면과 표준 BOM 산식은 한 회사의 도면 정의로 돈다(tests/conftest.py)
    with company_drawing_attached(), override_settings(**STRUCTURED):
        yield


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
    # 제작 인원·일수는 도면의 설비 종류·크기에 맞는 작업량 기준 줄의 값(회사 기준, 확실),
    # 비율과 규칙은 회사 기본값(추정)
    work = _lines(made, "fabrication")[0]
    persons = next(c for c in work["cells"] if c["field"] == "persons")
    assert (persons["state"], persons["origin"]) == ("sure", "standard")
    assert _cell(made, "admin", "percent")["origin"] == "default"
    assert _cell(made, "rule", "rounding")["state"] == "estimated"
    # 없음 5건 = 값 3건(제어반, 운반, 설치) + 비어 있는 필수 머리 칸 2건(받는 곳, 유효기간)
    assert made["missing_count"] == 5 and made["estimated_count"] >= 5
    assert len(made["head_missing"]) == 2
    body = summary["material"] + summary["purchase"] + summary["fabrication"]
    assert summary["body"] == body
    assert D(made["total_amount"]) == body + summary["admin"] + summary["profit"]
    # 실패 경로: 단위 칸은 여기서 고칠 수 없다
    unit = next(c for c in _lines(made, "material")[0]["cells"] if c["field"] == "unit")
    assert _edit(client, made, unit, text_value="장").status_code == 422
    blocked = client.post(f"/qte/estimates/{made['id']}/confirm", headers=CSRF)
    assert blocked.status_code == 409


def _field(line: dict[str, Any], name: str) -> dict[str, Any]:
    found: dict[str, Any] = next(c for c in line["cells"] if c["field"] == name)
    return found


def test_qte03_amount_is_shown_quantity_times_unit_price(
    make_client: MakeClient, test_engine: Engine, structured: None
) -> None:
    """QTE-03: 금액 = 화면에 보이는 수량(소수 둘째 자리 반올림) × 단가, 원 단위 반올림.

    손으로 계산한 값과 같아야 한다: 166.71 × 6,500 = 1,083,615원, 37.92 × 6,500 = 246,480원.
    (긴 수량 그대로 곱하면 1,083,647원, 246,469원이 되어 화면의 수량과 맞지 않는다.)
    """
    kit = _structured_kit()
    module = importlib.import_module(kit.compute.__module__)
    assert module.shown_quantity(D("166.7149")) == D("166.71")
    assert module.shown_quantity(D("37.9183")) == D("37.92")
    assert module.shown_quantity(D("0.005")) == D("0.01")  # 5는 올린다
    assert module.shown_quantity(D("0.0049")) == D("0.00")

    client = admin_client(make_client, test_engine)
    setup_structured(client, test_engine)
    made = _make(client, "bom", make_bom(client, ready_drawing(client, test_engine))["id"])
    # 처음 만든 견적: 줄마다 저장된 수량이 소수 둘째 자리까지이고, 금액은 그 수량 × 단가다
    lines = _lines(made, "material")
    assert lines
    for line in lines:
        quantity, price = D(_field(line, "quantity")["value"]), _field(line, "unit_price")["value"]
        assert quantity == quantity.quantize(D("0.01"))
        expected = (quantity * D(price or 0)).quantize(D(1), rounding="ROUND_HALF_UP")
        assert D(line["amount"]) == expected

    # 사람이 긴 수량을 넣어도 금액은 보이는 수량으로 계산한다(손 계산과 같다)
    first, second = lines[0], lines[1]
    for line, typed, by_hand in ((first, "166.7149", 1083615), (second, "37.9183", 246480)):
        assert _edit(client, made, _field(line, "quantity"), value=typed).status_code == 200
        edited = _edit(client, made, _field(line, "unit_price"), value="6500")
        assert edited.status_code == 200, edited.text
        key = line["line_key"]
        now = next(x for x in _lines(edited.json(), "material") if x["line_key"] == key)
        assert D(now["amount"]) == by_hand
    body = edited.json()
    rows = {x["line_key"]: x for x in _lines(body, "material")}
    assert _summary(body)["material"] == sum(D(x["amount"]) for x in rows.values())
    assert D(rows[first["line_key"]]["amount"]) == 1083615
    # 실패 경로: 숫자가 아닌 수량은 받지 않는다
    assert _edit(client, made, _field(first, "quantity"), value="많이").status_code == 422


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
    # 제작 인원은 지난 견적에서 고친 값(4)보다 회사 작업량 기준표(크기에 맞는 줄)가 먼저다
    persons = _cell(second, work_key, "persons")
    assert (persons["origin"], D(persons["value"])) == ("standard", D(1))
    # 값의 없음은 0건이고, 새 견적이라 필수 머리 칸 2건(받는 곳, 유효기간)만 비어 있다
    assert second["missing_count"] == 2
    assert not any(item["state"] == "missing" for item in second["checklist"])


def test_qte03_structured_failures(
    make_client: MakeClient, test_engine: Engine, structured: None
) -> None:
    """QTE-03 실패 경로: 없는 BOM과 다른 출처 종류는 422이고 견적이 남지 않는다."""
    client = admin_client(make_client, test_engine)
    setup_structured(client, test_engine)
    _post(client, "/qte/estimates", {"source_type": "bom", "source_id": 999999}, 422)
    _post(client, "/qte/estimates", {"source_type": "sample", "source_id": 1}, 422)
    assert client.get("/qte/estimates").json()["items"] == []


def test_qte03_synthetic_history_structured(
    make_client: MakeClient, test_engine: Engine, structured: None
) -> None:
    """QTE-03: 견적 구조 회사의 가상 견적 이력 뒤에는 제어반·운반이 추정으로 나온다."""
    client = admin_client(make_client, test_engine)
    setup_structured(client, test_engine)
    bom = make_bom(client, ready_drawing(client, test_engine))
    module: Any = company_module(_structured_company(), "estimate_history")
    assert module is not None
    today = date(2026, 10, 1)
    out = estimate_history.run(ClientCaller(client), module.VALUES, today)
    assert out == [f"확정한 가상 견적 {estimate_history.DEFAULT_COUNT}건"]
    made = _make(client, "bom", bom["id"], quote_date=today.isoformat())
    for section in ("control", "transport"):
        states = {_cell(made, line["line_key"], "price")["state"] for line in _lines(made, section)}
        assert states == {"estimated"}, section
