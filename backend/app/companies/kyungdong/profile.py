"""경동글로벌텍 프로필.

공정 기본값은 사업계획서 2쪽 공정도의 10개 공정이다(docs/kyungdong/decisions-for-pm.md 7번).
외주 공정은 소재 가공(003)과 버핑(006).

대응표: 기초데이터 양식 08의 공정코드 → 표준 공정. 양식 공정 행은 지우지 않는다.
포밍(P30)은 가공(004)에 임시로 이어 두었다 [가정]. 이 연결로 계산한 원가·견적에는 "확인 필요"가
붙는다(ASSUMED_PROCESS_CODES). 대응이 전혀 없는 공정(None)만 원가 계산에서 0원으로 넘기지 않고
"빠진 입력값"으로 표시되며, 현업 확인 항목이다.
대응표는 설정값 COMPANY_PROCESS_MAP(JSON)으로 덮어쓸 수 있다.
"""

from decimal import Decimal

from app.companies.kyungdong.drawing import DRAWING
from app.companies.kyungdong.request_form import WORK_TYPES
from app.company import (
    CompanyProfile,
    FieldCheckItem,
    FieldScreens,
    InspectionType,
    LeadTimeKpi,
    QuoteOverheadDefaults,
    SampleDocument,
    StandardProcess,
)

STANDARD_PROCESSES = (
    StandardProcess("001", "소재입고"),
    StandardProcess("002", "입고검사"),
    StandardProcess("003", "소재 가공", outsourced=True),
    StandardProcess("004", "가공"),
    StandardProcess("005", "제관 및 용접"),
    StandardProcess("006", "버핑", outsourced=True),
    StandardProcess("007", "조립"),
    StandardProcess("008", "수압 Test"),
    StandardProcess("009", "출하검사"),
    StandardProcess("010", "포장 및 출하"),
)

FORM_PROCESS_MAP: dict[str, str | None] = {
    # 기초데이터 양식 08의 공정코드 [가정: 이름으로 맞춘 대응, 현업 확인 필요]
    "P10": None,  # 수주·견적 — 공정도 10개에 없음(관리 업무)
    "P20": "002",  # 입고·보관 → 입고검사(소재입고 001과 한 줄로 관리되는지 확인 필요)
    # 포밍 → 가공 [가정: 임시 연결, 사용자 결정 2026-11-22]. 경동 공정이 맞는지 확인 필요
    "P30": "004",
    "P40": "005",  # 용접 → 제관 및 용접
    "P45": "008",  # 검사(치수·비파괴·수압) → 수압 Test(출하검사 009와 나뉘는지 확인 필요)
    "P50": "010",  # 포장 → 포장 및 출하
    "P60": "010",  # 보관·출하 → 포장 및 출하
    # 가상(synthetic) 양식의 공정코드(simulator/baseline.py)
    "VP-IN": "002",
    "VP-CUT": "004",
    "VP-WELD": "005",
    "VP-QC": "009",
}

# 현업 확인 전 임시 연결 [가정]
ASSUMED_PROCESS_CODES = frozenset({"P30"})

# 현장 화면의 작업 종류에서 빼는 것: 공장 안에서 하는 일이 아니다
NOT_SHOP_WORK = frozenset({"W-DESIGN", "W-INSTALL"})

# 검사 종류 [가정]: 공정도의 입고검사(002)·수압 Test(008)·출하검사(009).
# 수압·출하검사에 합격해야 출하한다.
INSPECTION_TYPES = (
    InspectionType("incoming", "입고검사", "material_lot"),
    # 수압·기밀·진공은 제품마다 적용 여부가 다르다. 건마다 현장 검사 화면에서 근거와 함께 정한다
    # (사용자 지시 2026-12-25). 정하지 않은 건은 지금까지처럼 수압만 요구한다.
    InspectionType(
        "hydro", "수압 Test", "production_order", required_for_shipment=True, applies_by_order=True
    ),
    InspectionType("airtight", "기밀 Test", "production_order", applies_by_order=True),
    InspectionType("vacuum", "진공 Test", "production_order", applies_by_order=True),
    InspectionType("outgoing", "출하검사", "production_order", required_for_shipment=True),
)

# 현장 화면(/pop, 2026-12-25). 확인 항목·중지 사유·완료 범위는 모두 [가정]이고 현업이 정한다
# (docs/kyungdong/field-screens.md의 질문). 작업 종류는 자료 요청 표의 작업 종류와 같은 코드다.
FIELD_SCREENS = FieldScreens(
    checks=(
        FieldCheckItem(
            "standard",
            "작업표준 확인",
            "start",
            processes=("001", "002", "004", "005", "007", "008", "010"),
        ),
        FieldCheckItem(
            "wps", "WPS · 용접 자격 확인", "start", allow_not_applicable=True, processes=("005",)
        ),
        FieldCheckItem("report", "검사 성적서 확인", "ship", processes=("009",)),
        FieldCheckItem("packing", "포장 · 구성품 확인", "ship", processes=("009",)),
    ),
    pause_reasons=(
        ("material", "자재 대기"),
        ("equipment", "설비 · 공구 문제"),
        ("drawing", "도면 · 지시 확인"),
        ("inspection", "검사 대기"),
        ("rest", "휴식"),
        ("other", "기타"),
    ),
    default_process="005",
    material_processes=("004", "005"),
    inspection_process="009",
    uses_parts=True,
    work_types=tuple((code, name) for code, name in WORK_TYPES if code not in NOT_SHOP_WORK),
    completed_scopes=("부위 일부", "부위 전체"),
    size_feature="capacity_l",
    size_unit="L",
)

# 리드타임 KPI(사업계획서 11~12쪽): 정의·기준값·목표값. 시간 단위.
LEAD_TIME_KPIS = (
    LeadTimeKpi(
        "manufacturing",
        "제조 리드타임",
        "work_order_confirmed",
        "packed",
        "작업지시 확정 ~ 포장 완료 평균 소요시간",
        baseline_hours=Decimal(1320),
        target_hours=Decimal(1080),
    ),
    LeadTimeKpi(
        "order_to_ship",
        "수주출하 리드타임",
        "order_confirmed",
        "shipped",
        "수주 확정 ~ 출하 완료 평균 소요시간 = Σ(출하 시각 − 수주 확정 시각) ÷ 건수",
        baseline_hours=Decimal(1440),
        target_hours=Decimal(1200),
    ),
)

# 가상 문서 묶음(documents/ 폴더). 내용은 모두 지어낸 것이고 실제 기준이 아니다.
# 가상 데이터 환경에만 넣는다(simulator.rag_docs). 문서번호의 VD = 가상 문서.
SAMPLE_DOCUMENTS = (
    SampleDocument(
        "VD-QS-001", "inspection_standard", "원자재 입고 검사 기준서", "1", "vd-qs-001.md"
    ),
    SampleDocument("VD-QS-002", "inspection_standard", "수압 시험 기준서", "1", "vd-qs-002.md"),
    SampleDocument("VD-QS-003", "shipping_standard", "출하 검사 기준서", "1", "vd-qs-003.md"),
    SampleDocument("VD-QS-004", "shipping_standard", "포장·출하 기준서", "1", "vd-qs-004.md"),
    SampleDocument("VD-WS-001", "work_standard", "용접 작업표준서", "1", "vd-ws-001.md"),
    SampleDocument("VD-WS-002", "work_standard", "표면 연마(버핑) 작업표준서", "1", "vd-ws-002.md"),
    SampleDocument("VD-QM-001", "claim_procedure", "클레임 대응 절차서", "1", "vd-qm-001.md"),
    SampleDocument("VD-QM-002", "quality_manual", "부적합품 처리 절차서", "1", "vd-qm-002.md"),
    SampleDocument(
        "VD-QM-003", "quality_manual", "원자재 LOT 식별·추적 관리 기준", "1", "vd-qm-003.md"
    ),
)

# 관리비·이윤 기본값 [가정]: 받은 견적서에서 가장 많이 나온 조합(일반관리비 10%, 기업이윤 5%,
# 본체 + 운반·설치에 곱하고 만 원 미만 버림). 확정값이 아니며 견적마다 바꿀 수 있다
# (docs/kyungdong/decisions-for-pm.md 59번).
OVERHEAD_DEFAULTS = QuoteOverheadDefaults(
    admin_percent=Decimal(10),
    profit_percent=Decimal(5),
    base="body_transport",
    rounding="floor_10000",
)

PROFILE = CompanyProfile(
    code="kyungdong",
    cost_structure="quote_structure",
    overhead_defaults=OVERHEAD_DEFAULTS,
    # 견적 작성 화면(값의 상태: 확실·추정·없음): 도면 BOM에서 견적서를 만든다
    estimate_module="app.companies.kyungdong.estimate",
    # 견적 구조 원가의 줄 계산과 이 회사만 쓰는 API(옵션 가격 기준, 작업량 기준, 자료 요청 표)
    cost_structure_module="app.companies.kyungdong.quote_structure",
    # 왼쪽 메뉴의 개발 용어를 일하는 말로 바꾼다 [가정, 사용자 지시 2026-12-09]. 기능과 주소는
    # 그대로이고, 메뉴에 마우스를 올리면 기능 목록의 이름이 함께 보인다.
    feature_labels={
        "QTE-01": "도면 올리기·분석",
        "QTE-02": "도면에서 읽은 값 확인",
        "QTE-03": "견적서 작성",
        "QTE-04": "자재 목록(BOM) 만들기",
        "QTE-05": "견적 금액 예측",
        "QTE-06": "금액에 영향을 준 항목",
        "PRC-02": "설비 수집 값",
        "HUB-01": "수주·자료 올리기",
        "HUB-02": "수주 조회",
        "HUB-05": "학습용 자료 내보내기",
    },
    api_modules=(
        "app.companies.kyungdong.request_import_api",
        "app.companies.kyungdong.options_api",
        "app.companies.kyungdong.work_api",
    ),
    display_name="경동글로벌텍",
    standard_processes=STANDARD_PROCESSES,
    form_process_map=FORM_PROCESS_MAP,
    assumed_process_codes=ASSUMED_PROCESS_CODES,
    legacy_real_environment="reference",
    inspection_types=INSPECTION_TYPES,
    field_screens=FIELD_SCREENS,
    lead_time_kpis=LEAD_TIME_KPIS,
    packing_process_code="010",
    # 화면의 열 이름과 꼬리표는 "포장", "포장 완료/포장 전"(공정 이름 "포장 및 출하"를 줄인 말)
    final_stage_label="포장",
    sample_documents=SAMPLE_DOCUMENTS,
    drawing=DRAWING,
    # 같은 도면을 Autodesk로도 읽어 견준다(QTE-02 "Autodesk 비교" 탭, PM 확인 2026-12-25).
    # 키가 없는 서버에서는 보이지 않고, 키를 넣으면 나타난다
    autodesk_compare=True,
    # 실제 도면도 보낼 수 있다(PM 확인 2026-12-25). 실제 자료 환경에서만 쓰고, 그 환경은 노트북에만 있다
    autodesk_real_drawings=True,
    # 이 회사 양식: 기초데이터 양식(여러 시트)과 자료 요청 표(HUB-01)
    import_forms=frozenset({"baseline", "request_table"}),
    terms={
        "production_order": "제작 건",
        "product_model": "제품 모델",
        "ml_input_examples": "내경·높이·두께·용량·재질",
        "shipping_document_examples": "출하 검사·수압 시험 기준, 클레임 대응 절차",
    },
    # 목록 화면 맨 위의 요약(2026-12-23 PM 미팅). 화면마다의 칸은 docs/kyungdong/decisions-for-pm.md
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
    notification_rules=(
        "delivery_risk",
        "inspection_fail",
        "equipment_stale",
        "claim_created",
        "shipment_blocked",
    ),
)
