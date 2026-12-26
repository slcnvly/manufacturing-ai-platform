"""자동 테스트 전용 회사 프로필 두 번째(실제 회사가 아니다): 공정·검사·가상 생산 흐름이 있는 회사.

추적 메뉴(INB·PRC·SHP·KPI·DSH)의 공통 코드 테스트는 이 회사의 가상 생산 시나리오
(eto_scenario.py)로 돈다. 실제 회사의 공정·검사·기준값이 바뀌거나 그 회사 폴더가 없는 브랜치에서도
공통 코드 테스트가 그대로 돌게 하려는 것이다.
- 공정 이름·일수·기준값은 모두 지어낸 것이다(어느 회사의 값도 아니다).
- 표준 공정이 없는 테스트 전용 회사는 testco다(양식 공정코드를 그대로 쓰는 경우).
- 이 폴더는 tests 아래에 있어 배포용 이미지에 들어가지 않는다(tests/conftest.py가 붙인다).
"""

from decimal import Decimal

from app.company import (
    AgentExample,
    CompanyProfile,
    DeliveryForm,
    ExtStatusLine,
    InspectionType,
    LeadTimeKpi,
    StandardProcess,
)

STANDARD_PROCESSES = (
    StandardProcess("001", "자재 받기"),
    StandardProcess("002", "자재 검사"),
    StandardProcess("003", "바깥 절단", outsourced=True),
    StandardProcess("004", "성형"),
    StandardProcess("005", "접합"),
    StandardProcess("006", "바깥 표면 손질", outsourced=True),
    StandardProcess("007", "조립"),
    StandardProcess("008", "기능 시험"),
    StandardProcess("009", "마지막 검사"),
    StandardProcess("010", "포장"),
)

# 기능 시험과 마지막 검사에 합격해야 출하한다
INSPECTION_TYPES = (
    InspectionType("incoming", "자재 검사", "material_lot"),
    InspectionType("function", "기능 시험", "production_order", required_for_shipment=True),
    InspectionType("final", "마지막 검사", "production_order", required_for_shipment=True),
)

# 기준값·목표값은 지어낸 값이다(eto_scenario.py의 일수 합에 맞춘 것)
LEAD_TIME_KPIS = (
    LeadTimeKpi(
        "manufacturing",
        "제조 리드타임",
        "work_order_confirmed",
        "packed",
        "작업지시 확정 ~ 포장 완료 평균 소요시간",
        baseline_hours=Decimal(1040),
        target_hours=Decimal(800),
    ),
    LeadTimeKpi(
        "order_to_ship",
        "수주출하 리드타임",
        "order_confirmed",
        "shipped",
        "수주 확정 ~ 출하 완료 평균 소요시간",
        baseline_hours=Decimal(1135),
        target_hours=Decimal(900),
    ),
)

PROFILE = CompanyProfile(
    code="testplant",
    # 표시 이름은 공통 코드에 나오지 않는 글자로 짓는다(회사 이름 검사가 앞 두 글자도 본다)
    display_name="퓨시험공장",
    standard_processes=STANDARD_PROCESSES,
    inspection_types=INSPECTION_TYPES,
    lead_time_kpis=LEAD_TIME_KPIS,
    packing_process_code="010",
    final_stage_label="포장",
    # 목록 화면 위의 요약을 모두 켠다(app/list_summary.py). 다른 테스트 회사는 켜지 않는다
    list_summaries=frozenset(
        {
            "orders",
            "shipments",
            "lot_trace",
            "lots",
            "lot_history",
            "inspections",
            "claims",
            "sales_orders",
            "estimates",
        }
    ),
    terms={"production_order": "시험 작업 묶음", "product_model": "시험 제품"},
    notification_rules=(
        "delivery_risk",
        "inspection_fail",
        "equipment_stale",
        "claim_created",
        "shipment_blocked",
    ),
    # 바깥 상태 서버 수집 틀(REQ-IOT)을 시험하는 가짜 원본과 라인(지어낸 값)
    ext_status_module="tests.company_fixtures.testplant.ext_status_source",
    ext_status_lines=(
        ExtStatusLine("L1", "PRESS-01"),
        ExtStatusLine("L2", "PRESS-02"),
    ),
    ext_status_collector_place="test-place",
    # 실제 자료 환경의 제한과 납기·출하일 엑셀 양식(지어낸 머리글)
    hide_real_delivery_rate=True,
    agent_real_tools=frozenset({"get_shipping_status", "get_lead_time_kpis"}),
    agent_examples=(
        AgentExample("지금 만들고 있는 건은 몇 건이야?", ("DSH",)),
        AgentExample("견적은 몇 건이야?", ("QTE",)),
        AgentExample("납기를 지킨 비율은 몇 %야?", ("KPI",), delivery_rate=True),
        AgentExample("최근에 얼마나 출하했어?", ("DSH",), data_kind="real"),
        AgentExample("납기를 지킨 비율은 얼마야?", ("DSH",), data_kind="real", delivery_rate=True),
    ),
    delivery_form=DeliveryForm(
        sheet_name="시험 납기표",
        order_no="시험번호",
        customer="받는 곳",
        site="보낼 곳",
        due_date="약속한 날",
        shipped_on="나간 날",
        weight_kg="무게(kg)",
        ignored=("차이",),
        item_code="T-PRODUCT",
        item_name="시험 제품",
    ),
)
