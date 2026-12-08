"""회사별 가상 데이터 시나리오가 그 회사 프로필과 맞는지 (PRC-01, SHP-01, SHP-03, INB-01).

시나리오가 있는 회사 전부를 본다(회사 이름은 적지 않는다). 값은 모두 가상(synthetic)이다.
"""

import importlib
from datetime import date
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.company import final_process_code, installed_companies, load_profile
from simulator.eto import EtoData, generate, load
from tests.trace_helpers import scalar

ANCHOR = date(2026, 11, 20)


def _scenario_companies() -> list[str]:
    found = []
    for code in installed_companies():
        try:
            importlib.import_module(f"app.companies.{code}.eto_scenario")
        except ModuleNotFoundError:
            continue
        found.append(code)
    return found


def _scenario(code: str) -> Any:
    return importlib.import_module(f"app.companies.{code}.eto_scenario").SCENARIO


def _data(code: str, count: int = 120) -> EtoData:
    profile = load_profile(code)
    return generate(
        _scenario(code),
        outsourced=frozenset(p.code for p in profile.standard_processes if p.outsourced),
        claim_types=tuple(profile.claim_types),
        anchor=ANCHOR,
        count=count,
    )


def test_every_real_company_profile_with_processes_has_a_scenario() -> None:
    """표준 공정이 있는 회사는 가상 데이터 시나리오가 있다(화면이 비지 않게)."""
    with_processes = [c for c in installed_companies() if load_profile(c).standard_processes]
    assert set(with_processes) <= set(_scenario_companies())
    # 회사가 하나만 있는 브랜치에서도 아래 테스트가 빈 목록으로 지나가지 않게 한다
    assert len(_scenario_companies()) >= 1


@pytest.mark.parametrize("code", _scenario_companies())
def test_scenario_uses_only_profile_processes_and_inspections(code: str) -> None:
    """PRC-01·SHP-03: 시나리오의 공정·검사는 그 회사 프로필에 있는 것이고 순서가 같다."""
    profile = load_profile(code)
    scenario = _scenario(code)
    codes = [p.code for p in profile.standard_processes]
    stage_codes = [s.process_code for s in scenario.stages]
    assert stage_codes == [c for c in codes if c in stage_codes]  # 프로필 순서 그대로
    assert len(set(stage_codes)) == len(stage_codes)
    assert final_process_code(profile) in stage_codes
    inspections = {s.inspection for s in scenario.stages if s.inspection}
    assert inspections <= {t.code for t in profile.inspection_types}
    # 출하 조건이 되는 검사는 시나리오가 모두 만든다(없으면 가상 출하가 규칙과 어긋난다)
    required = {t.code for t in profile.inspection_types if t.required_for_shipment}
    assert required <= inspections


@pytest.mark.parametrize("code", _scenario_companies())
def test_scenario_tracking_shape_matches_profile(code: str) -> None:
    """PRC-01·SHP-01: 시나리오의 추적 구조(수주 → 작업지시 → 제품 LOT)는 회사 프로필과 같다."""
    profile = load_profile(code)
    scenario = _scenario(code)
    data = _data(code)
    rows_per_order = len(data.orders) / len({o.order_no for o in data.orders})
    extra_lots = sum(len(o.more_shipments) for o in data.orders)
    if profile.work_orders_per_order == "one":
        assert scenario.work_orders_max == 1 and rows_per_order == 1
        assert all(o.work_order_seq == 1 for o in data.orders)
    else:
        assert scenario.work_orders_max > 1 and rows_per_order > 1
    if profile.lots_per_work_order == "one":
        assert scenario.lots_max == 1 and extra_lots == 0
    else:
        assert scenario.lots_max > 1 and extra_lots > 0


@pytest.mark.parametrize("code", _scenario_companies())
def test_scenario_is_deterministic_and_has_all_states(code: str) -> None:
    """고정 시드: 같은 입력이면 같은 결과이고, 출하 완료·진행 중 건이 모두 있다 (SHP-01)."""
    data = _data(code)
    assert data == _data(code)
    assert len({o.order_no for o in data.orders}) == 120
    shipped = [o for o in data.orders if o.shipment_no]
    in_progress = [o for o in data.orders if o.processes and not o.shipment_no]
    assert shipped and in_progress
    required = {t.code for t in load_profile(code).inspection_types if t.required_for_shipment}
    for order in shipped:
        passed = {i.inspection_type for i in order.inspections if i.result == "pass"}
        assert required <= passed, order.order_no


@pytest.mark.parametrize("code", _scenario_companies())
def test_scenario_loads_into_database(code: str, test_engine: Engine) -> None:
    """INB-01·SHP-01: 만든 가상 건이 DB에 들어가고 건수가 맞다. 두 번 넣어도 늘지 않는다."""
    data = _data(code, count=40)
    with Session(test_engine) as db, db.begin():
        first = load(db, data, "synthetic")
    with Session(test_engine) as db, db.begin():
        load(db, data, "synthetic")
    assert first
    # 수주는 40건. 만드는 일(작업지시)은 수주 1건에 여러 건일 수 있다(양산형 회사)
    assert scalar(test_engine, "SELECT count(DISTINCT order_no) FROM production_orders") == 40
    assert scalar(test_engine, "SELECT count(*) FROM production_orders") == len(data.orders)
    assert scalar(test_engine, "SELECT count(*) FROM material_lots") == len(data.lots)
    shipped = sum(1 + len(o.more_shipments) for o in data.orders if o.shipment_no)
    assert scalar(test_engine, "SELECT count(*) FROM shipments") == shipped
    not_synthetic = "SELECT count(*) FROM material_lots WHERE data_source <> 'synthetic'"
    assert scalar(test_engine, not_synthetic) == 0
