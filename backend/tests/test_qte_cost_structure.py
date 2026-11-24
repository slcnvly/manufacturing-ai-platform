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
from tests.helpers import CSRF, audit_rows
from tests.order_helpers import admin_client, override_settings, role_client
from tests.test_qte_bom import make_bom, ready_drawing, setup_baseline
from tests.test_qte_cad import MakeClient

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
    assert inputs.as_json() == {**INPUTS, "transport_amount": None}


# ---------------------------------------------------------------- API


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
        setup_baseline(client, test_engine)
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
        assert second["inputs"] == INPUTS
        assert {c["code"] for c in second["overhead_bases"]} == {
            "body",
            "body_transport",
            "fabrication",
        }
        # 앞 계산을 지우지 않는다. 조회는 가장 최근 계산
        assert _count(test_engine) == 2
        assert _quote(client, bom["id"])["quote_id"] == second["quote_id"]
        audit = audit_rows(test_engine, "rule_quote.recalculated")
        assert len(audit) == 1 and "500000" not in str(audit[0])


def test_structured_quote_zero_transport_and_zero_rates(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 운반·설치 0원은 "없음"으로 계산하고, 비율 0인 관리비·이윤은 줄을 만들지 않는다."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_baseline(client, test_engine)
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
        setup_baseline(client, test_engine)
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
        setup_baseline(client, test_engine)
        bom = make_bom(client, ready_drawing(client, test_engine))
        assert _recalculate(client, bom["id"], **changes).status_code == 422
        assert _count(test_engine) == 1


def test_recalculate_permissions_and_missing_bom(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 금액 권한이 없는 역할은 403, 없는 BOM은 404."""
    with override_settings(**STRUCTURED):
        admin = admin_client(make_client, test_engine)
        setup_baseline(admin, test_engine)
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
    setup_baseline(client, test_engine)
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
