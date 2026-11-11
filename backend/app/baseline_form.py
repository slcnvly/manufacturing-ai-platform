"""기초데이터 입력 양식(여러 시트) 정의와 읽기 (HUB-01, KD-1).

양식 구조(시트 이름·헤더·필수 표시·코드목록 그룹 이름)는 커밋 허용 범위다
(docs/decisions.md 2026-11-11).
데이터 행·설계안 행·회사 고유 값은 코드에 넣지 않는다.

공통 규칙(docs/kyungdong-baseline.md 1장): 4행 헤더(★ = 필수), 5행 입력 안내,
6행 작성 예시(읽지 않음),
7행부터 데이터. 자동계산 열과 이번 범위에서 저장하지 않는 열(개인정보 포함)은 읽지 않는다.
코드목록 시트는 3행이 그룹 이름, 4행부터 값이다.

업로드 검증·확정은 app/baseline_import.py, API는 app/hub_baseline.py.
파일 검사(확장자·zip 구조·압축 해제 상한)는 수주 업로드(app/order_excel.py)의 함수를 그대로 쓴다.
"""

import io
import logging
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from openpyxl import load_workbook

from app.order_excel import (
    REQUIRED_MESSAGE,
    TEXT_CODE_MESSAGE,
    UNREADABLE_DETAIL,
    FileRejected,
    UploadLimits,
    display_value,
)
from app.order_excel import _parse_date as parse_date
from app.order_excel import _parse_decimal as parse_decimal
from app.order_excel import _parse_int as parse_int

logger = logging.getLogger(__name__)

Kind = Literal["code", "text", "int", "decimal", "date", "yn"]
Issue = dict[str, str | None]

HEADER_ROW = 4
DATA_START_ROW = 7
CODE_LIST_SHEET = "코드목록"
CODE_LIST_HEADER_ROW = 3

YN_MESSAGE = "Y 또는 N으로 입력해 주세요."
CODE_LIST_WARNING = "코드목록에 없는 값입니다."


@dataclass(frozen=True)
class FormColumn:
    """양식 열 하나. field가 None이면 읽지 않는다(자동계산·저장하지 않는 열·개인정보)."""

    header: str
    field: str | None = None
    kind: Kind = "text"
    # ★ 필수: 비면 오류
    required: bool = False
    # ★ 필수지만 비면 경고만 [가정](양식이 나중 입력을 허용하는 열)
    soft_required: bool = False
    max_length: int | None = None
    # 코드목록 그룹 이름. 목록에 없는 값은 경고
    code_group: str | None = None
    # 단가·금액·원가(또는 그 내역이 들어가는 열). permissions.can_view_prices 역할에만 보여준다.
    price: bool = False

    @property
    def starred(self) -> bool:
        return self.required or self.soft_required


@dataclass(frozen=True)
class Reference:
    """다른 시트 코드 참조. 대상은 같은 파일의 정상 행 또는 DB에 확정된 행."""

    fields: tuple[str, ...]
    target: str
    header: str
    # 없으면 경고만(기본은 오류)
    soft: bool = False


@dataclass(frozen=True)
class SheetSpec:
    name: str
    title: str
    key: tuple[str, ...]
    columns: tuple[FormColumn, ...]
    refs: tuple[Reference, ...] = ()

    @property
    def read_columns(self) -> tuple[FormColumn, ...]:
        return tuple(c for c in self.columns if c.field is not None)

    def header_of(self, field_name: str) -> str:
        for column in self.columns:
            if column.field == field_name:
                return column.header
        return field_name


def _c(header: str, field_name: str | None = None, kind: Kind = "text", **kw: Any) -> FormColumn:
    return FormColumn(header, field_name, kind, **kw)


def _skip(header: str) -> FormColumn:
    return FormColumn(header)


# 참조 대상 시트 이름
PARTNERS = "03_거래처"
LOCATIONS = "04_위치"
MATERIALS = "05_자재"
MODELS = "06_제품모델"
BOM_TEMPLATES = "07-1_표준BOM"
BOM_LINES = "07-2_표준BOM상세"
PROCESSES = "08_공정"
QUOTE_RATES = "17_견적단가기준"
DRAWINGS = "20_도면수주매핑"
QUOTES = "21_견적이력"

# 이번 범위(KD-1) 시트. 순서 = 확정 순서(참조 대상이 먼저).
# 04↔08은 두 단계(위치 먼저, 공정 후 연결).
SHEETS: tuple[SheetSpec, ...] = (
    SheetSpec(
        PARTNERS,
        "3. 거래처 (고객사·공급사·외주가공)",
        ("customer_code",),
        (
            _c("거래처 코드", "customer_code", "code", required=True, max_length=50),
            _c("거래처명", "customer_name", required=True, max_length=200),
            _c("구분", "partner_type", required=True, max_length=50, code_group="거래처 구분"),
            _c("유형", "partner_kind", required=True, max_length=50, code_group="거래처 유형"),
            # 아래 열은 이번 범위에서 저장하지 않는다.
            # 담당자명·연락처·이메일은 개인정보라 읽지도 않는다.
            _skip("고객 업종"),
            _skip("사업자등록번호"),
            _skip("담당자명"),
            _skip("연락처"),
            _skip("이메일"),
            _skip("납품 주소"),
            _skip("고객 특기사양(요약)"),
            _skip("등급"),
            _skip("비고"),
        ),
    ),
    SheetSpec(
        LOCATIONS,
        "4. 작업장·보관위치",
        ("location_code",),
        (
            _c("위치 코드", "location_code", "code", required=True, max_length=50),
            _c("위치명", "location_name", required=True, max_length=200),
            _c("유형", "location_type", required=True, max_length=50, code_group="위치 유형"),
            _c("관련 공정", "related_process_code", "code", max_length=50),
            _c("건물·구역", "building_area", max_length=200),
            _c("비고", "remarks", max_length=1000),
        ),
        # 공정은 위치 다음에 확정하므로 없어도 경고만 하고, 공정 확정 후 연결한다.
        (Reference(("related_process_code",), PROCESSES, "관련 공정", soft=True),),
    ),
    SheetSpec(
        PROCESSES,
        "8. 공정",
        ("process_code",),
        (
            _c("공정 코드", "process_code", "code", required=True, max_length=50),
            _c("공정명", "process_name", required=True, max_length=100),
            _c("공정 순서", "sequence", "int", required=True),
            _c("표준 공수(h)", "standard_hours", "decimal"),
            _c("작업장", "work_center_code", "code", max_length=50),
            # 사용자(02) 시트는 업로드하지 않으므로 담당자 로그인 ID는 저장하지 않는다.
            _skip("담당자(로그인 ID)"),
            _c(
                "데이터 수집 방식",
                "collection_method",
                required=True,
                max_length=50,
                code_group="데이터 수집 방식",
            ),
            _c("수집 항목", "collected_items", max_length=500),
            _c("작업표준서 번호", "work_standard_no", max_length=100),
            _c("스마트패드 작업지시", "smartpad_order", "yn"),
            _c("비고", "remarks", max_length=1000),
        ),
        (Reference(("work_center_code",), LOCATIONS, "작업장"),),
    ),
    SheetSpec(
        MATERIALS,
        "5. 자재 (판재·파이프·플랜지·구매품)",
        ("item_code",),
        (
            _c("자재 코드", "item_code", "code", required=True, max_length=50),
            _c("자재명", "item_name", required=True, max_length=200),
            _c("재질", "material_grade", required=True, max_length=100, code_group="재질"),
            _c("형태", "material_form", required=True, max_length=50, code_group="자재 형태"),
            _c("두께(mm)", "thickness_mm", "decimal"),
            _c("규격", "spec", max_length=200),
            _c("단위", "default_unit", required=True, max_length=20, code_group="단위"),
            _c("주 공급 거래처", "primary_supplier_code", "code", max_length=50),
            _skip("공급처명(자동)"),
            _c("Heat No. 관리", "heat_no_managed", "yn"),
            _c("안전재고", "safety_stock", "decimal"),
            _c("기본 보관위치", "default_location_code", "code", max_length=50),
            _c("비고", "remarks", max_length=1000),
        ),
        (
            Reference(("primary_supplier_code",), PARTNERS, "주 공급 거래처"),
            Reference(("default_location_code",), LOCATIONS, "기본 보관위치"),
        ),
    ),
    SheetSpec(
        MODELS,
        "6. 제품군·모델 (견적·통계 집계 단위)",
        ("model_code",),
        (
            _c("모델 코드", "model_code", "code", required=True, max_length=50),
            _c("모델명", "model_name", required=True, max_length=200),
            _c("제품군", "product_family", required=True, max_length=50, code_group="제품군"),
            _c("용량 범위", "capacity_range", max_length=100),
            _c("설계 압력", "design_pressure", max_length=100),
            _c("설계 온도", "design_temperature", max_length=100),
            _c("주 재질", "main_material", max_length=100, code_group="재질"),
            _c("CAD 도면 분류명", "cad_category", max_length=200),
            _skip("표준 BOM(자동)"),
            _c(
                "운영 상태",
                "operating_status",
                required=True,
                max_length=20,
                code_group="운영 상태",
            ),
            _c("비고", "remarks", max_length=1000),
        ),
    ),
    SheetSpec(
        BOM_TEMPLATES,
        "7-1. 제품군별 표준 BOM 템플릿 — 헤더",
        ("template_code", "version"),
        (
            _c("템플릿 코드", "template_code", "code", required=True, max_length=50),
            _c("모델 코드", "model_code", "code", required=True, max_length=50),
            _skip("모델명(자동)"),
            _c("버전", "version", "int", required=True),
            _c("유효 시작일", "valid_from", "date", required=True),
            _c("기준 용량", "base_capacity", max_length=100),
            _c("근거 수주번호", "source_order_nos", max_length=500),
            _skip("상세 건수(자동)"),
            _c("비고", "remarks", max_length=1000),
        ),
        (Reference(("model_code",), MODELS, "모델 코드"),),
    ),
    SheetSpec(
        BOM_LINES,
        "7-2. 표준 BOM — 부위·자재 상세",
        ("template_code", "version", "part", "material_code"),
        (
            _c("템플릿 코드", "template_code", "code", required=True, max_length=50),
            _c("버전", "version", "int", required=True),
            _c("부위", "part", required=True, max_length=50, code_group="BOM 부위"),
            _c("자재 코드", "material_code", "code", required=True, max_length=50),
            _skip("자재명(자동)"),
            _c("기준 수량", "base_quantity", "decimal", required=True),
            _c("단위", "unit", required=True, max_length=20, code_group="단위"),
            _c("수량 산식", "quantity_formula", max_length=500),
            _c("주 공정", "main_process_code", "code", required=True, max_length=50),
            _c("객체인식 클래스", "detection_class", max_length=100),
            _c("비고", "remarks", max_length=1000),
        ),
        (
            Reference(("template_code", "version"), BOM_TEMPLATES, "템플릿 코드"),
            Reference(("material_code",), MATERIALS, "자재 코드"),
            Reference(("main_process_code",), PROCESSES, "주 공정"),
        ),
    ),
    SheetSpec(
        QUOTE_RATES,
        "17. 견적 단가 기준 (재질·임률·외주·간접비) — 관리자 이상 열람",
        ("rate_type", "target_code", "valid_from"),
        (
            _c("단가 유형", "rate_type", required=True, max_length=50, code_group="단가 유형"),
            _c("대상 코드", "target_code", required=True, max_length=100),
            _c("대상명·설명", "target_name", max_length=200),
            _c("단가", "unit_price", "decimal", required=True, price=True),
            _c("단가 단위", "price_unit", required=True, max_length=50),
            _c("유효 시작일", "valid_from", "date", required=True),
            _c("유효 종료일", "valid_to", "date"),
            _c("근거", "basis", max_length=500, price=True),
            _c("비고", "remarks", max_length=1000, price=True),
        ),
    ),
    SheetSpec(
        DRAWINGS,
        "20. 도면번호 ↔ 수주번호 매핑",
        ("drawing_no", "revision", "order_no"),
        (
            _c("도면번호", "drawing_no", "code", required=True, max_length=100),
            _c("Rev", "revision", required=True, max_length=50),
            # 과거 도면은 수주번호가 없는 경우가 많아 비면 경고만 [가정]
            _c("수주번호", "order_no", soft_required=True, max_length=100),
            _c("제작번호", "manufacturing_no", max_length=100),
            _c("모델 코드", "model_code", "code", max_length=50),
            _c("도면 유형", "drawing_type", required=True, max_length=50, code_group="도면 유형"),
            _c("최신 Rev", "is_latest", "yn"),
            _c("파일 형식", "file_format", required=True, max_length=20, code_group="파일 형식"),
            _c("DWG 원본 보유", "has_dwg_original", "yn"),
            _c("파일명(도면함 기준)", "file_name", max_length=500),
            _c("비고", "remarks", max_length=1000),
        ),
        (Reference(("model_code",), MODELS, "모델 코드"),),
    ),
    SheetSpec(
        QUOTES,
        "21. 과거 견적 이력 (CAD 견적 AI 학습·견적 정확도 KPI)",
        ("quote_no",),
        (
            _c("견적번호", "quote_no", "code", required=True, max_length=100),
            _c("견적일", "quote_date", "date", required=True),
            _c("수주번호", "order_no", max_length=100),
            _c("수주 여부", "is_ordered", "yn"),
            _c("고객 코드", "customer_code", "code", max_length=50),
            _c("모델 코드", "model_code", "code", max_length=50),
            _c("도면번호", "drawing_no", "code", max_length=100),
            _c("주 재질", "main_material", max_length=100, code_group="재질"),
            _c("총중량(kg)", "total_weight_kg", "decimal"),
            _c("주요 치수", "main_dimensions", max_length=200),
            _c("견적 금액(원)", "quote_amount", "decimal", required=True, price=True),
            _c("실제 원가(원)", "actual_cost", "decimal", price=True),
            _skip("오차율(자동)"),
            _c("원본 파일명", "source_file_name", max_length=500),
            # 비고에는 원가 내역이 들어 있어 금액 열과 같이 다룬다. Agent에는 보내지 않는다.
            _c("비고", "remarks", max_length=4000, price=True),
        ),
        (
            Reference(("customer_code",), PARTNERS, "고객 코드"),
            Reference(("model_code",), MODELS, "모델 코드"),
            Reference(("drawing_no",), DRAWINGS, "도면번호", soft=True),
        ),
    ),
)
SHEET_BY_NAME = {s.name: s for s in SHEETS}
# 코드목록이 가장 먼저 확정된다.
SHEET_ORDER = (CODE_LIST_SHEET, *(s.name for s in SHEETS))

# 양식에 있지만 이번 범위(KD-1)에서 가져오지 않는 시트.
# 02 사용자 시트는 업로드하지 않는다(승인 결정).
OUT_OF_SCOPE_SHEETS = frozenset(
    {
        "0_작성안내",
        "00_진행현황",
        "01_회사정보",
        "02_사용자",
        "09_설비",
        "10_용접사자격",
        "11_WPS",
        "12_검사기준",
        "13_불량유형",
        "14_센서매핑",
        "15_점검교정계획",
        "16_KPI목표",
        "18_자재기초재고",
        "19_진행중수주",
        "22_RAG문서",
        "23_공통코드확인",
    }
)
OUT_OF_SCOPE_REASON = "이번 범위가 아닌 시트라 가져오지 않았습니다."
UNKNOWN_SHEET_REASON = "양식에 없는 시트라 가져오지 않았습니다."
EMPTY_SHEET_REASON = "데이터 행이 없습니다."

_SPACES = re.compile(r"\s+")


def normalize_form_header(value: object) -> str:
    """헤더 비교용: ★ 제거, NFKC, 공백·줄바꿈을 한 칸으로."""
    text = unicodedata.normalize("NFKC", str(value)).replace("★", "")
    return _SPACES.sub(" ", text).strip()


@dataclass
class SheetRows:
    name: str
    # (엑셀 행 번호, 헤더 → 셀 값). 읽는 열이 모두 빈 행은 제외한다.
    rows: list[tuple[int, dict[str, Any]]]


@dataclass
class WorkbookData:
    # 코드목록 시트가 있으면 그룹 → 값 목록(순서 유지), 없으면 None
    code_lists: dict[str, list[str]] | None
    code_list_columns: dict[str, int] = field(default_factory=dict)
    sheets: dict[str, SheetRows] = field(default_factory=dict)
    skipped: list[dict[str, str]] = field(default_factory=list)


def _is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def read_workbook(content: bytes, limits: UploadLimits) -> WorkbookData:
    """양식 파일을 읽는다. 양식과 다른 헤더는 FileRejected(파일 전체 거부)."""
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl은 손상 파일에 여러 종류의 예외를 낸다.
        logger.warning("baseline excel unreadable: %s", type(exc).__name__)
        raise FileRejected(UNREADABLE_DETAIL) from None
    try:
        return _read(workbook, limits)
    except FileRejected:
        raise
    except Exception as exc:
        logger.warning("baseline excel unreadable: %s", type(exc).__name__)
        raise FileRejected(UNREADABLE_DETAIL) from None
    finally:
        workbook.close()


def _read(workbook: Any, limits: UploadLimits) -> WorkbookData:
    data = WorkbookData(code_lists=None)
    total = 0
    for raw_name in workbook.sheetnames:
        name = unicodedata.normalize("NFKC", str(raw_name)).strip()
        worksheet = workbook[raw_name]
        if name == CODE_LIST_SHEET:
            data.code_lists, data.code_list_columns = _read_code_lists(worksheet)
            continue
        spec = SHEET_BY_NAME.get(name)
        if spec is None:
            reason = OUT_OF_SCOPE_REASON if name in OUT_OF_SCOPE_SHEETS else UNKNOWN_SHEET_REASON
            data.skipped.append({"sheet": name, "reason": reason})
            continue
        rows = _read_sheet(spec, worksheet.iter_rows(min_row=HEADER_ROW, values_only=True))
        if not rows:
            data.skipped.append({"sheet": name, "reason": EMPTY_SHEET_REASON})
            continue
        total += len(rows)
        if total > limits.max_rows:
            raise FileRejected(f"데이터 행 수가 상한({limits.max_rows:,}행)을 넘습니다.")
        data.sheets[name] = SheetRows(name, rows)
    if not data.sheets and not data.code_lists:
        raise FileRejected(
            "가져올 수 있는 시트가 없습니다. 기초데이터 양식 파일인지 확인해 주세요."
        )
    return data


def _read_code_lists(worksheet: Any) -> tuple[dict[str, list[str]], dict[str, int]]:
    rows = worksheet.iter_rows(min_row=CODE_LIST_HEADER_ROW, values_only=True)
    header = next(rows, None) or ()
    groups: dict[int, str] = {}
    for index, value in enumerate(header):
        if not _is_blank(value):
            groups[index] = normalize_form_header(value)
    lists: dict[str, list[str]] = {g: [] for g in groups.values()}
    for values in rows:
        for index, group in groups.items():
            value = values[index] if index < len(values) else None
            if not _is_blank(value):
                text = display_value(value).strip()
                if text not in lists[group]:
                    lists[group].append(text)
    columns = {group: index + 1 for index, group in groups.items()}
    return lists, columns


def _read_sheet(
    spec: SheetSpec, rows: Iterator[tuple[Any, ...]]
) -> list[tuple[int, dict[str, Any]]]:
    header_row = next(rows, None)
    if header_row is None:
        raise FileRejected(f"{spec.name}: 헤더 행(4행)이 없습니다.")
    positions = _header_positions(spec, header_row)
    read = spec.read_columns
    result: list[tuple[int, dict[str, Any]]] = []
    for offset, values in enumerate(rows, start=HEADER_ROW + 1):
        if offset < DATA_START_ROW:
            continue  # 5행 입력 안내, 6행 작성 예시
        cells = {
            c.header: values[positions[c.header]] if positions[c.header] < len(values) else None
            for c in read
        }
        if all(_is_blank(v) for v in cells.values()):
            continue
        result.append((offset, cells))
    return result


def _header_positions(spec: SheetSpec, header_row: tuple[Any, ...]) -> dict[str, int]:
    known = {c.header for c in spec.columns}
    positions: dict[str, int] = {}
    unknown: list[str] = []
    duplicated: list[str] = []
    for index, value in enumerate(header_row):
        if _is_blank(value):
            continue
        header = normalize_form_header(value)
        if header not in known:
            unknown.append(header)
        elif header in positions:
            duplicated.append(header)
        else:
            positions[header] = index
    missing = [c.header for c in spec.columns if c.header not in positions]
    problems = []
    if missing:
        problems.append("없는 열: " + ", ".join(missing))
    if duplicated:
        problems.append("중복 열: " + ", ".join(duplicated))
    if unknown:
        problems.append("알 수 없는 열: " + ", ".join(unknown))
    if problems:
        raise FileRejected(f"{spec.name} 시트 헤더가 양식과 다릅니다. " + " / ".join(problems))
    return positions


# ---------------------------------------------------------------- 행 형식 검증


@dataclass
class FormRow:
    row_number: int
    raw_values: dict[str, str]
    values: dict[str, Any]
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)
    # DB와 비교한 결과(insert / update / unchanged)와 변경 전후 {헤더: {"before", "after"}}
    action: str | None = None
    changes: dict[str, dict[str, str | None]] | None = None

    def error(self, header: str | None, message: str) -> None:
        self.errors.append({"field": header, "message": message})

    def warn(self, header: str | None, message: str) -> None:
        self.warnings.append({"field": header, "message": message})


def _parse_yn(value: object) -> tuple[bool | None, str | None]:
    if _is_blank(value):
        return None, None
    text = str(value).strip().upper()
    if text == "Y":
        return True, None
    if text == "N":
        return False, None
    return None, YN_MESSAGE


def _parse_code(value: object) -> tuple[str | None, str | None]:
    if _is_blank(value):
        return None, None
    if not isinstance(value, str):
        return None, TEXT_CODE_MESSAGE
    return value.strip(), None


def _parse_text(value: object) -> tuple[str | None, str | None]:
    if _is_blank(value):
        return None, None
    return display_value(value).strip(), None


def _json_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


def validate_form_row(
    spec: SheetSpec,
    row_number: int,
    cells: dict[str, Any],
    code_lists: dict[str, list[str]] | None,
) -> FormRow:
    """행 하나의 형식 검증. values에는 JSON으로 저장할 수 있는 값만 넣는다."""
    row = FormRow(row_number, {h: display_value(v) for h, v in cells.items()}, {})
    for column in spec.read_columns:
        assert column.field is not None
        raw = cells.get(column.header)
        parsed: Any
        error: str | None
        if column.kind == "code":
            parsed, error = _parse_code(raw)
        elif column.kind == "text":
            parsed, error = _parse_text(raw)
        elif column.kind == "int":
            parsed, error = parse_int(raw)
        elif column.kind == "decimal":
            parsed, error = parse_decimal(raw)
        elif column.kind == "date":
            parsed, error = parse_date(raw)
        else:
            parsed, error = _parse_yn(raw)
        if error is None and parsed is None:
            if column.required:
                error = REQUIRED_MESSAGE
            elif column.soft_required:
                row.warn(column.header, REQUIRED_MESSAGE)
        if (
            error is None
            and isinstance(parsed, str)
            and column.max_length is not None
            and len(parsed) > column.max_length
        ):
            error = f"{column.max_length}자 이하로 입력해 주세요."
        if error is not None:
            row.error(column.header, error)
            continue
        if parsed is None:
            continue
        if column.code_group and code_lists is not None:
            allowed = code_lists.get(column.code_group)
            if allowed is not None and str(parsed) not in allowed:
                row.warn(column.header, CODE_LIST_WARNING)
        row.values[column.field] = _json_value(parsed)
    _sheet_rules(spec.name, row)
    return row


def _negative(row: FormRow, spec_name: str, field_name: str, *, allow_zero: bool = True) -> None:
    value = row.values.get(field_name)
    if value is None:
        return
    number = Decimal(value)
    if number < 0 or (not allow_zero and number == 0):
        header = SHEET_BY_NAME[spec_name].header_of(field_name)
        row.error(header, "0 이상이어야 합니다." if allow_zero else "0보다 커야 합니다.")
        del row.values[field_name]


def _sheet_rules(name: str, row: FormRow) -> None:
    """시트별 범위·조건부 필수 규칙."""
    v = row.values
    if name == MATERIALS:
        _negative(row, name, "thickness_mm")
        _negative(row, name, "safety_stock")
        if v.get("material_form") == "판재" and "thickness_mm" not in v:
            row.warn("두께(mm)", "판재는 두께가 필요합니다.")
    elif name == PROCESSES:
        _negative(row, name, "standard_hours")
    elif name == BOM_LINES:
        _negative(row, name, "base_quantity")
    elif name == QUOTE_RATES:
        _negative(row, name, "unit_price")
        start, end = v.get("valid_from"), v.get("valid_to")
        if start is not None and end is not None and end < start:
            row.error("유효 종료일", "유효 종료일이 유효 시작일보다 빠릅니다.")
            del v["valid_to"]
    elif name == QUOTES:
        _negative(row, name, "quote_amount")
        _negative(row, name, "actual_cost")
        if v.get("is_ordered") is True and "actual_cost" not in v:
            row.warn("실제 원가(원)", "수주된 견적은 실제 원가가 필요합니다(견적 정확도 계산).")


def key_of(spec: SheetSpec, values: dict[str, Any]) -> tuple[Any, ...] | None:
    """업무 키. 키 필드가 비어 있으면 None(20 시트의 수주번호는 빈 값을 ""로 본다)."""
    key: list[Any] = []
    for name in spec.key:
        value = values.get(name)
        if value is None:
            if spec.name == DRAWINGS and name == "order_no":
                value = ""
            else:
                return None
        key.append(value)
    return tuple(key)
