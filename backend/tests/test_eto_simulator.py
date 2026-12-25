"""가상 데이터 생성기 테스트: 수주 → 입고 → 공정 → 검사 → 출하 → 클레임.

요구사항: INB-01, PRC-01, SHP-01, KPI-01.

값은 모두 synthetic(가상)이다. 시나리오는 회사 폴더에서, 공정·검사 종류는 회사 프로필에서 받는다.
"""

import importlib
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from statistics import mean

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.company import load_profile
from app.models import (
    Claim,
    Inspection,
    MaterialLot,
    MaterialUsage,
    ProcessResult,
    ProductionOrder,
    Shipment,
)
from simulator.eto import (
    OPEN_DUE_MARGIN_DAYS,
    PENDING_PER_DAY,
    SEED,
    EtoData,
    GenOrder,
    GenShipment,
    _plan_pending_shipments,
    clear_generated,
    generate,
    load,
)

ANCHOR = date(2026, 11, 2)


# 공정·검사·가상 생산 시나리오가 있는 테스트 전용 회사(tests/company_fixtures/testplant)
SCENARIO_COMPANY = "testplant"


def scenario_company() -> str:
    """공통 코드 테스트가 쓰는 시나리오 회사: 공정·검사가 있는 테스트 전용 회사.

    실제 회사의 시나리오는 test_company_scenarios.py와 그 회사의 테스트 폴더에서 본다.
    """
    return SCENARIO_COMPANY


def make_data(count: int = 80, seed: int | None = None, company: str | None = None) -> EtoData:
    company = company or scenario_company()
    profile = load_profile(company)
    scenario = importlib.import_module(f"app.companies.{company}.eto_scenario").SCENARIO
    return generate(
        scenario,
        outsourced=frozenset(p.code for p in profile.standard_processes if p.outsourced),
        claim_types=tuple(profile.claim_types),
        anchor=ANCHOR,
        count=count,
        seed=SEED if seed is None else seed,
    )


def test_adm04_pending_shipments_keep_only_a_few_late() -> None:
    """ADM-04, SHP-01: 나눠 내는 출하의 남은 몫도 지난 예정은 정한 수만 둔다."""

    def pending(due: date, shipped: bool = False) -> GenOrder:
        at = datetime(2026, 10, 1, tzinfo=UTC)
        order = replace(make_data(count=1).orders[0], due_date=due, shipped_at=at)
        order.more_shipments = [GenShipment("S", "L", at if shipped else None, None)]
        return order

    late = [pending(ANCHOR - timedelta(days=n)) for n in range(20, 10, -1)]
    done, later = pending(ANCHOR - timedelta(days=9), True), pending(ANCHOR + timedelta(days=9))
    _plan_pending_shipments([*late, done, later], ANCHOR, 2)
    plans = [o.more_shipments[0].planned_on for o in late]
    assert [p < ANCHOR for p in plans if p] == [True] * 2 + [False] * 8
    assert plans.count(ANCHOR) == PENDING_PER_DAY
    assert done.more_shipments[0].planned_on is None
    assert later.more_shipments[0].planned_on is None
    # 정한 수가 없는 회사 시나리오는 손대지 않는다
    untouched = [pending(ANCHOR - timedelta(days=3))]
    _plan_pending_shipments(untouched, ANCHOR, 0)
    assert untouched[0].more_shipments[0].planned_on is None


def test_kpi01_generator_is_deterministic() -> None:
    """같은 시드·기준일이면 같은 결과, 시드가 다르면 다른 결과 (KPI-01)."""
    assert make_data() == make_data()
    assert make_data(seed=1) != make_data()


def test_prc01_generated_chain_is_linked_by_numbers() -> None:
    """수주 1건 = 제작 1건이고 LOT·공정·검사·출하·클레임이 그 건에 이어진다 (PRC-01, SHP-02)."""
    data = make_data()
    profile = load_profile(scenario_company())
    codes = [p.code for p in profile.standard_processes]
    lot_nos = {lot.lot_no for lot in data.lots}
    assert len(data.orders) == 80
    assert len({o.order_no for o in data.orders}) == 80
    shipped = [o for o in data.orders if o.shipment_no]
    in_progress = [o for o in data.orders if o.processes and not o.shipment_no]
    not_started = [o for o in data.orders if not o.processes]
    assert shipped and in_progress and not_started
    for order in data.orders:
        assert set(order.lot_nos) <= lot_nos
        assert [p.process_code for p in order.processes] == codes[: len(order.processes)]
        for process in order.processes:
            assert process.started_at is not None
            assert process.ended_at is None or process.ended_at >= process.started_at
    # 공정 10개, 외주 공정은 외주처가 있다
    full = shipped[0]
    assert len(full.processes) == len(codes) == 10
    outsourced = {p.code for p in profile.standard_processes if p.outsourced}
    assert {p.process_code for p in full.processes if p.is_outsourced} == outsourced
    assert all(p.vendor_code for p in full.processes if p.is_outsourced)
    # 출하한 건은 출하에 필요한 검사에 모두 합격했다
    required = {t.code for t in profile.inspection_types if t.required_for_shipment}
    for order in shipped:
        passed = {i.inspection_type for i in order.inspections if i.result == "pass"}
        assert required <= passed
    # 여러 제작 건이 함께 쓴 원자재 LOT, 불합격 LOT(쓰이지 않음), 클레임이 있다
    used = [no for o in data.orders for no in o.lot_nos]
    assert len(used) > len(set(used))
    failed = {lot.lot_no for lot in data.lots if lot.result == "fail"}
    assert failed and not failed & set(used)
    assert any(o.claim_no for o in shipped)
    assert all(o.shipment_no for o in data.orders if o.claim_no)


def test_kpi01_generated_lead_times_are_near_plan_baseline() -> None:
    """리드타임 평균이 프로필의 기준값 근처이고 일부는 납기를 넘긴다 (KPI-01)."""
    check_lead_times_near_baseline(scenario_company())


def check_lead_times_near_baseline(company: str) -> None:
    """가상 자료의 리드타임 평균이 그 회사 프로필의 기준값 ±3% 안, 납기 준수율이 약 60%인지 본다.

    실제 회사의 시나리오는 그 회사의 테스트 폴더에서 이 확인을 부른다.
    """
    data = make_data(company=company)
    manufacturing: list[float] = []
    order_to_ship: list[float] = []
    late = 0
    missing = 0
    for order in data.orders:
        if not order.shipped_at:
            continue
        packed = order.processes[-1].ended_at
        if order.work_order_confirmed_at and packed:
            manufacturing.append((packed - order.work_order_confirmed_at).total_seconds() / 86400)
        else:
            missing += 1
        if order.order_confirmed_at:
            order_to_ship.append(
                (order.shipped_at - order.order_confirmed_at).total_seconds() / 86400
            )
        if order.shipped_at.date() > order.due_date:
            late += 1
    # 조정(2026-11-22): 평균이 회사 프로필의 기준값 ±3% 안, 납기 준수율이 약 60%
    baselines = [k.baseline_hours for k in load_profile(company).lead_time_kpis]
    assert len(baselines) == 2
    for hours, baseline in zip(
        (mean(manufacturing) * 24, mean(order_to_ship) * 24), baselines, strict=True
    ):
        assert baseline is not None
        assert abs(hours - float(baseline)) / float(baseline) < 0.03
    shipped_count = sum(1 for o in data.orders if o.shipped_at)
    assert 0.55 <= (shipped_count - late) / shipped_count <= 0.65
    assert missing >= 2  # 시각이 빠진 건(리드타임 계산에서 빠져야 한다)


def test_inb01_load_writes_rows_and_does_not_overwrite(test_engine: Engine) -> None:
    """DB에 넣은 건수가 생성 결과와 같고, 다시 넣으면 건너뛴다 (INB-01, SHP-01)."""
    data = make_data(count=40)
    with Session(test_engine) as db, db.begin():
        counts = load(db, data, "synthetic")
    assert counts["orders"] == 40
    assert counts["lots"] == len(data.lots)
    with Session(test_engine) as db:

        def total(model: type) -> int:
            return db.scalar(select(func.count()).select_from(model)) or 0

        assert total(ProductionOrder) == 40
        assert total(MaterialLot) == len(data.lots)
        assert total(MaterialUsage) == sum(len(o.lot_nos) for o in data.orders)
        assert total(ProcessResult) == sum(len(o.processes) for o in data.orders)
        assert total(Shipment) == sum(1 for o in data.orders if o.shipment_no)
        assert total(Claim) == sum(1 for o in data.orders if o.claim_no)
        lot_inspections = sum(1 for lot in data.lots if lot.result)
        assert total(Inspection) == lot_inspections + sum(len(o.inspections) for o in data.orders)
        assert set(db.scalars(select(ProductionOrder.data_source))) == {"synthetic"}
    with Session(test_engine) as db, db.begin():
        assert load(db, data, "synthetic") == {"skipped": 1}
    with Session(test_engine) as db:
        assert (db.scalar(select(func.count()).select_from(ProductionOrder)) or 0) == 40


def test_kpi01_replace_removes_only_generated_rows(test_engine: Engine) -> None:
    """다시 넣기: 생성기가 넣은 건만 지우고, 화면에서 등록한 원자재 LOT은 남긴다 (KPI-01)."""
    data = make_data(count=40)
    with Session(test_engine) as db, db.begin():
        load(db, data, "synthetic")
        supplier_id = db.scalars(select(MaterialLot.supplier_id)).first()
        db.add(
            MaterialLot(
                lot_no="RM-261122-001",
                received_on=ANCHOR,
                supplier_id=supplier_id,
                material_grade="STS304",
                spec="PLATE",
                weight_kg=10,
                data_source="synthetic",
            )
        )
    with Session(test_engine) as db, db.begin():
        removed = clear_generated(db)
        assert removed["orders"] == 40
        assert removed["lots"] == len(data.lots)
        assert load(db, data, "synthetic")["orders"] == 40
    with Session(test_engine) as db:
        assert (db.scalar(select(func.count()).select_from(ProductionOrder)) or 0) == 40
        assert (db.scalar(select(func.count()).select_from(MaterialLot)) or 0) == len(data.lots) + 1
        assert db.scalars(
            select(MaterialLot.lot_no).where(MaterialLot.lot_no == "RM-261122-001")
        ).one()


def _generate_with(late_open_orders: int) -> EtoData:
    company = scenario_company()
    profile = load_profile(company)
    scenario = importlib.import_module(f"app.companies.{company}.eto_scenario").SCENARIO
    return generate(
        replace(scenario, late_open_orders=late_open_orders),
        outsourced=frozenset(p.code for p in profile.standard_processes if p.outsourced),
        claim_types=tuple(profile.claim_types),
        anchor=ANCHOR,
    )


def _open_late_days(data: EtoData) -> list[int]:
    """진행 중(시작했고 출하 전)인데 기준일에 납기가 지난 수주: 지난 일수(수주마다 한 번)."""
    late = {
        o.order_no: (ANCHOR - o.due_date).days
        for o in data.orders
        if o.processes and o.shipped_at is None and o.due_date < ANCHOR
    }
    return sorted(late.values())


def test_prc01_generator_makes_a_few_open_orders_late_on_the_anchor_day() -> None:
    """PRC-01: 넣는 날 기준으로 "납기 지남"이 정한 건수만큼만 나온다. 끝난 건은 그대로다."""
    base, pulled = _generate_with(0), _generate_with(2)
    assert _open_late_days(pulled) == [2, 5]
    # 당긴 두 건 말고는 모든 값이 같다(난수 순서가 바뀌지 않는다). 출하가 끝난 건은 하나도 안 바뀐다
    changed = [(a, b) for a, b in zip(base.orders, pulled.orders, strict=True) if a != b]
    assert len({a.order_no for a, _ in changed}) == 2
    assert all(a.shipped_at is None and replace(a, due_date=b.due_date) == b for a, b in changed)
    assert base.lots == pulled.lots and base.plans == pulled.plans
    # 0이면 아무것도 당기지 않는다(기본값)
    assert base == make_data()
    # 고르지 않은 진행 중 수주는 다음 날이나 그다음 날 보여 줘도 납기가 지나지 않는다
    rest = [o for o in pulled.orders if o.shipped_at is None and o.due_date >= ANCHOR]
    assert rest and min((o.due_date - ANCHOR).days for o in rest) >= OPEN_DUE_MARGIN_DAYS
    # 실패 경로: 진행 중인 건보다 많이 달라고 해도 진행 중인 건만 당기고 멈추지 않는다
    everything = _generate_with(10_000)
    open_orders = {o.order_no for o in everything.orders if o.processes and o.shipped_at is None}
    assert 0 < len(_open_late_days(everything)) <= len(open_orders)
    shipped = [o for o in everything.orders if o.shipped_at]
    assert shipped == [o for o in base.orders if o.shipped_at]
