"""클레임분석 API 테스트 (SHP-04): 클레임 등록·수정·조회와 집계. 데이터는 모두 synthetic이다."""

from collections import Counter
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import load_profile
from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, count, override_settings, role_client
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import NOW, make_order, seed_generated

MakeClient = Callable[[], TestClient]
TODAY = NOW.date().isoformat()


def shipment(engine: Engine, order_no: str, lot_no: str, shipped: bool = True) -> None:
    order_id = make_order(engine, order_no)
    execute(
        engine,
        "INSERT INTO shipments (shipment_no, product_lot_no, production_order_id, shipped_at)"
        " VALUES (:no, :lot, :id, :at)",
        no=f"SH-{lot_no}",
        lot=lot_no,
        id=order_id,
        at=NOW - timedelta(days=20) if shipped else None,
    )


def codes() -> tuple[str, str]:
    profile = load_profile(scenario_company())
    return next(iter(profile.claim_types)), profile.standard_processes[4].code


def payload(lot_no: str, **changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "product_lot_no": lot_no,
        "received_on": (NOW - timedelta(days=3)).date().isoformat(),
        "claim_type": codes()[0],
        "description": "가상 클레임 내용",
    }
    base.update(changes)
    return base


def test_shp04_create_update_and_analysis(make_client: MakeClient, test_engine: Engine) -> None:
    """클레임을 제품 LOT에 등록하고 원인 공정·상태를 고치면 집계에 반영된다 (SHP-04)."""
    client = admin_client(make_client, test_engine)
    shipment(test_engine, "VSO-T-0001", "VFG-T-1")
    shipment(test_engine, "VSO-T-0002", "VFG-T-2")
    claim_type, process = codes()
    profile = load_profile(scenario_company())
    with override_settings(company=scenario_company()):
        empty = client.get("/shp/claim-analysis").json()
        assert empty["claim_count"] == 0 and empty["shipped_count"] == 2
        assert Decimal(empty["claim_rate"]) == 0 and empty["by_type"] == []
        first = client.post("/shp/claims", json=payload(" VFG-T-1 "), headers=CSRF)
        assert first.status_code == 201, first.text
        made = first.json()
        day = payload("x")["received_on"].replace("-", "")[2:]
        assert made["claim_no"] == f"CL-{day}-001" and made["status"] == "open"
        assert made["order_no"] == "VSO-T-0001" and made["customer_name"] == "가상 고객사 T1"
        assert made["claim_type_name"] == profile.claim_types[claim_type]
        assert made["cause_process_name"] is None and made["data_source"] == "synthetic"
        second = client.post(
            "/shp/claims",
            json=payload("VFG-T-1", claim_no="HAND-CL-1", cause_process_code=process),
            headers=CSRF,
        ).json()
        assert second["claim_no"] == "HAND-CL-1"
        url = f"/shp/claims/{made['id']}"
        changed = client.patch(
            url, json={"cause_process_code": process, "status": "closed"}, headers=CSRF
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["status"] == "closed"
        assert changed.json()["cause_process_name"] == profile.standard_processes[4].name
        assert client.patch(url, json={"status": "closed"}, headers=CSRF).status_code == 200
        cleared = client.patch(url, json={"cause_process_code": None}, headers=CSRF).json()
        assert cleared["cause_process_code"] is None

        page = client.get("/shp/claims").json()
        assert page["total"] == 2 and page["data_kind"] == "synthetic"
        assert [t["code"] for t in page["types"]] == list(profile.claim_types)
        assert len(page["processes"]) == len(profile.standard_processes)
        assert client.get("/shp/claims", params={"state": "open"}).json()["total"] == 1
        assert client.get("/shp/claims", params={"q": "hand-cl"}).json()["total"] == 1

        analysis = client.get("/shp/claim-analysis").json()
    assert analysis["claim_count"] == 2 and analysis["open_count"] == 1
    assert analysis["shipped_count"] == 2 and analysis["claimed_shipment_count"] == 1
    assert Decimal(analysis["claim_rate"]) == Decimal("50.0")
    assert analysis["by_type"] == [
        {"key": claim_type, "name": profile.claim_types[claim_type], "count": 2}
    ]
    assert analysis["by_customer"][0]["count"] == 2
    # 원인 공정이 비어 있는 건은 "미정"으로 따로 센다
    assert {(b["key"], b["name"], b["count"]) for b in analysis["by_cause_process"]} == {
        ("", "미정", 1),
        (process, profile.standard_processes[4].name, 1),
    }
    assert sum(b["count"] for b in analysis["monthly"]) == 2
    assert len(audit_rows(test_engine, "claim.created")) == 2
    updated = audit_rows(test_engine, "claim.updated")
    assert len(updated) == 2 and updated[0]["before"]["status"] == "open"


def test_shp04_rejects_invalid_input_without_saving(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """없는 제품 LOT·출하 전 LOT·없는 유형·없는 공정·미래 접수일·중복 번호는 거부한다 (SHP-04)."""
    client = admin_client(make_client, test_engine)
    shipment(test_engine, "VSO-T-0001", "VFG-T-1")
    shipment(test_engine, "VSO-T-0002", "VFG-T-2", shipped=False)
    tomorrow = (NOW + timedelta(days=2)).date().isoformat()
    with override_settings(company=scenario_company()):
        ok = client.post("/shp/claims", json=payload("VFG-T-1", claim_no="DUP-1"), headers=CSRF)
        assert ok.status_code == 201
        cases: list[tuple[dict[str, Any], int]] = [
            (payload("VFG-T-1", claim_no="DUP-1"), 409),
            (payload("VFG-T-2"), 409),
            (payload("NO-SUCH"), 422),
            (payload("VFG-T-1", claim_type="nope"), 422),
            (payload("VFG-T-1", cause_process_code="NOPE"), 422),
            (payload("VFG-T-1", received_on=tomorrow), 422),
            (payload("VFG-T-1", received_on="2026-13-01"), 422),
            (payload("VFG-T-1", description="   "), 422),
            (payload("VFG-T-1", unknown=1), 422),
            ({}, 422),
        ]
        for case, expected in cases:
            response = client.post("/shp/claims", json=case, headers=CSRF)
            assert response.status_code == expected, (case, response.text)
        url = f"/shp/claims/{ok.json()['id']}"
        for change in ({"status": "done"}, {"claim_type": "nope"}, {"description": None}):
            assert client.patch(url, json=change, headers=CSRF).status_code == 422
        assert client.patch(url, json={"claim_no": "X"}, headers=CSRF).status_code == 422
        assert (
            client.patch("/shp/claims/999999", json={"status": "closed"}, headers=CSRF).status_code
            == 404
        )
    assert count(test_engine, "claims") == 1
    assert audit_rows(test_engine, "claim.updated") == []


def test_shp04_permissions(make_client: MakeClient, test_engine: Engine) -> None:
    """로그인·권한·CSRF: 읽기 전용 역할은 등록·수정 403 (SHP-04)."""
    admin = admin_client(make_client, test_engine)
    shipment(test_engine, "VSO-T-0001", "VFG-T-1")
    data = payload("VFG-T-1")
    anonymous = make_client()
    assert anonymous.get("/shp/claims").status_code == 401
    assert anonymous.get("/shp/claim-analysis").status_code == 401
    assert anonymous.post("/shp/claims", json=data, headers=CSRF).status_code == 401
    assert admin.post("/shp/claims", json=data).status_code == 403  # CSRF 헤더 없음
    with override_settings(company=scenario_company()):
        viewer = role_client(make_client, test_engine, "viewer1", "viewer")
        assert viewer.get("/shp/claims").status_code == 200
        assert viewer.get("/shp/claim-analysis").status_code == 200
        assert viewer.post("/shp/claims", json=data, headers=CSRF).status_code == 403
        logistics = role_client(make_client, test_engine, "logi1", "logistics")
        made = logistics.post("/shp/claims", json=data, headers=CSRF)
        assert made.status_code == 201
        url = f"/shp/claims/{made.json()['id']}"
        assert viewer.patch(url, json={"status": "closed"}, headers=CSRF).status_code == 403
    assert count(test_engine, "claims") == 1


def test_shp04_generated_claims_analysis(make_client: MakeClient, test_engine: Engine) -> None:
    """가상 데이터: 집계 건수가 생성 결과와 같다 (SHP-04)."""
    data = seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    claimed = [o for o in data.orders if o.claim_no]
    shipped = [o for o in data.orders if o.shipped_at]
    with override_settings(company=scenario_company()):
        analysis = client.get("/shp/claim-analysis").json()
        page = client.get("/shp/claims").json()
    assert analysis["claim_count"] == page["total"] == len(claimed) > 0
    assert analysis["shipped_count"] == len(shipped)
    expected_rate = Decimal(len(claimed)) * 100 / len(shipped)
    assert abs(Decimal(analysis["claim_rate"]) - expected_rate) <= Decimal("0.05")
    by_type = Counter(o.claim_type for o in claimed)
    assert {b["key"]: b["count"] for b in analysis["by_type"]} == dict(by_type)
    undecided = sum(1 for o in claimed if o.claim_cause_process is None)
    found = next((b["count"] for b in analysis["by_cause_process"] if b["key"] == ""), 0)
    assert found == undecided
    assert "price" not in str(analysis) and "amount" not in str(analysis)
    assert TODAY >= page["items"][0]["received_on"]
