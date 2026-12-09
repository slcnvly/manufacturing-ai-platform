"""현장의 부재 목록과 견적 저장 API 테스트 (QTE-02, QTE-03). 값은 모두 가상 값이다.

- 정상 경로: 부재 목록 만들기 → 고치기 → 확정 → 견적 저장(판 번호, 줄, 합계) → 최종 표시.
- 실패 경로: 확정한 목록은 못 고침(409), 확정 전 목록으로 견적 못 만듦(409), 다른 현장의 목록(422),
  금액 권한 없는 역할(만들기 403, 조회는 금액 없음), 빠진 입력값은 합계 없음, 다른 구조의 회사 404.
"""

from collections.abc import Callable, Iterator
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.companies.onetouch.test_qte_site_api import _company, _customers, _masters, _post
from tests.helpers import CSRF, audit_holds_number, audit_rows, holds_number
from tests.order_helpers import admin_client, override_settings, role_client

MakeClient = Callable[[], TestClient]
D = Decimal


@pytest.fixture
def site_company() -> Iterator[None]:
    with override_settings(company=_company(True)):
        yield


def _site(client: TestClient, customer: str, name: str = "가상 현장") -> dict[str, Any]:
    body = {"customer_code": customer, "name": name, "first_seen_on": "2026-04-07"}
    return dict(_post(client, "/qte/sites", body))


def _lines() -> dict[str, Any]:
    return {
        "lines": [
            {
                "zone": "가상 1동",
                "name": "가상 부재 가",
                "spec_code": "가상C-두꺼움",
                "length_mm": "3000",
                "quantity": "10",
                "is_punched": True,
            },
            {
                "name": "가상 부재 나",
                "spec_code": "가상C-얇음",
                "length_mm": "2000",
                "quantity": "5",
            },
        ]
    }


def _confirmed_list(client: TestClient, site_id: int) -> int:
    made = _post(client, f"/qte/sites/{site_id}/member-lists", _lines())
    done = client.post(f"/qte/member-lists/{made['id']}/confirm", headers=CSRF)
    assert done.status_code == 200, done.text
    return int(made["id"])


def _quote_body(list_id: int, quote_date: str = "2026-04-07") -> dict[str, Any]:
    return {
        "quote_date": quote_date,
        "member_list_id": list_id,
        "adjustments": [{"line_no": 2, "adjustment_per_kg": "50"}],
        "units": [{"item_code": "가상볼트", "quantity": "100"}],
        "transports": [{"description": "가상 운반 1대", "amount": "300000"}],
        "deductions": [{"description": "가상 차감", "amount": "50000"}],
    }


def test_qte02_member_list_draft_edit_confirm(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-02: 부재 목록은 고치는 중에는 줄을 통째로 바꿀 수 있고, 확정하면 고칠 수 없다."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, first)
    made = _post(client, f"/qte/sites/{site['id']}/member-lists", _lines())
    assert (made["status"], made["source"], made["line_count"]) == ("draft", "manual", 2)
    assert [line["line_no"] for line in made["lines"]] == [1, 2]
    assert made["lines"][0]["zone"] == "가상 1동" and made["lines"][0]["is_punched"] is True
    assert made["lines"][1]["zone"] is None and made["lines"][1]["is_punched"] is None

    shorter = {"lines": _lines()["lines"][:1]}
    replaced = client.put(f"/qte/member-lists/{made['id']}", json=shorter, headers=CSRF)
    assert replaced.status_code == 200 and replaced.json()["line_count"] == 1
    confirmed = client.post(f"/qte/member-lists/{made['id']}/confirm", headers=CSRF)
    assert confirmed.status_code == 200 and confirmed.json()["status"] == "confirmed"
    assert confirmed.json()["confirmed_at"] is not None
    # 실패 경로: 확정 뒤에는 고치기·다시 확정이 409
    assert (
        client.put(f"/qte/member-lists/{made['id']}", json=shorter, headers=CSRF).status_code == 409
    )
    assert client.post(f"/qte/member-lists/{made['id']}/confirm", headers=CSRF).status_code == 409
    listed = client.get(f"/qte/sites/{site['id']}/member-lists").json()["items"]
    assert [(m["id"], m["status"], m["lines"]) for m in listed] == [(made["id"], "confirmed", None)]
    assert [
        r["action"] for r in audit_rows(test_engine) if r["action"].startswith("member_list")
    ] == [
        "member_list.created",
        "member_list.lines_replaced",
        "member_list.confirmed",
    ]


def test_qte02_member_list_validation(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-02 실패 경로: 없는 현장·없는 규격·빈 목록·0 이하의 길이는 거부하고 남기지 않는다."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, first)
    path = f"/qte/sites/{site['id']}/member-lists"
    _post(client, "/qte/sites/999999/member-lists", _lines(), 404)
    _post(client, path, {"lines": []}, 422)
    bad = _lines()
    bad["lines"][1]["spec_code"] = "없는규격"
    _post(client, path, bad, 422)
    bad = _lines()
    bad["lines"][0]["length_mm"] = "0"
    _post(client, path, bad, 422)
    assert client.get(path).json()["items"] == []
    assert client.get("/qte/member-lists/999999").status_code == 404


def test_qte03_quote_is_saved_with_lines_and_revisions(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03: 확정한 부재 목록 + 단가표로 견적을 저장한다. 판 번호가 올라가고 최종은 하나뿐이다."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, first)
    list_id = _confirmed_list(client, site["id"])
    quote = _post(client, f"/qte/sites/{site['id']}/quotes", _quote_body(list_id))
    assert (quote["revision"], quote["is_complete"], quote["is_final"]) == (1, True, False)
    assert quote["site_no"] == site["site_no"] and quote["prices_hidden"] is False
    kinds = [line["kind"] for line in quote["lines"]]
    assert kinds == ["member", "member", "unit", "transport", "deduction"]
    first_line, second_line = quote["lines"][0], quote["lines"][1]
    # 줄 1: 대응표로 얇은 규격(단중 4.0), 120kg × 거래처 단가 1,200
    assert first_line["name"] == "가상 1동 - 가상 부재 가"
    assert (first_line["drawing_spec_code"], first_line["quote_spec_code"]) == (
        "가상C-두꺼움",
        "가상C-얇음",
    )
    assert D(first_line["amount"]) == D(144000) and first_line["rate_source"] == "customer"
    # 줄 2: 4.0 × 2m × 5 = 40kg × (1,200 + 줄 조정 50)
    assert D(second_line["weight_kg"]) == D(40) and D(second_line["amount"]) == D(50000)
    assert D(quote["total_weight_kg"]) == D(160)
    assert D(quote["total"]) == D(144000 + 50000 + 30000 + 300000 - 50000)

    # 다시 읽어도 같은 값이다(저장한 계산 결과)
    again = client.get(f"/qte/site-quotes/{quote['id']}").json()
    assert again["lines"] == quote["lines"] and again["total"] == quote["total"]

    second = _post(client, f"/qte/sites/{site['id']}/quotes", _quote_body(list_id, "2026-07-01"))
    assert second["revision"] == 2 and "협의 단가 없음(일반 단가 사용)" in second["notes"]
    for target in (quote, second):
        marked = client.post(f"/qte/site-quotes/{target['id']}/final", headers=CSRF)
        assert marked.status_code == 200 and marked.json()["is_final"] is True
    listed = client.get(f"/qte/sites/{site['id']}/quotes").json()["items"]
    assert [(q["revision"], q["is_final"]) for q in listed] == [(1, False), (2, True)]
    created = audit_rows(test_engine, "site_quote.created")
    assert created[0]["after"]["revision"] == 1 and created[0]["after"]["line_count"] == 5
    # 감사 로그에 금액이 남지 않는다
    for word in ("144000", "474000", "300000"):
        assert not audit_holds_number(test_engine, word)


def test_qte03_quote_rules_and_missing_inputs(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03 실패 경로: 확정 전 목록 409, 다른 현장·없는 줄 번호 422, 빠진 입력값은 합계 없음."""
    client = admin_client(make_client, test_engine)
    first, second = _customers(client, test_engine)
    _masters(client, first)
    site = _site(client, first)
    other = _site(client, second, "가상 현장 둘")
    draft = _post(client, f"/qte/sites/{site['id']}/member-lists", _lines())
    path = f"/qte/sites/{site['id']}/quotes"
    _post(client, path, _quote_body(draft["id"]), 409)
    list_id = _confirmed_list(client, site["id"])
    _post(client, f"/qte/sites/{other['id']}/quotes", _quote_body(list_id), 422)
    wrong = _quote_body(list_id)
    wrong["adjustments"] = [{"line_no": 9, "adjustment_per_kg": "1"}]
    _post(client, path, wrong, 422)
    _post(client, "/qte/sites/999999/quotes", _quote_body(list_id), 404)
    assert client.get(path).json()["items"] == []

    # 단가 적용 시작일보다 앞선 견적: 저장은 되지만 합계가 없고 완전하지 않다(0으로 채우지 않는다)
    early = _post(client, path, _quote_body(list_id, "2025-12-31"))
    assert early["is_complete"] is False and early["total"] is None
    assert "kg당 자재원가: 가상C-얇음" in early["missing_inputs"]
    assert early["lines"][0]["amount"] is None and D(early["lines"][0]["weight_kg"]) == D(120)
    assert client.get("/qte/site-quotes/999999").status_code == 404


def test_qte03_saved_quote_hides_amounts_from_roles_without_price_permission(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03 실패 경로: 금액 권한이 없는 역할은 견적을 만들 수 없고(403), 조회해도 금액이 없다."""
    admin = admin_client(make_client, test_engine)
    first, _ = _customers(admin, test_engine)
    _masters(admin, first)
    site = _site(admin, first)
    list_id = _confirmed_list(admin, site["id"])
    quote = _post(admin, f"/qte/sites/{site['id']}/quotes", _quote_body(list_id, "2026-07-01"))
    viewer = role_client(make_client, test_engine, "quote.viewer", "viewer")
    path = f"/qte/sites/{site['id']}/quotes"
    assert viewer.post(path, json=_quote_body(list_id), headers=CSRF).status_code == 403
    assert viewer.post(f"/qte/site-quotes/{quote['id']}/final", headers=CSRF).status_code == 403
    assert (
        viewer.post(
            f"/qte/sites/{site['id']}/member-lists", json=_lines(), headers=CSRF
        ).status_code
        == 403
    )
    detail = viewer.get(f"/qte/site-quotes/{quote['id']}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["prices_hidden"] is True and body["total"] is None
    assert D(body["total_weight_kg"]) == D(160)
    assert all(line["amount"] is None and line["unit_price"] is None for line in body["lines"])
    assert all(line["rate_source"] is None for line in body["lines"])
    assert body["notes"] == ["도면 규격 가상C-두꺼움 → 견적 규격 가상C-얇음"]
    for word in ("156000", "300000", "50000", "1300"):
        assert not holds_number(body, word)
    listed = viewer.get(path)
    assert listed.status_code == 200 and listed.json()["items"][0]["total"] is None
    # 부재 목록은 금액이 없는 자료라 볼 수 있다
    assert viewer.get(f"/qte/member-lists/{list_id}").status_code == 200


def test_qte03_direct_price_replaces_rate_table_and_is_marked(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03: 줄에 kg당 단가를 직접 넣으면 단가표 대신 그 값을 쓰고 출처가 "직접 입력"으로 남는다.

    금액 권한이 없는 역할에는 출처와 알림이 나가지 않는다. 음수 단가는 거부한다(422).
    """
    admin = admin_client(make_client, test_engine)
    first, _ = _customers(admin, test_engine)
    _masters(admin, first)
    site = _site(admin, first)
    list_id = _confirmed_list(admin, site["id"])
    path = f"/qte/sites/{site['id']}/quotes"
    body = {
        "quote_date": "2026-04-07",
        "member_list_id": list_id,
        "adjustments": [{"line_no": 2, "direct_price_per_kg": "2000"}],
    }
    quote = _post(admin, path, body)
    first_line, second = quote["lines"]
    assert first_line["rate_source"] == "customer"
    # 둘째 줄: 단중 4.0 × 2m × 5개 = 40kg, 직접 넣은 2,000원/kg
    assert (second["rate_source"], D(second["weight_kg"])) == ("direct", D(40))
    assert (D(second["unit_price"]), D(second["amount"])) == (D(2000), D(80000))
    assert "직접 입력한 단가(단가표를 쓰지 않음)" in quote["notes"]
    viewer = role_client(make_client, test_engine, "quote.viewer", "viewer")
    hidden = viewer.get(f"/qte/site-quotes/{quote['id']}").json()
    assert all(line["rate_source"] is None for line in hidden["lines"])
    assert not [n for n in hidden["notes"] if "단가" in n]
    bad = {**body, "adjustments": [{"line_no": 2, "direct_price_per_kg": "-1"}]}
    assert admin.post(path, json=bad, headers=CSRF).status_code == 422
    assert len(admin.get(path).json()["items"]) == 1
    # 자재원가와 가공비로 나눠 넣을 수도 있다(둘 다 넣어야 하고, 한 값과 함께 넣을 수 없다)
    split = {"line_no": 2, "direct_material_per_kg": "1500", "direct_processing_per_kg": "400"}
    quote = _post(admin, path, {**body, "adjustments": [split]})
    second = quote["lines"][1]
    assert (second["rate_source"], D(second["unit_price"])) == ("direct", D(1900))
    assert D(second["amount"]) == D(76000)
    for wrong in (
        {"line_no": 2, "direct_material_per_kg": "1500"},
        {**split, "direct_price_per_kg": "2000"},
    ):
        refused = admin.post(path, json={**body, "adjustments": [wrong]}, headers=CSRF)
        assert refused.status_code == 422, refused.text
    assert len(admin.get(path).json()["items"]) == 2


def test_qte03_site_quote_api_is_404_for_company_with_another_structure(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 이 구조를 쓰지 않는 회사에서는 부재 목록·견적 경로가 모두 404다."""
    client = admin_client(make_client, test_engine)
    with override_settings(company=_company(False)):
        for path in ("/qte/sites/1/member-lists", "/qte/member-lists/1", "/qte/sites/1/quotes"):
            assert client.get(path).status_code == 404, path
        assert client.get("/qte/site-quotes/1").status_code == 404
        assert client.post("/qte/member-lists/1/confirm", headers=CSRF).status_code == 404
