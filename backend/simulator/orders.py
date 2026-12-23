"""수주 엑셀 synthetic 생성기 (HUB-01, HUB-02, MST-03).

고정 시드라 같은 입력이면 같은 셀 값이 나온다.

  python -m simulator.orders write-files --out .synthetic/orders  # 정상·오류 사례 파일 생성
  python -m simulator.orders seed-master  # 가상 품목·거래처를 개발 DB에 등록

생성한 엑셀 파일은 커밋하지 않는다(.gitignore). 테스트는 이 모듈의 함수로 파일을 메모리에서 만든다.
파일 바이트에는 생성 시각이 들어가므로 같은 셀 값이어도 SHA-256은 실행마다 다르다.
"""

import argparse
import io
import random
import sys
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import Workbook

from app.order_excel import HEADERS

SEED = 20261109
DEFAULT_ROW_COUNT = 30

# 가상 기준정보. 이름은 지어낸 것이고 실제 회사·품목을 가리키지 않는다.
# 2026-12-23 PM 결정으로 이름에 "가상"을 넣지 않는다(화면에 표시하지 않음). 생성기 자료인지는
# 행의 data_source(synthetic)로 구분한다.
# 거래처코드 "0071"은 앞자리 0이 있는 코드(텍스트로 저장해야 보존됨) 사례다.
ITEMS: tuple[tuple[str, str, str], ...] = (
    ("ITM-0001", "냉연코일 A", "KG"),
    ("ITM-0002", "냉연코일 B", "KG"),
    ("ITM-0003", "브래킷", "EA"),
    ("ITM-0004", "패널", "EA"),
    ("ITM-0005", "프레임", "EA"),
)
CUSTOMERS: tuple[tuple[str, str], ...] = (
    ("C-0001", "가나산업"),
    ("C-0002", "다라정밀"),
    ("0071", "마바테크"),
)
UNKNOWN_ITEM_CODE = "ITM-9999"
BASE_DATE = date(2026, 10, 1)

Row = list[Any]


def _column(header: str) -> int:
    return HEADERS.index(header)


def normal_rows(
    count: int = DEFAULT_ROW_COUNT, *, seed: int = SEED, order_prefix: str = "SO-2610-"
) -> list[Row]:
    """정상 수주 행(헤더 순서). 수주 하나에 1~3개 라인, 업무 키는 모두 다르다."""
    rng = random.Random(seed)
    rows: list[Row] = []
    order_seq = 0
    while len(rows) < count:
        order_seq += 1
        order_no = f"{order_prefix}{order_seq:05d}"
        order_date = BASE_DATE + timedelta(days=rng.randrange(0, 40))
        customer_code = rng.choice(CUSTOMERS)[0]
        for line_no in range(1, rng.randint(1, 3) + 1):
            if len(rows) >= count:
                break
            item_code, _, unit = rng.choice(ITEMS)
            if unit == "KG":
                quantity: Decimal | int = Decimal(rng.randrange(5000, 200000)) / 10
                unit_price: Decimal | int = Decimal(rng.randrange(800, 1500))
            else:
                quantity = rng.randrange(10, 2000)
                unit_price = Decimal(rng.randrange(1000, 90000)) / 10
            rows.append(
                [
                    order_no,
                    line_no,
                    order_date,
                    customer_code,
                    item_code,
                    quantity,
                    unit if rng.random() < 0.7 else None,  # 비어 있으면 품목 기본 단위
                    unit_price,
                    order_date + timedelta(days=rng.randrange(7, 45)),
                    f"DWG-{rng.randrange(1, 400):04d}" if rng.random() < 0.5 else None,
                    f"QT-{order_seq:05d}" if rng.random() < 0.5 else None,
                    "분할 납품 가능" if line_no == 1 else None,
                ]
            )
    return rows


def workbook_bytes(
    rows: Sequence[Row],
    *,
    headers: Sequence[str] = HEADERS,
    sheet_name: str = "수주",
    extra_sheets: Sequence[str] = (),
) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = sheet_name
    sheet.append(list(headers))
    for row in rows:
        sheet.append(list(row))
    # 코드 열은 텍스트 서식(@)으로 둔다(템플릿 권장 형식).
    for header in ("수주번호", "거래처코드", "품목코드", "도면번호", "견적번호"):
        if header in headers:
            index = list(headers).index(header) + 1
            for (cell,) in sheet.iter_rows(min_row=2, min_col=index, max_col=index):
                if isinstance(cell.value, str):
                    cell.number_format = "@"
    for name in extra_sheets:
        workbook.create_sheet(name).append(["메모"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _set(rows: list[Row], index: int, header: str, value: Any) -> None:
    rows[index][_column(header)] = value


# ---------------------------------------------------------------- 사례 파일


@dataclass(frozen=True)
class Case:
    file_name: str
    description: str
    # "ok": 오류 없이 미리보기, "rows": 행 오류, "file": 파일 전체 거부
    expect: str
    build: Callable[[], bytes]


def case_normal() -> bytes:
    return workbook_bytes(normal_rows())


def case_missing_required_column() -> bytes:
    headers = [h for h in HEADERS if h != "수량"]
    rows = [[v for h, v in zip(HEADERS, r, strict=True) if h != "수량"] for r in normal_rows(5)]
    return workbook_bytes(rows, headers=headers)


def case_invalid_date() -> bytes:
    rows = normal_rows(5)
    _set(rows, 0, "수주일자", "2026-13-01")
    _set(rows, 1, "수주일자", "2026-02-30")
    return workbook_bytes(rows)


def case_wrong_date_format() -> bytes:
    rows = normal_rows(5)
    _set(rows, 0, "수주일자", "2026/11/09")
    _set(rows, 1, "수주일자", 20261109)
    _set(rows, 2, "납기일", "2026.11.30")
    return workbook_bytes(rows)


def case_negative_quantity() -> bytes:
    rows = normal_rows(5)
    _set(rows, 0, "수량", -5)
    _set(rows, 1, "수량", 0)
    return workbook_bytes(rows)


def case_unknown_item_code() -> bytes:
    rows = normal_rows(5)
    _set(rows, 0, "품목코드", UNKNOWN_ITEM_CODE)
    return workbook_bytes(rows)


def case_duplicate_rows() -> bytes:
    rows = normal_rows(5)
    rows.append(list(rows[0]))
    return workbook_bytes(rows)


def case_numeric_code_cell() -> bytes:
    rows = normal_rows(5)
    _set(rows, 0, "거래처코드", 71)  # "0071"이 숫자 셀이 되어 앞자리 0이 사라진 경우
    _set(rows, 1, "품목코드", 1001)
    return workbook_bytes(rows)


def case_unit_mismatch() -> bytes:
    rows = normal_rows(5)
    _set(rows, 0, "품목코드", "ITM-0001")  # 기본 단위 KG
    _set(rows, 0, "단위", "M")
    return workbook_bytes(rows)


def header_variants() -> list[str]:
    """앞뒤 공백·전각 공백·조합형(NFD) 한글이 섞인 헤더. 정규화 후 템플릿과 같다."""
    variants = list(HEADERS)
    variants[0] = " 수주번호 "
    variants[1] = "　행번호"
    variants[2] = unicodedata.normalize("NFD", "수주일자")
    variants[5] = "수량\t"
    return variants


def case_header_whitespace() -> bytes:
    return workbook_bytes(normal_rows(5), headers=header_variants())


def case_no_order_sheet() -> bytes:
    return workbook_bytes(normal_rows(5), sheet_name="Sheet1", extra_sheets=("메모",))


def other_batch_rows() -> list[Row]:
    """정상 파일과 업무 키 2개가 겹치는 다른 파일(1~2행 겹침, 3행은 새 키)."""
    rows = normal_rows(2)
    rows.append(normal_rows(1, order_prefix="SO-2611-")[0])
    return rows


def case_other_batch_key() -> bytes:
    return workbook_bytes(other_batch_rows())


def many_rows(count: int) -> list[Row]:
    """상한 경계용: 업무 키가 모두 다른 행 count개."""
    rows: list[Row] = []
    template = normal_rows(1)[0]
    for number in range(1, count + 1):
        row = list(template)
        row[_column("수주번호")] = f"SO-BULK-{number:06d}"
        row[_column("행번호")] = 1
        rows.append(row)
    return rows


def cases(max_rows: int = 20_000) -> list[Case]:
    return [
        Case("01_normal.xlsx", "정상 30행", "ok", case_normal),
        Case(
            "02_missing_required_column.xlsx",
            "필수 컬럼(수량) 없음",
            "file",
            case_missing_required_column,
        ),
        Case("03_invalid_date.xlsx", "존재하지 않는 날짜 2행", "rows", case_invalid_date),
        Case(
            "04_wrong_date_format.xlsx",
            "허용하지 않는 날짜 형식 3행",
            "rows",
            case_wrong_date_format,
        ),
        Case("05_negative_quantity.xlsx", "음수·0 수량 2행", "rows", case_negative_quantity),
        Case(
            "06_unknown_item_code.xlsx",
            "등록되지 않은 품목코드 1행",
            "rows",
            case_unknown_item_code,
        ),
        Case("07_duplicate_rows.xlsx", "파일 안 업무 키 중복 2행", "rows", case_duplicate_rows),
        Case("08_numeric_code_cell.xlsx", "숫자 셀 코드 2행", "rows", case_numeric_code_cell),
        Case("09_unit_mismatch.xlsx", "품목 기본 단위와 다른 단위 1행", "rows", case_unit_mismatch),
        Case(
            "10_header_whitespace.xlsx",
            "헤더 공백·조합형 한글(정상 처리)",
            "ok",
            case_header_whitespace,
        ),
        Case(
            "11_no_order_sheet.xlsx",
            "'수주' 시트 없음 → 첫 시트(Sheet1)",
            "ok",
            case_no_order_sheet,
        ),
        Case(
            "12_other_batch_key.xlsx",
            "01_normal과 업무 키 2개 겹침(01 확정 후 업로드하면 행 오류)",
            "ok",
            case_other_batch_key,
        ),
        Case(
            "13_max_rows.xlsx",
            f"행 수 상한 정확히 {max_rows:,}행",
            "ok",
            lambda: workbook_bytes(many_rows(max_rows)),
        ),
        Case(
            "14_over_max_rows.xlsx",
            f"행 수 상한 초과 {max_rows + 1:,}행",
            "file",
            lambda: workbook_bytes(many_rows(max_rows + 1)),
        ),
        Case("15_old_format.xls", "구버전 .xls", "file", lambda: OLE_SAMPLE),
        Case("16_macro.xlsm", "매크로 포함 형식 .xlsm", "file", case_normal),
    ]


# .xls(OLE 복합 문서) 시작 바이트 + 임의 내용. 실제 .xls가 아니라 형식 감지용 표본이다.
OLE_SAMPLE = bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00" * 504


DEFAULT_KEY_PREFIX = "SO-"


def apply_key_prefix(content: bytes, key_prefix: str) -> bytes:
    """수주번호 열의 "SO-" 접두어를 key_prefix로 바꾼다.

    시연 때 개발 DB에 이미 확정한 수주와 키가 겹치지 않게 하기 위함이다.

    .xlsx가 아닌 표본(.xls)은 그대로 둔다. 같은 파일 안·파일 사이의 키 관계는 유지된다.
    """
    if key_prefix == DEFAULT_KEY_PREFIX or not content.startswith(b"PK"):
        return content
    from openpyxl import load_workbook

    from app.order_excel import normalize_header

    workbook = load_workbook(io.BytesIO(content))
    for sheet in workbook.worksheets:
        header = [normalize_header(c.value) if c.value is not None else "" for c in sheet[1]]
        if "수주번호" not in header:
            continue
        column = header.index("수주번호") + 1
        for (cell,) in sheet.iter_rows(min_row=2, min_col=column, max_col=column):
            value = cell.value
            if isinstance(value, str) and value.startswith(DEFAULT_KEY_PREFIX):
                cell.value = key_prefix + value[len(DEFAULT_KEY_PREFIX) :]
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def write_files(out_dir: Path, max_rows: int, key_prefix: str = DEFAULT_KEY_PREFIX) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for case in cases(max_rows):
        path = out_dir / case.file_name
        path.write_bytes(apply_key_prefix(case.build(), key_prefix))
        written.append(path)
    return written


# ---------------------------------------------------------------- 기준정보 등록


def seed_master() -> tuple[int, int]:
    """가상 품목·거래처를 DATABASE_URL의 DB에 등록한다(이미 있으면 건너뜀). 감사 로그를 남긴다."""
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.audit import AuditContext, record_audit
    from app.config import get_settings
    from app.db import get_engine
    from app.models import Customer, Item

    if get_settings().data_kind != "synthetic":
        raise SystemExit("DATA_KIND=synthetic 에서만 가상 기준정보를 등록할 수 있습니다.")
    ctx = AuditContext.for_cli()
    added_items = added_customers = 0
    with Session(get_engine()) as db:
        for code, name, unit in ITEMS:
            if db.scalar(select(Item.id).where(Item.item_code == code)) is None:
                item = Item(
                    item_code=code, item_name=name, default_unit=unit, data_source="synthetic"
                )
                db.add(item)
                db.flush()
                record_audit(
                    db,
                    ctx,
                    action="cli.item.created",
                    target_type="item",
                    target_id=item.id,
                    after={"item_code": code, "item_name": name, "default_unit": unit},
                )
                added_items += 1
        for code, name in CUSTOMERS:
            if db.scalar(select(Customer.id).where(Customer.customer_code == code)) is None:
                customer = Customer(customer_code=code, customer_name=name, data_source="synthetic")
                db.add(customer)
                db.flush()
                record_audit(
                    db,
                    ctx,
                    action="cli.customer.created",
                    target_type="customer",
                    target_id=customer.id,
                    after={"customer_code": code, "customer_name": name},
                )
                added_customers += 1
        db.commit()
    return added_items, added_customers


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m simulator.orders")
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("write-files", help="정상·오류 사례 엑셀 파일 생성")
    write.add_argument("--out", type=Path, default=Path(".synthetic/orders"))
    write.add_argument("--max-rows", type=int, default=20_000, help="경계 사례의 행 수 상한")
    write.add_argument(
        "--key-prefix",
        default=DEFAULT_KEY_PREFIX,
        help='수주번호 접두어(기본 "SO-"). 개발 DB에 이미 확정한 수주와 겹치지 않게 할 때 바꾼다',
    )
    sub.add_parser("seed-master", help="가상 품목·거래처를 개발 DB에 등록")
    args = parser.parse_args(argv)

    if args.command == "write-files":
        for path in write_files(args.out, args.max_rows, args.key_prefix):
            print(path)
        return 0
    items, customers = seed_master()
    print(
        f"가상 품목 {items}건, 가상 거래처 {customers}건을 등록했습니다(이미 있는 코드는 건너뜀)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
