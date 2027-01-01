"""자동 테스트 전용 회사 프로필(실제 회사가 아니다).

공통 코드의 테스트는 이 프로필로 돈다. 실제 회사 프로필의 값이 바뀌어도 공통 코드 테스트가
흔들리지 않게 하려는 것이다(회사별 동작은 override_settings(company=...)로 따로 테스트한다).
- 표준 공정 목록이 없다(양식 공정코드를 그대로 쓴다).
- 이 폴더는 tests 아래에 있어 배포용 이미지에 들어가지 않는다(tests/conftest.py가 붙인다).
"""

from app.company import CompanyProfile, LeadTimeKpi
from tests.company_fixtures.testco.drawing import DRAWING

PROFILE = CompanyProfile(
    code="testco",
    # 표시 이름은 공통 코드에 나오지 않는 글자로 짓는다(회사 이름 검사가 앞 두 글자도 본다)
    display_name="큐테스트사",
    lead_time_kpis=(
        LeadTimeKpi(
            "order_to_ship",
            "수주출하 리드타임",
            "order_confirmed",
            "shipped",
            "수주 확정 ~ 출하 완료 평균 소요시간",
        ),
    ),
    terms={"production_order": "시험 건", "product_model": "시험 제품"},
    drawing=DRAWING,
    autodesk_compare=True,
    autodesk_real_drawings=True,
    # 견적 작성 공통 틀을 시험하는 견적 도구(실제 회사의 견적 구조가 아니다)
    estimate_module="tests.company_fixtures.testco.estimate",
    notification_rules=(
        "delivery_risk",
        "inspection_fail",
        "equipment_stale",
        "claim_created",
        "shipment_blocked",
    ),
)
