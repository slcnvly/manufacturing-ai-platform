"""현황 그래프 자료와 납기 비율 숨김, Agent 현황 도구 테스트.

DSH-01~04, KPI-01, KPI-02, HUB-03, ADM-04, AGT-01.
데이터는 모두 synthetic이고 실제 모델은 부르지 않는다.
"""

import json
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.agent_tools import ToolContext, run_tool
from app.company import final_process_code, load_profile
from app.dsh_charts import DELAY_BUCKETS, NO_DATA_SUMMARY, NO_TYPE, defect_type, delay_code
from app.models import EquipmentTelemetry, Estimate, User
from app.permissions import can_view_prices
from tests.agent_fakes import answer, call, fake_agent
from tests.helpers import CSRF, execute
from tests.order_helpers import admin_client, override_settings, role_client
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import NOW, make_order, scalar, seed_generated

MakeClient = Callable[[], TestClient]
CHARTS = ("/dsh/production-charts", "/dsh/quality-charts", "/dsh/shipping-charts")
SECRET_AMOUNT = 987654321
SECRET_NO = "EST-SECRET-77"


def ship(engine: Engine, order_id: int, days_ago: int, no: str = "VSH-1") -> int:
    execute(
        engine,
        "INSERT INTO shipments (shipment_no, product_lot_no, production_order_id, shipped_at)"
        " VALUES (:no, :no, :id, now() - make_interval(days => :days))",
        no=no,
        id=order_id,
        days=days_ago,
    )
    value: int = scalar(engine, "SELECT id FROM shipments WHERE shipment_no = :no", no=no)
    return value


def local_today(engine: Engine) -> date:
    day: date = scalar(engine, "SELECT (now() AT TIME ZONE 'Asia/Seoul')::date")
    return day


# ---------------------------------------------------------------- 자료 없음, 권한, 기간


def test_dsh_charts_without_data_say_so_instead_of_zero(
    make_client: MakeClient, test_engine: Engine
) -> None:
    client = admin_client(make_client, test_engine)
    with override_settings(company=scenario_company()):
        production, quality, shipping = (client.get(p).json() for p in CHARTS)
        equipment = client.get("/dsh/equipment-charts").json()
    assert production["summary"] == NO_DATA_SUMMARY and production["finished_quantity"] is None
    assert production["daily"] == [] and production["rows"] == []
    assert quality["fail_rate"] is None and quality["defects"] == []
    assert all(i["points"] == [] and i["fail_rate"] is None for i in quality["inspections"])
    assert shipping["weight_kg"] is None and shipping["on_time_rate"] is None
    assert shipping["daily"] == [] and shipping["delays"] == []
    assert equipment["lines"] == [] and equipment["availability_percent"] is None
    assert production["basis"] == {"date_from": None, "date_to": None, "count": 0}


@pytest.mark.parametrize("path", [*CHARTS, "/dsh/equipment-charts"])
def test_dsh_charts_need_login_and_valid_period(
    make_client: MakeClient, test_engine: Engine, path: str
) -> None:
    assert make_client().get(path).status_code == 401
    client = admin_client(make_client, test_engine)
    assert client.get(path, params={"days": 1, "window_minutes": 1}).status_code == 422


# ---------------------------------------------------------------- 생산 (DSH-01)


def test_dsh01_charts_match_status_page(make_client: MakeClient, test_engine: Engine) -> None:
    """그래프의 숫자와 표의 숫자가 같고, 줄을 세면 그래프의 숫자가 나온다."""
    seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    with override_settings(company=scenario_company()):
        status = client.get("/dsh/production").json()
        charts = client.get("/dsh/production-charts", params={"days": 366}).json()
    for key in ("not_started_count", "in_progress_count", "completed_count"):
        assert charts[key] == status[key]
    assert {p["process_code"]: p["done_count"] for p in charts["processes"]} == {
        p["process_code"]: p["done_count"] for p in status["processes"]
    }
    assert sum(d["finished_count"] for d in charts["daily"]) == charts["finished_count"] > 0
    in_progress = [r for r in charts["rows"] if r["status"] == "in_progress"]
    assert len(in_progress) == charts["in_progress_count"]
    first = charts["processes"][0]
    assert first["running_count"] == sum(
        1 for r in in_progress if r["process_code"] == first["process_code"]
    )
    assert charts["basis"]["count"] >= charts["finished_count"]


def test_dsh01_finished_quantity_uses_plan_and_unknown_is_null(
    make_client: MakeClient, test_engine: Engine
) -> None:
    client = admin_client(make_client, test_engine)
    with override_settings(company=scenario_company()):
        final = final_process_code(load_profile(scenario_company()))
        known = make_order(test_engine, "VSO-1", planned_quantity=Decimal("12.5"))
        unknown = make_order(test_engine, "VSO-2")
        for order_id, days in ((known, 1), (unknown, 3)):
            execute(
                test_engine,
                "INSERT INTO process_results (production_order_id, process_code, started_at,"
                " ended_at) VALUES (:id, :code, now() - make_interval(days => :d, hours => 1),"
                " now() - make_interval(days => :d))",
                id=order_id,
                code=final,
                d=days,
            )
        body = client.get("/dsh/production-charts").json()
    assert body["finished_count"] == 2 and Decimal(body["finished_quantity"]) == Decimal("12.5")
    made = {d["day"]: d["quantity"] for d in body["daily"] if d["finished_count"]}
    assert list(made.values()).count(None) == 1 and len(made) == 2
    assert "2건을 끝냈습니다(수량 12.5)" in body["summary"]


# ---------------------------------------------------------------- 품질 (DSH-02)


def test_dsh02_defect_types_and_cumulative_percent(
    make_client: MakeClient, test_engine: Engine
) -> None:
    client = admin_client(make_client, test_engine)
    profile = load_profile(scenario_company())
    code = next(t.code for t in profile.inspection_types if t.required_for_shipment)
    order_id = make_order(test_engine)
    found = ["치수 불량: 길이 3mm 부족", "치수 불량(폭)", "긁힘", None]
    for i, details in enumerate(found):
        execute(
            test_engine,
            "INSERT INTO inspections (inspection_type, production_order_id, result, inspected_at,"
            " details) VALUES (:t, :id, 'fail', now() - make_interval(days => :d), :details)",
            t=code,
            id=order_id,
            d=i + 1,
            details=details,
        )
    with override_settings(company=scenario_company()):
        target = client.put(
            f"/kpi/targets/fail_rate.{code}", json={"baseline": "8", "target": "5"}, headers=CSRF
        )
        assert target.status_code == 200, target.text
        body = client.get("/dsh/quality-charts").json()
        kpi = client.get("/kpi/quality").json()
    assert [(d["name"], d["count"]) for d in body["defects"]][0] == ("치수 불량", 2)
    assert {d["name"] for d in body["defects"]} == {"치수 불량", "긁힘", NO_TYPE}
    assert Decimal(body["defects"][-1]["cumulative_percent"]) == 100
    trend = next(i for i in body["inspections"] if i["code"] == code)
    assert Decimal(trend["target"]) == 5 and sum(p["fail_count"] for p in trend["points"]) == 4
    assert "가장 많은 불량은 치수 불량(2건)" in body["summary"]
    # 월별 값의 분모를 더하면 전체 분모다 (KPI-02)
    rate = next(i for i in kpi["inspections"] if i["code"] == code)["fail_rate"]
    assert sum(m["denominator"] for m in rate["monthly"]) == rate["denominator"] == 4


def test_dsh02_defect_type_reads_only_the_head() -> None:
    assert defect_type("용접 불량, 다시 작업") == "용접 불량"
    assert defect_type("   ") == defect_type(None) == NO_TYPE


# ---------------------------------------------------------------- 출하 (DSH-04)


def test_dsh04_weight_from_lines_and_unknown_weight(
    make_client: MakeClient, test_engine: Engine
) -> None:
    client = admin_client(make_client, test_engine)
    first = ship(test_engine, make_order(test_engine, "VSO-1"), 1, "VSH-1")
    ship(test_engine, make_order(test_engine, "VSO-2"), 2, "VSH-2")
    # 무엇이 가장 많은지 함께 적는다(중량을 모르면 건수)
    assert "건수가 가장 많은 거래처는" in client.get("/dsh/shipping-charts").json()["summary"]
    execute(
        test_engine,
        "INSERT INTO member_specs (spec_code, shape, height, width, thickness,"
        " unit_weight_kg_per_m, data_source, created_by)"
        " SELECT 'VS-1', 'square_tube', 50, 50, 2, 3, 'synthetic', min(id) FROM users",
    )
    execute(
        test_engine,
        "INSERT INTO shipment_lines (shipment_id, line_no, name, spec_id, length_mm, quantity)"
        " SELECT :s, 1, '부재', id, 2500, 4 FROM member_specs",
        s=first,
    )
    body = client.get("/dsh/shipping-charts").json()
    # 2.5m × 4개 × 3kg/m = 30kg. 줄이 없는 출하는 0이 아니라 모르는 것이다
    assert Decimal(body["weight_kg"]) == 30 and body["weighed_count"] == 1
    assert "중량이 가장 많은 거래처는" in body["summary"]
    weights = {r["shipment_no"]: r["weight_kg"] for r in body["rows"]}
    assert Decimal(weights["VSH-1"]) == 30 and weights["VSH-2"] is None


def test_dsh04_delay_buckets_have_no_gap() -> None:
    codes = [b[0] for b in DELAY_BUCKETS]
    seen = [delay_code(d) for d in range(-40, 60)]
    assert set(seen) == set(codes) and seen == sorted(seen, key=codes.index)
    assert (delay_code(0), delay_code(3), delay_code(4)) == ("on_day", "late_3", "late_7")


# ---------------------------------------------------------------- 납기 비율 숨김 (ADM-04)


def test_adm04_hidden_delivery_rate_disappears_everywhere(
    make_client: MakeClient, test_engine: Engine
) -> None:
    client = admin_client(make_client, test_engine)
    today = local_today(test_engine)
    ship(test_engine, make_order(test_engine, due_date=today - timedelta(days=10)), 1)
    url = "/adm/system-settings/delivery_rate_visible"
    with override_settings(company=scenario_company()):
        assert client.get("/dsh/shipping-charts").json()["judged_count"] == 1
        assert client.patch(url, json={"value": "2"}, headers=CSRF).status_code == 422
        off = client.patch(url, json={"value": "0"}, headers=CSRF)
        assert off.status_code == 200 and off.json()["kind"] == "bool"
        charts = client.get("/dsh/shipping-charts").json()
        status = client.get("/dsh/shipping").json()
        kpi = client.get("/kpi/lead-times").json()["delivery"]
        dashboard = client.get("/hub/dashboard").json()
        shipments = client.get("/shp/shipments").json()["items"]
        examples = client.get("/agt/status").json()["examples"]
    assert charts["delivery_rate_visible"] is False and charts["delays"] == []
    for key in ("on_time_count", "judged_count", "on_time_rate", "average_delay_days"):
        assert charts[key] is None
    assert charts["median_delay_days"] is None and "납기를 지킨" not in charts["summary"]
    assert all(r["delay_days"] is None and r["delay_code"] is None for r in charts["rows"])
    assert status["on_time_rate"] is None and status["monthly"][0]["late_count"] is None
    assert (kpi["visible"], kpi["on_time_rate"], kpi["late_count"], kpi["monthly"]) == (
        False,
        None,
        None,
        [],
    )
    assert dashboard["on_time_rate"] is None and dashboard["on_time_judged_count"] == 0
    assert shipments[0]["on_time"] is None
    # 건마다의 처음 납기도 보내지 않는다(출하일과 견주면 늦은 날수가 된다)
    assert shipments[0]["due_date"] is None
    assert charts["rows"] and all(r["due_date"] is None for r in charts["rows"])
    assert examples and not any("비율" in e for e in examples)


def test_adm04_real_environment_starts_hidden_and_can_be_turned_on(
    make_client: MakeClient, test_engine: Engine
) -> None:
    client = admin_client(make_client, test_engine)
    url = "/adm/system-settings/delivery_rate_visible"
    with override_settings(company=scenario_company(), data_kind="real"):
        assert client.get("/dsh/shipping-charts").json()["delivery_rate_visible"] is False
        assert client.get("/agt/status").json()["examples"] == ["최근에 얼마나 출하했어?"]
        me = client.get("/auth/me").json()
        # 이 회사의 실제 자료는 납기·출하일 양식이라 건의 이름 칸에 현장 이름이 있다
        assert (me["due_dates_visible"], me["product_label"]) == (False, "현장")
        assert client.patch(url, json={"value": "1"}, headers=CSRF).status_code == 200
        assert client.get("/auth/me").json()["due_dates_visible"] is True
        assert client.get("/dsh/shipping-charts").json()["delivery_rate_visible"] is True
        assert len(client.get("/agt/status").json()["examples"]) == 2


def test_adm04_late_days_are_hidden_in_home_and_list_summary(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-02·PRC-01: 납기 비율을 숨기면 첫 화면과 목록 요약의 글에도 납기와 늦은 날수가 없다."""
    client = admin_client(make_client, test_engine)
    late = local_today(test_engine) - timedelta(days=3)
    make_order(test_engine, due_date=late)

    def texts() -> str:
        home = client.get("/flow/home").json()["sections"]
        summary = client.get("/flow/list-summary/process_results").json()
        rows = [r["detail"] for s in home for r in s["rows"]]
        return json.dumps([rows, summary.get("urgent")], ensure_ascii=False)

    with override_settings(company=scenario_company()):
        me = client.get("/auth/me").json()
        assert (me["due_dates_visible"], me["product_label"]) == (True, "제품")
        assert late.isoformat() in texts() and "3일 지남" in texts()
        url = "/adm/system-settings/delivery_rate_visible"
        assert client.patch(url, json={"value": "0"}, headers=CSRF).status_code == 200
        assert late.isoformat() not in texts() and "일 지남" not in texts()


# ---------------------------------------------------------------- 주문 한 건의 상태 (AGT-01)


def status_of(engine: Engine, query: str) -> Any:
    user_id = scalar(engine, "SELECT min(id) FROM users")
    values: dict[str, Any] = {
        "engine": engine,
        "user_id": user_id,
        "data_environment": "synthetic",
        "max_result_chars": 12_000,
        "remaining_ms": 10_000,
    }
    outcome = run_tool("get_order_status", json.dumps({"query": query}), ToolContext(**values))
    return outcome.output


def add_site(engine: Engine, name: str, no: str) -> int:
    execute(
        engine,
        "INSERT INTO sites (site_no, customer_id, name, first_seen_on, data_source, created_by)"
        " SELECT :no, min(id), :name, current_date, 'synthetic', (SELECT min(id) FROM users)"
        " FROM customers",
        no=no,
        name=name,
    )
    value: int = scalar(engine, "SELECT id FROM sites WHERE site_no = :no", no=no)
    return value


def test_agt01_order_status_answers_for_one_site_only(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """현장 이름(일부, "… 현장")이나 번호로 찾은 그 주문만 센다. 다른 주문은 섞이지 않는다."""
    admin_client(make_client, test_engine)
    make_order(test_engine, "VSO-T-0009", product_name="다른 주문")
    site = add_site(test_engine, "하늘 시험 공장 신축", "VSITE-1")
    done = make_order(test_engine, "VSO-T-0001", work_order_no="VWO-1", site_id=site)
    make_order(test_engine, "VSO-T-0002", work_order_no="VWO-2", site_id=site)
    ship(test_engine, done, 0)
    for query in ("하늘 시험 공장", "하늘 시험 공장 신축 현장", "VSITE-1"):
        body = status_of(test_engine, query)
        assert (body["count"], body["shipped_order_count"]) == (2, 1), query
        states = {r["work_order_no"]: r["status"] for r in body["rows"]}
        assert states["VWO-1"] == "출하 완료" and states["VWO-2"] != "출하 완료"
        assert {r["site_name"] for r in body["rows"]} == {"하늘 시험 공장 신축"}
    one = status_of(test_engine, "VSO-T-0001")
    assert one["count"] == 1 and one["rows"][0]["product_lot_nos"] == ["VSH-1"]
    assert one["rows"][0]["shipped_on"] == local_today(test_engine).isoformat()
    assert "price" not in json.dumps(one) and "amount" not in json.dumps(one)


def test_agt01_order_status_failures(make_client: MakeClient, test_engine: Engine) -> None:
    """실패 경로: 없는 이름은 0건, 짧은 말은 실행하지 않음, 숨긴 환경은 출하한 건의 납기 없음."""
    client = admin_client(make_client, test_engine)
    ship(test_engine, make_order(test_engine), 1)
    none = status_of(test_engine, "없는 현장")
    assert none["count"] == 0 and none["rows"] == [] and "없습니다" in none["summary"]
    # LIKE의 특수 글자는 글자 그대로 찾는다
    assert status_of(test_engine, "%%")["count"] == 0
    assert status_of(test_engine, " 가 ")["error"] == "invalid_arguments"
    assert "due_date" in status_of(test_engine, "VSO-T-0001")["rows"][0]
    url = "/adm/system-settings/delivery_rate_visible"
    assert client.patch(url, json={"value": "0"}, headers=CSRF).status_code == 200
    hidden = status_of(test_engine, "VSO-T-0001")
    assert hidden["delivery_rate_hidden"] is True and "due_date" not in hidden["rows"][0]


# ---------------------------------------------------------------- 설비 (DSH-03)


def telemetry(engine: Engine, points: list[tuple[int, str, float | None]], code: str) -> None:
    with Session(engine) as db, db.begin():
        for seq, (seconds_ago, state, speed) in enumerate(points):
            at = NOW_DB(engine) - timedelta(seconds=seconds_ago)
            db.add(
                EquipmentTelemetry(
                    message_id=str(uuid.uuid4()),
                    equipment_code=code,
                    seq=seq,
                    equipment_time=at,
                    received_at=at,
                    state=state,
                    produced_count=0,
                    signals=None if speed is None else {"speed_m_min": speed},
                    data_source="synthetic",
                )
            )


def NOW_DB(engine: Engine) -> datetime:  # noqa: N802 - DB 시계의 지금
    now: datetime = scalar(engine, "SELECT now()")
    return now


def test_dsh03_segments_gap_and_speed(make_client: MakeClient, test_engine: Engine) -> None:
    client = admin_client(make_client, test_engine)
    # 가동 → (긴 빈 시간 = 통신 끊김) → 알람 → 가동, 마지막 신호는 방금
    points: list[tuple[int, str, float | None]] = [
        *((s, "RUN", 10.0) for s in range(1200, 899, -10)),
        *((s, "ALARM", 0.0) for s in range(300, 199, -10)),
        *((s, "RUN", 20.0) for s in range(190, -1, -10)),
    ]
    telemetry(test_engine, points, "VEQ-1")
    with override_settings(company=scenario_company(), iot_gap_seconds=30):
        body = client.get("/dsh/equipment-charts", params={"window_minutes": 60}).json()
    [line] = body["lines"]
    assert [s["state"] for s in line["segments"]] == ["RUN", "DISCONNECTED", "ALARM", "RUN"]
    for left, right in zip(line["segments"], line["segments"][1:], strict=False):
        assert left["ended_at"] == right["started_at"]
    assert line["state"] == "RUN" and line["alarm_count"] == 1
    # 가동 약 500초 ÷ 관측 약 600초(통신이 끊긴 시간은 넣지 않는다)
    assert 78 <= Decimal(line["availability_percent"]) <= 90
    speeds = {Decimal(p["speed"]) for p in line["speeds"]}
    assert Decimal("10.0") in speeds and max(speeds) <= 20
    # 신호가 온 적 없는 라인은 따로 접어 둔다
    assert body["never_connected"] and body["running_count"] == 1


def test_dsh03_stale_line_is_disconnected(make_client: MakeClient, test_engine: Engine) -> None:
    client = admin_client(make_client, test_engine)
    telemetry(test_engine, [(1000, "RUN", None), (990, "RUN", None)], "VEQ-1")
    with override_settings(company=scenario_company()):
        body = client.get("/dsh/equipment-charts", params={"window_minutes": 60}).json()
    [line] = body["lines"]
    assert line["state_name"] == "통신 끊김" and body["disconnected_count"] == 1
    assert line["segments"][-1]["state"] == "DISCONNECTED" and line["speeds"] == []


# ---------------------------------------------------------------- 금액 역할 (ADM-02)


def test_adm02_company_can_narrow_price_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    assert can_view_prices("production") and not can_view_prices("viewer")
    narrowed = replace(
        load_profile(scenario_company()), price_view_roles=frozenset({"admin", "estimator"})
    )
    monkeypatch.setattr("app.company.profile_for", lambda _settings: narrowed)
    assert can_view_prices("admin") and can_view_prices("estimator")
    assert not can_view_prices("production")


# ---------------------------------------------------------------- Agent 도구 (AGT-01)


def add_estimate(engine: Engine) -> None:
    with Session(engine) as db, db.begin():
        user_id = db.query(User.id).order_by(User.id).limit(1).scalar()
        db.add(
            Estimate(
                estimate_no=SECRET_NO,
                source_type="manual",
                title="시험 견적",
                customer_name="가상 고객사 T1",
                quote_date=NOW.date(),
                total_amount=Decimal(SECRET_AMOUNT),
                data_source="synthetic",
                created_by=user_id,
            )
        )


def ask(client: TestClient, question: str) -> dict[str, Any]:
    response = client.post("/agt/questions", json={"question": question}, headers=CSRF)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_agt01_status_tools_give_the_same_numbers_as_screens(
    make_client: MakeClient, test_engine: Engine
) -> None:
    seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    add_estimate(test_engine)
    company = scenario_company()
    with override_settings(company=company):
        screens = [client.get(p).json() for p in CHARTS]
    steps = [
        call("get_production_status", {"days": None}),
        call("get_quality_status", {"days": None}),
        call("get_shipping_status", {"days": None}),
        call("get_equipment_status", {"window_minutes": None}),
        call("list_estimates", {}),
        answer("확인했습니다."),
    ]
    with fake_agent(steps, company=company) as fake:
        ask(client, "지금 현황을 알려줘")
    sent = fake.outputs_sent(-1)
    assert [s["summary"] for s in sent[:3]] == [s["summary"] for s in screens]
    assert sent[1]["fail_count"] == screens[1]["fail_count"]
    assert sent[2]["shipped_count"] == screens[2]["shipped_count"]
    assert sent[3]["count"] == 0
    assert Decimal(sent[4]["rows"][0]["total_amount_won"]) == SECRET_AMOUNT


def test_agt01_lead_time_tool_gives_days_so_the_model_does_not_divide(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """걸린 날 수를 도구가 계산해 준다(24시간 = 1일, KPI-01)."""
    seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    steps = [
        call("get_lead_time_kpis", {"date_from": None, "date_to": None}),
        answer("확인했습니다."),
    ]
    with fake_agent(steps, company=scenario_company()) as fake:
        ask(client, "평균 며칠 걸렸어?")
    kpis = fake.outputs_sent(-1)[0]["lead_times"]
    measured = [k for k in kpis if k["average_hours"] is not None]
    assert measured
    for kpi in measured:
        assert abs(Decimal(kpi["average_days"]) * 24 - Decimal(kpi["average_hours"])) <= 2


def test_agt01_estimate_amount_hidden_without_price_role(
    make_client: MakeClient, test_engine: Engine
) -> None:
    admin_client(make_client, test_engine)
    add_estimate(test_engine)
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    steps = [call("list_estimates", {}), answer("금액은 볼 수 없습니다.")]
    with fake_agent(steps, company=scenario_company()) as fake:
        ask(viewer, "최근 견적 금액은?")
    sent = json.dumps([r.input_items for r in fake.requests], ensure_ascii=False, default=str)
    assert str(SECRET_AMOUNT) not in sent


def test_agt01_real_environment_sends_only_delivery_and_shipping(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """실제 자료 환경: 정한 도구만 주고, 관리자라도 금액·견적번호·납기 비율이 요청에 없다."""
    client = admin_client(make_client, test_engine)
    today = local_today(test_engine)
    ship(
        test_engine,
        make_order(test_engine, due_date=today - timedelta(days=9), quote_no=SECRET_NO),
        1,
    )
    add_estimate(test_engine)
    steps = [
        # 모델이 허락하지 않은 도구의 이름을 지어내도 실행하지 않는다
        call("list_estimates", {}),
        call("trace_lot", {"number": "VSO-T-0001"}),
        call("get_quote_breakdown", {"number": SECRET_NO}),
        call("get_shipping_status", {"days": None}),
        call("get_lead_time_kpis", {"date_from": None, "date_to": None}),
        answer("출하는 1건입니다."),
    ]
    changes: dict[str, Any] = {
        "company": scenario_company(),
        "data_kind": "real",
        "agent_allowed_data_environments": "real",
    }
    with fake_agent(steps, **changes) as fake:
        ask(client, "최근 출하를 알려줘")
    names = {t["name"] for r in fake.requests for t in r.tools}
    assert names == {"get_shipping_status", "get_lead_time_kpis"}
    outputs = fake.outputs_sent(-1)
    assert all("rows" not in o and "order" not in o for o in outputs[:3])
    assert outputs[3]["shipped_count"] == 1 and outputs[3]["delivery_rate_hidden"] is True
    assert outputs[4]["delivery_rate_hidden"] is True and "delivery" not in outputs[4]
    results = json.dumps(outputs, ensure_ascii=False)
    for word in (str(SECRET_AMOUNT), SECRET_NO, "price", "amount", "cost", "phone", "quote_no"):
        assert word not in results, word
    assert "납기를 지킨" not in results
