"""원터치 프로필.

값의 근거는 원터치 사업계획서(60쪽)의 쪽 번호로 적는다. 계획서에 근거가 없는 값은 넣지 않는다
(화면에는 "원터치 계획서 기준 미정"으로 나온다). 정한 이유는 docs/onetouch/decisions.md.
코드 값(공정코드·설비코드)은 계획서에 없어 [가정]으로 지었다. 실제 코드 체계가 오면 바꾼다.
"""

from decimal import Decimal

from app.companies.onetouch.drawing import DRAWING
from app.companies.onetouch.ext_status import SIGNAL_LABELS
from app.company import (
    AgentExample,
    CompanyProfile,
    DataQualityTarget,
    DeliveryForm,
    EquipmentSpec,
    ExtStatusLine,
    FieldCheckItem,
    FieldScreens,
    InspectionType,
    LeadTimeKpi,
    ProcessRoute,
    StandardProcess,
)

# 제품군(15쪽): 금속 프로파일
PRODUCT_FAMILIES = ("잔넬", "T바", "각관", "C형강")

# 표준 공정(2·21쪽): 코일 투입 – 피딩 – 타공 – 성형 – 용접 – 절단 – 검사 – 출하.
# 묶음·포장은 2026-12-26 회신("생산 완료 = 다발로 묶고 포장까지")으로 절단 뒤에 넣었다.
# 일부를 외주로 만든다고 했으나 어느 공정인지 몰라 모두 사내 공정으로 둔다 [가정].
STANDARD_PROCESSES = (
    StandardProcess("P10", "코일 투입"),
    StandardProcess("P20", "피딩"),
    StandardProcess("P30", "타공"),
    StandardProcess("P40", "성형"),
    StandardProcess("P50", "용접"),
    StandardProcess("P60", "절단"),
    StandardProcess("P65", "묶음·포장"),
    StandardProcess("P70", "검사"),
    StandardProcess("P80", "출하"),
)
WELDING_CODE = "P50"
CUTTING_CODE = "P60"
# 만든 것으로 보는 마지막 공정 = 묶음·포장(2026-12-26 회신). 검사와 출하는 검사결과관리·출하관리가
# 따로 다룬다.
FINAL_PROCESS_CODE = "P65"

# 제품마다 다른 공정(2026-12-26 회신): C형강에는 용접이 없다. 각관은 모두 거친다.
# 잔넬과 T바는 답에 없어 표준 공정을 그대로 둔다 [가정].
PROCESS_ROUTES = (
    ProcessRoute(
        tuple(p.code for p in STANDARD_PROCESSES if p.code != WELDING_CODE),
        shapes=("c_channel",),
        words=("C형강",),
    ),
    ProcessRoute(
        tuple(p.code for p in STANDARD_PROCESSES), shapes=("square_tube",), words=("각관",)
    ),
)

# 검사 종류: 입고 품질 판단(24쪽), 비전 검사(8·16·38쪽: 형상·용접·치수), 중량 검사(38쪽).
# 53쪽 "검사 합격 LOT만 출하"에 따라 비전·중량 검사를 출하 조건으로 둔다 [가정].
INSPECTION_TYPES = (
    InspectionType("incoming", "입고검사", "material_lot"),
    InspectionType("vision", "비전 검사", "production_order", required_for_shipment=True),
    InspectionType("weight", "중량 검사", "production_order", required_for_shipment=True),
)

# 현장 화면(/pop, 2026-12-25). 확인 항목·중지 사유는 모두 [가정]이고 현업이 정한다
# (docs/onetouch/field-screens.md의 질문).
FIELD_SCREENS = FieldScreens(
    checks=(
        FieldCheckItem("standard", "작업표준 · 준비 확인", "start"),
        FieldCheckItem("coil_match", "투입 코일과 지시값 대조", "start", processes=("P10",)),
        FieldCheckItem("marking", "마킹 확인", "close", processes=(CUTTING_CODE,)),
    ),
    pause_reasons=(
        ("coil", "코일 교체 · 대기"),
        ("equipment", "설비 이상"),
        ("setup", "금형 · 조건 조정"),
        ("quality", "품질 확인"),
        ("rest", "휴식"),
        ("other", "기타"),
    ),
    # 시안의 첫 화면이 절단이다. 첫 공정(코일 투입)은 "공정 변경"으로 고른다
    default_process=CUTTING_CODE,
    material_processes=("P10",),
    uses_quantity=True,
    # 묶음·포장을 마감하면 양품 수량으로 제품 LOT(출하 전)이 생긴다 [가정]
    lot_process=FINAL_PROCESS_CODE,
)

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

# 수집 대상 설비(25쪽 연계 대상, 37~40쪽 데이터 수집 표). 설비코드는 [가정].
_PROCESS_SIGNALS = ("속도", "압력", "온도", "전류", "가동시간")
_CONDITION_SIGNALS = ("진동", "전류", "온도", "RPM")
# 메시지에 싣는 신호 이름 [가정: 지은 이름]. 위의 말과 같은 순서다.
_PROCESS_KEYS = ("speed", "pressure", "temperature", "current", "run_seconds")
_CONDITION_KEYS = ("vibration", "current", "temperature", "rpm")


def _plc(code: str, name: str) -> EquipmentSpec:
    """공정 설비 PLC: OPC-UA, 0.5초 주기(38쪽)."""
    return EquipmentSpec(
        code, name, "plc", _PROCESS_SIGNALS, "OPC-UA", Decimal("0.5"), "38쪽", _PROCESS_KEYS
    )


def _sensor(code: str, name: str) -> EquipmentSpec:
    """설비 상태 센서: 1초 주기(38쪽). [가정] 수집기가 PLC와 같은 방식(OPC-UA)으로 읽는다."""
    return EquipmentSpec(
        code, name, "sensor", _CONDITION_SIGNALS, "센서", Decimal(1), "38쪽", _CONDITION_KEYS
    )


_PLAN_EQUIPMENT = (
    _plc("ROLLFORM-01", "롤포밍기"),
    _plc("WELDER-01", "고주파 용접기"),
    _plc("CUTTER-01", "절단기"),
    _sensor("UNCOILER-01", "언코일러"),
    _sensor("ROLLFORM-01-S", "롤포밍기 상태"),
    _sensor("WELDER-01-S", "용접기 상태"),
    _sensor("CUTTER-01-S", "절단기(상태 센서)"),
    # 비전 검사 설비와 저울은 건별 수집이다(주기 없음). 수집기가 주기적으로 읽지 않는다
    EquipmentSpec(
        "VISION-01", "비전 검사 설비", "vision", ("제품 이미지", "치수"), "Edge PC", None, "38쪽"
    ),
    EquipmentSpec("SCALE-01", "중량 저울", "scale", ("중량", "합격 여부"), "RS-232", None, "38쪽"),
)

# 펀칭 라인(REQ-IOT): 회사 서버가 모아 둔 라인 상태를 HTTP로 당겨 읽는다
# (docs/onetouch/mes-integration-design.md 4절). 라인 하나를 설비 하나로 둔다.
# 주기가 없으므로(None) OPC-UA 수집기와 가상 PLC는 이 설비를 읽지 않는다.
# 상태 행은 바깥 상태 수집기가 이 설비 코드로 쌓는다.
# 라인코드는 회사 서버가 쓰는 값 그대로이고, 설비코드는 [가정]으로 지었다.
_LINE_STATUS_REFERENCE = "MES 연동 안내서 Rev 1.1"
# 조관2호는 안내서·비트표에 없고 실제 서버의 지금 상태에만 있다(2026-12-25 사용자 확인).
# 이미 쓰던 설비코드를 바꾸지 않으려고 번호는 뒤에 붙였다. 순서는 화면에 보이는 순서다.
_PUNCH_LINES = (
    ("조관1호", "PUNCH-01", "펀칭 라인 조관 1호"),
    ("조관2호", "PUNCH-05", "펀칭 라인 조관 2호"),
    ("C형강1호", "PUNCH-02", "펀칭 라인 C형강 1호"),
    ("C형강2호", "PUNCH-03", "펀칭 라인 C형강 2호"),
    ("C형강3호", "PUNCH-04", "펀칭 라인 C형강 3호"),
)
EXT_STATUS_LINES = tuple(ExtStatusLine(line, code) for line, code, _ in _PUNCH_LINES)
EQUIPMENT: tuple[EquipmentSpec, ...] = _PLAN_EQUIPMENT + tuple(
    EquipmentSpec(
        code,
        name,
        "line_status",
        tuple(SIGNAL_LABELS.values()),
        "HTTP",
        None,
        _LINE_STATUS_REFERENCE,
        tuple(SIGNAL_LABELS),
    )
    for _, code, name in _PUNCH_LINES
)

# 데이터 유효성 목표(42~44쪽)
DATA_QUALITY_TARGETS = (
    DataQualityTarget(
        "accuracy",
        "데이터 정확성",
        Decimal(95),
        "도면 인식 결과·설비 수집값·검사값을 수작업 해석·실측값·측정 장비 값과 비교",
        "44쪽",
    ),
    DataQualityTarget(
        "consistency",
        "데이터 정합성",
        Decimal(95),
        "도면 객체 ↔ BOM ↔ 생산 데이터 교차 확인, 공정 조건 ↔ 품질 결과의 일관성",
        "44쪽",
    ),
    DataQualityTarget(
        "linkage",
        "데이터 연계성",
        Decimal(95),
        "수주 → 도면 → BOM → 생산 → 검사 → 출하 연결, LOT 기준 추적, 누락·단절 점검",
        "44쪽",
    ),
    DataQualityTarget(
        "time_sync",
        "시계열 데이터 신뢰성(동기화율)",
        Decimal(95),
        "수집 시각 정렬·동기화, 수집 주기(0.5초·1초) 일관성, 결측·지연 보정 확인",
        "44쪽",
    ),
    DataQualityTarget(
        "ai_fitness",
        "AI 학습 적합성",
        None,
        "견적 모델 학습 뒤 성능 평가, 학습·검증·시험 데이터 분리 기준(목표: 활용 적합 판정)",
        "44쪽",
    ),
)

# 받은 "납기·출하일" 엑셀의 머리글 그대로(2026-12-26 회신).
# 차이(일)는 엑셀이 계산한 칸이라 읽지 않는다
DELIVERY_FORM = DeliveryForm(
    sheet_name="납기·출하일",
    order_no="수주번호",
    customer="거래처",
    site="현장",
    due_date="처음 잡은 납기",
    shipped_on="실제 출하일",
    weight_kg="중량(kg)",
    ignored=("차이(일)",),
)

_CLOSED_PREDICTION = (
    "원터치에서는 견적이 식으로 계산되어 금액 예측을 쓰지 않습니다. "
    "협의 단가 추천으로 재정의할 예정입니다."
)

PROFILE = CompanyProfile(
    code="onetouch",
    display_name="원터치",
    legacy_real_environment="onetouch",
    standard_processes=STANDARD_PROCESSES,
    process_routes=PROCESS_ROUTES,
    # 올리는 자료의 공정코드는 표준 공정 코드를 그대로 쓴다고 본다 [가정: 원터치 양식이 오기 전].
    # 목록에 없는 공정코드는 "대응 없음"(빠진 입력값)으로 표시된다.
    form_process_map={process.code: process.code for process in STANDARD_PROCESSES},
    packing_process_code=FINAL_PROCESS_CODE,
    # 추적 구조 [가정, 사용자 결정 2026-11-29]: 수주 1건에 작업지시 여러 건, 작업지시 1건에 제품 LOT
    # 여러 개(양산형). 근거: 16쪽 "작업지시 및 공정 진행 데이터(Job/LOT 기반)". PM 질문 6번.
    work_orders_per_order="many",
    lots_per_work_order="many",
    # 견적 = 중량 × kg당 단가(자재원가 + 가공비 ± 조정) + 운반비 + 볼트 세트(결정 79)
    weight_quote_module="app.companies.onetouch.weight_quote",
    # 견적 작성 화면(값의 상태: 확실·추정·없음): 현장의 부재 목록에서 견적서를 만든다
    estimate_module="app.companies.onetouch.estimate",
    # 받은 송장(인수증) 4건의 칸 순서와 말 그대로다(사용자 결정 2026-12-09): 위쪽에 날짜·납품처,
    # 줄은 NO·품명·규격·길이·수량·비고. 출하번호·제품 LOT은 송장에 없는 시스템 번호라 뒤에 둔다.
    shipment_columns=(
        ("date", "날짜"),
        ("to", "납품처"),
        ("item", "품명"),
        ("quantity", "수량"),
        ("remarks", "비고"),
        ("shipment_no", "출하번호"),
        ("lot", "제품 LOT"),
    ),
    # [가정] 송장 줄의 비고 칸에는 다발 번호를 보인다(출하 줄에 비고가 따로 없다)
    shipment_line_columns=(
        ("line_no", "NO"),
        ("name", "품명"),
        ("spec", "규격"),
        ("length", "길이"),
        ("quantity", "수량"),
        ("bundle", "비고"),
    ),
    # 금액 예측 화면은 닫아 둔다(사용자 결정 2026-12-02). 견적 금액은 식으로 나온다.
    # [가정] 다시 정의할 방향: QTE-05 = 거래처·규격·시기별 kg당 단가 추천, QTE-06 = 단가 근거 설명.
    closed_features={
        "QTE-05": _CLOSED_PREDICTION,
        "QTE-06": _CLOSED_PREDICTION,
    },
    # 왼쪽 메뉴의 이름을 그 화면의 제목(이 회사가 쓰는 말)과 맞춘다 [가정, 사용자 지시 2026-12-09].
    # 기능과 주소는 그대로다.
    feature_labels={
        "QTE-01": "현장 · 현장 도면",
        "QTE-02": "부재 목록",
        "QTE-03": "견적",
        "HUB-01": "수주·자료 올리기",
        "HUB-02": "수주 조회",
    },
    # QTE-04(자재 목록)는 이 회사에서 QTE-02와 같은 화면(부재 목록)이다. 메뉴에는 한 줄만 둔다
    # (사용자 결정 2026-12-10). 기능은 그대로이고 QTE-04의 주소는 부재 목록 화면으로 간다.
    merged_features={"QTE-04": "QTE-02"},
    # 큰 현장 도면 [가정, 사용자 결정 2026-12-01]: 올리기 150MB, 변환 300초, 추출 600초·3GB.
    # 멈춘 작업으로 보는 시간은 변환 + 추출보다 길게 둔다.
    cad_limits={
        "cad_upload_max_file_bytes": 150 * 1024 * 1024,
        "cad_convert_timeout_seconds": 300,
        "cad_extract_timeout_seconds": 600,
        "cad_extract_max_memory_mb": 3072,
        "cad_job_stale_seconds": 1200,
    },
    # 도면에서 읽는 항목(31쪽 객체 정보). 항목·규칙은 [가정]
    drawing=DRAWING,
    # 현장의 부재 목록을 Autodesk로도 읽어 견준다(QTE-02 "도면 인식 비교", 사용자 지시 2026-12-25).
    # 키가 없는 서버에서는 보이지 않고, 키를 넣으면 나타난다.
    # 실제 도면은 PM 확인 전에는 보내지 않는다
    autodesk_compare=True,
    inspection_types=INSPECTION_TYPES,
    field_screens=FIELD_SCREENS,
    lead_time_kpis=LEAD_TIME_KPIS,
    product_families=PRODUCT_FAMILIES,
    equipment=EQUIPMENT,
    # 펀칭 라인 상태를 회사 서버에서 당겨 읽는다(REQ-IOT). 원본 모듈·라인 ↔ 설비 코드.
    ext_status_module="app.companies.onetouch.ext_status",
    ext_status_lines=EXT_STATUS_LINES,
    # 수집기를 켜도 되는 한 곳 = 시연 서버(그 서버의 EXT_STATUS_PLACE가 이 이름이어야 한다).
    # 회사 서버는 한 계정이 한 곳에서만 접속할 수 있어, 두 곳에서 동시에 켜지 않게 하는 장치다.
    # 개발 컴퓨터에서 켜려면 이 한 줄을 그 컴퓨터의 이름으로 바꾼다(그러면 시연 서버는 뜨지 않는다).
    ext_status_collector_place="demo-server",
    data_quality_targets=DATA_QUALITY_TARGETS,
    # 단가·원가는 대표와 견적 담당만 본다(2026-12-26 회신 13번). 대표는 관리자 역할로 본다 [가정]
    price_view_roles=frozenset({"admin", "estimator"}),
    # 실제 자료에서 납기 지킨 비율과 납기 차이 분포는 숨기고 시작한다
    # (사용자 지시 2026-12-26, ADM-04)
    hide_real_delivery_rate=True,
    # 실제 자료에서 Agent가 읽는 것은 납기와 출하뿐이다(사용자 지시 2026-12-26)
    agent_real_tools=frozenset(
        {"get_shipping_status", "get_lead_time_kpis", "list_delivery_risks"}
    ),
    # 실제 모델에 세 번씩 물어 세 번 모두 맞은 질문만 둔다(2026-12-26 시험, AGT-01)
    agent_examples=(
        AgentExample(
            "지금 만드는 중인 작업지시는 몇 건이고 어느 공정에 가장 많이 있나요?", ("DSH",)
        ),
        AgentExample("최근 90일 불량률은 얼마이고 가장 많은 불량 유형은 무엇인가요?", ("DSH",)),
        AgentExample("최근 8시간 동안 설비별 가동률과 알람 횟수를 알려 주세요.", ("DSH",)),
        AgentExample(
            "최근 30일 동안 출하한 중량과 중량이 가장 많은 거래처를 알려 주세요.", ("DSH",)
        ),
        AgentExample(
            "납기가 지났는데 아직 출하하지 않은 작업지시를 납기가 이른 순서로 알려 주세요.",
            ("SHP",),
        ),
        AgentExample("지금 확정한 견적과 작성 중인 견적은 각각 몇 건인가요?", ("QTE",)),
        # 실제 자료에서 보이는 질문(납기와 출하만). 납기를 지킨 비율은 묻지 않는다
        AgentExample(
            "최근 출하한 건수와 총 중량, 중량이 가장 많은 거래처를 알려 주세요.",
            ("DSH",),
            data_kind="real",
        ),
        AgentExample("수주부터 출하까지 평균 며칠이 걸렸나요?", ("KPI",), data_kind="real"),
        AgentExample(
            "날짜를 확인해야 하는 수주는 몇 건이고 수주번호는 무엇인가요?",
            ("DSH",),
            data_kind="real",
        ),
    ),
    delivery_form=DELIVERY_FORM,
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
    # 역할: 계획서에는 "역할 기반 접근 제어"(53쪽)와 사용자 계층(관리자 웹, 현장 단말, 모바일,
    # 17쪽)만 있고 역할 목록이 없다. 공통 역할 이름을 그대로 쓴다(role_labels 없음). PM 질문.
)
