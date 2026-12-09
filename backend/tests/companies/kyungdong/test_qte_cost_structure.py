"""견적 구조 원가(QTE-03): 운반·설치 줄, 일반관리비·기업이윤, 견적별 입력으로 다시 계산.

금액은 모두 지어낸 값이다(실제 견적서의 금액이 아니다). Decimal로 정확히 비교한다.
"""

from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.company import QuoteOverheadDefaults
from app.qte_cost import QuoteInputs, overhead_amount, overhead_basis
from tests.companies.kyungdong.company_generators import SYNTHETIC_WORK_STANDARDS
from tests.companies.kyungdong.test_qte_bom import make_bom, ready_drawing, setup_baseline
from tests.companies.kyungdong.test_qte_cad import MakeClient
from tests.helpers import CSRF, audit_rows, execute, holds_number
from tests.order_helpers import admin_client, override_settings, role_client

STRUCTURED = {"qte_cost_structure": "quote_structure"}
INPUTS: dict[str, Any] = {
    "transport_amount": "500000",
    "admin_percent": "10",
    "profit_percent": "5",
    "overhead_base": "body_transport",
    "overhead_rounding": "floor_10000",
}


# ---------------------------------------------------------------- 순수 계산


def test_overhead_floor_to_ten_thousand_on_body_plus_transport() -> None:
    """QTE-03: (본체 + 운반·설치) × 비율에서 만 원 미만을 버린다(관리비·이윤 각각)."""
    body, transport = Decimal(8_764_000), Decimal(300_000)
    basis = overhead_basis("body_transport", body=body, fabrication=None, transport=transport)
    assert basis == Decimal(9_064_000)
    admin = overhead_amount(basis, Decimal(10), "floor_10000")  # 906,400 → 900,000
    profit = overhead_amount(basis, Decimal(5), "floor_10000")  # 453,200 → 450,000
    assert (admin, profit) == (Decimal(900_000), Decimal(450_000))
    assert body + transport + admin + profit == Decimal(10_414_000)


@pytest.mark.parametrize(
    ("rounding", "expected"),
    [
        ("none", Decimal("906400")),
        ("floor_10000", Decimal(900_000)),
        ("ceil_1000000", Decimal(1_000_000)),
    ],
)
def test_overhead_rounding_choices(rounding: Any, expected: Decimal) -> None:
    """QTE-03: 끝자리 처리 세 가지(그대로 / 만 원 미만 버림 / 백만 원 올림)."""
    assert overhead_amount(Decimal(9_064_000), Decimal(10), rounding) == expected


def test_overhead_rounding_keeps_exact_multiples() -> None:
    """QTE-03: 이미 단위에 맞는 금액은 올림·버림으로 바뀌지 않는다."""
    assert overhead_amount(Decimal(10_000_000), Decimal(10), "ceil_1000000") == Decimal(1_000_000)
    assert overhead_amount(Decimal(1_000_000), Decimal(5), "floor_10000") == Decimal(50_000)


def test_overhead_basis_choices_and_missing() -> None:
    """QTE-03: 곱하는 바탕 세 가지. 필요한 값이 없으면 0으로 치지 않고 None."""
    values = {"body": Decimal(100), "fabrication": Decimal(60), "transport": Decimal(7)}
    assert overhead_basis("body", **values) == Decimal(100)
    assert overhead_basis("fabrication", **values) == Decimal(60)
    assert overhead_basis("body_transport", **values) == Decimal(107)
    assert (
        overhead_basis("body_transport", body=Decimal(100), fabrication=None, transport=None)
        is None
    )
    assert (
        overhead_basis("fabrication", body=Decimal(100), fabrication=None, transport=Decimal(1))
        is None
    )


def test_quote_inputs_defaults_leave_transport_empty() -> None:
    """QTE-03: 회사 기본값으로 만든 입력은 운반·설치가 "넣지 않음"이다."""
    inputs = QuoteInputs.defaults(
        QuoteOverheadDefaults(Decimal(10), Decimal(5), "body_transport", "floor_10000")
    )
    expected = {**INPUTS, "transport_amount": None, "selections": [], "work": None}
    assert inputs.as_json() == expected


# ---------------------------------------------------------------- API


def setup_structured(client: TestClient, engine: Engine) -> None:
    """가상 기초데이터 + 가상 제작 작업량 기준(견적 구조의 제작비가 계산되게)."""
    setup_baseline(client, engine)
    for standard in SYNTHETIC_WORK_STANDARDS:
        response = client.post("/qte/work-standards", json=standard, headers=CSRF)
        assert response.status_code == 201, response.text


def _count(engine: Engine) -> int:
    """쌓인 원가 계산 행 수."""
    with engine.connect() as connection:
        return int(connection.execute(text("SELECT count(*) FROM rule_quotes")).scalar_one())


def _quote(client: TestClient, bom_id: int) -> dict[str, Any]:
    response = client.get(f"/qte/boms/{bom_id}/quote")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _recalculate(client: TestClient, bom_id: int, **changes: Any) -> Any:
    return client.put(f"/qte/boms/{bom_id}/quote", json={**INPUTS, **changes}, headers=CSRF)


def _by_kind(quote: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    return [line for line in quote["lines"] if line["kind"] == kind]


def test_structured_quote_needs_transport_then_recalculates(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 운반·설치를 넣기 전에는 불완전(0으로 치지 않음), 넣으면 관리비·이윤·합계가 나온다."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        bom = make_bom(client, ready_drawing(client, test_engine))
        first = _quote(client, bom["id"])
        assert first["structure"] == "quote_structure"
        assert first["status"] == "incomplete" and first["total_amount"] is None
        assert first["inputs"]["transport_amount"] is None
        assert _by_kind(first, "indirect") == []
        transport = _by_kind(first, "transport")[0]
        assert transport["amount"] is None and "운반·설치" in transport["missing"][0]
        body = Decimal(first["subtotal_amount"])  # 본체(자재 + 제작)는 이미 계산된다

        response = _recalculate(client, bom["id"])
        assert response.status_code == 200, response.text
        second = response.json()
        assert second["quote_id"] > first["quote_id"]
        assert second["status"] == "complete"
        assert Decimal(second["subtotal_amount"]) == body
        basis = body + Decimal(500_000)
        admin = (basis * Decimal(10) / 100 // 10_000) * 10_000
        profit = (basis * Decimal(5) / 100 // 10_000) * 10_000
        assert Decimal(_by_kind(second, "admin")[0]["amount"]) == admin
        assert Decimal(_by_kind(second, "profit")[0]["amount"]) == profit
        assert Decimal(second["total_amount"]) == basis + admin + profit
        assert {name: second["inputs"][name] for name in INPUTS} == INPUTS
        assert second["inputs"]["selections"] == []
        assert {c["code"] for c in second["overhead_bases"]} == {
            "body",
            "body_transport",
            "fabrication",
        }
        # 앞 계산을 지우지 않는다. 조회는 가장 최근 계산
        assert _count(test_engine) == 2
        assert _quote(client, bom["id"])["quote_id"] == second["quote_id"]
        audit = audit_rows(test_engine, "rule_quote.recalculated")
        assert len(audit) == 1
        assert not holds_number([audit[0]["before"], audit[0]["after"]], "500000")


def test_structured_quote_zero_transport_and_zero_rates(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 운반·설치 0원은 "없음"으로 계산하고, 비율 0인 관리비·이윤은 줄을 만들지 않는다."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        bom = make_bom(client, ready_drawing(client, test_engine))
        response = _recalculate(
            client, bom["id"], transport_amount="0", profit_percent="0", overhead_base="body"
        )
        quote = response.json()
        assert quote["status"] == "complete"
        assert _by_kind(quote, "profit") == []
        body = Decimal(quote["subtotal_amount"])
        admin = (body * Decimal(10) / 100 // 10_000) * 10_000
        assert Decimal(quote["total_amount"]) == body + admin


def test_quote_document_uses_latest_calculation(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 견적서는 가장 최근 계산의 합계로 만든다(다시 계산 전에는 금액 미확정)."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        bom = make_bom(client, ready_drawing(client, test_engine))
        url = f"/qte/boms/{bom['id']}/quote-documents"
        before = client.post(url, json={"quantity": 1}, headers=CSRF).json()
        assert before["cost_status"] == "incomplete" and before["unit_price"] is None
        total = _recalculate(client, bom["id"]).json()["total_amount"]
        after = client.post(url, json={"quantity": 2}, headers=CSRF).json()
        assert after["unit_price"] == total
        assert Decimal(after["total_amount"]) == Decimal(total) * 2


@pytest.mark.parametrize(
    "changes",
    [
        {"transport_amount": "-1"},
        {"admin_percent": "101"},
        {"profit_percent": "-0.1"},
        {"overhead_base": "everything"},
        {"overhead_rounding": "round"},
    ],
)
def test_recalculate_rejects_bad_inputs(
    make_client: MakeClient, test_engine: Engine, changes: dict[str, Any]
) -> None:
    """QTE-03 실패 경로: 음수 금액, 범위 밖 비율, 없는 바탕·끝자리 값은 422. 계산을 쌓지 않는다."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        bom = make_bom(client, ready_drawing(client, test_engine))
        assert _recalculate(client, bom["id"], **changes).status_code == 422
        assert _count(test_engine) == 1


def test_recalculate_permissions_and_missing_bom(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 금액 권한이 없는 역할은 403, 없는 BOM은 404."""
    with override_settings(**STRUCTURED):
        admin = admin_client(make_client, test_engine)
        setup_structured(admin, test_engine)
        bom = make_bom(admin, ready_drawing(admin, test_engine))
        assert _recalculate(admin, 999_999).status_code == 404
        viewer = role_client(make_client, test_engine, "viewer1", "viewer")
        assert _recalculate(viewer, bom["id"]).status_code == 403
        # 생산 역할: 금액은 보지만 QTE 쓰기 권한이 없다
        production = role_client(make_client, test_engine, "prod1", "production")
        assert _recalculate(production, bom["id"]).status_code == 403
        assert _count(test_engine) == 1


def test_process_hours_structure_is_unchanged(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 공정 공수 구조(회사 설정)는 그대로다 — 간접비 줄이 있고 견적별 입력을 받지 않는다."""
    client = admin_client(make_client, test_engine)
    setup_structured(client, test_engine)
    bom = make_bom(client, ready_drawing(client, test_engine))
    quote = _quote(client, bom["id"])
    assert quote["structure"] == "process_hours" and quote["inputs"] == {}
    assert quote["status"] == "complete" and _by_kind(quote, "indirect")
    assert _by_kind(quote, "transport") == [] and quote["overhead_bases"] == []
    assert _recalculate(client, bom["id"]).status_code == 409


def test_company_profile_selects_structure(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 구조는 회사 프로필이 정하고 설정값으로 덮어쓸 수 있다(공통 코드에 회사 분기 없음)."""
    from app.company import cost_structure, load_profile
    from app.config import get_settings

    settings = get_settings()
    assert cost_structure(settings) == load_profile(settings.company).cost_structure
    forced = settings.model_copy(update={"qte_cost_structure": "quote_structure"})
    assert cost_structure(forced) == "quote_structure"


# ---------------------------------------------------------------- 구매품, "장" 단위 단가

PLATE = "SUS316L-PL-6T"  # 가상 판재(표준 BOM의 단위는 "장")
MOTOR = "VG-MOTOR-5K"  # 가상 구매품(자재 형태 "구매품(…)", 단위 EA)


def _set_rate(engine: Engine, target: str, price: int, unit: str) -> None:
    execute(
        engine,
        "UPDATE quote_rates SET unit_price = :price, price_unit = :unit "
        "WHERE target_code = :target",
        target=target,
        price=price,
        unit=unit,
    )


def _line(quote: dict[str, Any], target: str) -> list[dict[str, Any]]:
    return [line for line in quote["lines"] if line["target_code"] == target]


def test_purchase_items_are_counted_separately_in_quote_structure(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 견적 구조에서는 구매품을 자재와 따로 센다. 공정 공수 구조에서는 자재 줄 그대로다."""
    client = admin_client(make_client, test_engine)
    setup_structured(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    plain = _quote(client, make_bom(client, file_id)["id"])
    assert [line["kind"] for line in _line(plain, MOTOR)] == ["material"]
    with override_settings(**STRUCTURED):
        structured = _quote(client, make_bom(client, file_id)["id"])
    motor = _line(structured, MOTOR)[0]
    assert motor["kind"] == "purchase" and motor["amount"] == _line(plain, MOTOR)[0]["amount"]
    assert {line["kind"] for line in _line(structured, PLATE)} == {"material"}
    # 본체에는 구매품도 들어 있다
    direct = [
        line
        for line in structured["lines"]
        if line["kind"] in ("material", "purchase", "fabrication")
    ]
    assert Decimal(structured["subtotal_amount"]) >= sum(Decimal(line["amount"]) for line in direct)


def test_sheet_unit_price_is_quantity_times_price(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 단가 단위가 원/장이면 장 수 × 단가다(kg당으로 바꾸지 않는다). "매"는 "장"과 같다."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        file_id = ready_drawing(client, test_engine)
        for unit in ("원/장", "원/매"):
            _set_rate(test_engine, PLATE, 477_000, unit)
            bom = make_bom(client, file_id)
            sheets = {line["part"]: Decimal(line["quantity"]) for line in bom["lines"]}
            lines = _line(_quote(client, bom["id"]), PLATE)
            assert len(lines) == 2
            for line in lines:
                part = line["description"].split(" · ")[0]
                assert (
                    line["basis_unit"] == "장" and Decimal(line["basis_quantity"]) == sheets[part]
                )
                assert Decimal(line["amount"]) == sheets[part] * 477_000


def test_price_unit_that_does_not_match_bom_unit_is_missing(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 단가 단위가 표준 BOM 단위와 다르면 0으로 치지 않고 빠진 입력값이다."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        _set_rate(test_engine, MOTOR, 2_800_000, "원/장")  # 구매품의 단위는 EA다
        bom = make_bom(client, ready_drawing(client, test_engine))
        response = _recalculate(client, bom["id"])
        quote = response.json()
        motor = _line(quote, MOTOR)[0]
        assert motor["amount"] is None and "단가 단위(원/장)" in motor["missing"][0]
        assert quote["status"] == "incomplete" and quote["total_amount"] is None
        assert quote["subtotal_amount"] is None  # 본체도 불완전
        admin = _by_kind(quote, "admin")[0]
        assert admin["amount"] is None and "불완전" in admin["missing"][0]


def test_unit_synonym_ea_and_gae(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 단가 단위 "원/개"는 표준 BOM 단위 EA와 같은 단위로 본다."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        _set_rate(test_engine, MOTOR, 2_800_000, "원/개")
        bom = make_bom(client, ready_drawing(client, test_engine))
        motor = _line(_quote(client, bom["id"]), MOTOR)[0]
        assert motor["amount"] == "2800000" and motor["missing"] == []
