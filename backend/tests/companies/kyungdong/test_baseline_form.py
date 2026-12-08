"""기초데이터 양식 정의·읽기 단위 테스트 (HUB-01, KD-1). 가상 양식 파일만 쓴다."""

import pytest

from app.baseline_form import (
    CODE_LIST_SHEET,
    MATERIALS,
    MODELS,
    QUOTES,
    SHEET_BY_NAME,
    SHEET_ORDER,
    normalize_form_header,
    read_workbook,
    validate_form_row,
)
from app.order_excel import FileRejected, UploadLimits
from app.permissions import can_view_prices
from tests.companies.kyungdong.company_generators import CODE_LISTS, normal_rows, workbook_bytes

LIMITS = UploadLimits(max_uncompressed_bytes=50_000_000, max_compression_ratio=100, max_rows=20_000)


def test_header_normalization() -> None:
    """KD-1: ★·줄바꿈·전각 공백을 무시하고 헤더를 비교한다."""
    assert normalize_form_header("★ 거래처 코드") == "거래처 코드"
    assert normalize_form_header(" ★거래처\n코드 ") == "거래처 코드"
    assert normalize_form_header("총중량（kg）") == "총중량(kg)"


def test_reads_from_row_7_and_ignores_example_and_formula_rows() -> None:
    """KD-1: 6행 예시와 수식만 있는 행은 읽지 않고, 7행부터 데이터로 읽는다."""
    data = read_workbook(workbook_bytes(), LIMITS)
    models = data.sheets[MODELS].rows
    assert [n for n, _ in models] == [7, 8, 9]
    assert models[0][1]["모델 코드"] == "VM-R1000"
    # 자동계산 열("표준 BOM(자동)")은 읽지 않는다
    assert "표준 BOM(자동)" not in models[0][1]
    assert data.code_lists == CODE_LISTS
    assert {s["sheet"] for s in data.skipped} == {"0_작성안내", "02_사용자"}


def test_empty_sheet_is_skipped() -> None:
    """KD-1: 데이터 행이 없는 시트는 건너뛰고 이유를 남긴다."""
    data = read_workbook(workbook_bytes({MODELS: [], QUOTES: normal_rows()[QUOTES]}), LIMITS)
    assert MODELS not in data.sheets
    assert {"sheet": MODELS, "reason": "데이터 행이 없습니다."} in data.skipped


def test_extra_header_rejected() -> None:
    """KD-1 실패 경로: 양식에 없는 열이 있으면 파일 전체 거부."""
    content = workbook_bytes(sheet_options={MATERIALS: {"extra_headers": ["임의 열"]}})
    with pytest.raises(FileRejected, match="알 수 없는 열: 임의 열"):
        read_workbook(content, LIMITS)


def test_code_column_must_be_text() -> None:
    """KD-1 실패 경로: 코드 열이 숫자 셀이면 오류(앞자리 0 보존)."""
    spec = SHEET_BY_NAME[MODELS]
    row = validate_form_row(
        spec,
        7,
        {"모델 코드": 1000, "모델명": "가상", "제품군": "반응기", "운영 상태": "생산"},
        None,
    )
    assert row.errors == [
        {
            "field": "모델 코드",
            "message": "숫자 셀입니다. 텍스트 형식으로 저장해 주세요(앞자리 0 보존).",
        }
    ]


def test_code_list_check_skipped_without_list() -> None:
    """KD-1: 코드목록이 없으면(파일·DB 모두) 목록 검사를 하지 않는다."""
    spec = SHEET_BY_NAME[MODELS]
    cells = {"모델 코드": "VM-X", "모델명": "가상", "제품군": "없는군", "운영 상태": "생산"}
    assert validate_form_row(spec, 7, cells, None).warnings == []
    assert validate_form_row(spec, 7, cells, CODE_LISTS).warnings == [
        {"field": "제품군", "message": "코드목록에 없는 값입니다."}
    ]


def test_sheet_order_and_price_columns() -> None:
    """KD-1: 확정 순서는 코드목록이 먼저, 금액·원가·비고(21)는 단가 열로 표시."""
    assert SHEET_ORDER[0] == CODE_LIST_SHEET
    assert (
        SHEET_ORDER.index("04_위치") < SHEET_ORDER.index("08_공정") < SHEET_ORDER.index("05_자재")
    )
    prices = [c.header for c in SHEET_BY_NAME[QUOTES].columns if c.price]
    assert prices == ["견적 금액(원)", "실제 원가(원)", "비고"]


@pytest.mark.parametrize(
    ("role", "visible"),
    [
        ("admin", True),
        ("production", True),
        ("estimator", True),
        ("logistics", False),
        ("viewer", False),
        ("unknown", False),
    ],
)
def test_can_view_prices(role: str, visible: bool) -> None:
    """KD-1: 단가·금액·원가 열람은 admin·production·estimator만(승인 2026-11-11)."""
    assert can_view_prices(role) is visible
