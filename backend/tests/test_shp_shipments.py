"""출하관리 API 테스트 (SHP-01): 등록·수정·조회, 제품 LOT 부여, 검사 합격 조건.

데이터는 모두 synthetic(가상)이다. 필수 검사 종류는 회사 프로필에서 받는다.
"""

import re
from collections.abc import Callable
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import load_profile
from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, count, override_settings, role_client
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import NOW, add_inspection, make_order, scalar, seed_generated

MakeClient = Callable[[], TestClient]


def required_codes() -> list[str]:
    profile = load_profile(scenario_company())
    return [t.code for t in profile.inspection_types if t.required_for_shipment]


def pass_all(engine: Engine, order_id: int) -> None:
    for code in required_codes():
        add_inspection(engine, order_id, code)


def test_shp01_create_assigns_numbers_and_lists(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """출하번호·제품 LOT을 서버가 부여하고, 납기 준수 여부와 함께 목록에 나온다 (SHP-01)."""
    client = admin_client(make_client, test_engine)
    order_id = make_order(test_engine)
    late_id = make_order(test_engine, "VSO-T-0002", due_date=(NOW - timedelta(days=30)).date())
    pass_all(test_engine, order_id)
    pass_all(test_engine, late_id)
    shipped_at = (NOW - timedelta(days=7)).isoformat()
    with override_settings(company=scenario_company()):
        made = client.post(
            "/shp/shipments",
            json={"production_order_id": order_id, "shipped_at": shipped_at},
            headers=CSRF,
        )
        assert made.status_code == 201, made.text
        body = made.json()
        assert re.fullmatch(r"SH-\d{6}-001", body["shipment_no"])
        assert re.fullmatch(r"FG-\d{6}-001", body["product_lot_no"])
        assert body["order_no"] == "VSO-T-0001" and body["customer_name"] == "가상 고객사 T1"
        assert body["on_time"] is True and body["claim_count"] == 0
        assert body["data_source"] == "synthetic"
        late = client.post(
            "/shp/shipments",
            json={
                "production_order_id": late_id,
                "shipped_at": shipped_at,
                "product_lot_no": " HAND-FG-1 ",
            },
            headers=CSRF,
        ).json()
        assert late["shipment_no"].endswith("-002") and late["product_lot_no"] == "HAND-FG-1"
        assert late["on_time"] is False
        page = client.get("/shp/shipments").json()
    assert page["total"] == 2 and page["data_kind"] == "synthetic"
    assert [r["code"] for r in page["required_inspections"]] == required_codes()
    assert client.get("/shp/shipments", params={"q": "hand-fg"}).json()["total"] == 1
    assert client.get("/shp/shipments", params={"state": "planned"}).json()["total"] == 0
    assert client.get("/shp/shipments", params={"state": "shipped"}).json()["total"] == 2
    created = audit_rows(test_engine, "shipment.created")
    assert len(created) == 2 and created[0]["after"]["product_lot_no"] == body["product_lot_no"]


def test_shp01_only_passed_orders_can_be_shipped(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """필수 검사에 합격하지 않은 제작 건은 출하 완료를 넣을 수 없다. 예정 등록은 된다 (SHP-01)."""
    client = admin_client(make_client, test_engine)
    order_id = make_order(test_engine)
    codes = required_codes()
    assert codes
    shipped_at = (NOW - timedelta(days=1)).isoformat()
    with override_settings(company=scenario_company()):
        options = client.get("/shp/shippable-orders").json()
        assert len(options) == 1 and len(options[0]["missing_inspections"]) == len(codes)
        # 품명의 일부만 넣어도 찾는다. 맞는 것이 없으면 빈 목록이다
        part = {"q": options[0]["product_name"][1:]}
        assert [o["id"] for o in client.get("/shp/shippable-orders", params=part).json()] == [
            order_id
        ]
        assert client.get("/shp/shippable-orders", params={"q": "없는-이름"}).json() == []
        refused = client.post(
            "/shp/shipments",
            json={"production_order_id": order_id, "shipped_at": shipped_at},
            headers=CSRF,
        )
        assert refused.status_code == 409 and "합격하지 않았습니다" in refused.json()["detail"]
        assert count(test_engine, "shipments") == 0
        planned = client.post(
            "/shp/shipments",
            json={"production_order_id": order_id, "planned_ship_date": "2026-12-01"},
            headers=CSRF,
        )
        assert planned.status_code == 201 and planned.json()["shipped_at"] is None
        assert planned.json()["on_time"] is None
        url = f"/shp/shipments/{planned.json()['id']}"
        # 합격 뒤에 불합격이 다시 나오면 가장 최근 결과로 판단한다
        for code in codes:
            add_inspection(test_engine, order_id, code, "pass", NOW - timedelta(days=4))
        add_inspection(test_engine, order_id, codes[-1], "fail", NOW - timedelta(days=3))
        assert client.patch(url, json={"shipped_at": shipped_at}, headers=CSRF).status_code == 409
        add_inspection(test_engine, order_id, codes[-1], "pass", NOW - timedelta(days=2))
        done = client.patch(url, json={"shipped_at": shipped_at}, headers=CSRF)
        assert done.status_code == 200 and done.json()["shipped_at"] is not None
        assert client.get("/shp/shippable-orders").json() == []
    logs = audit_rows(test_engine, "shipment.updated")
    assert len(logs) == 1 and logs[0]["before"]["shipped_at"] is None


def test_shp01_rejects_invalid_input_without_saving(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """없는 제작 건·중복 출하·중복 제품 LOT·미래 시각·형식 오류는 거부한다 (SHP-01)."""
    client = admin_client(make_client, test_engine)
    first = make_order(test_engine)
    second = make_order(test_engine, "VSO-T-0002")
    pass_all(test_engine, first)
    pass_all(test_engine, second)
    with override_settings(company=scenario_company()):
        made = client.post(
            "/shp/shipments",
            json={"production_order_id": first, "product_lot_no": "DUP-FG"},
            headers=CSRF,
        )
        assert made.status_code == 201
        future = (NOW + timedelta(days=1)).isoformat()
        cases = [
            ({"production_order_id": first}, 409),
            ({"production_order_id": second, "product_lot_no": "DUP-FG"}, 409),
            ({"production_order_id": 999999}, 422),
            ({"production_order_id": second, "shipped_at": future}, 422),
            ({"production_order_id": second, "shipped_at": "2026-11-01T10:00:00"}, 422),
            ({"production_order_id": second, "product_lot_no": "A B"}, 422),
            ({"production_order_id": second, "unknown": 1}, 422),
            ({}, 422),
        ]
        for payload, expected in cases:
            response = client.post("/shp/shipments", json=payload, headers=CSRF)
            assert response.status_code == expected, (payload, response.text)
        assert count(test_engine, "shipments") == 1
        url = f"/shp/shipments/{made.json()['id']}"
        assert client.patch(url, json={"product_lot_no": "X"}, headers=CSRF).status_code == 422
        assert (
            client.patch("/shp/shipments/999999", json={"remarks": "x"}, headers=CSRF).status_code
            == 404
        )
        # 클레임이 있는 출하는 출하 완료를 취소할 수 없다
        shipped_at = (NOW - timedelta(days=1)).isoformat()
        assert client.patch(url, json={"shipped_at": shipped_at}, headers=CSRF).status_code == 200
        execute(
            test_engine,
            "INSERT INTO claims (claim_no, shipment_id, received_on, claim_type, description)"
            " VALUES ('VCL-T-1', :id, CURRENT_DATE, 'quality', '가상')",
            id=made.json()["id"],
        )
    assert client.patch(url, json={"shipped_at": None}, headers=CSRF).status_code == 409
    assert scalar(test_engine, "SELECT count(*) FROM shipments WHERE shipped_at IS NULL") == 0


def test_shp01_permissions(make_client: MakeClient, test_engine: Engine) -> None:
    """로그인·권한·CSRF: 읽기 전용 역할은 등록·수정 403, 입고·출하 역할은 쓴다 (SHP-01)."""
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine)
    other_id = make_order(test_engine, "VSO-T-0002")
    payload = {"production_order_id": order_id}
    anonymous = make_client()
    assert anonymous.get("/shp/shipments").status_code == 401
    assert anonymous.get("/shp/shippable-orders").status_code == 401
    assert anonymous.post("/shp/shipments", json=payload, headers=CSRF).status_code == 401
    assert admin.post("/shp/shipments", json=payload).status_code == 403  # CSRF 헤더 없음
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.get("/shp/shipments").status_code == 200
    assert viewer.post("/shp/shipments", json=payload, headers=CSRF).status_code == 403
    logistics = role_client(make_client, test_engine, "logi1", "logistics")
    made = logistics.post("/shp/shipments", json=payload, headers=CSRF)
    assert made.status_code == 201
    url = f"/shp/shipments/{made.json()['id']}"
    assert viewer.patch(url, json={"remarks": "x"}, headers=CSRF).status_code == 403
    assert logistics.patch(url, json={"remarks": "확인"}, headers=CSRF).json()["remarks"] == "확인"
    production = role_client(make_client, test_engine, "prod1", "production")
    assert (
        production.post(
            "/shp/shipments", json={"production_order_id": other_id}, headers=CSRF
        ).status_code
        == 403
    )
    assert count(test_engine, "shipments") == 1
    # 출하 등록 권한이 있어도 검사 결과는 등록하지 못한다(권한이 따로다, 2026-11-22)
    inspection = {
        "inspection_type": required_codes()[0],
        "target_no": "VSO-T-0001",
        "result": "pass",
        "inspected_at": (NOW - timedelta(days=1)).isoformat(),
    }
    with override_settings(company=scenario_company()):
        assert logistics.post("/shp/inspections", json=inspection, headers=CSRF).status_code == 403
    assert logistics.get("/auth/me").json()["actions"] == ["shipment.write"]
    assert admin.get("/auth/me").json()["actions"] == [
        "drawing.approve",
        "inspection.write",
        "order_import.write",
        "shipment.write",
    ]


def test_shp01_generated_shipments_are_listed(make_client: MakeClient, test_engine: Engine) -> None:
    """가상 데이터 생성기가 넣은 출하가 납기 준수 여부·클레임 건수와 함께 나온다 (SHP-01)."""
    data = seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    shipped = [o for o in data.orders if o.shipment_no]
    page = client.get("/shp/shipments", params={"page_size": 200}).json()
    assert page["total"] == len(shipped)
    assert {r["on_time"] for r in page["items"]} == {True, False}
    assert sum(r["claim_count"] for r in page["items"]) == sum(1 for o in shipped if o.claim_no)
    assert "price" not in str(page)  # 금액은 이 화면에 없다
    # 출하 줄을 쓰지 않는 출하는 줄 수가 0이다
    assert {r["line_count"] for r in page["items"]} == {0}


def test_shp01_screen_columns_are_empty_without_company_setting(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """실패 경로: 프로필에 출하 칸 순서가 없는 회사는 빈 값을 받는다(화면은 기본 순서) (SHP-01)."""
    company = scenario_company()
    assert load_profile(company).shipment_columns == ()
    with override_settings(company=company):
        me = admin_client(make_client, test_engine).get("/auth/me").json()
    assert me["shipment_columns"] == [] and me["shipment_line_columns"] == []
