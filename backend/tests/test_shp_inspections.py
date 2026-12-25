"""검사결과관리 API 테스트 (SHP-03): 검사 결과 등록·조회, 합격 LOT만 출하.

데이터는 모두 synthetic(가상)이다. 검사 종류는 회사 프로필에서 받는다.
"""

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import load_profile
from tests.helpers import CSRF, audit_rows
from tests.order_helpers import admin_client, count, override_settings, role_client
from tests.test_eto_simulator import scenario_company
from tests.test_inb_receipts import body as lot_body
from tests.test_inb_receipts import supplier
from tests.trace_helpers import NOW, make_order, scalar, seed_generated

MakeClient = Callable[[], TestClient]


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat()


def type_codes() -> tuple[str, list[str]]:
    """(원자재 LOT 검사 코드, 출하에 필요한 제작 건 검사 코드들)"""
    types = load_profile(scenario_company()).inspection_types
    lot_type = next(t.code for t in types if t.target == "material_lot")
    return lot_type, [t.code for t in types if t.required_for_shipment]


def payload(kind: str, target_no: str, **changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "inspection_type": kind,
        "target_no": target_no,
        "result": "pass",
        "inspected_at": iso(2),
        "inspector": "가상 검사자",
    }
    base.update(changes)
    return base


def test_shp03_only_passed_orders_ship_and_reinspection_unblocks(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """검사에 합격해야 출하할 수 있다. 불합격이면 막히고 재검사 합격이면 풀린다 (SHP-03)."""
    client = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, "VSO-T-0001")
    lot_type, required = type_codes()
    ship = {"production_order_id": order_id, "shipped_at": iso(0.1)}
    with override_settings(company=scenario_company()):
        assert client.get("/shp/blocked-orders").json() == []  # 검사 전인 건은 목록에 없다
        first = client.post(
            "/shp/inspections", json=payload(required[0], " VSO-T-0001 "), headers=CSRF
        )
        assert first.status_code == 201, first.text
        made = first.json()
        assert made["target"] == "production_order" and made["target_no"] == "VSO-T-0001"
        assert made["target_description"] == "가상 탱크" and made["data_source"] == "synthetic"
        for code in required[1:-1]:
            client.post("/shp/inspections", json=payload(code, "VSO-T-0001"), headers=CSRF)
        failed = payload(
            required[-1], "VSO-T-0001", result="fail", details="누설", inspected_at=iso(1)
        )
        assert client.post("/shp/inspections", json=failed, headers=CSRF).status_code == 201
        blocked = client.get("/shp/blocked-orders").json()
        assert [b["order_no"] for b in blocked] == ["VSO-T-0001"]
        assert len(blocked[0]["missing_inspections"]) == 1
        assert blocked[0]["failed_inspections"] == blocked[0]["missing_inspections"]
        assert client.post("/shp/shipments", json=ship, headers=CSRF).status_code == 409
        # 재검사 합격(더 늦은 시각) → 출하할 수 있다
        retest = payload(required[-1], "VSO-T-0001", inspected_at=iso(0.5))
        assert client.post("/shp/inspections", json=retest, headers=CSRF).status_code == 201
        assert client.get("/shp/blocked-orders").json() == []
        assert client.post("/shp/shipments", json=ship, headers=CSRF).status_code == 201

        # 원자재 LOT 검사: 입고관리의 "입고검사" 칸에 나온다
        sid = supplier(test_engine)
        lot = client.post("/inb/material-lots", json=lot_body(sid), headers=CSRF).json()
        on_lot = client.post(
            "/shp/inspections", json=payload(lot_type, lot["lot_no"], result="fail"), headers=CSRF
        ).json()
        assert on_lot["target"] == "material_lot" and on_lot["target_no"] == lot["lot_no"]
        assert client.get("/inb/material-lots").json()["items"][0]["latest_inspection"] == "fail"

        page = client.get("/shp/inspections").json()
        assert page["data_kind"] == "synthetic" and page["total"] == len(required) + 2
        assert [t["code"] for t in page["types"] if t["required_for_shipment"]] == required
        assert client.get("/shp/inspections", params={"result": "fail"}).json()["total"] == 2
        assert (
            client.get("/shp/inspections", params={"inspection_type": lot_type}).json()["total"]
            == 1
        )
        assert (
            client.get("/shp/inspections", params={"q": "vso-t"}).json()["total"]
            == len(required) + 1
        )
    logs = audit_rows(test_engine, "inspection.created")
    assert len(logs) == len(required) + 2 and logs[0]["after"]["target_no"] == "VSO-T-0001"


def test_shp03_rejects_invalid_input_without_saving(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """없는 종류·없는 대상·종류와 맞지 않는 대상·미래 시각·형식 오류는 거부한다 (SHP-03)."""
    client = admin_client(make_client, test_engine)
    make_order(test_engine, "VSO-T-0001")
    lot_type, required = type_codes()
    cases: list[dict[str, Any]] = [
        payload("nope", "VSO-T-0001"),
        payload(required[0], "NO-SUCH"),
        payload(lot_type, "VSO-T-0001"),  # 원자재 LOT 검사에 수주번호
        payload(required[0], "VSO-T-0001", inspected_at=iso(-1)),
        payload(required[0], "VSO-T-0001", inspected_at="2026-11-01T10:00:00"),
        payload(required[0], "VSO-T-0001", result="조건부"),
        payload(required[0], "VSO-T-0001", unknown=1),
        payload(required[0], "  "),
        {},
    ]
    with override_settings(company=scenario_company()):
        for case in cases:
            response = client.post("/shp/inspections", json=case, headers=CSRF)
            assert response.status_code == 422, (case, response.text)
        assert client.get("/shp/inspections", params={"result": "x"}).status_code == 422
    assert count(test_engine, "inspections") == 0
    assert client.patch("/shp/inspections/1", json={}, headers=CSRF).status_code in (404, 405)
    assert client.delete("/shp/inspections/1", headers=CSRF).status_code in (404, 405)


def test_shp03_permissions(make_client: MakeClient, test_engine: Engine) -> None:
    """검사 등록은 생산·품질과 관리자만. 출하 담당(입고·출하)·조회·견적 역할은 403 (SHP-03).

    2026-11-22 사용자 결정으로 바뀜: 전에는 출하물류관리 쓰기 권한(입고·출하 역할)이 등록했다.
    """
    admin = admin_client(make_client, test_engine)
    make_order(test_engine, "VSO-T-0001")
    _lot_type, required = type_codes()
    data = payload(required[0], "VSO-T-0001")
    anonymous = make_client()
    assert anonymous.get("/shp/inspections").status_code == 401
    assert anonymous.get("/shp/blocked-orders").status_code == 401
    assert anonymous.post("/shp/inspections", json=data, headers=CSRF).status_code == 401
    assert admin.post("/shp/inspections", json=data).status_code == 403  # CSRF 헤더 없음
    with override_settings(company=scenario_company()):
        viewer = role_client(make_client, test_engine, "viewer1", "viewer")
        assert viewer.get("/shp/inspections").status_code == 200
        assert viewer.get("/shp/blocked-orders").status_code == 200
        assert viewer.post("/shp/inspections", json=data, headers=CSRF).status_code == 403
        for login_id, role in (("logi1", "logistics"), ("est1", "estimator")):
            other = role_client(make_client, test_engine, login_id, role)
            assert other.post("/shp/inspections", json=data, headers=CSRF).status_code == 403
        assert count(test_engine, "inspections") == 0
        production = role_client(make_client, test_engine, "prod1", "production")
        assert production.post("/shp/inspections", json=data, headers=CSRF).status_code == 201
        # 검사 등록 권한이 있어도 출하는 등록하지 못한다(권한이 따로다)
        order_id = scalar(test_engine, "SELECT id FROM production_orders")
        ship = {"production_order_id": order_id}
        assert production.post("/shp/shipments", json=ship, headers=CSRF).status_code == 403
        assert production.get("/auth/me").json()["actions"] == ["inspection.write"]
        # 견적 담당의 동작 권한은 도면 승인과 수주 엑셀 올리기뿐이다(검사·출하 등록은 없다)
        assert other.get("/auth/me").json()["actions"] == ["drawing.approve", "order_import.write"]
    assert count(test_engine, "inspections") == 1 and count(test_engine, "shipments") == 0


def test_shp03_generated_inspections_are_listed(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """가상 데이터: 검사 건수가 생성 결과와 같고 합격·불합격이 모두 있다 (SHP-03)."""
    data = seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    expected = sum(1 for lot in data.lots if lot.result) + sum(
        len(o.inspections) for o in data.orders
    )
    fails = sum(1 for lot in data.lots if lot.result == "fail") + sum(
        1 for o in data.orders for i in o.inspections if i.result == "fail"
    )
    with override_settings(company=scenario_company()):
        page = client.get("/shp/inspections", params={"page_size": 200}).json()
        failed = client.get("/shp/inspections", params={"result": "fail"}).json()
        blocked = client.get("/shp/blocked-orders").json()
    assert page["total"] == expected and failed["total"] == fails > 0
    assert {r["target"] for r in page["items"]} == {"material_lot", "production_order"}
    # 생성기의 진행 중인 건 가운데 필수 검사를 다 받지 못한 건이 출하 차단 목록에 나온다
    assert all(b["missing_inspections"] for b in blocked)
    assert "price" not in str(page)
