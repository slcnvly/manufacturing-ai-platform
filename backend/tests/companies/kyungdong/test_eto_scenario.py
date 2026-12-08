"""이 회사의 가상 생산 시나리오가 프로필의 기준값에 맞춰져 있는지 (KPI-01, PRC-01).

값은 모두 가상(synthetic)이다. 시나리오와 프로필이 맞는지(공정·검사 코드)는 공통 테스트
tests/test_company_scenarios.py가 설치된 회사 모두에 대해 본다.
"""

from app.company import load_profile
from tests.test_eto_simulator import check_lead_times_near_baseline, make_data

COMPANY = "kyungdong"


def test_kpi01_generated_lead_times_are_near_plan_baseline() -> None:
    """제조 리드타임은 약 55일, 수주출하는 약 60일 근처이고 일부는 납기를 넘긴다 (KPI-01)."""
    check_lead_times_near_baseline(COMPANY)


def test_prc01_generated_orders_follow_the_ten_processes() -> None:
    """수주 1건 = 제작 1건이고, 출하한 건은 공정 10개를 차례로 다 거쳤다 (PRC-01)."""
    data = make_data(company=COMPANY)
    codes = [p.code for p in load_profile(COMPANY).standard_processes]
    assert len(codes) == 10 and len(data.orders) == 80
    shipped = [o for o in data.orders if o.shipment_no]
    assert shipped
    for order in shipped:
        assert [p.process_code for p in order.processes] == codes
