"""입고 예정("오늘 들어올 것") 테스트 (INB-01). 데이터는 모두 synthetic.

입고 예정은 가상 생성기가 만든다(simulator.eto). 화면은 아직 들어오지 않은 예정을 보여 주고,
그 줄에서 입고를 등록하면 예정이 원자재 LOT에 이어져 목록에서 빠진다.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from app.models import InboundPlan
from simulator.eto import business_today, generate_plans, load_plans
from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, count, role_client
from tests.test_eto_simulator import ANCHOR, make_data
from tests.test_inb_receipts import body, supplier

MakeClient = Callable[[], TestClient]


def _today(engine: Engine) -> date:
    with engine.connect() as connection:
        day: date = connection.execute(
            text("SELECT (now() AT TIME ZONE 'Asia/Seoul')::date")
        ).scalar_one()
    return day


def _plan(engine: Engine, supplier_id: int, plan_no: str, expected_on: date) -> int:
    execute(
        engine,
        "INSERT INTO inbound_plans (plan_no, expected_on, supplier_id, material_grade, spec,"
        " weight_kg, data_source) VALUES (:no, :day, :sid, 'STS304', 'PLATE 6T', 500, 'synthetic')",
        no=plan_no,
        day=expected_on,
        sid=supplier_id,
    )
    with engine.connect() as connection:
        value: int = connection.execute(
            text("SELECT id FROM inbound_plans WHERE plan_no = :no"), {"no": plan_no}
        ).scalar_one()
    return value


def test_inb01_plans_list_shows_what_has_not_arrived(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """오늘까지 들어올 예정만(지난 것이 먼저) 보이고, 뒤의 것은 days_ahead로 본다 (INB-01)."""
    client = admin_client(make_client, test_engine)
    sid = supplier(test_engine)
    today = _today(test_engine)
    _plan(test_engine, sid, "VPO-T-01", today)
    _plan(test_engine, sid, "VPO-T-02", today - timedelta(days=2))
    _plan(test_engine, sid, "VPO-T-03", today + timedelta(days=2))
    listed = client.get("/inb/inbound-plans")
    assert listed.status_code == 200, listed.text
    out = listed.json()
    assert out["today"] == today.isoformat() and out["data_kind"] == "synthetic"
    assert [p["plan_no"] for p in out["items"]] == ["VPO-T-02", "VPO-T-01"]
    assert out["items"][0]["supplier_name"] == "가상 공급처 VS-01"
    assert "unit_price" not in out["items"][0]
    ahead = client.get("/inb/inbound-plans", params={"days_ahead": 3}).json()
    assert [p["plan_no"] for p in ahead["items"]] == ["VPO-T-02", "VPO-T-01", "VPO-T-03"]
    # 조회 역할도 볼 수 있다(단가가 없는 자료)
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert len(viewer.get("/inb/inbound-plans").json()["items"]) == 2


def test_inb01_receipt_from_plan_links_and_removes_it(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """예정의 줄에서 입고를 등록하면 목록에서 빠지고 감사 로그에 번호가 남는다 (INB-01)."""
    client = role_client(make_client, test_engine, "logi1", "logistics")
    sid = supplier(test_engine)
    today = _today(test_engine)
    plan_id = _plan(test_engine, sid, "VPO-T-01", today)
    made = client.post(
        "/inb/material-lots",
        json=body(sid, unit_price=..., received_on=today.isoformat(), inbound_plan_id=plan_id),
        headers=CSRF,
    )
    assert made.status_code == 201, made.text
    assert client.get("/inb/inbound-plans").json()["items"] == []
    with Session(test_engine) as db:
        linked = db.scalars(select(InboundPlan.material_lot_id)).one()
    assert linked == made.json()["id"]
    (log,) = audit_rows(test_engine, "material_lot.created")
    assert log["after"]["inbound_plan_no"] == "VPO-T-01"


def test_inb01_receipt_from_plan_rejects_bad_plan(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """실패 경로: 없는 예정 404, 이미 들어온 예정 409, 읽기 역할 403 (INB-01)."""
    client = admin_client(make_client, test_engine)
    sid = supplier(test_engine)
    today = _today(test_engine)
    plan_id = _plan(test_engine, sid, "VPO-T-01", today)
    missing = client.post(
        "/inb/material-lots", json=body(sid, inbound_plan_id=plan_id + 100), headers=CSRF
    )
    assert missing.status_code == 404
    assert missing.json()["detail"] == "입고 예정을 찾을 수 없습니다."
    assert count(test_engine, "material_lots") == 0
    first = client.post("/inb/material-lots", json=body(sid, inbound_plan_id=plan_id), headers=CSRF)
    assert first.status_code == 201, first.text
    again = client.post("/inb/material-lots", json=body(sid, inbound_plan_id=plan_id), headers=CSRF)
    assert again.status_code == 409
    assert again.json()["detail"] == "이미 입고를 등록한 입고 예정입니다."
    assert count(test_engine, "material_lots") == 1
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    other = _plan(test_engine, sid, "VPO-T-02", today)
    denied = viewer.post("/inb/material-lots", json=body(sid, inbound_plan_id=other), headers=CSRF)
    assert denied.status_code == 403
    assert make_client().get("/inb/inbound-plans").status_code == 401


def test_inb01_home_shows_arriving_today(make_client: MakeClient, test_engine: Engine) -> None:
    """첫 화면(입고·출하): 오늘 들어올 것의 줄에서 그 예정의 입고 등록 창으로 간다 (INB-01)."""
    client = role_client(make_client, test_engine, "logi1", "logistics")
    sid = supplier(test_engine)
    today = _today(test_engine)
    plan_id = _plan(test_engine, sid, "VPO-T-01", today - timedelta(days=1))
    _plan(test_engine, sid, "VPO-T-02", today + timedelta(days=1))
    sections = {s["key"]: s for s in client.get("/flow/home").json()["sections"]}
    section = sections["arriving_today"]
    assert section["title"] == "오늘 들어올 것" and section["total"] == 1
    (row,) = section["rows"]
    assert row["link"] == f"/inb-01?plan={plan_id}" and row["action"] == "입고 등록"
    assert "VPO-T-01" in row["detail"] and "(지남)" in row["detail"]


def test_inb01_generator_makes_plans_around_the_anchor() -> None:
    """가상 생성기: 기준일 앞뒤의 입고 예정을 만들고 같은 입력이면 같은 결과다 (INB-01)."""
    data = make_data(count=10)
    assert [p.plan_no for p in data.plans] == [p.plan_no for p in make_data(count=10).plans]
    days = [p.expected_on for p in data.plans]
    assert days.count(ANCHOR) == 3 and min(days) < ANCHOR < max(days)
    assert len({p.plan_no for p in data.plans}) == len(data.plans)
    assert all(p.plan_no.startswith("VPO-") and p.weight_kg > 0 for p in data.plans)
    suppliers = {code for code, _, kind in data.partners if kind == "공급처"}
    assert {p.supplier_code for p in data.plans} <= suppliers
    # 다른 날에는 다른 번호가 나온다(날마다 그날의 예정이 더해진다)
    import importlib

    from tests.test_eto_simulator import scenario_company

    scenario = importlib.import_module(f"app.companies.{scenario_company()}.eto_scenario").SCENARIO
    later = generate_plans(scenario, anchor=ANCHOR + timedelta(days=30))
    assert not {p.plan_no for p in later} & {p.plan_no for p in data.plans}


def test_inb01_generator_anchor_is_the_business_day() -> None:
    """가상 생성기의 기준일은 화면의 "오늘"(업무 시간대)이다. 지난 입고 예정은 1건뿐이다 (INB-01).

    실패하던 경우: 한국 시각 새벽(UTC로는 전날)에 돌리면 기준일이 하루 전이 되어, 그날 "오늘"로
    만든 예정 3건까지 화면에서 지난 예정(모두 4건)으로 보였다.
    """
    import importlib

    from tests.test_eto_simulator import scenario_company

    dawn = datetime(2026, 12, 14, 18, 50, tzinfo=UTC)  # 한국 시각 12월 15일 03:50
    today = business_today(dawn)
    assert today == date(2026, 12, 15)
    assert business_today(datetime(2026, 12, 15, 5, 0, tzinfo=UTC)) == date(2026, 12, 15)
    scenario = importlib.import_module(f"app.companies.{scenario_company()}.eto_scenario").SCENARIO
    days = [p.expected_on for p in generate_plans(scenario, anchor=today)]
    assert sum(day < today for day in days) == 1
    assert days.count(today) == 3


def test_inb01_load_plans_adds_once(test_engine: Engine) -> None:
    """실패 경로: 같은 번호의 예정은 다시 넣지 않는다(덮어쓰지 않음) (INB-01)."""
    data = make_data(count=10)
    with Session(test_engine) as db, db.begin():
        assert load_plans(db, data, "synthetic") == len(data.plans)
    with Session(test_engine) as db, db.begin():
        assert load_plans(db, data, "synthetic") == 0
    with Session(test_engine) as db:
        assert (db.scalar(select(func.count()).select_from(InboundPlan)) or 0) == len(data.plans)
        assert set(db.scalars(select(InboundPlan.data_source))) == {"synthetic"}
