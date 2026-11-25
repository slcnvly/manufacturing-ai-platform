"""자료 요청 표(엑셀, 시트 6개)의 구조와 읽기 (HUB-01, QTE-03, QTE-05).

회사에 보내는 표는 "미리 채운 칸"(우리가 가진 값)과 "✎ 칸"(회사가 적는 값)으로 되어 있다.
채워서 돌아온 파일을 올리면 시트마다 ✎ 칸을 읽어 시스템에 넣는다(넣는 곳은 app/request_import.py).
- 1행 제목, 2행 안내, 3행 머리글, 4행 예시(첫 칸이 "예시"), 5행부터 자료.
- 머리글이 정의와 다르면 그 시트는 가져오지 않는다(무엇이 다른지 알려 준다).
- ✎ 칸이 모두 빈 줄은 "답 없음"이다. 오류가 아니고 아무것도 바꾸지 않는다.
- 이 모듈은 DB를 보지 않는다. 금액은 Decimal, 인원·일수도 Decimal(반나절 = 0.5).
"""

import hashlib
import io
import logging
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from openpyxl import Workbook, load_workbook

from app.order_excel import FileRejected, UploadLimits, display_value

logger = logging.getLogger(__name__)

HEADER_ROW = 3
EXAMPLE_MARK = "예시"
COMPANY_MARK = "✎"
UNREADABLE_DETAIL = "엑셀 파일을 읽을 수 없습니다."
NO_SHEET_DETAIL = "가져올 수 있는 시트가 없습니다. 자료 요청 표 파일인지 확인해 주세요."
UNKNOWN_SHEET_REASON = "자료 요청 표에 없는 시트라 가져오지 않았습니다."
EMPTY_SHEET_REASON = "자료 줄이 없습니다."
MAX_AMOUNT = Decimal("1000000000000")
MAX_TEXT = 500

PAIRS = "① 견적-도면 짝"
RATES = "② 자재 구매 단가"
WORK = "③ 제작 작업량"
OPTIONS = "④ 옵션·제어반 가격"
COSTS = "⑤ 실제 원가"
ANSWERS = "⑥ 도면 20개 확인"

# 표 ③의 작업 종류(머리글의 이름 → 작업량 기준의 작업 종류 코드)
WORK_TYPES: tuple[tuple[str, str], ...] = (
    ("W-DESIGN", "설계"),
    ("W-LASER", "레이저 절단"),
    ("W-BEND", "벤딩·성형"),
    ("W-WELD", "용접"),
    ("W-POLISH", "연마"),
    ("W-ASSEMBLY", "조립"),
    ("W-INSTALL", "시운전·설치"),
)
# 표 ④의 "구분" → 옵션·제어반 가격 기준의 종류
OPTION_CATEGORIES = {"제어반": "control_panel", "교반기·부속": "body_part", "추가 옵션": "option"}
# 표 ⑥의 "맞는 쪽" → 정답의 correct_side
ANSWER_SIDES = {
    "프로그램": "rule",
    "AI": "vision",
    "둘 다 맞음": "both",
    "둘 다 틀림": "neither",
    "모름": "unknown",
}
YES = {"예", "네", "Y", "YES", "O", "TRUE"}
NO = {"아니요", "아니오", "N", "NO", "X", "FALSE"}

_SPACES = re.compile(r"\s+")
_SPLIT = re.compile(r"[\n;,]+")
_MONTH = re.compile(r"^(\d{4})[-./년 ]+(\d{1,2})월?$")

Issue = dict[str, str | None]


@dataclass(frozen=True)
class Column:
    header: str
    field: str
    price: bool = False

    @property
    def company(self) -> bool:
        return self.header.startswith(COMPANY_MARK)


@dataclass(frozen=True)
class Sheet:
    name: str
    title: str
    columns: tuple[Column, ...]
    # 줄을 가리키는 미리 채운 칸(보낸 표와 견줄 때의 짝)
    key_fields: tuple[str, ...]

    @property
    def headers(self) -> list[str]:
        return [c.header for c in self.columns]

    @property
    def price_headers(self) -> list[str]:
        return [c.header for c in self.columns if c.price]


def _work_columns() -> tuple[Column, ...]:
    columns = []
    for code, name in WORK_TYPES:
        columns.append(Column(f"✎ {name} 인원(명)", f"{code}:persons"))
        columns.append(Column(f"✎ {name} 일수(일)", f"{code}:days"))
    return tuple(columns)


SHEETS: tuple[Sheet, ...] = (
    Sheet(
        PAIRS,
        "① 견적과 도면의 짝",
        (
            Column("번호", "no"),
            Column("견적일", "quote_date"),
            Column("견적 번호(견적서에 적힌 것)", "quote_no"),
            Column("품명", "product_name"),
            Column("견적 파일 이름(날짜가 가장 늦은 판)", "file_name"),
            Column("같은 건의 판 수", "version_count"),
            Column("저희가 찾은 도면 폴더", "folder"),
            Column("그 폴더의 도면 수", "folder_count"),
            Column("✎ 맞는 도면 파일 이름", "drawings"),
            Column("✎ 최종 견적입니까(예/아니요)", "is_final"),
            Column("✎ 수주하셨습니까(예/아니요)", "is_ordered"),
            Column("✎ 메모", "memo"),
        ),
        ("file_name",),
    ),
    Sheet(
        RATES,
        "② 자재와 구매품의 구매 단가",
        (
            Column("구분", "kind"),
            Column("자재·구매품", "name"),
            Column("나온 견적 건수", "count"),
            Column("읽은 값: 견적서에 적힌 품목·규격", "read_spec"),
            Column("읽은 값: 단가(원)", "read_price", price=True),
            Column("읽은 값: 단위", "read_unit"),
            Column("읽은 값: 견적 날짜", "read_date"),
            Column("읽은 값: 어느 파일에서", "read_file"),
            Column("✎ 읽은 값이 맞습니까(예/아니요)", "read_ok"),
            Column("✎ 지금 구매 단가(원)", "price", price=True),
            Column("✎ 단위(장·kg·m·개)", "unit"),
            Column("✎ 언제 기준(연-월)", "month"),
        ),
        ("name",),
    ),
    Sheet(
        WORK,
        "③ 제작에 든 작업량",
        (
            Column("견적일", "quote_date"),
            Column("견적 번호", "quote_no"),
            Column("품명", "product_name"),
            Column("견적 파일 이름", "file_name"),
            Column("견적서의 제작비(원, 읽힌 건만)", "fabrication_amount", price=True),
            *_work_columns(),
            Column("✎ 메모(외주로 한 작업 등)", "memo"),
        ),
        ("file_name",),
    ),
    Sheet(
        OPTIONS,
        "④ 옵션, 제어반, 교반기 가격을 정하는 기준",
        (
            Column("구분", "category"),
            Column("견적서에 적힌 이름", "name"),
            Column("견적서의 금액(원)", "amount", price=True),
            Column("견적일", "quote_date"),
            Column("어느 견적", "product_name"),
            Column("견적 파일 이름", "file_name"),
            Column("✎ 이 금액을 정하는 기준", "basis"),
            Column("✎ 지금도 같은 금액입니까(예/아니요)", "same_amount"),
        ),
        ("category", "name", "file_name"),
    ),
    Sheet(
        COSTS,
        "⑤ 수주한 건의 실제 원가",
        (
            Column("견적일", "quote_date"),
            Column("견적 번호", "quote_no"),
            Column("품명", "product_name"),
            Column("견적 파일 이름", "file_name"),
            Column("견적 합계(원)", "quote_amount", price=True),
            Column("✎ 자재비(원)", "material", price=True),
            Column("✎ 외주비(원)", "outsourcing", price=True),
            Column("✎ 인건비(원)", "labor", price=True),
            Column("✎ 합계만 아시면 합계(원)", "total", price=True),
            Column("✎ 메모", "memo"),
        ),
        ("file_name",),
    ),
    Sheet(
        ANSWERS,
        "⑥ 도면 20개에서 읽은 값이 맞는지",
        (
            Column("번호", "no"),
            Column("도면 파일", "drawing_file"),
            Column("항목", "feature_label"),
            Column("프로그램이 읽은 값", "rule_value"),
            Column("프로그램이 어디서 읽었나", "rule_source"),
            Column("AI가 그림에서 읽은 값", "vision_value"),
            Column("확대 그림 파일", "zoom_image"),
            Column("전체 그림 파일", "full_image"),
            Column("✎ 맞는 쪽(프로그램/AI/둘 다 맞음/둘 다 틀림/모름)", "side"),
            Column("✎ 둘 다 틀렸다면 맞는 값", "correct_value"),
            Column("✎ 메모", "memo"),
        ),
        ("drawing_file", "feature_label"),
    ),
)
SHEET_ORDER = [s.name for s in SHEETS]
SHEET_BY_NAME = {s.name: s for s in SHEETS}


def normalize(value: object) -> str:
    """머리글·시트 이름 비교용: NFKC, 공백·줄바꿈을 한 칸으로."""
    return _SPACES.sub(" ", unicodedata.normalize("NFKC", str(value))).strip()


_SHEET_BY_NORMALIZED = {normalize(s.name): s for s in SHEETS}


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


@dataclass
class RequestRow:
    row_number: int
    # 머리글 → 화면에 보여 줄 글자
    raw_values: dict[str, str]
    # 칸 이름 → 셀 값(읽은 그대로)
    cells: dict[str, Any]
    # 형식 검증을 통과한 값(JSON으로 저장할 수 있는 값). 오류가 있으면 쓰지 않는다
    values: dict[str, Any] = field(default_factory=dict)
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)
    action: str | None = None
    changes: dict[str, dict[str, str | None]] | None = None

    def error(self, header: str | None, message: str) -> None:
        self.errors.append({"field": header, "message": message})

    def warn(self, header: str | None, message: str) -> None:
        self.warnings.append({"field": header, "message": message})


@dataclass
class RequestWorkbook:
    sheets: dict[str, list[RequestRow]] = field(default_factory=dict)
    skipped: list[dict[str, str]] = field(default_factory=list)


def read_workbook(content: bytes, limits: UploadLimits) -> RequestWorkbook:
    """자료 요청 표를 읽는다(형식 검증은 parse_rows). 읽을 수 없으면 FileRejected."""
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl은 손상 파일에 여러 종류의 예외를 낸다.
        logger.warning("request excel unreadable: %s", type(exc).__name__)
        raise FileRejected(UNREADABLE_DETAIL) from None
    try:
        return _read(workbook, limits)
    except FileRejected:
        raise
    except Exception as exc:
        logger.warning("request excel unreadable: %s", type(exc).__name__)
        raise FileRejected(UNREADABLE_DETAIL) from None
    finally:
        workbook.close()


def _read(workbook: Any, limits: UploadLimits) -> RequestWorkbook:
    data = RequestWorkbook()
    total = 0
    for raw_name in workbook.sheetnames:
        sheet = _SHEET_BY_NORMALIZED.get(normalize(raw_name))
        if sheet is None:
            data.skipped.append({"sheet": normalize(raw_name), "reason": UNKNOWN_SHEET_REASON})
            continue
        rows = workbook[raw_name].iter_rows(min_row=HEADER_ROW, values_only=True)
        header = [normalize(v) if not _blank(v) else "" for v in (next(rows, None) or ())]
        expected = [normalize(h) for h in sheet.headers]
        if header[: len(expected)] != expected:
            wrong = next(
                (
                    f"{index + 1}번째 칸은 '{want}'이어야 합니다"
                    for index, want in enumerate(expected)
                    if index >= len(header) or header[index] != want
                ),
                "머리글이 다릅니다",
            )
            data.skipped.append(
                {"sheet": sheet.name, "reason": f"3행의 머리글이 보낸 표와 다릅니다: {wrong}."}
            )
            continue
        found = []
        for offset, values in enumerate(rows, start=HEADER_ROW + 1):
            cells = {
                column.field: (values[index] if index < len(values) else None)
                for index, column in enumerate(sheet.columns)
            }
            if all(_blank(v) for v in cells.values()):
                continue
            first = cells[sheet.columns[0].field]
            if isinstance(first, str) and first.strip() == EXAMPLE_MARK:
                continue
            raw = {c.header: display_value(cells[c.field]).strip() for c in sheet.columns}
            found.append(RequestRow(offset, raw, cells))
        if not found:
            data.skipped.append({"sheet": sheet.name, "reason": EMPTY_SHEET_REASON})
            continue
        total += len(found)
        if total > limits.max_rows:
            raise FileRejected(f"자료 줄 수가 상한({limits.max_rows:,}줄)을 넘습니다.")
        data.sheets[sheet.name] = found
    if not data.sheets:
        raise FileRejected(NO_SHEET_DETAIL)
    return data


# ---------------------------------------------------------------- 칸 값 읽기


class CellError(ValueError):
    """칸 하나의 형식 오류(사용자에게 보여 줄 문구)."""


def text_of(value: object, limit: int = MAX_TEXT) -> str | None:
    if _blank(value):
        return None
    text = display_value(value).strip()
    if len(text) > limit:
        raise CellError(f"{limit}자 이하로 적어 주세요.")
    return text


def yes_no(value: object) -> bool | None:
    text = text_of(value)
    if text is None:
        return None
    upper = text.upper()
    if upper in YES:
        return True
    if upper in NO:
        return False
    raise CellError("예 또는 아니요로 적어 주세요.")


def number(value: object, *, maximum: Decimal = MAX_AMOUNT) -> Decimal | None:
    """0 이상의 수. 쉼표와 '원'은 떼고 읽는다."""
    if _blank(value):
        return None
    if isinstance(value, bool):
        raise CellError("숫자로 적어 주세요.")
    if isinstance(value, int | float | Decimal):
        text = str(value)
    else:
        text = str(value).replace(",", "").replace("원", "").strip()
    try:
        result = Decimal(text)
    except InvalidOperation:
        raise CellError("숫자로 적어 주세요.") from None
    if not result.is_finite() or result < 0:
        raise CellError("0 이상의 숫자로 적어 주세요.")
    if result > maximum:
        raise CellError("값이 너무 큽니다.")
    return result


def day(value: object) -> date | None:
    if _blank(value):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        raise CellError("날짜는 YYYY-MM-DD로 적어 주세요.") from None


def month_start(value: object) -> date | None:
    """연-월(2026-08, 2026.8, 2026년 8월) 또는 날짜 → 그 달의 1일."""
    if _blank(value):
        return None
    if isinstance(value, datetime | date):
        return date(value.year, value.month, 1)
    match = _MONTH.match(str(value).strip())
    if match is None:
        try:
            found = date.fromisoformat(str(value).strip()[:10])
        except ValueError:
            raise CellError("연-월은 2026-08처럼 적어 주세요.") from None
        return date(found.year, found.month, 1)
    year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12:
        raise CellError("연-월은 2026-08처럼 적어 주세요.")
    return date(year, month, 1)


def num_text(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.normalize():f}"


def _cell(row: RequestRow, sheet: Sheet, name: str, reader: Any) -> Any:
    """칸을 읽고, 형식 오류는 줄의 오류로 적는다(값은 None)."""
    header = next(c.header for c in sheet.columns if c.field == name)
    try:
        return reader(row.cells[name])
    except CellError as exc:
        row.error(header, str(exc))
        return None


def _header(sheet: Sheet, name: str) -> str:
    return next(c.header for c in sheet.columns if c.field == name)


def _seed(row: RequestRow, sheet: Sheet) -> dict[str, Any]:
    """견적 이력 1건을 가리키는 값(견적 파일 이름이 열쇠)."""
    file_name = _cell(row, sheet, "file_name", text_of)
    if file_name is None and not row.errors:
        row.error(_header(sheet, "file_name"), "견적 파일 이름이 비어 있습니다.")
    quote_date = _cell(row, sheet, "quote_date", day)
    return {
        "file_name": file_name,
        "quote_no": _cell(row, sheet, "quote_no", lambda v: text_of(v, 100)),
        "quote_date": quote_date.isoformat() if quote_date else None,
    }


def _parse_pairs(row: RequestRow, sheet: Sheet) -> None:
    values = _seed(row, sheet)
    drawings_text = _cell(row, sheet, "drawings", lambda v: text_of(v, 5000))
    drawings = [n.strip() for n in _SPLIT.split(drawings_text or "") if n.strip()]
    if len(set(drawings)) != len(drawings):
        row.error(_header(sheet, "drawings"), "같은 도면 파일 이름을 두 번 적었습니다.")
    if any(len(n) > MAX_TEXT for n in drawings) or len(drawings) > 50:
        row.error(_header(sheet, "drawings"), "도면 파일 이름이 너무 길거나 너무 많습니다.")
    values.update(
        drawings=drawings,
        is_final=_cell(row, sheet, "is_final", yes_no),
        is_ordered=_cell(row, sheet, "is_ordered", yes_no),
        memo=_cell(row, sheet, "memo", lambda v: text_of(v, 1000)),
    )
    values["answered"] = bool(drawings) or any(
        values[k] is not None for k in ("is_final", "is_ordered", "memo")
    )
    row.values = values


def _parse_rates(row: RequestRow, sheet: Sheet) -> None:
    name = _cell(row, sheet, "name", lambda v: text_of(v, 100))
    price = _cell(row, sheet, "price", number)
    unit = _cell(row, sheet, "unit", lambda v: text_of(v, 20))
    month = _cell(row, sheet, "month", month_start)
    read_ok = _cell(row, sheet, "read_ok", yes_no)
    if name is None:
        row.error(_header(sheet, "name"), "자재·구매품 이름이 비어 있습니다.")
    if price is not None:
        if unit is None:
            row.error(_header(sheet, "unit"), "단가를 적은 줄은 단위도 적어 주세요.")
        if month is None and not any(e["field"] == _header(sheet, "month") for e in row.errors):
            row.error(_header(sheet, "month"), "단가를 적은 줄은 언제 기준인지도 적어 주세요.")
    elif unit is not None or month is not None:
        row.error(_header(sheet, "price"), "단위나 기준 연-월만 있고 단가가 없습니다.")
    row.values = {
        "name": name,
        "kind": _cell(row, sheet, "kind", lambda v: text_of(v, 50)),
        "price": num_text(price),
        "unit": unit,
        "month": month.isoformat() if month else None,
        "read_ok": read_ok,
        "answered": price is not None,
    }


def _parse_work(row: RequestRow, sheet: Sheet) -> None:
    values = _seed(row, sheet)
    work = []
    for code, name in WORK_TYPES:
        persons = _cell(row, sheet, f"{code}:persons", lambda v: number(v, maximum=Decimal(1000)))
        days = _cell(row, sheet, f"{code}:days", lambda v: number(v, maximum=Decimal(10000)))
        if (persons is None) != (days is None):
            row.error(
                _header(sheet, f"{code}:persons"), f"{name}: 인원과 일수를 둘 다 적어 주세요."
            )
        elif persons is not None and days is not None:
            work.append(
                {"code": code, "name": name, "persons": num_text(persons), "days": num_text(days)}
            )
    values.update(work=work, memo=_cell(row, sheet, "memo", lambda v: text_of(v, 1000)))
    values["answered"] = bool(work)
    row.values = values


def _parse_options(row: RequestRow, sheet: Sheet) -> None:
    category_text = _cell(row, sheet, "category", text_of)
    name = _cell(row, sheet, "name", lambda v: text_of(v, 200))
    amount = _cell(row, sheet, "amount", number)
    basis = _cell(row, sheet, "basis", text_of)
    same = _cell(row, sheet, "same_amount", yes_no)
    answered = basis is not None or same is not None
    category = OPTION_CATEGORIES.get(category_text or "")
    if answered:
        if category is None:
            choices = " / ".join(OPTION_CATEGORIES)
            row.error(_header(sheet, "category"), f"구분은 {choices} 가운데 하나여야 합니다.")
        if name is None:
            row.error(_header(sheet, "name"), "이름이 비어 있습니다.")
        if amount is None and not any(e["field"] == _header(sheet, "amount") for e in row.errors):
            row.error(_header(sheet, "amount"), "견적서의 금액이 비어 있습니다.")
    row.values = {
        "category": category,
        "name": name,
        "amount": num_text(amount),
        "file_name": _cell(row, sheet, "file_name", text_of),
        "basis": basis,
        "same_amount": same,
        "answered": answered,
    }


def _parse_costs(row: RequestRow, sheet: Sheet) -> None:
    values = _seed(row, sheet)
    names = ("material", "outsourcing", "labor", "total")
    parts = {k: _cell(row, sheet, k, number) for k in names}
    quote_amount = _cell(row, sheet, "quote_amount", number)
    if all(parts[k] is not None for k in ("material", "outsourcing", "labor")):
        summed = sum((v for k, v in parts.items() if k != "total" and v is not None), Decimal(0))
        if parts["total"] is not None and parts["total"] != summed:
            row.error(_header(sheet, "total"), "합계가 자재비 + 외주비 + 인건비와 다릅니다.")
    values.update({k: num_text(v) for k, v in parts.items()})
    values.update(
        quote_amount=num_text(quote_amount),
        memo=_cell(row, sheet, "memo", lambda v: text_of(v, 1000)),
    )
    values["answered"] = any(v is not None for v in parts.values())
    row.values = values


def _parse_answers(row: RequestRow, sheet: Sheet) -> None:
    drawing_file = _cell(row, sheet, "drawing_file", text_of)
    label = _cell(row, sheet, "feature_label", lambda v: text_of(v, 100))
    side_text = _cell(row, sheet, "side", lambda v: text_of(v, 50))
    correct_value = _cell(row, sheet, "correct_value", text_of)
    side = ANSWER_SIDES.get(normalize(side_text)) if side_text else None
    if side_text is not None and side is None:
        choices = " / ".join(ANSWER_SIDES)
        row.error(_header(sheet, "side"), f"맞는 쪽은 {choices} 가운데 하나로 적어 주세요.")
    if side_text is None and correct_value is not None:
        row.error(_header(sheet, "side"), "맞는 값만 있고 맞는 쪽이 비어 있습니다.")
    if side is not None and (drawing_file is None or label is None):
        row.error(_header(sheet, "drawing_file"), "도면 파일 또는 항목이 비어 있습니다.")
    if side == "neither" and correct_value is None:
        row.warn(_header(sheet, "correct_value"), "둘 다 틀림인데 맞는 값이 비어 있습니다.")
    row.values = {
        "drawing_file": drawing_file,
        "feature_label": label,
        "rule_value": _cell(row, sheet, "rule_value", text_of),
        "vision_value": _cell(row, sheet, "vision_value", text_of),
        "side": side,
        "correct_value": correct_value,
        "memo": _cell(row, sheet, "memo", lambda v: text_of(v, 1000)),
        "answered": side is not None,
    }


_PARSERS = {
    PAIRS: _parse_pairs,
    RATES: _parse_rates,
    WORK: _parse_work,
    OPTIONS: _parse_options,
    COSTS: _parse_costs,
    ANSWERS: _parse_answers,
}


def row_key(sheet: Sheet, cells: dict[str, Any]) -> tuple[str, ...]:
    return tuple(display_value(cells[name]).strip() for name in sheet.key_fields)


def parse_workbook(data: RequestWorkbook) -> None:
    """모든 줄의 형식을 검증해 row.values / row.errors를 채운다. 같은 줄이 두 번 나오면 오류."""
    for name, rows in data.sheets.items():
        sheet = SHEET_BY_NAME[name]
        seen: dict[tuple[str, ...], int] = {}
        for row in rows:
            _PARSERS[name](row, sheet)
            key = row_key(sheet, row.cells)
            if row.values.get("answered") and key in seen:
                row.error(None, f"{seen[key]}행과 같은 줄입니다(답을 한 줄에만 적어 주세요).")
            elif row.values.get("answered"):
                seen[key] = row.row_number


def mark_prefill_changes(data: RequestWorkbook, sent: RequestWorkbook) -> int:
    """보낸 표와 견줘 미리 채운 칸이 바뀐 줄에 경고를 단다. 경고를 단 줄 수를 돌려준다."""
    marked = 0
    for name, rows in data.sheets.items():
        sheet = SHEET_BY_NAME[name]
        prefilled = [c for c in sheet.columns if not c.company]
        original = {row_key(sheet, r.cells): r for r in sent.sheets.get(name, [])}
        for row in rows:
            before = original.get(row_key(sheet, row.cells))
            if before is None:
                row.warn(None, "보낸 표에 없는 줄입니다(줄을 더했거나 열쇠 칸을 고쳤습니다).")
                marked += 1
                continue
            changed = [
                c.header
                for c in prefilled
                if row.raw_values[c.header] != before.raw_values[c.header]
            ]
            for header in changed:
                row.warn(header, "미리 채운 칸이 보낸 값과 다릅니다.")
            marked += 1 if changed else 0
    return marked


def file_seed(file_name: str) -> str:
    """견적 번호가 없거나 겹칠 때 쓰는 대신 번호(견적 파일 이름에서 만든다)."""
    return "REQ-" + hashlib.sha256(file_name.encode()).hexdigest()[:12]


def build_workbook(rows_by_sheet: dict[str, list[dict[str, Any]]]) -> bytes:
    """같은 구조의 표를 만든다(가상 자료·테스트용). 줄은 칸 이름 → 값."""
    workbook = Workbook(write_only=True)
    for sheet in SHEETS:
        if sheet.name not in rows_by_sheet:
            continue
        worksheet = workbook.create_sheet(sheet.name)
        worksheet.append([sheet.title])
        worksheet.append(["✎ 표시가 있는 칸만 적어 주세요."])
        worksheet.append(sheet.headers)
        worksheet.append([EXAMPLE_MARK])
        for row in rows_by_sheet[sheet.name]:
            worksheet.append([row.get(c.field) for c in sheet.columns])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
