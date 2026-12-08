"""제작 작업량 기준과 제작비 (QTE-03, 견적 구조).

제작비 = Σ 작업 종류별 인원 × 일수 × 1인 1일 단가. 값은 모두 지어낸 것이다.
가상 기준(simulator/qte.py): 절단·벤딩 1명, 용접·조립 2명. 일수는 반응기 1,500L 미만 2·4일,
이상 3·6일, 용량을 모르면 2.5·5일. 가상 임률: VP-CUT 280,000원/md, VP-WELD 300,000원/md.
"""

from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.companies.kyungdong.company_generators import SYNTHETIC_WORK_STANDARDS, VesselSpec
from tests.companies.kyungdong.test_qte_bom import make_bom, ready_drawing, setup_baseline
from tests.companies.kyungdong.test_qte_cad import MakeClient
from tests.companies.kyungdong.test_qte_cost_structure import (
    INPUTS,
    STRUCTURED,
    _by_kind,
    setup_structured,
)
from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, override_settings, role_client

STANDARD = dict(SYNTHETIC_WORK_STANDARDS[0])


def _quote(client: TestClient, bom_id: int) -> dict[str, Any]:
    body: dict[str, Any] = client.get(f"/qte/boms/{bom_id}/quote").json()
    return body


def _recalculate(client: TestClient, bom_id: int, work: Any) -> Any:
    return client.put(f"/qte/boms/{bom_id}/quote", json={**INPUTS, "work": work}, headers=CSRF)


def _amounts(quote: dict[str, Any]) -> dict[str, Decimal]:
    return {line["target_code"]: Decimal(line["amount"]) for line in _by_kind(quote, "fabrication")}


def test_work_standard_crud(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 작업량 기준 등록·수정·쓰지 않음 처리와 감사 로그."""
    client = admin_client(make_client, test_engine)
    created = client.post("/qte/work-standards", json=STANDARD, headers=CSRF)
    assert created.status_code == 201, created.text
    row = created.json()
    assert (row["persons"], row["days"], row["size_max"]) == ("1", "2", "1500")
    changed = {**STANDARD, "days": "2.5", "is_active": False}
    updated = client.put(f"/qte/work-standards/{row['id']}", json=changed, headers=CSRF)
    assert updated.status_code == 200 and updated.json()["days"] == "2.5"
    listing = client.get("/qte/work-standards").json()
    assert [i["is_active"] for i in listing["items"]] == [False]
    assert len(audit_rows(test_engine, "quote_work_standard.updated")) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"persons": "-1"},
        {"days": "-0.5"},
        {"size_min": "1500", "size_max": "1500"},
        {"work_type_code": "빈칸 있음"},
        {"work_type_name": "  "},
        {"rate_code": ""},
    ],
)
def test_work_standard_rejects_bad_values(
    make_client: MakeClient, test_engine: Engine, change: dict[str, Any]
) -> None:
    """QTE-03 실패 경로: 음수 인원·일수, 뒤집힌 크기 구간, 잘못된 코드, 빈 이름·임률 코드는 422."""
    client = admin_client(make_client, test_engine)
    response = client.post("/qte/work-standards", json={**STANDARD, **change}, headers=CSRF)
    assert response.status_code == 422
    assert client.get("/qte/work-standards").json()["items"] == []


def test_work_standard_permissions_and_missing(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: QTE 쓰기 권한이 없으면 등록·수정 403, 없는 id는 404."""
    admin = admin_client(make_client, test_engine)
    row = admin.post("/qte/work-standards", json=STANDARD, headers=CSRF).json()
    assert admin.put("/qte/work-standards/999999", json=STANDARD, headers=CSRF).status_code == 404
    production = role_client(make_client, test_engine, "prod1", "production")
    assert production.post("/qte/work-standards", json=STANDARD, headers=CSRF).status_code == 403
    url = f"/qte/work-standards/{row['id']}"
    assert production.put(url, json=STANDARD, headers=CSRF).status_code == 403


def test_fabrication_suggested_from_size_band(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 제작비는 작업량 기준의 제안값으로 계산한다 — 용량 구간에 따라 일수가 다르다."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        expected = {
            1000: {"VW-CUT": Decimal(1 * 2 * 280_000), "VW-WELD": Decimal(2 * 4 * 300_000)},
            2000: {"VW-CUT": Decimal(1 * 3 * 280_000), "VW-WELD": Decimal(2 * 6 * 300_000)},
        }
        for capacity, amounts in expected.items():
            spec = VesselSpec(capacity_l=capacity, drawing_no=f"VD-WORK-{capacity}")
            file_id = ready_drawing(client, test_engine, spec, model="VM-R1000")
            confirm = client.patch(
                f"/qte/cad-files/{file_id}/features/capacity_l",
                json={"confirm": True},
                headers=CSRF,
            )
            assert confirm.status_code == 200, confirm.text
            quote = _quote(client, make_bom(client, file_id)["id"])
            assert _amounts(quote) == amounts
            assert quote["inputs"]["work_source"] == "suggested"
            assert _by_kind(quote, "labor") == [] and _by_kind(quote, "outsource") == []
            assert "기준 제안" in _by_kind(quote, "fabrication")[0]["description"]


def test_fabrication_without_known_size_uses_open_rows(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 도면에 용량 값이 없으면 크기 구간이 없는 기준 줄을 쓴다."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        file_id = ready_drawing(client, test_engine)
        # 도면에서 용량을 읽지 못한 경우를 만든다
        execute(test_engine, "DELETE FROM cad_features WHERE name = 'capacity_l'")
        bom = make_bom(client, file_id)
        assert bom["variables"]["capacity_l"] is None
        quote = _quote(client, bom["id"])
        assert _amounts(quote) == {
            "VW-CUT": Decimal("2.5") * 280_000,
            "VW-WELD": Decimal(2 * 5 * 300_000),
        }


def test_entered_work_replaces_suggestion(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 견적 담당이 넣은 작업량이 제안값을 대신한다. 뺀 작업은 계산하지 않는다."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        bom = make_bom(client, ready_drawing(client, test_engine))
        work = [{"work_type_code": "VW-WELD", "persons": "3", "days": "1.5"}]
        response = _recalculate(client, bom["id"], work)
        assert response.status_code == 200, response.text
        quote = response.json()
        assert _amounts(quote) == {"VW-WELD": Decimal("4.5") * 300_000}
        line = _by_kind(quote, "fabrication")[0]
        assert line["basis_quantity"] == "4.5" and line["basis_unit"] == "md"
        assert "3명 × 1.5일(입력)" in line["description"]
        assert quote["inputs"]["work_source"] == "entered" and quote["inputs"]["work"] == work
        assert quote["status"] == "complete"
        # 작업량을 보내지 않으면 다시 제안값으로 돌아간다
        again = _recalculate(client, bom["id"], None).json()
        assert again["inputs"]["work_source"] == "suggested" and len(_amounts(again)) == 2


def test_hourly_labor_rate_uses_hours_per_day(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 임률 단위가 원/h면 인원 × 일수 × 하루 공수 × 단가다."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        execute(
            test_engine,
            "UPDATE quote_rates SET unit_price = 40000, price_unit = '원/h' "
            "WHERE target_code = 'VP-WELD'",
        )
        bom = make_bom(client, ready_drawing(client, test_engine))
        work = [{"work_type_code": "VW-WELD", "persons": "2", "days": "3"}]
        quote = _recalculate(client, bom["id"], work).json()
        assert _amounts(quote) == {"VW-WELD": Decimal(2 * 3 * 8 * 40_000)}


def test_no_work_standard_is_missing_not_zero(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03 실패 경로: 작업량 기준도 입력도 없으면 제작비를 0으로 치지 않는다(합계 불완전)."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_baseline(client, test_engine)  # 작업량 기준 없음
        bom = make_bom(client, ready_drawing(client, test_engine))
        quote = client.put(f"/qte/boms/{bom['id']}/quote", json=INPUTS, headers=CSRF).json()
        line = _by_kind(quote, "fabrication")[0]
        assert line["amount"] is None and "제작 작업량" in line["missing"][0]
        assert quote["status"] == "incomplete" and quote["subtotal_amount"] is None
        empty = _recalculate(client, bom["id"], []).json()  # 작업을 모두 뺀 입력도 마찬가지
        assert "넣은 작업이 없습니다" in _by_kind(empty, "fabrication")[0]["missing"][0]


def test_missing_labor_rate_and_bad_work_input(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 임률이 없으면 빠진 입력값, 기준에 없는·두 번 넣은 작업 종류는 422."""
    with override_settings(**STRUCTURED):
        client = admin_client(make_client, test_engine)
        setup_structured(client, test_engine)
        bom = make_bom(client, ready_drawing(client, test_engine))
        weld = {"work_type_code": "VW-WELD", "persons": "1", "days": "1"}
        assert _recalculate(client, bom["id"], [weld, weld]).status_code == 422
        unknown = [{"work_type_code": "VW-NONE", "persons": "1", "days": "1"}]
        assert _recalculate(client, bom["id"], unknown).status_code == 422
        negative = [{**weld, "persons": "-1"}]
        assert _recalculate(client, bom["id"], negative).status_code == 422
        execute(  # 임률의 유효 기간을 지난 날짜로 돌린다(오늘 유효한 임률이 없게)
            test_engine,
            "UPDATE quote_rates SET valid_from = '2020-01-01', valid_to = '2020-12-31' "
            "WHERE target_code = 'VP-WELD'",
        )
        quote = _recalculate(client, bom["id"], [weld]).json()
        line = _by_kind(quote, "fabrication")[0]
        assert line["amount"] is None and line["missing"] == ["빠진 입력값: 임률(17, VP-WELD)"]
        assert quote["status"] == "incomplete"
