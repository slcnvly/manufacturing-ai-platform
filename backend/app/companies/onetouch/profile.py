"""원터치 프로필.

값의 근거는 원터치 사업계획서(60쪽)의 쪽 번호로 적는다. 계획서에 근거가 없는 값은 넣지 않는다
(화면에는 "원터치 계획서 기준 미정"으로 나온다). 정한 이유는 docs/onetouch/decisions.md.

표준 공정 목록은 실제 공정이 확인되기 전이라 비워 둔다(docs/onetouch/decisions-for-pm.md).
비어 있으면 공정 대응을 하지 않고 업로드한 공정코드를 그대로 쓴다.
"""

from app.company import CompanyProfile, LeadTimeKpi

# 리드타임 KPI: 계획서 9쪽 측정방법 표의 "수주출하 리드타임"(수주일 ~ 출하일 소요일수)만
# 근거가 있다.
# 8쪽 성과지표 표의 값은 모두 "(예시)"라 기준값·목표값은 넣지 않는다.
LEAD_TIME_KPIS = (
    LeadTimeKpi(
        "order_to_ship",
        "수주출하 리드타임",
        "order_confirmed",
        "shipped",
        "수주일 ~ 출하일 평균 소요시간(계획서 9쪽 측정방법)",
    ),
)

PROFILE = CompanyProfile(
    code="onetouch",
    display_name="원터치",
    legacy_real_environment="onetouch",
    lead_time_kpis=LEAD_TIME_KPIS,
    terms={
        # 16쪽 "작업지시 및 공정 진행 데이터(Job/LOT 기반)", 17쪽 "작업지시 확인"
        # ("건"을 붙인 것은 문장의 조사 때문이다 [가정])
        "production_order": "작업지시 건",
        # 53쪽 품질기준 관리 "제품별 품질 기준 및 검사 기준"
        "product_model": "제품",
        # 31쪽 객체 기반 Feature
        "ml_input_examples": "홀 수량·절단 길이·형상 복잡도·두께·재질",
        # 25쪽 출하·물류 Agent의 입력 문서
        "shipping_document_examples": "품질 기준서·출하 기준서, 클레임 대응 매뉴얼",
    },
    # 알림 규칙의 근거: 납기 위험 18쪽(납기 지연 위험 오더), 검사 불합격 51·53쪽(품질 이상 확인),
    # 설비 수신 끊김 17쪽(설비 상태 및 이상 알림) [가정: 수신 끊김을 설비 이상의 하나로 본다],
    # 클레임 등록 25·53쪽, 출하가 막힌 건 53쪽(검사 합격 LOT만 출하)
    notification_rules=(
        "delivery_risk",
        "inspection_fail",
        "equipment_stale",
        "claim_created",
        "shipment_blocked",
    ),
)
