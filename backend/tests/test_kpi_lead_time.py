"""생산성 KPI 테스트 (KPI-01): 제조 리드타임, 수주출하 리드타임, 납기 준수율.

데이터는 모두 synthetic(가상)이다. KPI 정의·기준값·목표값은 회사 프로필에서 받는다.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import LeadTimeKpi, final_process_code, load_profile
from app.kpi_lead_time import OrderTimes, delivery, lead_time
from tests.helpers import execute
from tests.order_helpers import admin_client, override_settings, role_client
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import make_order, scalar, seed_generated

MakeClient = Callable[[], TestClient]

T0 = datetime(2026, 9, 1, 0, 0, tzinfo=UTC)
KPI = LeadTimeKpi("m", "제조", "work_order_confirmed", "packed", "정의", Decimal(100), Decimal(80))


def times(
    start_h: float | None,
    end_h: float | None,
    *,
    shipped_h: float | None = None,
    due: date | None = None,
) -> OrderTimes:
    def at(hours: float | None) -> datetime | None:
        return None if hours is None else T0 + timedelta(hours=hours)

    packed, shipped = at(end_h), at(shipped_h)
    return OrderTimes(
        order_confirmed=at(0),
        work_order_confirmed=at(start_h),
        packed=packed,
        shipped=shipped,
        packed_on=packed.date() if packed else None,
        shipped_on=shipped.date() if shipped else None,
        due_date=due,
    )


def test_kpi01_average_excludes_missing_and_invalid_times() -> None:
    """시각이 빠진 건·순서가 뒤집힌 건은 평균에서 빼고 따로 센다. 0시간으로 치지 않는다 (KPI-01)."""
    rows = [
        times(0, 100),
        times(0, 201),
        times(None, 300, shipped_h=310),  # 시작 누락
        times(0, None, shipped_h=310),  # 끝 누락(출하는 됨)
        times(50, 10),  # 끝이 시작보다 앞
        times(0, None),  # 진행 중: 후보가 아니다
    ]
    result = lead_time(KPI, rows)
    assert (result.count, result.excluded_missing, result.excluded_invalid) == (2, 2, 1)
    assert result.average_hours == Decimal("150.5")
    assert result.baseline_hours == Decimal(100) and result.target_hours == Decimal(80)
    assert [(m.month, m.count, m.average_hours) for m in result.monthly] == [
        ("2026-09", 2, Decimal("150.5"))
    ]
    empty = lead_time(KPI, [times(0, None)])
    assert empty.count == 0 and empty.average_hours is None and empty.monthly == []


def test_kpi01_period_filter_and_delivery_rate() -> None:
    """기간은 끝 시각의 날짜로 거른다. 납기일이 없는 출하는 준수율 판단에서 뺀다 (KPI-01)."""
    rows = [
        times(0, 24, shipped_h=30, due=date(2026, 9, 2)),  # 9/2 출하, 납기 안
        times(0, 24 * 40, shipped_h=24 * 40 + 1, due=date(2026, 10, 1)),  # 10/11 출하, 넘김
        times(0, 24 * 41, shipped_h=24 * 41 + 1, due=None),  # 납기일 없음
    ]
    september = lead_time(KPI, rows, date(2026, 9, 1), date(2026, 9, 30))
    assert september.count == 1 and september.average_hours == Decimal("24.0")
    assert lead_time(KPI, rows, date_from=date(2026, 10, 1)).count == 2
    result = delivery(rows)
    assert (result.shipped_count, result.on_time_count, result.late_count) == (3, 1, 1)
    assert result.no_due_date_count == 1 and result.on_time_rate == Decimal("50.0")
    assert delivery([times(0, None)]).on_time_rate is None


def test_kpi01_api_matches_generated_data(make_client: MakeClient, test_engine: Engine) -> None:
    """가상 데이터: 기준·목표·현재값, 대상 건수, 시각 누락 건수가 생성 결과와 같다 (KPI-01)."""
    data = seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    profile = load_profile(scenario_company())
    final = final_process_code(profile)
    shipped = [o for o in data.orders if o.shipped_at]
    with override_settings(company=scenario_company()):
        response = client.get("/kpi/lead-times")
        dashboard = client.get("/hub/dashboard").json()
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data_kind"] == "synthetic"
    by_code = {k["code"]: k for k in body["lead_times"]}
    assert list(by_code) == [k.code for k in profile.lead_time_kpis]

    manufacturing: list[float] = []
    missing = 0
    for order in data.orders:
        packed = next((p.ended_at for p in order.processes if p.process_code == final), None)
        if packed is None and order.shipped_at is None:
            continue
        if packed is None or order.work_order_confirmed_at is None:
            missing += 1
            continue
        manufacturing.append((packed - order.work_order_confirmed_at).total_seconds() / 3600)
    kpi = by_code["manufacturing"]
    assert kpi["count"] == len(manufacturing) and kpi["excluded_missing"] == missing >= 2
    assert kpi["excluded_invalid"] == 0
    expected = sum(manufacturing) / len(manufacturing)
    assert abs(Decimal(kpi["average_hours"]) - Decimal(str(expected))) <= Decimal("0.1")
    assert Decimal(kpi["baseline_hours"]) == profile.lead_time_kpis[0].baseline_hours
    assert Decimal(kpi["target_hours"]) == profile.lead_time_kpis[0].target_hours
    assert sum(m["count"] for m in kpi["monthly"]) == kpi["count"]

    ship = by_code["order_to_ship"]
    with_start = [o for o in shipped if o.order_confirmed_at]
    assert ship["count"] == len(with_start)
    assert ship["excluded_missing"] == len(shipped) - len(with_start) >= 1
    # 조정한 가상 데이터: 평균이 기준값 ±3% 안, 납기 준수율 55~65%
    for item in (kpi, ship):
        ratio = Decimal(item["average_hours"]) / Decimal(item["baseline_hours"])
        assert Decimal("0.97") <= ratio <= Decimal("1.03")
    assert body["delivery"]["shipped_count"] == len(shipped)
    assert 55 <= Decimal(body["delivery"]["on_time_rate"]) <= 65

    # 대시보드(HUB-03)는 같은 계산의 요약을 보여준다
    brief = {k["code"]: k for k in dashboard["lead_times"]}
    assert brief["manufacturing"]["average_hours"] == kpi["average_hours"]
    assert brief["manufacturing"]["excluded_count"] == missing
    assert dashboard["on_time_rate"] == body["delivery"]["on_time_rate"]
    assert "price" not in response.text


def test_kpi01_missing_times_are_not_counted_as_zero(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """작업지시 확정 시각이 없는 출하 건은 0시간이 아니라 "시각 누락"으로 센다 (KPI-01)."""
    client = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, work_order_confirmed_at=None)
    execute(
        test_engine,
        "INSERT INTO shipments (shipment_no, product_lot_no, production_order_id, shipped_at)"
        " VALUES ('VSH-T-1', 'VFG-T-1', :id, now() - interval '1 day')",
        id=order_id,
    )
    assert scalar(test_engine, "SELECT count(*) FROM shipments") == 1
    with override_settings(company=scenario_company()):
        body = client.get("/kpi/lead-times").json()
    kpi = {k["code"]: k for k in body["lead_times"]}
    assert kpi["manufacturing"]["count"] == 0
    assert kpi["manufacturing"]["average_hours"] is None
    assert kpi["manufacturing"]["excluded_missing"] == 1
    assert kpi["order_to_ship"]["count"] == 1
    assert Decimal(kpi["order_to_ship"]["average_hours"]) > 1000


def test_kpi01_permissions_and_period_validation(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """로그인 필요, 읽기 전용, 기간 형식·순서 오류는 422 (KPI-01)."""
    assert make_client().get("/kpi/lead-times").status_code == 401
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    ok = viewer.get("/kpi/lead-times", params={"date_from": "2026-01-01", "date_to": "2026-12-31"})
    assert ok.status_code == 200 and ok.json()["date_from"] == "2026-01-01"
    assert all(k["count"] == 0 and k["average_hours"] is None for k in ok.json()["lead_times"])
    assert ok.json()["delivery"]["on_time_rate"] is None
    bad = viewer.get("/kpi/lead-times", params={"date_from": "2026-12-31", "date_to": "2026-01-01"})
    assert bad.status_code == 422
    assert viewer.get("/kpi/lead-times", params={"date_from": "어제"}).status_code == 422
    assert viewer.post("/kpi/lead-times", headers={"X-CSRF-Protection": "1"}).status_code == 405
