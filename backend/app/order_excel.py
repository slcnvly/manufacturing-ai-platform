"""수주 엑셀(.xlsx) 파일 검사와 행 검증 (HUB-01). DB를 쓰지 않는 순수 로직.

처리 순서:
  1) check_file_name: 확장자(.xlsx만, .xls/.xlsm은 안내 문구)
  2) inspect_container: 파일 형식(OLE/zip), 압축 해제 총량·압축 비율(zip bomb 방지),
     매크로 포함 여부
  3) read_sheet: openpyxl read_only로 시트 선택("수주" 우선, 없으면 첫 시트)·헤더 검사·행 읽기
  4) validate_row: 행 하나의 형식 검증(기준정보·중복 검사는 app/order_import.py)

업무 규칙 중 회사 확인 전 값은 모두 [가정]이다
(docs/decisions.md, docs/onetouch/data-requirements/sales-orders.md).
openpyxl은 defusedxml이 설치되어 있으면 XML 파싱에 자동으로 사용한다.
"""

import io
import logging
import re
import unicodedata
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any

from openpyxl import load_workbook

logger = logging.getLogger(__name__)

# 시트 이름 [가정]: 이 이름의 시트를 우선 읽고 없으면 첫 시트를 읽는다.
PREFERRED_SHEET_NAME = "수주"


@dataclass(frozen=True)
class Column:
    header: str
    field: str
    required: bool
    kind: str  # code | text | int | decimal | date
    max_length: int | None = None


# 템플릿 헤더(고정) [가정]. 순서는 템플릿 열 순서다.
COLUMNS: tuple[Column, ...] = (
    Column("수주번호", "order_no", True, "code", 50),
    Column("행번호", "line_no", True, "int"),
    Column("수주일자", "order_date", True, "date"),
    Column("거래처코드", "customer_code", True, "code", 50),
    Column("품목코드", "item_code", True, "code", 50),
    Column("수량", "quantity", True, "decimal"),
    Column("단위", "unit", False, "text", 20),
    Column("단가", "unit_price", False, "decimal"),
    Column("납기일", "due_date", False, "date"),
    Column("도면번호", "drawing_no", False, "code", 50),
    Column("견적번호", "quote_no", False, "code", 50),
    Column("비고", "remarks", False, "text", 500),
)
COLUMN_BY_HEADER = {c.header: c for c in COLUMNS}
HEADERS = tuple(c.header for c in COLUMNS)
REQUIRED_HEADERS = tuple(c.header for c in COLUMNS if c.required)

XLSX_ONLY_DETAIL = "xlsx로 저장해서 올려 주세요."
NOT_XLSX_DETAIL = "xlsx 파일만 올릴 수 있습니다."
UNREADABLE_DETAIL = "엑셀 파일을 읽을 수 없습니다. xlsx로 다시 저장해서 올려 주세요."
TEXT_CODE_MESSAGE = "숫자 셀입니다. 텍스트 형식으로 저장해 주세요(앞자리 0 보존)."
DATE_FORMAT_MESSAGE = "날짜는 엑셀 날짜 셀 또는 YYYY-MM-DD 텍스트로 입력해 주세요."
REQUIRED_MESSAGE = "필수 값이 비어 있습니다."

# 구버전 엑셀(.xls 등 OLE 복합 문서)의 시작 바이트
OLE_MAGIC = bytes.fromhex("D0CF11E0A1B11AE1")
MACRO_EXTENSIONS = frozenset({".xls", ".xlsm", ".xlsb", ".xlt", ".xltm"})
_DATE_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}")


class FileRejected(Exception):
    """파일 전체를 거부한다. 메시지는 사용자에게 그대로 보여주는 고정 문구다."""


@dataclass(frozen=True)
class UploadLimits:
    max_uncompressed_bytes: int
    max_compression_ratio: int
    max_rows: int


@dataclass
class SheetData:
    sheet_name: str
    # (엑셀 행 번호, 헤더 → 셀 값). 완전히 빈 행은 제외한다.
    rows: list[tuple[int, dict[str, Any]]]


@dataclass
class RowResult:
    raw_values: dict[str, str]
    # 형식 검증을 통과한 필드 값(JSON 직렬화 가능한 값). 오류가 있어도 통과한 필드는 남는다.
    values: dict[str, Any]
    errors: list[dict[str, str | None]] = field(default_factory=list)

    def add_error(self, header: str | None, message: str) -> None:
        self.errors.append({"field": header, "message": message})


def normalize_header(value: object) -> str:
    """헤더 비교용: NFKC 정규화 후 앞뒤 공백 제거."""
    return unicodedata.normalize("NFKC", str(value)).strip()


def safe_file_name(name: str | None) -> str:
    """경로 구성요소를 떼고 255자로 자른 표시용 파일명."""
    base = PureWindowsPath(PurePosixPath(name or "").name).name
    return base[:255] or "(이름 없음)"


def check_file_name(name: str | None) -> None:
    suffix = PurePosixPath(safe_file_name(name)).suffix.lower()
    if suffix in MACRO_EXTENSIONS:
        raise FileRejected(XLSX_ONLY_DETAIL)
    if suffix != ".xlsx":
        raise FileRejected(NOT_XLSX_DETAIL)


def inspect_container(content: bytes, limits: UploadLimits) -> None:
    """openpyxl로 열기 전에 zip 구조만 검사한다(압축은 풀지 않는다)."""
    if content.startswith(OLE_MAGIC):
        raise FileRejected(XLSX_ONLY_DETAIL)
    buffer = io.BytesIO(content)
    if not zipfile.is_zipfile(buffer):
        raise FileRejected(NOT_XLSX_DETAIL)
    try:
        with zipfile.ZipFile(buffer) as archive:
            infos = archive.infolist()
            total = sum(info.file_size for info in infos)
            if total > limits.max_uncompressed_bytes:
                raise FileRejected(
                    f"압축을 푼 크기가 상한({limits.max_uncompressed_bytes:,} 바이트)을 넘습니다."
                )
            for info in infos:
                if info.file_size == 0:
                    continue
                if (
                    info.compress_size == 0
                    or info.file_size / info.compress_size > limits.max_compression_ratio
                ):
                    raise FileRejected("압축 비율이 비정상적으로 높은 파일입니다.")
            names = {info.filename for info in infos}
            if "[Content_Types].xml" not in names or "xl/workbook.xml" not in names:
                raise FileRejected(NOT_XLSX_DETAIL)
            content_types = archive.read("[Content_Types].xml")
    except zipfile.BadZipFile:
        raise FileRejected(NOT_XLSX_DETAIL) from None
    if b"macroEnabled" in content_types or "xl/vbaProject.bin" in names:
        raise FileRejected(XLSX_ONLY_DETAIL)


def _is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def read_sheet(content: bytes, limits: UploadLimits) -> SheetData:
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl은 손상 파일에 여러 종류의 예외를 낸다.
        logger.warning("order excel unreadable: %s", type(exc).__name__)
        raise FileRejected(UNREADABLE_DETAIL) from None
    try:
        return _read_workbook(workbook, limits)
    except FileRejected:
        raise
    except Exception as exc:
        logger.warning("order excel unreadable: %s", type(exc).__name__)
        raise FileRejected(UNREADABLE_DETAIL) from None
    finally:
        workbook.close()


def _read_workbook(workbook: Any, limits: UploadLimits) -> SheetData:
    sheet_names: list[str] = list(workbook.sheetnames)
    if not sheet_names:
        raise FileRejected("시트가 없습니다.")
    preferred = [n for n in sheet_names if normalize_header(n) == PREFERRED_SHEET_NAME]
    sheet_name = preferred[0] if preferred else sheet_names[0]
    rows_iter: Iterable[tuple[Any, ...]] = workbook[sheet_name].iter_rows(values_only=True)

    iterator = iter(rows_iter)
    header_row = next(iterator, None)
    if header_row is None:
        raise FileRejected("헤더 행이 없습니다.")
    positions = _header_positions(header_row)

    rows: list[tuple[int, dict[str, Any]]] = []
    for row_number, values in enumerate(iterator, start=2):
        cells = {
            header: values[index] if index < len(values) else None
            for header, index in positions.items()
        }
        if all(_is_blank(v) for v in values):
            continue
        rows.append((row_number, cells))
        if len(rows) > limits.max_rows:
            raise FileRejected(f"데이터 행 수가 상한({limits.max_rows:,}행)을 넘습니다.")
    if not rows:
        raise FileRejected("데이터 행이 없습니다.")
    return SheetData(sheet_name=sheet_name, rows=rows)


def _header_positions(header_row: tuple[Any, ...]) -> dict[str, int]:
    positions: dict[str, int] = {}
    unknown: list[str] = []
    duplicated: list[str] = []
    for index, value in enumerate(header_row):
        if _is_blank(value):
            continue  # 빈 헤더 열은 읽지 않는다 [가정]
        header = normalize_header(value)
        if header not in COLUMN_BY_HEADER:
            unknown.append(header)
        elif header in positions:
            duplicated.append(header)
        else:
            positions[header] = index
    missing = [h for h in REQUIRED_HEADERS if h not in positions]
    problems = []
    if missing:
        problems.append("필수 컬럼 없음: " + ", ".join(missing))
    if duplicated:
        problems.append("중복 컬럼: " + ", ".join(duplicated))
    if unknown:
        problems.append("알 수 없는 컬럼: " + ", ".join(unknown))
    if problems:
        raise FileRejected("템플릿 헤더와 다릅니다. " + " / ".join(problems))
    return positions


def display_value(value: object) -> str:
    """미리보기 화면에 보여줄 셀 값 문자열."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time(0) else value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return str(value)


def _is_number(value: object) -> bool:
    return isinstance(value, int | float | Decimal) and not isinstance(value, bool)


def _parse_code(value: object) -> tuple[str | None, str | None]:
    if _is_blank(value):
        return None, None
    if not isinstance(value, str):
        return None, TEXT_CODE_MESSAGE
    return value.strip(), None


def _parse_text(value: object) -> tuple[str | None, str | None]:
    if _is_blank(value):
        return None, None
    if isinstance(value, str):
        return value.strip(), None
    return display_value(value), None


def _parse_int(value: object) -> tuple[int | None, str | None]:
    message = "1 이상의 정수로 입력해 주세요."
    if _is_blank(value):
        return None, None
    number: int | None = None
    if isinstance(value, int) and not isinstance(value, bool):
        number = value
    elif isinstance(value, float) and value.is_integer():
        number = int(value)
    elif isinstance(value, str) and value.strip().isdecimal():
        number = int(value.strip())
    if number is None or number < 1:
        return None, message
    return number, None


def _parse_decimal(value: object) -> tuple[Decimal | None, str | None]:
    message = "숫자로 입력해 주세요."
    if _is_blank(value):
        return None, None
    try:
        if isinstance(value, float):
            # 엑셀 셀 값은 double이다. repr은 원래 입력한 자릿수의 최단 표현을 준다.
            number = Decimal(repr(value))
        elif _is_number(value) or isinstance(value, str):
            number = Decimal(str(value).strip())
        else:
            return None, message
    except InvalidOperation:
        return None, message
    if not number.is_finite():
        return None, message
    return number, None


def _parse_date(value: object) -> tuple[date | None, str | None]:
    if _is_blank(value):
        return None, None
    if isinstance(value, datetime):
        if value.time() != time(0):
            return None, "시각이 포함된 값입니다. " + DATE_FORMAT_MESSAGE
        return value.date(), None
    if isinstance(value, date):
        return value, None
    if isinstance(value, str) and _DATE_TEXT.fullmatch(value.strip()):
        try:
            return date.fromisoformat(value.strip()), None
        except ValueError:
            return None, "존재하지 않는 날짜입니다."
    return None, DATE_FORMAT_MESSAGE


def validate_row(cells: dict[str, Any]) -> RowResult:
    """행 하나의 형식 검증. values에는 JSON으로 저장할 수 있는 값만 넣는다."""
    result = RowResult(raw_values={h: display_value(v) for h, v in cells.items()}, values={})
    for column in COLUMNS:
        if column.header not in cells:
            continue  # 선택 컬럼이 파일에 없음
        raw = cells[column.header]
        parsed: Any
        error: str | None
        if column.kind == "code":
            parsed, error = _parse_code(raw)
        elif column.kind == "text":
            parsed, error = _parse_text(raw)
        elif column.kind == "int":
            parsed, error = _parse_int(raw)
        elif column.kind == "decimal":
            parsed, error = _parse_decimal(raw)
        else:
            parsed, error = _parse_date(raw)
        if error is None and parsed is None and column.required:
            error = REQUIRED_MESSAGE
        if (
            error is None
            and isinstance(parsed, str)
            and column.max_length is not None
            and len(parsed) > column.max_length
        ):
            error = f"{column.max_length}자 이하로 입력해 주세요."
        if error is not None:
            result.add_error(column.header, error)
            continue
        if parsed is None:
            continue
        if isinstance(parsed, Decimal):
            result.values[column.field] = str(parsed)
        elif isinstance(parsed, date):
            result.values[column.field] = parsed.isoformat()
        else:
            result.values[column.field] = parsed

    _check_ranges(result)
    return result


def _check_ranges(result: RowResult) -> None:
    quantity = result.values.get("quantity")
    if quantity is not None and Decimal(quantity) <= 0:
        result.add_error("수량", "수량은 0보다 커야 합니다.")
        del result.values["quantity"]
    unit_price = result.values.get("unit_price")
    if unit_price is not None and Decimal(unit_price) < 0:
        result.add_error("단가", "단가는 0 이상이어야 합니다.")
        del result.values["unit_price"]
    order_date = result.values.get("order_date")
    due_date = result.values.get("due_date")
    # 납기일은 수주일자 이후 [가정]
    if order_date is not None and due_date is not None and due_date < order_date:
        result.add_error("납기일", "납기일이 수주일자보다 빠릅니다.")
        del result.values["due_date"]
