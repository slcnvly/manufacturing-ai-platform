"""현장 단위 견적의 기준정보와 단가표 계산 API 테스트 (QTE-03). 값은 모두 가상 값이다.

- 회사 이름은 적지 않는다. 이 구조를 쓰는 회사 프로필을 골라 쓴다(없는 회사에서는 404).
- 정상 경로: 현장 번호, 규격, 대응표, 거래처 단가 → 일반 단가 순서, 차감 줄, 합계(Decimal 일치).
- 실패 경로: 다른 구조의 회사 404, 금액 권한 없는 역할 403·금액 없음, 중복 409, 입력 검증 422,
  단가 없음은 0이 아니라 빠진 입력값.
"""

from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import installed_companies, load_profile
from tests.helpers import CSRF, audit_holds_number, audit_rows, holds_number
from tests.order_helpers import admin_client, override_settings, role_client, seed_master

MakeClient = Callable[[], TestClient]
D = Decimal


def _company(with_module: bool) -> str:
    for code in installed_companies():
        if bool(load_profile(code).weight_quote_module) == with_module:
            return code
    raise AssertionError("조건에 맞는 회사 프로필이 없습니다.")


@pytest.fixture
def site_company() -> Iterator[None]:
    with override_settings(company=_company(True)):
        yield


def _post(client: TestClient, path: str, body: dict[str, Any], expected: int = 201) -> Any:
    response = client.post(path, json=body, headers=CSRF)
    assert response.status_code == expected, response.text
    return response.json()


def _customers(client: TestClient, test_engine: Engine) -> tuple[str, str]:
    """가상 거래처 두 곳의 코드(기준정보는 seed_master가 넣는다)."""
    from simulator.orders import CUSTOMERS

    seed_master(test_engine)
    return CUSTOMERS[0][0], CUSTOMERS[1][0]


def _spec(
    code: str, thickness: str, weight: str | None, shape: str = "c_channel"
) -> dict[str, Any]:
    return {
        "spec_code": code,
        "shape": shape,
        "height": "100",
        "width": "50",
        "thickness": thickness,
        "unit_weight_kg_per_m": weight,
    }


def _masters(client: TestClient, first: str) -> None:
    """가상 규격 둘(도면용 두꺼운 것, 견적용 얇은 것), 대응표, 일반 단가, 거래처 단가, 볼트 단가."""
    _post(client, "/qte/member-specs", _spec("가상C-두꺼움", "2.5", "4.5"))
    _post(client, "/qte/member-specs", _spec("가상C-얇음", "2.0", "4.0"))
    # 대응표는 거래처마다 따로 둔다(가상 거래처 모두에 같은 줄)
    from simulator.orders import CUSTOMERS

    for code, _ in CUSTOMERS:
        mapping = {"drawing_spec_code": "가상C-두꺼움", "quote_spec_code": "가상C-얇음"}
        _post(client, "/qte/spec-mappings", {**mapping, "customer_code": code, "note": "가상"})
    general = {
        "spec_code": "가상C-얇음",
        "valid_from": "2026-01-01",
        "material_cost_per_kg": "1000",
        "processing_cost_per_kg": "300",
    }
    _post(client, "/qte/weight-rates", general)
    _post(
        client,
        "/qte/weight-rates",
        {
            **general,
            "customer_code": first,
            "valid_from": "2026-03-01",
            "valid_to": "2026-06-30",
            "adjustment_per_kg": "-100",
        },
    )
    _post(
        client,
        "/qte/unit-prices",
        {
            "item_code": "가상볼트",
            "item_name": "가상 볼트 세트",
            "valid_from": "2026-01-01",
            "material_cost_each": "250",
            "processing_cost_each": "50",
        },
    )


def _quote(customer: str | None, quote_date: str) -> dict[str, Any]:
    return {
        "customer_code": customer,
        "quote_date": quote_date,
        "members": [
            {
                "name": "가상 부재",
                "spec_code": "가상C-두꺼움",
                "length_mm": "3000",
                "quantity": "10",
            }
        ],
        "units": [{"item_code": "가상볼트", "quantity": "100"}],
        "transports": [{"description": "가상 운반 1대", "amount": "300000"}],
        "deductions": [{"description": "가상 차감", "amount": "50000"}],
    }


# ---------------------------------------------------------------- 현장·규격·대응표


def test_qte03_site_number_is_generated_per_customer_and_month(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03: 현장 번호는 거래처 코드 + 연월 + 순번으로 우리가 만든다."""
    client = admin_client(make_client, test_engine)
    first, second = _customers(client, test_engine)
    body = {"customer_code": first, "name": "가상 현장 가", "first_seen_on": "2026-04-07"}
    a = _post(client, "/qte/sites", body)
    b = _post(client, "/qte/sites", {**body, "name": "가상 현장 나"})
    c = _post(client, "/qte/sites", {**body, "customer_code": second})
    d = _post(client, "/qte/sites", {**body, "first_seen_on": "2026-05-01"})
    assert [x["site_no"] for x in (a, b, c, d)] == [
        f"{first}-2604-001",
        f"{first}-2604-002",
        f"{second}-2604-001",
        f"{first}-2605-001",
    ]
    listed = client.get("/qte/sites").json()["items"]
    assert [s["site_no"] for s in listed] == sorted(x["site_no"] for x in (a, b, c, d))
    assert audit_rows(test_engine, "site.created")[0]["after"]["site_no"] == a["site_no"]
    # 실패 경로: 없는 거래처, 빈 이름
    _post(client, "/qte/sites", {**body, "customer_code": "없는거래처"}, 422)
    _post(client, "/qte/sites", {**body, "name": "  "}, 422)


def test_qte03_member_spec_and_mapping_rules(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03: 규격 등록·수정, 대응표의 고유 조건(거래처 × 도면 규격)과 입력 검증."""
    client = admin_client(make_client, test_engine)
    first, second = _customers(client, test_engine)
    thick = _post(client, "/qte/member-specs", _spec("가상C-두꺼움", "2.5", None))
    _post(client, "/qte/member-specs", _spec("가상C-얇음", "2.0", "4.0"))
    assert thick["unit_weight_kg_per_m"] is None
    _post(client, "/qte/member-specs", _spec("가상C-두꺼움", "2.5", "4.5"), 409)
    _post(client, "/qte/member-specs", _spec("가상-0", "0", "1"), 422)
    updated = client.put(
        f"/qte/member-specs/{thick['id']}", json=_spec("가상C-두꺼움", "2.5", "4.5"), headers=CSRF
    )
    assert updated.status_code == 200 and D(updated.json()["unit_weight_kg_per_m"]) == D("4.5")
    assert (
        client.put("/qte/member-specs/999999", json=_spec("x", "1", "1"), headers=CSRF).status_code
        == 404
    )

    pair = {"drawing_spec_code": "가상C-두꺼움", "quote_spec_code": "가상C-얇음"}
    # 대응표는 거래처별이다: 거래처 없는 줄은 받지 않는다
    _post(client, "/qte/spec-mappings", pair, 422)
    mine = {**pair, "customer_code": first}
    made = _post(client, "/qte/spec-mappings", mine)
    assert made["customer_code"] == first and made["is_assumed"] is True
    _post(client, "/qte/spec-mappings", mine, 409)  # 거래처 × 도면 규격마다 하나
    _post(client, "/qte/spec-mappings", {**pair, "customer_code": second})  # 다른 거래처는 따로
    _post(client, "/qte/spec-mappings", {**mine, "quote_spec_code": "가상C-두꺼움"}, 422)
    _post(client, "/qte/spec-mappings", {**mine, "quote_spec_code": "없는규격"}, 422)
    _post(client, "/qte/spec-mappings", {**pair, "customer_code": "없는거래처"}, 422)
    assert len(client.get("/qte/spec-mappings").json()["items"]) == 2
    assert len(audit_rows(test_engine, "spec_mapping.created")) == 2


# ---------------------------------------------------------------- 단가표와 계산


def test_qte03_quote_uses_mapping_customer_rate_and_deduction(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03: 대응표로 규격을 바꾸고, 기간 안이면 거래처 단가를, 차감 줄은 합계에서 뺀다."""
    client = admin_client(make_client, test_engine)
    first, second = _customers(client, test_engine)
    _masters(client, first)

    body = _post(client, "/qte/site-quotes/calculate", _quote(first, "2026-04-07"), 200)
    member, bolt, transport, deduction = body["lines"]
    assert (member["drawing_spec_code"], member["quote_spec_code"]) == (
        "가상C-두꺼움",
        "가상C-얇음",
    )
    assert member["mapping_assumed"] is True and member["rate_source"] == "customer"
    # 견적 규격의 단중 4.0 × 3m × 10 = 120kg, 거래처 단가 1,000 + 300 − 100 = 1,200
    assert D(member["weight_kg"]) == D(120) and D(member["unit_price"]) == D(1200)
    assert D(member["amount"]) == D(144000)
    assert D(bolt["amount"]) == D(30000) and D(transport["amount"]) == D(300000)
    assert deduction["kind"] == "deduction" and D(deduction["amount"]) == D(-50000)
    assert D(body["deduction_total"]) == D(-50000)
    assert D(body["total"]) == D(144000 + 30000 + 300000 - 50000)
    assert body["missing_inputs"] == [] and body["prices_hidden"] is False
    assert body["notes"] == ["도면 규격 가상C-두꺼움 → 견적 규격 가상C-얇음"]


def test_qte03_quote_falls_back_to_general_rate_and_says_so(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03: 거래처 단가가 없으면(기간 밖, 다른 거래처) 일반 단가를 쓰고 그 사실을 알린다."""
    client = admin_client(make_client, test_engine)
    first, second = _customers(client, test_engine)
    _masters(client, first)
    for customer, quote_date in ((first, "2026-07-01"), (second, "2026-04-07")):
        body = _post(client, "/qte/site-quotes/calculate", _quote(customer, quote_date), 200)
        member = body["lines"][0]
        assert member["rate_source"] == "general" and D(member["unit_price"]) == D(1300)
        assert "협의 단가 없음(일반 단가 사용)" in body["notes"]
        assert D(body["total"]) == D(156000 + 30000 + 300000 - 50000)
    # 거래처를 정하지 않은 견적에는 대응표를 쓰지 않는다(대응표는 거래처별이다).
    # 도면 규격 그대로라 그 규격의 단가가 없으면 빠진 입력값으로 나온다
    plain = _post(client, "/qte/site-quotes/calculate", _quote(None, "2026-04-07"), 200)
    line = plain["lines"][0]
    assert line["quote_spec_code"] == line["drawing_spec_code"] == "가상C-두꺼움"
    assert line["mapping_assumed"] is None and line["rate_source"] is None
    assert "kg당 자재원가: 가상C-두꺼움" in plain["missing_inputs"]
    assert plain["notes"] == []


def test_qte03_missing_rate_is_reported_not_zero(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03 실패 경로: 단가·단중·차감 금액이 없으면 합계가 null이고 빠진 입력값이 나온다."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    quote = _quote(first, "2025-12-31")  # 단가 적용 시작일보다 앞선 견적
    quote["deductions"] = [{"description": "가상 차감"}]
    body = _post(client, "/qte/site-quotes/calculate", quote, 200)
    assert body["total"] is None and body["lines"][0]["amount"] is None
    assert body["lines"][0]["rate_source"] is None
    assert body["missing_inputs"] == [
        "kg당 자재원가: 가상C-얇음",
        "kg당 가공비: 가상C-얇음",
        "개당 자재원가: 가상볼트",
        "개당 가공비: 가상볼트",
        "차감 금액: 가상 차감",
    ]
    assert D(body["lines"][0]["weight_kg"]) == D(120)
    # 없는 규격은 422
    quote["members"][0]["spec_code"] = "없는규격"
    _post(client, "/qte/site-quotes/calculate", quote, 422)


def test_qte03_prices_are_hidden_from_roles_without_price_permission(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03 실패 경로: 금액 권한이 없는 역할은 단가표가 403이고 계산은 중량만 받는다."""
    admin = admin_client(make_client, test_engine)
    first, _ = _customers(admin, test_engine)
    _masters(admin, first)
    viewer = role_client(make_client, test_engine, "site.viewer", "viewer")
    assert viewer.get("/qte/weight-rates").status_code == 403
    assert viewer.get("/qte/unit-prices").status_code == 403
    assert viewer.get("/qte/member-specs").status_code == 200
    assert (
        viewer.post(
            "/qte/member-specs", json=_spec("가상-뷰어", "2", "1"), headers=CSRF
        ).status_code
        == 403
    )
    response = viewer.post(
        "/qte/site-quotes/calculate", json=_quote(first, "2026-04-07"), headers=CSRF
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["prices_hidden"] is True and body["total"] is None
    assert D(body["total_weight_kg"]) == D(120)
    assert all(line["amount"] is None and line["unit_price"] is None for line in body["lines"])
    assert all(line["rate_source"] is None for line in body["lines"])
    assert body["missing_inputs"] == [] and "협의 단가 없음(일반 단가 사용)" not in body["notes"]
    for word in ("144000", "1200", "300000", "50000"):
        assert not holds_number(body, word)
    # 감사 로그에 단가 값이 남지 않는다
    assert not audit_holds_number(test_engine, "1000")


def test_qte03_rate_rules_and_validation(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03 실패 경로: 같은 규격·거래처·시작일의 단가는 하나, 기간·음수 단가 검증, 수정."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    base = {
        "spec_code": "가상C-얇음",
        "valid_from": "2026-01-01",
        "material_cost_per_kg": "1",
        "processing_cost_per_kg": "1",
    }
    _post(client, "/qte/weight-rates", base, 409)
    _post(
        client,
        "/qte/weight-rates",
        {**base, "valid_from": "2026-02-01", "valid_to": "2026-01-01"},
        422,
    )
    _post(
        client,
        "/qte/weight-rates",
        {**base, "valid_from": "2026-02-01", "material_cost_per_kg": "-1"},
        422,
    )
    _post(client, "/qte/weight-rates", {**base, "spec_code": "없는규격"}, 422)
    rates = client.get("/qte/weight-rates").json()["items"]
    assert len(rates) == 2
    general = next(r for r in rates if r["customer_code"] is None)
    changed = client.put(
        f"/qte/weight-rates/{general['id']}",
        json={**base, "processing_cost_per_kg": "400", "material_cost_per_kg": "1000"},
        headers=CSRF,
    )
    assert changed.status_code == 200 and D(changed.json()["processing_cost_per_kg"]) == D(400)
    assert client.put("/qte/weight-rates/999999", json=base, headers=CSRF).status_code == 404
    unit = client.get("/qte/unit-prices").json()["items"][0]
    _post(
        client,
        "/qte/unit-prices",
        {
            k: unit[k]
            for k in (
                "item_code",
                "item_name",
                "valid_from",
                "material_cost_each",
                "processing_cost_each",
            )
        },
        409,
    )


def test_qte03_site_api_is_404_for_company_with_another_structure(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 이 구조를 쓰지 않는 회사에서는 조회·등록·계산이 모두 404다."""
    client = admin_client(make_client, test_engine)
    with override_settings(company=_company(False)):
        for path in (
            "/qte/sites",
            "/qte/member-specs",
            "/qte/spec-mappings",
            "/qte/weight-rates",
            "/qte/unit-prices",
        ):
            assert client.get(path).status_code == 404, path
        assert (
            client.post("/qte/member-specs", json=_spec("가상", "2", "1"), headers=CSRF).status_code
            == 404
        )
        assert (
            client.post(
                "/qte/site-quotes/calculate", json=_quote(None, "2026-04-07"), headers=CSRF
            ).status_code
            == 404
        )


def test_qte03_site_api_requires_login_and_csrf(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03 실패 경로: 로그인하지 않으면 401, CSRF 헤더가 없으면 403이다."""
    assert make_client().get("/qte/sites").status_code == 401
    client = admin_client(make_client, test_engine)
    assert client.post("/qte/member-specs", json=_spec("가상", "2", "1")).status_code == 403
