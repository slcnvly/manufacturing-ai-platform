"""품질 KPI 조회(KPI-02)와 KPI 관리(KPI-03) 테스트. 데이터는 모두 synthetic(가상)이다."""

from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import load_profile
from tests.helpers import CSRF, audit_rows
from tests.order_helpers import admin_client, count, override_settings, role_client
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import NOW, add_inspection, make_order, seed_generated

MakeClient = Callable[[], TestClient]


def test_kpi02_quality_kpis_match_generated_data(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """불량률·첫 검사 합격률·클레임 발생률이 생성 결과와 같다 (KPI-02)."""
    data = seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    profile = load_profile(scenario_company())
    with override_settings(company=scenario_company()):
        response = client.get("/kpi/quality")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data_kind"] == "synthetic" and body["defect_types_available"] is False
    assert [i["code"] for i in body["inspections"]] == [t.code for t in profile.inspection_types]
    lot_type = next(t.code for t in profile.inspection_types if t.target == "material_lot")
    lot_kpi = next(i for i in body["inspections"] if i["code"] == lot_type)
    inspected = [lot for lot in data.lots if lot.result]
    failed = [lot for lot in inspected if lot.result == "fail"]
    assert lot_kpi["fail_rate"]["denominator"] == len(inspected)
    assert lot_kpi["fail_rate"]["numerator"] == len(failed) > 0
    expected = Decimal(len(failed)) * 100 / len(inspected)
    assert abs(Decimal(lot_kpi["fail_rate"]["value"]) - expected) <= Decimal("0.05")
    assert lot_kpi["fail_rate"]["direction"] == "lower"
    assert lot_kpi["first_pass_rate"]["direction"] == "higher"
    # 제작 건 검사: 불합격 뒤 재검사 합격이 있으면 첫 검사 합격률 < 100
    order_kpis = [i for i in body["inspections"] if i["code"] != lot_type]
    refails = sum(1 for o in data.orders for i in o.inspections if i.result == "fail")
    assert sum(i["fail_rate"]["numerator"] for i in order_kpis) == refails
    claimed = sum(1 for o in data.orders if o.claim_no)
    shipped = sum(1 for o in data.orders if o.shipped_at)
    assert body["claim_count"] == claimed
    assert (body["claim_rate"]["numerator"], body["claim_rate"]["denominator"]) == (
        claimed,
        shipped,
    )
    assert sum(b["count"] for b in body["claims_by_cause"]) == claimed
    assert "price" not in response.text


def test_kpi02_empty_rates_are_null_and_period_filters(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """검사가 없으면 비율은 null(0%가 아니다). 기간으로 거른다 (KPI-02)."""
    client = admin_client(make_client, test_engine)
    profile = load_profile(scenario_company())
    code = next(t.code for t in profile.inspection_types if t.target == "production_order")
    with override_settings(company=scenario_company()):
        empty = client.get("/kpi/quality").json()
        assert all(i["fail_rate"]["value"] is None for i in empty["inspections"])
        assert empty["claim_rate"]["value"] is None and empty["claims_by_cause"] == []
        order_id = make_order(test_engine)
        add_inspection(test_engine, order_id, code, "fail", NOW - timedelta(days=40))
        add_inspection(test_engine, order_id, code, "pass", NOW - timedelta(days=2))
        full = client.get("/kpi/quality").json()
        recent = client.get(
            "/kpi/quality", params={"date_from": (NOW - timedelta(days=10)).date().isoformat()}
        ).json()
        bad = client.get(
            "/kpi/quality", params={"date_from": "2026-12-31", "date_to": "2026-01-01"}
        )

    def kpi(body: dict) -> dict:  # type: ignore[type-arg]
        return next(i for i in body["inspections"] if i["code"] == code)

    assert Decimal(kpi(full)["fail_rate"]["value"]) == Decimal("50.0")
    assert Decimal(kpi(full)["first_pass_rate"]["value"]) == 0
    assert Decimal(kpi(recent)["fail_rate"]["value"]) == 0
    assert Decimal(kpi(recent)["first_pass_rate"]["value"]) == Decimal("100.0")
    assert bad.status_code == 422


def test_kpi03_set_targets_and_history(make_client: MakeClient, test_engine: Engine) -> None:
    """목표값을 정하면 KPI 화면들에 바로 쓰이고 이력이 남는다. 기본값은 회사 설정 (KPI-03)."""
    client = admin_client(make_client, test_engine)
    profile = load_profile(scenario_company())
    lead = profile.lead_time_kpis[0]
    with override_settings(company=scenario_company()):
        listed = client.get("/kpi/targets").json()
        assert listed["can_edit"] is True
        codes = [i["code"] for i in listed["items"]]
        assert codes[: len(profile.lead_time_kpis)] == [k.code for k in profile.lead_time_kpis]
        assert {"claim_rate", "on_time_rate"} <= set(codes)
        first = listed["items"][0]
        assert Decimal(first["baseline"]) == lead.baseline_hours and first["set_at"] is None
        claim = next(i for i in listed["items"] if i["code"] == "claim_rate")
        assert claim["baseline"] is None and claim["target"] is None and claim["unit"] == "percent"

        saved = client.put(
            f"/kpi/targets/{lead.code}",
            json={"baseline": "1300", "target": "1000.5", "note": " 2027년 목표 "},
            headers=CSRF,
        )
        assert saved.status_code == 200, saved.text
        assert Decimal(saved.json()["target"]) == Decimal("1000.5")
        assert saved.json()["note"] == "2027년 목표" and saved.json()["set_by"] == "admin1 이름"
        client.put("/kpi/targets/claim_rate", json={"target": "2"}, headers=CSRF)
        client.put(f"/kpi/targets/{lead.code}", json={"baseline": "1300"}, headers=CSRF)

        lead_times = client.get("/kpi/lead-times").json()["lead_times"][0]
        assert Decimal(lead_times["baseline_hours"]) == 1300 and lead_times["target_hours"] is None
        quality = client.get("/kpi/quality").json()
        assert Decimal(quality["claim_rate"]["target"]) == 2
        assert quality["claim_rate"]["baseline"] is None
        dashboard = client.get("/hub/dashboard").json()["lead_times"][0]
        assert Decimal(dashboard["baseline_hours"]) == 1300

        history = client.get(f"/kpi/targets/{lead.code}/history").json()
        assert [h["target"] for h in history] == [None, "1000.5"]
        assert client.get("/kpi/targets/claim_rate/history").json()[0]["set_by"] == "admin1 이름"
    assert count(test_engine, "kpi_targets") == 3
    logs = audit_rows(test_engine, "kpi_target.set")
    assert len(logs) == 3 and logs[0]["after"]["target"] == "1000.5"
    assert Decimal(logs[0]["before"]["baseline"]) == lead.baseline_hours


def test_kpi03_rejects_invalid_input_and_requires_admin(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """없는 KPI·음수·100% 초과·형식 오류는 거부, 설정은 관리자만 (KPI-03)."""
    client = admin_client(make_client, test_engine)
    lead = load_profile(scenario_company()).lead_time_kpis[0].code
    with override_settings(company=scenario_company()):
        cases = [
            ("/kpi/targets/nope", {"target": "1"}, 404),
            (f"/kpi/targets/{lead}", {"target": "-1"}, 422),
            (f"/kpi/targets/{lead}", {"target": "abc"}, 422),
            (f"/kpi/targets/{lead}", {"target": "1", "unknown": 1}, 422),
            ("/kpi/targets/claim_rate", {"target": "100.5"}, 422),
        ]
        for path, payload, expected in cases:
            response = client.put(path, json=payload, headers=CSRF)
            assert response.status_code == expected, (path, payload, response.text)
        assert client.get("/kpi/targets/nope/history").status_code == 404
        assert client.put(f"/kpi/targets/{lead}", json={"target": "1"}).status_code == 403
        anonymous = make_client()
        for path in ("/kpi/quality", "/kpi/targets", f"/kpi/targets/{lead}/history"):
            assert anonymous.get(path).status_code == 401
        for login_id, role in (("viewer1", "viewer"), ("prod1", "production")):
            reader = role_client(make_client, test_engine, login_id, role)
            assert reader.get("/kpi/targets").json()["can_edit"] is False
            assert reader.get("/kpi/quality").status_code == 200
            denied = reader.put(f"/kpi/targets/{lead}", json={"target": "1"}, headers=CSRF)
            assert denied.status_code == 403
    assert count(test_engine, "kpi_targets") == 0
    assert audit_rows(test_engine, "kpi_target.set") == []
