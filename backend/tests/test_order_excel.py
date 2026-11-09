"""수주 엑셀 파일 검사·행 검증 단위 테스트 (HUB-01). DB를 쓰지 않는다. 데이터는 synthetic."""

import io
import unicodedata
import zipfile
from datetime import date, datetime
from typing import Any

import pytest

from app.order_excel import (
    DATE_FORMAT_MESSAGE,
    HEADERS,
    NOT_XLSX_DETAIL,
    REQUIRED_MESSAGE,
    TEXT_CODE_MESSAGE,
    XLSX_ONLY_DETAIL,
    FileRejected,
    UploadLimits,
    check_file_name,
    inspect_container,
    read_sheet,
    safe_file_name,
    validate_row,
)
from simulator.orders import (
    OLE_SAMPLE,
    case_header_whitespace,
    case_missing_required_column,
    case_no_order_sheet,
    case_normal,
    many_rows,
    normal_rows,
    workbook_bytes,
)

LIMITS = UploadLimits(
    max_uncompressed_bytes=50 * 1024 * 1024, max_compression_ratio=100, max_rows=20
)


def _cells(**overrides: Any) -> dict[str, Any]:
    base = dict(zip(HEADERS, normal_rows(1)[0], strict=True))
    base.update(overrides)
    return base


def _messages(cells: dict[str, Any]) -> list[tuple[str | None, str]]:
    return [(e["field"], str(e["message"])) for e in validate_row(cells).errors]


# ---------------------------------------------------------------- 파일 이름·형식


@pytest.mark.parametrize("name", ["a.xls", "a.XLSM", "a.xlsb", "dir/a.xls"])
def test_hub01_old_and_macro_extensions_ask_for_xlsx(name: str) -> None:
    with pytest.raises(FileRejected, match=XLSX_ONLY_DETAIL):
        check_file_name(name)


@pytest.mark.parametrize("name", ["a.csv", "a", "a.xlsx.txt", None])
def test_hub01_other_extensions_rejected(name: str | None) -> None:
    with pytest.raises(FileRejected, match=NOT_XLSX_DETAIL):
        check_file_name(name)


def test_hub01_xlsx_extension_accepted_case_insensitive() -> None:
    check_file_name("수주.XLSX")


def test_hub01_file_name_strips_path_components() -> None:
    assert safe_file_name("../../etc/a.xlsx") == "a.xlsx"
    assert safe_file_name("C:\\Users\\x\\a.xlsx") == "a.xlsx"
    assert safe_file_name("") == "(이름 없음)"


def test_hub01_ole_content_is_old_excel() -> None:
    """확장자를 .xlsx로 바꾼 .xls 파일도 내용으로 감지한다."""
    with pytest.raises(FileRejected, match=XLSX_ONLY_DETAIL):
        inspect_container(OLE_SAMPLE, LIMITS)


def test_hub01_non_zip_content_rejected() -> None:
    with pytest.raises(FileRejected, match=NOT_XLSX_DETAIL):
        inspect_container(b"order_no,line_no\n1,1\n", LIMITS)


def test_hub01_zip_without_workbook_rejected() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("readme.txt", "가상")
    with pytest.raises(FileRejected, match=NOT_XLSX_DETAIL):
        inspect_container(buffer.getvalue(), LIMITS)


def _with_member(content: bytes, name: str, data: bytes) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(content))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            payload = source.read(info.filename)
            if info.filename == name:
                payload = data
            target.writestr(info.filename, payload)
        if name not in source.namelist():
            target.writestr(name, data)
    return buffer.getvalue()


def test_hub01_zip_bomb_ratio_rejected() -> None:
    """압축 비율이 상한(100배)을 넘는 항목이 있으면 압축을 풀기 전에 거부한다."""
    bomb = _with_member(case_normal(), "xl/media/zeros.bin", b"\x00" * (2 * 1024 * 1024))
    with pytest.raises(FileRejected, match="압축 비율"):
        inspect_container(bomb, LIMITS)


def test_hub01_uncompressed_total_limit() -> None:
    content = case_normal()
    total = sum(i.file_size for i in zipfile.ZipFile(io.BytesIO(content)).infolist())
    inspect_container(content, UploadLimits(total, 100, 20))
    with pytest.raises(FileRejected, match="압축을 푼 크기"):
        inspect_container(content, UploadLimits(total - 1, 100, 20))


def test_hub01_macro_enabled_content_rejected() -> None:
    """이름이 .xlsx여도 매크로 포함 형식(content type)이면 거부한다."""
    content = case_normal()
    types = zipfile.ZipFile(io.BytesIO(content)).read("[Content_Types].xml")
    macro = types.replace(b"spreadsheetml.sheet.main+xml", b"sheet.macroEnabled.main+xml")
    assert macro != types
    with pytest.raises(FileRejected, match=XLSX_ONLY_DETAIL):
        inspect_container(_with_member(content, "[Content_Types].xml", macro), LIMITS)


def test_hub01_corrupt_workbook_rejected() -> None:
    broken = _with_member(case_normal(), "xl/workbook.xml", b"<not-xml")
    inspect_container(broken, LIMITS)
    with pytest.raises(FileRejected, match="읽을 수 없습니다"):
        read_sheet(broken, LIMITS)


def test_hub01_xml_entity_expansion_rejected() -> None:
    """defusedxml: 엔티티 선언이 있는 XML(billion laughs류)은 읽지 않는다."""
    evil = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">'
        b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
        b'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">&b;</workbook>'
    )
    with pytest.raises(FileRejected, match="읽을 수 없습니다"):
        read_sheet(_with_member(case_normal(), "xl/workbook.xml", evil), LIMITS)


# ---------------------------------------------------------------- 시트·헤더·행 수


def test_hub01_reads_order_sheet_and_rows() -> None:
    sheet = read_sheet(case_normal(), UploadLimits(50 * 1024 * 1024, 100, 20_000))
    assert sheet.sheet_name == "수주"
    assert len(sheet.rows) == 30
    assert sheet.rows[0][0] == 2  # 헤더가 1행
    assert set(sheet.rows[0][1]) == set(HEADERS)


def test_hub01_prefers_order_sheet_even_if_not_first() -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    first = workbook.active
    assert first is not None
    first.title = "안내"
    first.append(["가상 안내"])
    order = workbook.create_sheet(" 수주 ")
    order.append(list(HEADERS))
    order.append(normal_rows(1)[0])
    buffer = io.BytesIO()
    workbook.save(buffer)
    sheet = read_sheet(buffer.getvalue(), LIMITS)
    assert sheet.sheet_name == " 수주 "
    assert len(sheet.rows) == 1


def test_hub01_no_order_sheet_reads_first_sheet() -> None:
    sheet = read_sheet(case_no_order_sheet(), LIMITS)
    assert sheet.sheet_name == "Sheet1"
    assert len(sheet.rows) == 5


def test_hub01_missing_required_column_rejects_file() -> None:
    with pytest.raises(FileRejected, match="필수 컬럼 없음: 수량"):
        read_sheet(case_missing_required_column(), LIMITS)


def test_hub01_header_whitespace_and_nfd_normalized() -> None:
    sheet = read_sheet(case_header_whitespace(), LIMITS)
    assert set(sheet.rows[0][1]) == set(HEADERS)
    assert all(not validate_row(cells).errors for _, cells in sheet.rows)


def test_hub01_optional_columns_may_be_absent() -> None:
    required = ["수주번호", "행번호", "수주일자", "거래처코드", "품목코드", "수량"]
    data = [[v for h, v in zip(HEADERS, r, strict=True) if h in required] for r in normal_rows(3)]
    sheet = read_sheet(workbook_bytes(data, headers=required), LIMITS)
    assert set(sheet.rows[0][1]) == set(required)


@pytest.mark.parametrize(
    ("headers", "message"),
    [
        ([*HEADERS, "할인율"], "알 수 없는 컬럼: 할인율"),
        ([*HEADERS, "수량"], "중복 컬럼: 수량"),
    ],
)
def test_hub01_unknown_or_duplicate_header_rejects_file(headers: list[str], message: str) -> None:
    rows = [[*r, None] for r in normal_rows(2)]
    with pytest.raises(FileRejected, match=message):
        read_sheet(workbook_bytes(rows, headers=headers), LIMITS)


def test_hub01_empty_sheet_rejected() -> None:
    with pytest.raises(FileRejected, match="데이터 행이 없습니다"):
        read_sheet(workbook_bytes([]), LIMITS)


def test_hub01_blank_rows_are_skipped() -> None:
    data = normal_rows(2)
    data.insert(1, [None] * len(HEADERS))
    data.insert(1, ["  "] + [None] * (len(HEADERS) - 1))
    sheet = read_sheet(workbook_bytes(data), LIMITS)
    assert [n for n, _ in sheet.rows] == [2, 5]


def test_hub01_row_limit_boundary_small() -> None:
    limits = UploadLimits(50 * 1024 * 1024, 100, 5)
    assert len(read_sheet(workbook_bytes(many_rows(5)), limits).rows) == 5
    with pytest.raises(FileRejected, match="상한\\(5행\\)"):
        read_sheet(workbook_bytes(many_rows(6)), limits)


def test_hub01_row_limit_boundary_default_20000() -> None:
    """기본 상한 20,000행: 정확히 20,000행은 통과, 20,001행은 거부(실제 크기 파일)."""
    limits = UploadLimits(50 * 1024 * 1024, 100, 20_000)
    over = workbook_bytes(many_rows(20_001))
    inspect_container(over, limits)
    with pytest.raises(FileRejected, match="상한\\(20,000행\\)"):
        read_sheet(over, limits)
    exact = workbook_bytes(many_rows(20_000))
    inspect_container(exact, limits)
    assert len(read_sheet(exact, limits).rows) == 20_000


# ---------------------------------------------------------------- 행 검증


def test_hub01_normal_row_values() -> None:
    result = validate_row(
        _cells(
            수량=1234.5, 단가=0.1, 수주일자=datetime(2026, 11, 9), 납기일=None, 단위=None, 비고=None
        )
    )
    assert result.errors == []
    assert result.values["quantity"] == "1234.5"
    assert result.values["unit_price"] == "0.1"  # float 오차 없이 Decimal 문자열
    assert result.values["order_date"] == "2026-11-09"
    assert "unit" not in result.values
    assert result.raw_values["수주일자"] == "2026-11-09"


@pytest.mark.parametrize("header", ["수주번호", "거래처코드", "품목코드", "도면번호", "견적번호"])
def test_hub01_numeric_code_cell_is_row_error(header: str) -> None:
    assert (header, TEXT_CODE_MESSAGE) in _messages(_cells(**{header: 1001}))


def test_hub01_code_whitespace_stripped() -> None:
    result = validate_row(_cells(수주번호="  SO-1  ", 품목코드="\tITM-0001 "))
    assert result.values["order_no"] == "SO-1"
    assert result.values["item_code"] == "ITM-0001"


def test_hub01_leading_zero_text_code_preserved() -> None:
    assert validate_row(_cells(거래처코드="0071")).values["customer_code"] == "0071"


@pytest.mark.parametrize(
    "header", ["수주번호", "행번호", "수주일자", "거래처코드", "품목코드", "수량"]
)
def test_hub01_required_value_missing(header: str) -> None:
    assert (header, REQUIRED_MESSAGE) in _messages(_cells(**{header: "  "}))


@pytest.mark.parametrize("value", ["2026/11/09", 20261109, "2026.11.09", "09-11-2026", "2026-1-9"])
def test_hub01_wrong_date_format(value: object) -> None:
    assert ("수주일자", DATE_FORMAT_MESSAGE) in _messages(_cells(수주일자=value))


@pytest.mark.parametrize("value", ["2026-13-01", "2026-02-30"])
def test_hub01_nonexistent_date(value: str) -> None:
    assert ("수주일자", "존재하지 않는 날짜입니다.") in _messages(_cells(수주일자=value))


def test_hub01_date_text_and_cell_accepted() -> None:
    assert validate_row(_cells(수주일자="2026-11-09", 납기일=None)).values["order_date"] == (
        "2026-11-09"
    )
    assert validate_row(_cells(수주일자=date(2026, 11, 9), 납기일=None)).errors == []


def test_hub01_datetime_with_time_rejected() -> None:
    messages = _messages(_cells(수주일자=datetime(2026, 11, 9, 13, 5)))
    assert any(f == "수주일자" and "시각이 포함된" in m for f, m in messages)


@pytest.mark.parametrize(("value", "ok"), [(-5, False), (0, False), ("0.001", True), (1, True)])
def test_hub01_quantity_must_be_positive(value: object, ok: bool) -> None:
    messages = _messages(_cells(수량=value))
    assert (("수량", "수량은 0보다 커야 합니다.") not in messages) == ok


@pytest.mark.parametrize("value", ["abc", "1,000", "NaN", "Infinity", True])
def test_hub01_quantity_not_number(value: object) -> None:
    assert ("수량", "숫자로 입력해 주세요.") in _messages(_cells(수량=value))


def test_hub01_negative_unit_price() -> None:
    assert ("단가", "단가는 0 이상이어야 합니다.") in _messages(_cells(단가=-1))
    assert validate_row(_cells(단가=0)).errors == []


@pytest.mark.parametrize(
    ("value", "ok"), [(1, True), ("3", True), (2.0, True), (0, False), (1.5, False), ("a", False)]
)
def test_hub01_line_no_positive_integer(value: object, ok: bool) -> None:
    messages = _messages(_cells(행번호=value))
    assert (("행번호", "1 이상의 정수로 입력해 주세요.") not in messages) == ok


def test_hub01_due_date_before_order_date() -> None:
    messages = _messages(_cells(수주일자="2026-11-09", 납기일="2026-11-08"))
    assert ("납기일", "납기일이 수주일자보다 빠릅니다.") in messages
    assert validate_row(_cells(수주일자="2026-11-09", 납기일="2026-11-09")).errors == []


def test_hub01_length_limits() -> None:
    assert ("수주번호", "50자 이하로 입력해 주세요.") in _messages(_cells(수주번호="S" * 51))
    assert validate_row(_cells(수주번호="S" * 50)).errors == []
    assert ("비고", "500자 이하로 입력해 주세요.") in _messages(_cells(비고="가" * 501))


def test_hub01_unit_numeric_cell_kept_as_text() -> None:
    """단위·비고는 코드 열이 아니므로 숫자 셀도 문자열로 받는다(단위 일치 검사는 기준정보 단계)."""
    assert validate_row(_cells(단위=1)).values["unit"] == "1"


def test_hub01_nfd_header_constant_differs_before_normalization() -> None:
    """테스트 전제: 조합형 헤더는 정규화 전에는 템플릿 헤더와 다른 문자열이다."""
    assert unicodedata.normalize("NFD", "수주일자") != "수주일자"
