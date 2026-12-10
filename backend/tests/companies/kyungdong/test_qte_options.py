"""옵션·제어반 가격 기준과 그 줄의 원가 계산 (QTE-03, 견적 구조).

금액은 모두 지어낸 값이다. Decimal로 정확히 비교한다.
"""

from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.companies.kyungdong.test_qte_bom import make_bom, ready_drawing, setup_baseline
from tests.companies.kyungdong.test_qte_cad import MakeClient
from tests.companies.kyungdong.test_qte_cost_structure import (
    INPUTS,
    STRUCTURED,
    _by_kind,
    setup_structured,
)
from tests.helpers import CSRF, audit_holds_number, audit_rows
from tests.order_helpers import admin_client, override_settings, role_client

PANEL = {
    "code": "VO-CP-STD",
    "name": "가상 제어반(기본)",
    "category": "control_panel",
    "pricing": "fixed",
    "amount": "1500000",
    "condition": "가상 기준: 인버터 1대",
}
AGITATOR = {
    "code": "VO-AG-01",
    "name": "가상 교반기",
    "category": "body_part",
    "pricing": "fixed",
    "amount": "2000000",
}
LOADCELL = {
    "code": "VO-LC",
    "name": "가상 로드셀",
    "category": "option",
    "pricing": "per_unit",
    "amount": "700000",
    "unit": "개",
}
UPGRADE = {
    "code": "VO-MAT",
    "name": "가상 재질 변경",
    "category": "option",
    "pricing": "percent_of_body",
    "amount": "20",
}


def _create(client: TestClient, body: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/qte/option-prices", json=body, headers=CSRF)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def _recalculate(client: TestClient, bom_id: int, selections: list[dict[str, Any]]) -> Any:
    body = {**INPUTS, "selections": selections}
    return client.put(f"/qte/boms/{bom_id}/quote", json=body, headers=CSRF)


def test_option_price_crud_and_audit_without_amounts(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 가격 기준 등록·수정·쓰지 않음 처리. 감사 로그에 금액을 남기지 않는다."""
    client = admin_client(make_client, test_engine)
    panel = _create(client, PANEL)
    assert panel["amount"] == "1500000" and panel["is_active"] is True
    listing = client.get("/qte/option-prices").json()
    assert [i["code"] for i in listing["items"]] == ["VO-CP-STD"]
    assert {c["code"] for c in listing["categories"]} == {"control_panel", "body_part", "option"}
    changed = {**PANEL, "amount": "1800000", "is_active": False}
    response = client.put(f"/qte/option-prices/{panel['id']}", json=changed, headers=CSRF)
    assert response.status_code == 200 and response.json()["amount"] == "1800000"
    assert response.json()["is_active"] is False
    audits = audit_rows(test_engine, "quote_option_price.updated")
    assert len(audits) == 1 and audits[0]["after"]["amount_changed"] is True
    assert not audit_holds_number(test_engine, "1800000")
    assert not audit_holds_number(test_engine, "1500000")


@pytest.mark.parametrize(
    ("change", "status_code"),
    [
        ({"amount": "-1"}, 422),
        ({"category": "etc"}, 422),
        ({"pricing": "per_unit", "unit": None}, 422),
        ({"pricing": "percent_of_body", "amount": "1001"}, 422),
        ({"code": "공백 있음"}, 422),
        ({"name": "   "}, 422),
    ],
)
def test_option_price_rejects_bad_values(
    make_client: MakeClient, test_engine: Engine, change: dict[str, Any], status_code: int
) -> None:
    """QTE-03 실패 경로: 음수 금액, 없는 종류, 단위 없는 수량 단가, 범위 밖 비율, 잘못된 코드."""
    client = admin_client(make_client, test_engine)
    response = client.post("/qte/option-prices", json={**PANEL, **change}, headers=CSRF)
    assert response.status_code == status_code
    assert client.get("/qte/option-prices").json()["items"] == []


def test_option_price_duplicate_code_and_code_change(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 같은 코드는 409, 코드는 바꿀 수 없다, 없는 id는 404."""
    client = admin_client(make_client, test_engine)
    panel = _create(client, PANEL)
    assert client.post("/qte/option-prices", json=PANEL, headers=CSRF).status_code == 409
    renamed = {**PANEL, "code": "VO-CP-NEW"}
    url = f"/qte/option-prices/{panel['id']}"
    assert client.put(url, json=renamed, headers=CSRF).status_code == 422
    assert client.put("/qte/option-prices/999999", json=PANEL, headers=CSRF).status_code == 404


def test_option_price_permissions(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03 실패 경로: 금액 권한이 없으면 조회도 403, 생산 역할은 보기만 한다."""
    admin = admin_client(make_client, test_engine)
    panel = _create(admin, PANEL)
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.get("/qte/option-prices").status_code == 403
    production = role_client(make_client, test_engine, "prod1", "production")
    assert production.get("/qte/option-prices").status_code == 200
    assert production.post("/qte/option-prices", json=AGITATOR, headers=CSRF).status_code == 403
    url = f"/qte/option-prices/{panel['id']}"
    assert production.put(url, json=PANEL, headers=CSRF).status_code == 403


def test_selected_options_in_structured_quote(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 제어반·부속은 본체에 더하고, 추가 옵션은 합계에 넣지 않고 따로 보여 준다."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        bom = make_bom(client, ready_drawing(client, test_engine))
        made = Decimal(client.get(f"/qte/boms/{bom['id']}/quote").json()["subtotal_amount"])
        ids = {o["code"]: _create(client, o)["id"] for o in (PANEL, AGITATOR, LOADCELL, UPGRADE)}
        selections = [
            {"option_id": ids["VO-CP-STD"]},
            {"option_id": ids["VO-AG-01"]},
            {"option_id": ids["VO-LC"], "quantity": "4"},
            {"option_id": ids["VO-MAT"]},
        ]
        response = _recalculate(client, bom["id"], selections)
        assert response.status_code == 200, response.text
        quote = response.json()
        assert quote["status"] == "complete"
        body = made + 1_500_000 + 2_000_000
        assert Decimal(quote["subtotal_amount"]) == body
        assert _by_kind(quote, "control_panel")[0]["amount"] == "1500000"
        agitator = [line for line in quote["lines"] if line["target_code"] == "VO-AG-01"][0]
        assert agitator["kind"] == "purchase" and agitator["in_total"] is True
        options = {line["target_code"]: line for line in _by_kind(quote, "option")}
        assert options["VO-LC"]["amount"] == "2800000"  # 4개 × 700,000
        upgrade = (made * Decimal(20) / 100).quantize(Decimal(1))
        assert Decimal(options["VO-MAT"]["amount"]) == upgrade  # 자재 + 구매품 + 제작의 20%
        assert all(line["in_total"] is False for line in options.values())
        basis = body + 500_000
        admin = (basis * 10 / 100 // 10_000) * 10_000
        profit = (basis * 5 / 100 // 10_000) * 10_000
        assert Decimal(quote["total_amount"]) == basis + admin + profit  # 옵션은 합계 밖
        assert quote["inputs"]["selections"][2] == {"option_id": ids["VO-LC"], "quantity": "4"}


def test_quote_document_keeps_amount_breakdown(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 견적서에 금액 구성이 남는다 — 본체와 그 안의 항목, 운반·설치, 관리비, 이윤, 옵션."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        bom = make_bom(client, ready_drawing(client, test_engine))
        ids = {o["code"]: _create(client, o)["id"] for o in (PANEL, AGITATOR, LOADCELL)}
        selections = [{"option_id": option_id} for option_id in ids.values()]
        quote = _recalculate(client, bom["id"], selections).json()
        url = f"/qte/boms/{bom['id']}/quote-documents"
        document = client.post(url, json={"quantity": 3}, headers=CSRF).json()
        breakdown = document["breakdown"]
        items = {item["code"]: item for item in breakdown["items"]}
        assert list(items) == [
            "material",
            "purchase",
            "fabrication",
            "control_panel",
            "transport",
            "admin",
            "profit",
        ]
        assert breakdown["body_amount"] == quote["subtotal_amount"]
        body_items = [Decimal(i["amount"]) for i in breakdown["items"] if i["in_body"]]
        assert sum(body_items) == Decimal(breakdown["body_amount"])
        outside = [Decimal(i["amount"]) for i in breakdown["items"] if not i["in_body"]]
        assert Decimal(breakdown["body_amount"]) + sum(outside) == Decimal(document["unit_price"])
        assert (
            items["admin"]["label"] == "일반관리비 10%" and items["transport"]["amount"] == "500000"
        )
        assert items["control_panel"]["amount"] == "1500000"
        assert breakdown["options"] == [{"label": "추가 옵션 · 가상 로드셀", "amount": "700000"}]
        # 구성은 1대 기준, 견적 금액 = 1대 금액 × 수량
        assert Decimal(document["total_amount"]) == Decimal(breakdown["total_amount"]) * 3


def test_quote_document_breakdown_missing_and_other_structure(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 금액을 못 구한 항목은 0이 아니라 빈 값이다. 공정 공수 구조에는 구성이 없다."""
    client = admin_client(make_client, test_engine)
    setup_structured(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    plain = make_bom(client, file_id)
    url = f"/qte/boms/{plain['id']}/quote-documents"
    assert client.post(url, json={"quantity": 1}, headers=CSRF).json()["breakdown"] == {}
    with override_settings(**STRUCTURED):
        bom = make_bom(client, file_id)  # 운반·설치를 아직 넣지 않았다
        url = f"/qte/boms/{bom['id']}/quote-documents"
        document = client.post(url, json={"quantity": 1}, headers=CSRF).json()
    items = {item["code"]: item["amount"] for item in document["breakdown"]["items"]}
    # 운반·설치는 빈 값. 이 시험 환경의 회사 기본 비율은 0%라 관리비·이윤 줄은 없다
    assert items["transport"] is None and "admin" not in items and "profit" not in items
    assert items["material"] is not None and document["breakdown"]["total_amount"] is None
    assert document["cost_status"] == "incomplete" and document["unit_price"] is None


def test_selection_of_missing_inactive_or_duplicate_option_is_rejected(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 없는·쓰지 않는·두 번 고른 가격 기준은 422이고 계산을 쌓지 않는다."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        bom = make_bom(client, ready_drawing(client, test_engine))
        panel = _create(client, PANEL)
        off = _create(client, {**AGITATOR, "is_active": False})
        for selections in (
            [{"option_id": 999_999}],
            [{"option_id": off["id"]}],
            [{"option_id": panel["id"]}, {"option_id": panel["id"]}],
            [{"option_id": panel["id"], "quantity": "0"}],
        ):
            assert _recalculate(client, bom["id"], selections).status_code == 422
        quote = client.get(f"/qte/boms/{bom['id']}/quote").json()
        assert quote["inputs"]["selections"] == [] and _by_kind(quote, "control_panel") == []


def test_percent_option_needs_complete_body(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03 실패 경로: 본체가 불완전하면 "본체의 %" 옵션을 0으로 치지 않는다."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_baseline(client, test_engine, formulas=False)  # 부피 산식이 없어 자재 금액이 빠진다
        bom = make_bom(client, ready_drawing(client, test_engine))
        upgrade = _create(client, UPGRADE)
        quote = _recalculate(client, bom["id"], [{"option_id": upgrade["id"]}]).json()
        line = _by_kind(quote, "option")[0]
        assert line["amount"] is None and "불완전" in line["missing"][0]
        assert quote["status"] == "incomplete"
