"""회사 프로필 로더(두 트랙 분리, decisions.md 2026-11-21).

- 공통 코드는 회사 이름·회사별 값을 직접 갖지 않고 `profile_for(settings)`만 읽는다.
- 설정된 회사(COMPANY)의 프로필 모듈 하나만 import한다. 다른 회사 모듈은 읽지 않는다.
- 공정: 회사 표준 공정 목록과 "양식 공정코드 → 표준 공정" 대응표를 둔다.
  대응표는 프로필 기본값에 설정값(COMPANY_PROCESS_MAP, JSON)을 덮어쓴다.
"""

import importlib
import json
import pkgutil
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import app.companies
from app.cad_features import NO_DRAWING_SPEC, DrawingSpec
from app.iot.contract import EquipmentConfig

if TYPE_CHECKING:
    from app.config import Settings

# 회사 코드 형식. 공통 코드에는 회사 코드 목록을 적지 않는다(설치된 회사 폴더로 판단).
COMPANY_CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,15}$")


def installed_companies() -> tuple[str, ...]:
    """이 실행 환경에 들어 있는 회사 폴더(app/companies/<회사>) 목록."""
    return tuple(sorted(m.name for m in pkgutil.iter_modules(app.companies.__path__) if m.ispkg))


class CompanyConfigError(ValueError):
    """회사 설정값 형식 오류(고정 문구만 담는다)."""


@dataclass(frozen=True)
class StandardProcess:
    code: str
    name: str
    # 외주 공정이면 임률 대신 외주 가공 단가로 계산한다.
    outsourced: bool = False


@dataclass(frozen=True)
class ProcessRoute:
    """제품에 따라 다른 공정 순서(app/process_routes.py). 표준 공정 가운데 거치는 것만 순서대로."""

    process_codes: tuple[str, ...]
    # 부재 규격의 모양(member_specs.shape). 규격이 없는 건은 제품 이름에 words가 들었는지 본다.
    shapes: tuple[str, ...] = ()
    words: tuple[str, ...] = ()


@dataclass(frozen=True)
class InspectionType:
    """검사 종류. target = 검사 대상(원자재 LOT 또는 제작 건)."""

    code: str
    name: str
    target: Literal["material_lot", "production_order"]
    # 이 검사에 합격해야 출하할 수 있다(SHP-03 "합격 LOT만 출하").
    required_for_shipment: bool = False
    # 건마다 적용 여부가 다른 검사(현장 화면에서 근거와 함께 정한다). 적용으로 정하면 합격해야
    # 출하할 수 있고, 해당 없음으로 정하면 required_for_shipment여도 묻지 않는다.
    applies_by_order: bool = False


@dataclass(frozen=True)
class FieldCheckItem:
    """현장 화면의 확인 항목. stage: start = 시작 전, close = 마감 전, ship = 출하 확정 전."""

    code: str
    label: str
    stage: Literal["start", "close", "ship"]
    # "해당 없음"을 고를 수 있는가(고르면 근거를 적어야 한다)
    allow_not_applicable: bool = False
    # 이 공정에서만 묻는다. 비우면 모든 공정
    processes: tuple[str, ...] = ()


@dataclass(frozen=True)
class FieldScreens:
    """현장 화면(/pop)의 회사 설정. 목록은 모두 현업 확인 전 값이라 회사 프로필에 둔다."""

    checks: tuple[FieldCheckItem, ...]
    # 중지 사유(코드, 이름)
    pause_reasons: tuple[tuple[str, str], ...]
    # 처음 열었을 때의 공정
    default_process: str
    # 원자재 LOT을 골라야 시작할 수 있는 공정
    material_processes: tuple[str, ...] = ()
    # 검사와 출하 확정을 하는 공정(그 화면으로 연다). 시간 기록 없이 검사만 한다
    inspection_process: str = ""
    # 수량(총생산·양품·불량·검사 대기)을 적는가
    uses_quantity: bool = False
    # 부위(BOM의 부위)로 나누어 적는가
    uses_parts: bool = False
    # 이 공정을 마감하면 양품 수량으로 제품 LOT(출하 전)을 만든다. 비우면 만들지 않는다
    lot_process: str = ""
    # 작업 종류와 완료 범위의 선택지. 비우면 묻지 않는다
    work_types: tuple[tuple[str, str], ...] = ()
    completed_scopes: tuple[str, ...] = ()
    # 용량으로 쓰는 도면 항목(담당자가 확인한 값만)과 단위
    size_feature: str = ""
    size_unit: str = ""


@dataclass(frozen=True)
class LeadTimeKpi:
    """리드타임 KPI 정의. start·end는 app/kpi_lead_time.py의 시각 이름."""

    code: str
    name: str
    start: Literal["order_confirmed", "work_order_confirmed"]
    end: Literal["packed", "shipped"]
    definition: str
    baseline_hours: Decimal | None = None
    target_hours: Decimal | None = None


@dataclass(frozen=True)
class DeliveryForm:
    """납기·출하일 엑셀 양식: 한 줄 = 수주 하나. 값은 모두 그 양식의 머리글 글자다."""

    sheet_name: str
    order_no: str
    customer: str
    site: str
    due_date: str
    shipped_on: str
    weight_kg: str
    # 양식에 있지만 읽지 않는 열(계산해서 만든 칸 등)
    ignored: tuple[str, ...] = ()
    # 확정할 때 수주 줄에 붙일 품목(없으면 만든다). 단위는 kg
    item_code: str = "PRODUCT"
    item_name: str = "제품"


@dataclass(frozen=True)
class AgentExample:
    """통합 AI질의의 추천 질문 하나. menus의 읽기 권한이 모두 있는 사용자에게만 보인다."""

    question: str
    menus: tuple[str, ...] = ()
    # 이 질문을 보이는 자료 종류
    data_kind: Literal["synthetic", "real"] = "synthetic"
    # 납기를 지킨 비율을 묻는 질문인가(숨기는 동안에는 보이지 않는다)
    delivery_rate: bool = False


# 회사 프로필이 정하지 않았을 때의 중립 기본값 [가정]
DEFAULT_INSPECTION_TYPES = (
    InspectionType("incoming", "입고검사", "material_lot"),
    InspectionType("outgoing", "출하검사", "production_order", required_for_shipment=True),
)
DEFAULT_CLAIM_TYPES: Mapping[str, str] = {"quality": "품질", "delivery": "납기", "other": "기타"}
DEFAULT_DOCUMENT_TYPES: Mapping[str, str] = {
    "inspection_standard": "검사기준서",
    "work_standard": "작업표준서",
    "quality_manual": "품질 매뉴얼",
    "shipping_standard": "출하 기준서",
    "claim_procedure": "클레임 대응 절차서",
    "other": "기타",
}


@dataclass(frozen=True)
class SampleDocument:
    """가상 문서 한 개(내용은 지어낸 것). file = 회사 폴더 documents/ 아래 파일 이름."""

    doc_no: str
    doc_type: str
    title: str
    revision: str
    file: str


def sample_document_text(company: str, file: str) -> str:
    """회사 폴더의 가상 문서 본문. 설정된 회사의 폴더만 읽는다."""
    package = importlib.import_module(f"app.companies.{company}")
    assert package.__file__ is not None
    return (Path(package.__file__).parent / "documents" / file).read_text(encoding="utf-8")


@dataclass(frozen=True)
class EquipmentSpec:
    """수집 대상 설비 한 종류(회사 계획서의 설비 구성). 수집 구성과 가상 설비를 만들 때의 기준이다.

    source = 값이 나오는 곳("plc", "sensor", "vision", "scale" 등), protocol = 연결 방식,
    period_seconds = 수집 주기(건별 수집이면 None), reference = 근거(계획서 쪽 번호).
    signal_keys = 메시지에 싣는 신호 이름(signals와 같은 순서, 영문 소문자). 비어 있으면 측정값을
    수집기로 읽지 않는 설비다(건별 수집 등).
    """

    code: str
    name: str
    source: str
    signals: tuple[str, ...]
    protocol: str
    period_seconds: Decimal | None
    reference: str
    signal_keys: tuple[str, ...] = ()

    @property
    def collected(self) -> bool:
        """수집기가 주기적으로 읽는 설비인가(주기와 신호 이름이 있다)."""
        return self.period_seconds is not None and bool(self.signal_keys)

    @property
    def signal_labels(self) -> dict[str, str]:
        """신호 이름 → 화면에 보이는 말."""
        return dict(zip(self.signal_keys, self.signals, strict=False))


@dataclass(frozen=True)
class ExtStatusLine:
    """바깥 상태 서버의 라인 하나 ↔ 우리 설비 코드(REQ-IOT). 상태 행은 이 설비 코드로 쌓인다."""

    line_code: str
    equipment_code: str


@dataclass(frozen=True)
class DataQualityTarget:
    """데이터 유효성 목표 한 항목. target_percent가 None이면 숫자 목표가 없는 판정 항목이다."""

    code: str
    name: str
    target_percent: Decimal | None
    method: str
    reference: str


# 리드타임 KPI의 공통 기본값은 없다. 회사 프로필이 정하지 않으면 KPI가 없는 것이다
# (다른 회사의 KPI 정의를 대신 보여 주지 않는다).
DEFAULT_LEAD_TIME_KPIS: tuple[LeadTimeKpi, ...] = ()

# 회사별 말(화면 문구·안내문). 공통 코드는 이 키로만 읽고, 값은 회사 프로필이 준다.
# 프로필에 없는 키는 "<회사> 계획서 기준 미정"으로 표시한다(다른 회사의 말을 대신 쓰지 않는다).
TERM_KEYS: tuple[str, ...] = (
    # 만드는 일의 단위(공정 실적·검사·출하가 붙는 건)
    "production_order",
    # 기준(품질 기준·작업 표준·작업 조건)을 붙이는 제품 단위
    "product_model",
    # 원가 예측(QTE-05)이 입력으로 쓰는 도면 값의 예
    "ml_input_examples",
    # 출하 Agent(SHP-05)가 찾아보는 문서의 예
    "shipping_document_examples",
)

# 알림 규칙 코드(app/notifications.py의 판정 함수와 짝). 어느 규칙을 쓰는지는 회사 프로필이 정한다.
NOTIFICATION_RULE_CODES: tuple[str, ...] = (
    "delivery_risk",
    "inspection_fail",
    "equipment_stale",
    "claim_created",
    "shipment_blocked",
)


# 추적 구조의 건수(회사 프로필의 work_orders_per_order, lots_per_work_order)
TrackingCount = Literal["one", "many"]

# 규칙 원가의 구조(QTE-03). process_hours = 자재 + 공정 표준 공수 임률 + 외주 + 간접비율,
# quote_structure = 견적서 구조(본체·옵션·운반·설치·관리비·이윤. 줄의 구성은 회사 모듈이 정한다).
CostStructure = Literal["process_hours", "quote_structure"]
# 관리비·이윤을 곱하는 바탕과 끝자리 처리(견적 구조에서만 쓴다)
OverheadBase = Literal["body", "body_transport", "fabrication"]
OverheadRounding = Literal["none", "floor_10000", "ceil_1000000"]
OVERHEAD_BASES: dict[str, str] = {
    "body": "본체만",
    "body_transport": "본체 + 운반·설치",
    "fabrication": "제작비만",
}
OVERHEAD_ROUNDINGS: dict[str, str] = {
    "none": "그대로",
    "floor_10000": "만 원 미만 버림",
    "ceil_1000000": "백만 원 올림",
}


@dataclass(frozen=True)
class QuoteOverheadDefaults:
    """관리비·이윤의 회사 기본값. 견적마다 바꿀 수 있다(바꾼 값은 그 원가 계산에 함께 남는다)."""

    admin_percent: Decimal = Decimal(0)
    profit_percent: Decimal = Decimal(0)
    base: OverheadBase = "body"
    rounding: OverheadRounding = "none"


@dataclass(frozen=True)
class CompanyProfile:
    code: str
    # 화면 상단·요청 템플릿 파일 이름에 쓰는 회사 표시 이름
    display_name: str
    # 회사 표준 공정. 비어 있으면 공정 대응을 하지 않는다(양식 공정코드를 그대로 쓴다).
    standard_processes: tuple[StandardProcess, ...] = ()
    # 제품마다 거치는 공정이 다르면 여기에 둔다. 맞는 것이 없는 제품은 표준 공정을 모두 거친다.
    process_routes: tuple[ProcessRoute, ...] = ()
    # 양식 공정코드 → 표준 공정 코드. None = "대응 없음"(현업 확인 항목)
    form_process_map: Mapping[str, str | None] = field(default_factory=dict)
    # 대응표 기본값 가운데 현업 확인 전에 임시로 이어 둔 양식 공정코드 [가정].
    # 이 연결로 계산한 원가 줄에는 "확인 필요" 메모가 붙는다. 설정값으로 덮어쓰면 확정으로 본다.
    assumed_process_codes: frozenset[str] = frozenset()
    # 회사 열이 생기기 전(migration 0011 이전) DB 표식에서 이 회사의 실제 데이터를 뜻하던 값.
    # migration 전 사전 검사(app/data_environment.precheck)가 쓴다.
    legacy_real_environment: str = ""
    # 검사 종류, 클레임 유형, 리드타임 KPI(기준·목표값 포함). 추적 메뉴(INB·SHP·PRC·KPI)가 쓴다.
    inspection_types: tuple[InspectionType, ...] = DEFAULT_INSPECTION_TYPES
    claim_types: Mapping[str, str] = field(default_factory=lambda: dict(DEFAULT_CLAIM_TYPES))
    lead_time_kpis: tuple[LeadTimeKpi, ...] = DEFAULT_LEAD_TIME_KPIS
    # "포장 완료" = 이 공정의 종료 시각. 비어 있으면 공정 목록의 마지막 공정.
    packing_process_code: str = ""
    # 화면에서 그 마지막 단계를 부르는 짧은 말(열 이름, "… 완료/… 전" 꼬리표).
    # 비어 있으면 마지막 공정의 이름을 쓴다.
    final_stage_label: str = ""
    # Agent가 찾아보는 문서의 종류(문서 등록 화면의 선택지)
    document_types: Mapping[str, str] = field(default_factory=lambda: dict(DEFAULT_DOCUMENT_TYPES))
    # 가상 데이터 환경에 넣는 가상 문서 묶음(회사 폴더의 documents/ 아래 파일). 없으면 넣지 않는다.
    sample_documents: tuple["SampleDocument", ...] = ()
    # 규칙 원가의 구조와 관리비·이윤 기본값. 설정값 QTE_COST_STRUCTURE로 구조를 덮어쓸 수 있다.
    cost_structure: CostStructure = "process_hours"
    overhead_defaults: QuoteOverheadDefaults = QuoteOverheadDefaults()
    # 이 회사만 쓰는 양식 가져오기(HUB-01): "baseline"(기초데이터 양식),
    # "request_table"(자료 요청 표).
    # 없는 회사에서는 탭이 보이지 않고 API가 404를 돌려준다.
    import_forms: frozenset[str] = frozenset()
    # 회사별 말(TERM_KEYS). 없는 키는 화면에 "미정"으로 나온다.
    terms: Mapping[str, str] = field(default_factory=dict)
    # 쓰는 알림 규칙(NOTIFICATION_RULE_CODES 가운데). 없으면 알림 규칙이 없다.
    notification_rules: tuple[str, ...] = ()
    # 역할 표시 이름 바꾸기(역할 코드 → 이름). 없는 역할은 공통 이름을 쓴다. 역할 구조는 공통이다.
    role_labels: Mapping[str, str] = field(default_factory=dict)
    # 제품군, 수집 대상 설비 구성, 데이터 유효성 목표(회사 계획서 기준). 없으면 미정이다.
    product_families: tuple[str, ...] = ()
    equipment: tuple[EquipmentSpec, ...] = ()
    data_quality_targets: tuple[DataQualityTarget, ...] = ()
    # 도면 정의(읽는 항목·표 라벨·글자 규칙·Vision 지시문). 없으면 도면에서 읽는 항목이 없다.
    drawing: DrawingSpec = NO_DRAWING_SPEC
    # 추적 구조. "one" = 수주 1건에 만드는 일(작업지시) 1건 / 만드는 일 1건에 출하(제품 LOT) 1개.
    # "many" = 여러 건·여러 개(양산형). "one"은 "many"의 특수한 경우다(순번 1, LOT 1개).
    work_orders_per_order: TrackingCount = "one"
    lots_per_work_order: TrackingCount = "one"
    # 중량 단가 견적(중량 × kg당 단가)을 쓰는 회사의 계산 모듈 경로. 비어 있으면 그 API는 404다.
    weight_quote_module: str = ""
    # 견적 작성 화면(값의 상태: 확실·추정·없음)의 회사 견적 도구 모듈 경로. 그 모듈은
    # app.estimate.EstimateKit을 KIT 이름으로 내놓는다. 비어 있으면 그 API는 404다.
    estimate_module: str = ""
    # 견적 구조 원가(cost_structure = "quote_structure")의 줄을 계산하는 회사 모듈 경로.
    # 줄의 구성과 이름은 회사마다 다르므로 회사 폴더에 둔다(app.qte_bom.structure_kit이 읽는다).
    cost_structure_module: str = ""
    # 출하 화면 "오늘 나갈 것"의 칸 순서와 머리글: (칸, 머리글). 회사가 쓰는 출하 서류(송장 등)의
    # 순서와 말을 따른다. 칸: date(출하 예정일), to(받는 곳), item(품명), quantity(수량),
    # remarks(비고), shipment_no(출하번호), lot(제품 LOT). 비우면 공통 기본 순서다.
    shipment_columns: tuple[tuple[str, str], ...] = ()
    # 출하 줄(출하 서류의 줄) 표의 칸 순서와 머리글. 칸: line_no, name, spec, length, quantity,
    # bundle. 비우면 출하 화면에 줄을 보여 주지 않는다.
    shipment_line_columns: tuple[tuple[str, str], ...] = ()
    # 왼쪽 메뉴에서 기능을 부르는 이 회사의 말(요구사항 ID → 이름). 없는 기능은 기능 목록의
    # 이름 그대로 나온다. 기능(45개)과 주소는 그대로이고 메뉴에 보이는 이름만 바뀐다.
    feature_labels: Mapping[str, str] = field(default_factory=dict)
    # 이 회사만 쓰는 기능의 API 모듈 경로(각 모듈은 router를 내놓는다, app/company_api.py).
    # 다른 회사의 실행 환경에는 그 주소가 없다(404).
    api_modules: tuple[str, ...] = ()
    # 도면 처리 상한의 회사 기본값(Settings 필드 이름 → 값). 큰 도면을 받는 회사만 둔다.
    # 설정값(환경변수)으로 코드 기본값과 다른 값을 주면 그 설정값이 이긴다.
    cad_limits: Mapping[str, int] = field(default_factory=dict)
    # 도면을 Autodesk로도 읽어 견주는 탭(QTE-02)을 쓰는가. 도면을 해외 서버로 보내는 기능이라
    # 회사가 허락한 곳만 켠다. 꺼 두면 탭도 없고 부르지도 않는다(app/cad_autodesk.py).
    autodesk_compare: bool = False
    # 실제 도면(실제 자료 환경)도 보내도 되는가. 승인을 받은 회사만 켠다. 설정으로는 풀 수 없다
    autodesk_real_drawings: bool = False
    # 이 회사에서 닫아 둔 기능(요구사항 ID → 화면에 보이는 안내). 메뉴에서 숨기고, 주소로 직접 열면
    # 안내만 보인다. 기능의 코드는 그대로 있다(다른 회사가 쓴다).
    closed_features: Mapping[str, str] = field(default_factory=dict)
    # 이 회사에서 한 메뉴 줄로 합친 기능(합쳐진 요구사항 ID → 남는 요구사항 ID).
    # 두 기능이 이 회사에서 같은 화면일 때 쓴다. 합쳐진 쪽은 메뉴에 나오지 않고 그 주소는
    # 남는 쪽 화면으로 간다.
    # 기능(API·권한)은 그대로다.
    merged_features: Mapping[str, str] = field(default_factory=dict)
    # 바깥 상태 서버에서 설비 상태를 당겨 읽는 회사(REQ-IOT)의 상태 원본 모듈 경로
    # (app/iot/ext_status/source.py의 약속을 따르는 회사 폴더의 모듈). 비어 있으면 이 기능이 없다:
    # 수집기는 뜨지 않고, 조회 API는 404이고, 화면에 나오지 않는다.
    ext_status_module: str = ""
    # 바깥 라인 코드 → 우리 설비 코드
    ext_status_lines: tuple[ExtStatusLine, ...] = ()
    # 실제 수집을 해도 되는 한 곳의 이름. 실행 환경의 EXT_STATUS_PLACE와 같아야 수집기가 돈다
    # (바깥 서버는 한 계정이 한 곳에서만 접속할 수 있다).
    ext_status_collector_place: str = ""
    # 목록 화면 맨 위에 요약(오늘·이번 주 건수, 납기 지남·임박, 단계별 건수, 급한 순서)을 보여 줄
    # 화면(app/list_summary.py SCREENS의 이름). 비우면 어느 화면에도 요약이 없다.
    list_summaries: frozenset[str] = frozenset()
    # 현장 화면(/pop) 설정. 없으면 그 화면과 메뉴가 없고 API는 404다(app/field_api.py)
    field_screens: FieldScreens | None = None
    # 단가·금액·원가를 볼 수 있는 역할. 비우면 공통 기본값(app/permissions.py PRICE_VIEW_ROLES)
    price_view_roles: frozenset[str] = frozenset()
    # 실제 자료 환경에서 납기를 지킨 비율과 납기 차이 분포를 숨기고 시작하는가(ADM-04에서 켠다)
    hide_real_delivery_rate: bool = False
    # 통합 AI질의의 추천 질문. 실제 AI로 여러 번 시험해 맞은 것만 적는다
    agent_examples: tuple[AgentExample, ...] = ()
    # 실제 자료 환경에서 Agent가 쓸 수 있는 도구. None이면 줄이지 않는다. 정한 회사는 이 도구만 쓰고
    # 금액 권한이 있는 사용자에게도 금액을 보내지 않는다(app/agent_runner.py)
    agent_real_tools: frozenset[str] | None = None
    # 수주 엑셀 올리기(HUB-01)에서 공통 템플릿과 함께 받는 납기·출하일 양식(app/order_delivery.py).
    # 없으면 공통 템플릿만 받는다
    delivery_form: DeliveryForm | None = None


def collected_equipment(profile: CompanyProfile) -> list[EquipmentConfig]:
    """수집기가 주기적으로 읽는 설비 구성(회사 프로필의 설비 가운데 주기·신호 이름이 있는 것)."""
    return [
        EquipmentConfig(e.code, float(e.period_seconds or 0), e.signal_keys)
        for e in profile.equipment
        if e.collected
    ]


def drawing_spec(settings: "Settings") -> DrawingSpec:
    """이 실행 환경(회사)의 도면 정의."""
    return profile_for(settings).drawing


def drawing_table_labels(settings: "Settings") -> dict[str, list[str]]:
    """표 라벨 사전: 설정값(CAD_TABLE_LABELS)이 있으면 그 값, 없으면 회사 도면 정의의 기본값."""
    if settings.cad_table_labels is not None:
        return settings.cad_table_labels
    return drawing_spec(settings).default_table_labels()


def drawing_kind_features(settings: "Settings") -> dict[str, list[str]]:
    """도면 종류별로 읽는 항목: 설정값(CAD_DRAWING_KIND_FEATURES) 또는 회사 도면 정의의 기본값."""
    if settings.cad_drawing_kind_features is not None:
        return settings.cad_drawing_kind_features
    return drawing_spec(settings).default_kind_features()


def undecided_label(profile: CompanyProfile) -> str:
    """회사 프로필에 값이 없을 때 화면에 보이는 문구."""
    return f"{profile.display_name} 계획서 기준 미정"


def term(profile: CompanyProfile, key: str) -> str:
    """회사별 말 하나. 프로필에 없으면 미정 문구(다른 회사의 말을 대신 쓰지 않는다)."""
    assert key in TERM_KEYS
    return profile.terms.get(key) or undecided_label(profile)


def terms(profile: CompanyProfile) -> dict[str, str]:
    return {key: term(profile, key) for key in TERM_KEYS}


def fill_terms(text: str, words: Mapping[str, str]) -> str:
    """문구 안의 {production_order} 같은 자리(TERM_KEYS)를 회사별 말로 바꾼다.

    str.format을 쓰지 않는다(문구에 다른 중괄호가 있어도 건드리지 않게).
    """
    for key, value in words.items():
        text = text.replace("{" + key + "}", value)
    return text


def worded(settings: "Settings", text: str) -> str:
    """서버가 만드는 문구(오류 안내 등)를 이 실행 환경 회사의 말로 채운다."""
    return fill_terms(text, terms(profile_for(settings)))


def final_process_name(profile: CompanyProfile) -> str:
    """마지막 공정(이 공정이 끝나면 만든 것으로 본다)의 이름. 공정 목록이 없으면 미정 문구."""
    code = final_process_code(profile)
    for process in profile.standard_processes:
        if process.code == code:
            return process.name
    return undecided_label(profile)


def final_stage_label(profile: CompanyProfile) -> str:
    """화면에서 마지막 단계를 부르는 말. 회사 프로필에 없으면 마지막 공정의 이름."""
    return profile.final_stage_label or final_process_name(profile)


def final_process_code(profile: CompanyProfile) -> str | None:
    """이 공정의 종료 시각을 "포장 완료"(제작 완료)로 본다. 공정 목록이 없으면 None."""
    if profile.packing_process_code:
        return profile.packing_process_code
    return profile.standard_processes[-1].code if profile.standard_processes else None


@dataclass(frozen=True)
class ProcessResolution:
    """양식 공정코드 하나를 표준 공정에 대응시킨 결과.

    status:
      - "passthrough": 회사에 표준 공정 목록이 없다 → 양식 공정코드를 그대로 쓴다.
      - "mapped": 표준 공정에 대응된다(standard에 값). assumed면 임시 연결 [가정].
      - "unmapped": 대응표에 없거나 "대응 없음"으로 적혀 있다 → 계산에서 빼지 말고 빠진 입력값.
    """

    status: Literal["passthrough", "mapped", "unmapped"]
    standard: StandardProcess | None = None
    assumed: bool = False


def load_profile(code: str) -> CompanyProfile:
    if not COMPANY_CODE_PATTERN.fullmatch(code) or code not in installed_companies():
        raise CompanyConfigError("COMPANY 값이 이 실행 환경에 설치된 회사가 아닙니다.")
    module = importlib.import_module(f"app.companies.{code}.profile")
    profile = module.PROFILE
    assert isinstance(profile, CompanyProfile) and profile.code == code
    return profile


def profile_for(settings: "Settings") -> CompanyProfile:
    return load_profile(settings.company)


def with_cad_limits(settings: "Settings") -> "Settings":
    """도면 처리 상한에 회사 기본값을 입힌 설정.

    회사 프로필에 값이 있고 설정값이 코드 기본값 그대로일 때만 회사 값을 쓴다
    (환경변수로 따로 준 값은 그대로 둔다).
    """
    limits = profile_for(settings).cad_limits
    fields = type(settings).model_fields
    changes = {
        name: value
        for name, value in limits.items()
        if getattr(settings, name) == fields[name].default
    }
    return settings.model_copy(update=changes) if changes else settings


def cost_structure(settings: "Settings") -> CostStructure:
    """이 실행 환경의 규칙 원가 구조: 설정값이 있으면 그 값, 없으면 회사 프로필 값."""
    return settings.qte_cost_structure or profile_for(settings).cost_structure


def _process_map_override(settings: "Settings") -> dict[str, str | None]:
    """설정값(COMPANY_PROCESS_MAP)으로 덮어쓴 대응."""
    raw = settings.company_process_map.strip()
    if not raw:
        return {}
    try:
        override = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CompanyConfigError("COMPANY_PROCESS_MAP은 JSON 객체여야 합니다.") from exc
    if not isinstance(override, dict) or not all(
        isinstance(k, str) and (v is None or isinstance(v, str)) for k, v in override.items()
    ):
        raise CompanyConfigError(
            "COMPANY_PROCESS_MAP은 {양식 공정코드: 표준 공정 코드 또는 null} 형식이어야 합니다."
        )
    return override


def process_map(settings: "Settings") -> dict[str, str | None]:
    """프로필 기본 대응표 + 설정값(COMPANY_PROCESS_MAP) 덮어쓰기."""
    merged: dict[str, str | None] = dict(profile_for(settings).form_process_map)
    merged.update(_process_map_override(settings))
    return merged


def resolve_process(settings: "Settings", form_code: str) -> ProcessResolution:
    profile = profile_for(settings)
    if not profile.standard_processes:
        return ProcessResolution("passthrough")
    target = process_map(settings).get(form_code)
    if target is None:
        return ProcessResolution("unmapped")
    assumed = (
        form_code in profile.assumed_process_codes
        and profile.form_process_map.get(form_code) == target
        and form_code not in _process_map_override(settings)
    )
    for process in profile.standard_processes:
        if process.code == target:
            return ProcessResolution("mapped", process, assumed)
    # 대응표가 표준 공정 목록에 없는 코드를 가리킨다 → 대응 없음으로 본다.
    return ProcessResolution("unmapped")
