"""중량 단가 견적 계산과 API 테스트 (QTE-03). 값은 모두 가상 값이다.

- 계산식은 회사 폴더의 모듈에 있다. 회사 이름은 테스트에 적지 않고,
  그 구조를 쓰는 회사 프로필을 골라 쓴다.
- 정상 경로: 중량 줄·개수 줄·운반비 줄의 금액과 합계(Decimal 정확 일치).
- 실패 경로: 빠진 입력값은 0이 아니라 None, 다른 구조의 회사는 404,
  금액 권한이 없으면 금액 없음, 입력 검증.
"""

import importlib
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import installed_companies, load_profile
from tests.helpers import CSRF, holds_number
from tests.order_helpers import admin_client, override_settings, role_client

MakeClient = Callable[[], TestClient]
D = Decimal
PATH = "/qte/weight-quote/calculate"


def _company(with_module: bool) -> str:
    for code in installed_companies():
        if bool(load_profile(code).weight_quote_module) == with_module:
            return code
    raise AssertionError("조건에 맞는 회사 프로필이 없습니다.")


def _engine() -> Any:
    return importlib.import_module(load_profile(_company(True)).weight_quote_module)


def _body() -> dict[str, Any]:
    return {
        "rates": [
            {
                "spec_code": "가상-C-100",
                "unit_weight_kg_per_m": "4.25",
                "material_cost_per_kg": "1000",
                "processing_cost_per_kg": "300",
            },
            {
                "spec_code": "가상-각-100",
                "unit_weight_kg_per_m": "6.5",
                "material_cost_per_kg": "1100",
                "processing_cost_per_kg": "400",
            },
        ],
        "members": [
            {
                "name": "가상 부재 1",
                "spec_code": "가상-C-100",
                "length_mm": "3000",
                "quantity": "10",
            },
            {
                "name": "가상 부재 2",
                "spec_code": "가상-각-100",
                "length_mm": "2345",
                "quantity": "7",
                "adjustment_per_kg": "-50",
            },
        ],
        "units": [
            {
                "name": "가상 볼트 세트",
                "quantity": "200",
                "material_cost_each": "250",
                "processing_cost_each": "50",
                "adjustment_each": "20",
            }
        ],
        "transports": [{"description": "가상 운반 1대", "amount": "300000"}],
    }


# ---------------------------------------------------------------- 계산(순수 함수)


def test_qte03_weight_lines_units_and_transport_add_up() -> None:
    """QTE-03: 줄 중량 = 단중 × 길이 × 수량(kg 반올림), 금액 = 중량 × (자재원가 + 가공비 + 조정)."""
    e = _engine()
    rates = {
        "A": e.SpecRate(D("4.25"), D("1000"), D("300")),
        "B": e.SpecRate(D("6.5"), D("1100"), D("400")),
    }
    result = e.calculate(
        [
            e.MemberLine("부재 1", "A", D("3000"), D("10")),
            e.MemberLine("부재 2", "B", D("2345"), D("7"), D("-50")),
        ],
        [e.UnitLine("볼트 세트", D("200"), D("250"), D("50"), D("20"))],
        [e.TransportLine("운반 1대", D("300000"))],
        rates,
    )
    first, second, bolt, transport = result.lines
    # 4.25 × 3 × 10 = 127.5 → 128kg(5 이상 올림), 128 × 1,300
    assert (first.weight_kg, first.unit_price, first.amount) == (D(128), D(1300), D(166400))
    # 6.5 × 2.345 × 7 = 106.6975 → 107kg, 107 × (1,100 + 400 − 50)
    assert (second.weight_kg, second.unit_price, second.amount) == (D(107), D(1450), D(155150))
    assert (bolt.unit_price, bolt.amount, bolt.weight_kg) == (D(320), D(64000), None)
    assert transport.amount == D(300000)
    assert result.total_weight_kg == D(235)
    assert result.material_total == D(128 * 1000 + 107 * 1100 + 200 * 250)
    assert result.processing_total == D(128 * 300 + 107 * 400 + 200 * 50)
    assert result.transport_total == D(300000)
    assert result.total == D(166400 + 155150 + 64000 + 300000)
    assert result.missing_inputs == ()


def test_qte03_missing_inputs_are_not_zero() -> None:
    """QTE-03 실패 경로: 값이 없는 항목은 0으로 치지 않는다. 그 줄의 금액과 합계가 None이다."""
    e = _engine()
    rates = {
        "A": e.SpecRate(D("4.25"), D("1000"), None),
        "B": e.SpecRate(None, D("1100"), D("400")),
    }
    result = e.calculate(
        [
            e.MemberLine("부재 1", "A", D("3000"), D("10")),
            e.MemberLine("부재 2", "B", D("2000"), D("1")),
            e.MemberLine("부재 3", "없는 규격", D("2000"), D("1")),
        ],
        [e.UnitLine("볼트 세트", D("10"), None, D("50"))],
        [e.TransportLine("운반", None)],
        rates,
    )
    first, second, third, bolt, transport = result.lines
    assert first.weight_kg == D(128) and first.amount is None
    assert first.missing == ("kg당 가공비: A",)
    assert second.weight_kg is None and second.amount is None
    assert second.missing == ("단중: B",)
    assert set(third.missing) == {
        "단중: 없는 규격",
        "kg당 자재원가: 없는 규격",
        "kg당 가공비: 없는 규격",
    }
    assert bolt.amount is None and bolt.missing == ("개당 자재원가: 볼트 세트",)
    assert transport.amount is None and transport.missing == ("운반비: 운반",)
    assert result.total is None and result.total_weight_kg is None
    assert result.material_total is None and result.transport_total is None
    assert len(result.missing_inputs) == 7


def test_qte03_empty_quote_is_zero_not_missing() -> None:
    """QTE-03: 줄이 하나도 없으면 합계 0이고 빠진 입력값이 없다(빠진 것과 없는 것을 구별한다)."""
    result = _engine().calculate([], [], [], {})
    assert result.total == D(0) and result.missing_inputs == ()


# ---------------------------------------------------------------- API


def test_qte03_api_returns_amounts_to_price_roles(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 금액을 볼 수 있는 역할에는 줄 금액과 합계가 나온다."""
    client = admin_client(make_client, test_engine)
    with override_settings(company=_company(True)):
        response = client.post(PATH, json=_body(), headers=CSRF)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["prices_hidden"] is False and body["data_kind"] == "synthetic"
    assert [D(line["amount"]) for line in body["lines"]] == [
        D(166400),
        D(155150),
        D(64000),
        D(300000),
    ]
    assert D(body["total"]) == D(685550) and D(body["total_weight_kg"]) == D(235)
    assert body["missing_inputs"] == []


def test_qte03_api_hides_amounts_from_roles_without_price_permission(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 금액 권한이 없는 역할에는 중량만 나온다(단가를 넣어 보내도 쓰지 않는다)."""
    client = role_client(make_client, test_engine, "weight.viewer", "viewer")
    with override_settings(company=_company(True)):
        response = client.post(PATH, json=_body(), headers=CSRF)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["prices_hidden"] is True
    assert D(body["total_weight_kg"]) == D(235)
    assert body["total"] is None and body["material_total"] is None
    assert body["transport_total"] is None
    for line in body["lines"]:
        assert line["amount"] is None and line["unit_price"] is None
        assert line["material_amount"] is None and line["processing_amount"] is None
    assert body["missing_inputs"] == []
    for word in ("166400", "685550", "300000", "1300"):
        assert not holds_number(body, word)


def test_qte03_api_reports_missing_inputs(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03 실패 경로: 단가가 없으면 합계가 null이고 빠진 입력값 목록이 나온다."""
    body = _body()
    del body["rates"][1]["processing_cost_per_kg"]
    body["transports"] = [{"description": "가상 운반 1대"}]
    client = admin_client(make_client, test_engine)
    with override_settings(company=_company(True)):
        result = client.post(PATH, json=body, headers=CSRF).json()
    assert result["total"] is None
    assert result["missing_inputs"] == ["kg당 가공비: 가상-각-100", "운반비: 가상 운반 1대"]
    assert D(result["lines"][0]["amount"]) == D(166400)
    assert result["lines"][1]["amount"] is None


def test_qte03_api_is_404_for_company_with_another_structure(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 이 구조를 쓰지 않는 회사에서는 404다."""
    client = admin_client(make_client, test_engine)
    with override_settings(company=_company(False)):
        assert client.post(PATH, json=_body(), headers=CSRF).status_code == 404


@pytest.mark.parametrize(
    "change",
    [
        lambda b: b["members"][0].update(length_mm="0"),
        lambda b: b["members"][0].update(quantity="-1"),
        lambda b: b["members"][0].update(name="  "),
        lambda b: b["rates"][0].update(material_cost_per_kg="-1"),
        lambda b: b["rates"].append(dict(b["rates"][0])),
        lambda b: b["units"][0].update(quantity="0"),
        lambda b: b["transports"][0].update(amount="-5"),
    ],
)
def test_qte03_api_rejects_bad_input(
    make_client: MakeClient, test_engine: Engine, change: Callable[[dict[str, Any]], None]
) -> None:
    """QTE-03 실패 경로: 0 이하의 길이·수량, 빈 이름, 음수 단가, 같은 규격 두 번은 422다."""
    body = _body()
    change(body)
    client = admin_client(make_client, test_engine)
    with override_settings(company=_company(True)):
        assert client.post(PATH, json=body, headers=CSRF).status_code == 422


def test_qte03_api_requires_login_and_csrf(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03 실패 경로: 로그인하지 않으면 401, CSRF 헤더가 없으면 403이다."""
    with override_settings(company=_company(True)):
        assert make_client().post(PATH, json=_body(), headers=CSRF).status_code == 401
        client = admin_client(make_client, test_engine)
        assert client.post(PATH, json=_body()).status_code == 403
