"""현황 대시보드 API 테스트: 생산(DSH-01), 품질(DSH-02), 출하(DSH-04). 데이터는 모두 synthetic."""

from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import final_process_code, load_profile
from tests.helpers import execute
from tests.order_helpers import admin_client, override_settings, role_client
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import NOW, add_inspection, make_order, scalar, seed_generated

MakeClient = Callable[[], TestClient]
PATHS = ("/dsh/production", "/dsh/quality", "/dsh/shipping")


def test_dsh01_production_status_matches_generated_data(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """진행 상태별 건수와 공정별 재공이 생성 결과와 같다 (DSH-01)."""
    data = seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    profile = load_profile(scenario_company())
    final = final_process_code(profile)
    # 마지막 공정을 마쳤거나 모두 나간 건(app.trace.order_finished)
    done = [
        o
        for o in data.orders
        if any(p.process_code == final and p.ended_at for p in o.processes)
        or o.shipped_at is not None
    ]
    idle = [o for o in data.orders if not o.processes]
    with override_settings(company=scenario_company()):
        body = client.get("/dsh/production").json()
    assert body["data_kind"] == "synthetic" and body["order_count"] == len(data.orders)
    assert body["not_started_count"] == len(idle) and body["completed_count"] == len(done)
    assert body["in_progress_count"] == len(data.orders) - len(idle) - len(done) > 0
    assert [p["process_code"] for p in body["processes"]] == [
        p.code for p in profile.standard_processes
    ]
    running = sum(p["running_count"] for p in body["processes"])
    assert running + body["waiting_count"] == body["in_progress_count"]
    first = body["processes"][0]
    assert first["done_count"] == sum(
        1 for o in data.orders if o.processes and o.processes[0].ended_at
    )
    assert body["open_orders"] and len(body["open_orders"]) <= 15
    days = [o["days_to_due"] for o in body["open_orders"] if o["days_to_due"] is not None]
    assert days == sorted(days)
    assert "price" not in str(body)


def test_dsh01_empty_and_missing_due_date_are_not_zero(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """자료가 없으면 0건·빈 목록, 납기일이 없는 건은 남은 날을 계산하지 않는다 (DSH-01)."""
    client = admin_client(make_client, test_engine)
    with override_settings(company=scenario_company()):
        empty = client.get("/dsh/production").json()
        assert empty["order_count"] == 0 and empty["open_orders"] == []
        order_id = make_order(test_engine, due_date=None)
        code = load_profile(scenario_company()).standard_processes[0].code
        execute(
            test_engine,
            "INSERT INTO process_results (production_order_id, process_code, started_at)"
            " VALUES (:id, :code, now() - interval '1 day')",
            id=order_id,
            code=code,
        )
        body = client.get("/dsh/production").json()
    assert body["in_progress_count"] == 1 and body["no_due_date_open_count"] == 1
    assert body["overdue_open_count"] == 0
    assert body["open_orders"][0]["days_to_due"] is None


def test_dsh02_quality_status(make_client: MakeClient, test_engine: Engine) -> None:
    """검사 종류별 불량률, 출하가 막힌 건수, 클레임률. 검사가 없으면 비율은 null (DSH-02)."""
    client = admin_client(make_client, test_engine)
    profile = load_profile(scenario_company())
    required = [t.code for t in profile.inspection_types if t.required_for_shipment]
    with override_settings(company=scenario_company()):
        empty = client.get("/dsh/quality").json()
        assert [i["code"] for i in empty["inspections"]] == [
            t.code for t in profile.inspection_types
        ]
        assert all(
            i["fail_rate"] is None and i["inspection_count"] == 0 for i in empty["inspections"]
        )
        assert empty["claim_rate"] is None and empty["recent_fails"] == []
        order_id = make_order(test_engine)
        add_inspection(test_engine, order_id, required[0], "fail", NOW - timedelta(days=3))
        add_inspection(test_engine, order_id, required[0], "pass", NOW - timedelta(days=2))
        body = client.get("/dsh/quality").json()
    stat = next(i for i in body["inspections"] if i["code"] == required[0])
    assert (stat["inspection_count"], stat["fail_count"], stat["target_count"]) == (2, 1, 1)
    assert Decimal(stat["fail_rate"]) == Decimal("50.0")
    assert Decimal(stat["first_pass_rate"]) == 0
    assert body["blocked_order_count"] == (1 if len(required) > 1 else 0)
    assert len(body["recent_fails"]) == 1 and body["recent_fails"][0]["target_no"] == "VSO-T-0001"

    data = seed_generated(test_engine)
    with override_settings(company=scenario_company()):
        full = client.get("/dsh/quality").json()
    claimed = sum(1 for o in data.orders if o.claim_no)
    assert full["claim_count"] == claimed and full["shipped_count"] > 0
    assert Decimal(full["claim_rate"]) > 0 and len(full["recent_fails"]) <= 10


def test_dsh04_shipping_status(make_client: MakeClient, test_engine: Engine) -> None:
    """출하 완료·납기 준수, 납기가 지났거나 가까운 미출하 건 (DSH-04)."""
    client = admin_client(make_client, test_engine)
    # 서버는 업무 시간대(한국 시간)의 오늘로 판단한다
    today = scalar(test_engine, "SELECT (now() AT TIME ZONE 'Asia/Seoul')::date")
    make_order(test_engine, "VSO-T-0001", due_date=today - timedelta(days=3))
    make_order(test_engine, "VSO-T-0002", due_date=today + timedelta(days=5))
    make_order(test_engine, "VSO-T-0003", due_date=today + timedelta(days=40))
    make_order(test_engine, "VSO-T-0004", due_date=None)
    shipped_id = make_order(test_engine, "VSO-T-0005", due_date=today - timedelta(days=10))
    execute(
        test_engine,
        "INSERT INTO shipments (shipment_no, product_lot_no, production_order_id, shipped_at)"
        " VALUES ('VSH-T-1', 'VFG-T-1', :id, now() - interval '20 days')",
        id=shipped_id,
    )
    body = client.get("/dsh/shipping").json()
    assert body["soon_days"] == 7 and body["shipped_count"] == 1
    assert (body["on_time_count"], body["late_count"]) == (1, 0)
    assert Decimal(body["on_time_rate"]) == Decimal("100.0")
    assert body["unshipped_order_count"] == 4
    assert (body["overdue_count"], body["due_soon_count"]) == (1, 1)
    assert body["no_due_date_unshipped_count"] == 1
    assert [p["order_no"] for p in body["pending"]] == ["VSO-T-0001", "VSO-T-0002"]
    assert [p["days_to_due"] for p in body["pending"]] == [-3, 5]
    assert sum(m["shipped_count"] for m in body["monthly"]) == 1
    with override_settings(delivery_soon_days=60):
        wider = client.get("/dsh/shipping").json()
    assert wider["due_soon_count"] == 2

    data = seed_generated(test_engine)
    full = client.get("/dsh/shipping").json()
    shipped = sum(1 for o in data.orders if o.shipped_at) + 1
    assert full["shipped_count"] == shipped
    assert full["on_time_count"] + full["late_count"] + full["no_due_date_shipped_count"] == shipped


def test_dsh_status_permissions_and_empty(make_client: MakeClient, test_engine: Engine) -> None:
    """로그인 필요, 읽기 전용. 자료가 없으면 비율은 null (DSH-01, DSH-02, DSH-04)."""
    anonymous = make_client()
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    for path in PATHS:
        assert anonymous.get(path).status_code == 401
        assert viewer.get(path).status_code == 200
        assert viewer.post(path, headers={"X-CSRF-Protection": "1"}).status_code == 405
    body = viewer.get("/dsh/shipping").json()
    assert body["shipped_count"] == 0 and body["on_time_rate"] is None and body["pending"] == []
