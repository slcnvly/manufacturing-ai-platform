"""데이터 요청 템플릿 테스트 (HUB-01 수주 템플릿 호환, QTE-01·QTE-03·QTE-04 요청 템플릿).

예시·채움 데이터는 모두 synthetic(가상)이다.
"""

import io
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter
from sqlalchemy import Engine

from app.company import load_profile
from app.config import get_settings
from app.order_excel import (
    HEADERS,
    PREFERRED_SHEET_NAME,
    REQUIRED_HEADERS,
    UploadLimits,
    read_sheet,
)
from data_requests.specs import (
    ASSUMED_MARK,
    BOM,
    CAD,
    DATASETS,
    LEAD_TIMES,
    ORDER_NOTES,
    ORDERS,
    PROCESSES,
    QUOTES,
    REVERSE_DATASETS,
    DatasetSpec,
)
from data_requests.templates import (
    DESCRIPTION_SHEET,
    EXAMPLE_LABEL,
    EXAMPLE_SHEET,
    TEXT_FORMAT,
    build_template,
    code_column_indexes,
    main,
)
from simulator.orders import Row, normal_rows
from tests.order_helpers import admin_client, seed_master, upload, upload_ok

LIMITS = UploadLimits(50 * 1024 * 1024, 100, 20_000)


def _open(content: bytes) -> Workbook:
    return load_workbook(io.BytesIO(content))


def _filled_order_template(rows: list[Row]) -> bytes:
    """사용자가 입력 시트 2행부터 값을 적은 것처럼 템플릿을 채운다."""
    workbook = _open(build_template(ORDERS))
    sheet = workbook[PREFERRED_SHEET_NAME]
    for row_index, values in enumerate(rows, start=2):
        for column_index, value in enumerate(values, start=1):
            sheet.cell(row=row_index, column=column_index, value=value)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------- 구성


@pytest.mark.parametrize("dataset", DATASETS, ids=lambda s: s.key)
def test_template_sheets_and_header_only_input(dataset: DatasetSpec) -> None:
    workbook = _open(build_template(dataset))
    assert workbook.sheetnames == [dataset.input_sheet, EXAMPLE_SHEET, DESCRIPTION_SHEET]
    sheet = workbook[dataset.input_sheet]
    assert [c.value for c in sheet[1]] == dataset.headers()
    # 입력 시트에는 예시 행이 없다(2행 이후 값 없음).
    assert all(cell.value is None for row in sheet.iter_rows(min_row=2) for cell in row)


@pytest.mark.parametrize("dataset", DATASETS, ids=lambda s: s.key)
def test_example_sheet_rows_marked_as_example(dataset: DatasetSpec) -> None:
    sheet = _open(build_template(dataset))[EXAMPLE_SHEET]
    assert "synthetic(가상)" in str(sheet.cell(row=1, column=1).value)
    assert [c.value for c in sheet[2]] == ["구분", *dataset.headers()]
    data_rows = list(sheet.iter_rows(min_row=3, values_only=True))
    assert len(data_rows) == len(dataset.examples) >= 1
    assert all(row[0] == EXAMPLE_LABEL for row in data_rows)


@pytest.mark.parametrize("dataset", DATASETS, ids=lambda s: s.key)
def test_description_sheet_covers_every_field(dataset: DatasetSpec) -> None:
    sheet = _open(build_template(dataset))[DESCRIPTION_SHEET]
    values = list(sheet.iter_rows(values_only=True))
    header_row = next(i for i, r in enumerate(values) if r[0] == "헤더")
    described = [r[0] for r in values[header_row + 1 :]]
    assert described == dataset.headers()
    for row in values[header_row + 1 :]:
        assert row[1] in {"필수", "선택"}
        assert row[9] in {"[가정]", "[확인]"}
        assert all(cell not in (None, "") for cell in row[2:9])


# ---------------------------------------------------------------- 코드 열 텍스트 서식


@pytest.mark.parametrize(
    ("dataset", "expected"),
    [
        (ORDERS, {"수주번호", "거래처코드", "품목코드", "도면번호", "견적번호"}),
        (BOM, {"부모품목코드", "자식품목코드", "도면번호"}),
        (
            QUOTES,
            {
                "견적번호",
                "거래처코드",
                "품목코드",
                "프로젝트번호",
                "도면번호",
                "수주번호",
                "견적서파일명",
            },
        ),
        (CAD, {"도면번호", "파일명", "품목코드", "견적번호", "수주번호"}),
        (PROCESSES, {"공정코드", "외주처코드"}),
    ],
    ids=lambda v: getattr(v, "key", ""),
)
def test_code_columns_are_text_format(dataset: DatasetSpec, expected: set[str]) -> None:
    assert {f.header for f in dataset.fields if f.is_code} == expected
    workbook = _open(build_template(dataset))
    sheet = workbook[dataset.input_sheet]
    example = workbook[EXAMPLE_SHEET]
    for column in code_column_indexes(dataset):
        letter = get_column_letter(column)
        assert sheet.column_dimensions[letter].number_format == TEXT_FORMAT
        assert sheet.cell(row=2, column=column).number_format == TEXT_FORMAT
        assert sheet.cell(row=1000, column=column).number_format == TEXT_FORMAT
        assert example.cell(row=3, column=column + 1).number_format == TEXT_FORMAT
    non_code = [i for i, f in enumerate(dataset.fields, start=1) if not f.is_code]
    assert all(sheet.cell(row=2, column=c).number_format != TEXT_FORMAT for c in non_code)


def test_leading_zero_code_kept_in_example() -> None:
    sheet = _open(build_template(QUOTES))[EXAMPLE_SHEET]
    column = [f.header for f in QUOTES.fields].index("거래처코드") + 2
    assert sheet.cell(row=3, column=column).value == "0071"


# ---------------------------------------------------------------- 수주 템플릿 = HUB-01 헤더


def test_order_template_matches_hub01_constants() -> None:
    """수주 템플릿 시트 이름·헤더·필수 여부는 HUB-01 업로드 검증 상수에서 온다."""
    assert ORDERS.input_sheet == PREFERRED_SHEET_NAME == "수주"
    assert ORDERS.headers() == list(HEADERS)
    assert tuple(f.header for f in ORDERS.fields if f.required) == REQUIRED_HEADERS
    assert set(ORDER_NOTES) == set(HEADERS)
    assert not any(ASSUMED_MARK in h for h in ORDERS.headers())


@pytest.mark.parametrize("dataset", [CAD, BOM, QUOTES], ids=lambda s: s.key)
def test_not_yet_uploadable_templates_mark_every_header_assumed(dataset: DatasetSpec) -> None:
    assert not dataset.upload_ready
    assert all(h.endswith(ASSUMED_MARK) for h in dataset.headers())
    sheet = _open(build_template(dataset))[DESCRIPTION_SHEET]
    assert "업로드 기능 개발 시 확정" in str(sheet.cell(row=1, column=1).value)


def test_filled_order_template_passes_hub01_validation_offline() -> None:
    sheet = read_sheet(_filled_order_template(normal_rows()), LIMITS)
    assert sheet.sheet_name == "수주"
    assert len(sheet.rows) == 30  # 작성예시 시트의 행은 읽지 않는다


def test_hub01_filled_order_template_uploads_without_errors(
    make_client: Callable[[], TestClient], test_engine: Engine
) -> None:
    """HUB-01: 템플릿에 synthetic 행을 채운 파일은 업로드 검증을 오류 없이 통과한다."""
    seed_master(test_engine)
    admin = admin_client(make_client, test_engine)
    batch = upload_ok(admin, _filled_order_template(normal_rows()), file_name="가상_수주.xlsx")
    assert batch["sheet_name"] == "수주"
    assert (batch["total_rows"], batch["error_rows"]) == (30, 0)


def test_hub01_empty_order_template_is_no_data(
    make_client: Callable[[], TestClient], test_engine: Engine
) -> None:
    """HUB-01: 빈 템플릿(헤더만, 텍스트 서식만 있는 빈 셀)은 "데이터 행 없음"으로 거부된다."""
    admin = admin_client(make_client, test_engine)
    response = upload(admin, build_template(ORDERS))
    assert response.status_code == 400
    assert response.json()["detail"] == "데이터 행이 없습니다."


def test_templates_cli_writes_one_file_per_dataset(tmp_path: Path) -> None:
    assert main(["--out", str(tmp_path)]) == 0
    company_name = load_profile(get_settings().company).display_name
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        f"{company_name}_{d.file_name}" for d in DATASETS
    )
    assert all(company_name not in d.file_name for d in DATASETS)


@pytest.mark.parametrize("dataset", DATASETS, ids=lambda s: s.key)
def test_markdown_table_lists_every_header(dataset: DatasetSpec) -> None:
    from data_requests.markdown import field_table

    table = field_table(dataset)
    assert len(table.strip().splitlines()) == 2 + len(dataset.fields)
    assert all(f"| {h} |" in table for h in dataset.headers())


def test_markdown_cli_rejects_unknown_key() -> None:
    from data_requests.markdown import main as markdown_main

    assert markdown_main(["unknown"]) == 2
    assert markdown_main(["orders"]) == 0


def _write_docs(tmp_path: Path) -> Path:
    from data_requests.check_docs import DOC_FILES, FIELDS_BEGIN, FIELDS_END
    from data_requests.markdown import field_table

    by_key = {d.key: d for d in DATASETS}
    for key, name in DOC_FILES.items():
        table = field_table(by_key[key])
        (tmp_path / name).write_text(
            f"# 문서\n\n{FIELDS_BEGIN}\n{table}{FIELDS_END}\n\n끝\n", encoding="utf-8"
        )
    return tmp_path


def test_doc_check_passes_when_tables_match(tmp_path: Path) -> None:
    from data_requests.check_docs import check

    assert check(_write_docs(tmp_path)) == []


def test_doc_check_fails_on_changed_table_and_write_restores(tmp_path: Path) -> None:
    from data_requests.check_docs import check
    from data_requests.check_docs import main as check_main

    docs = _write_docs(tmp_path)
    bom = docs / "bom.md"
    original = bom.read_text(encoding="utf-8")
    bom.write_text(
        original.replace("| 소요량 [가정] | 필수 |", "| 소요량 [가정] | 선택 |"), "utf-8"
    )
    assert check(docs) == ["bom.md: 필드 표가 specs.py와 다릅니다. --write로 다시 생성하세요."]
    assert check_main(["--docs", str(docs)]) == 1
    assert check(docs, write=True) == []
    assert bom.read_text(encoding="utf-8") == original
    assert check_main(["--docs", str(docs)]) == 0


@pytest.mark.parametrize(
    "content",
    ["# 표식 없음\n", "<!-- fields:end -->\n<!-- fields:begin -->\n"],
)
def test_doc_check_reports_missing_markers(tmp_path: Path, content: str) -> None:
    from data_requests.check_docs import check

    docs = _write_docs(tmp_path)
    (docs / "cad.md").write_text(content, encoding="utf-8")
    problems = check(docs)
    assert len(problems) == 1 and problems[0].startswith("cad.md: ")


def test_doc_check_reports_missing_file(tmp_path: Path) -> None:
    from data_requests.check_docs import check

    docs = _write_docs(tmp_path)
    (docs / "quotes.md").unlink()
    assert check(docs) == ["quotes.md: 문서가 없습니다."]


def test_process_template_has_outsourcing_on_process_row() -> None:
    """QTE-03: 공정 템플릿은 외주 여부를 공정코드와 같은 행(같은 입력 시트)에서 받는다."""
    headers = [f.header for f in PROCESSES.fields]
    assert headers[0] == "공정코드" and "외주 여부" in headers
    sheet = _open(build_template(PROCESSES))[PROCESSES.input_sheet]
    row = [c.value for c in sheet[1]]
    assert "공정코드 [가정]" in row and "외주 여부 [가정]" in row


# ---------------------------------------------------------------- 역공학 요청 템플릿 (2026-11-21)


@pytest.mark.parametrize("dataset", REVERSE_DATASETS, ids=lambda s: s.key)
def test_reverse_template_has_three_full_width_examples(dataset: DatasetSpec) -> None:
    """INB·SHP·KPI·QTE 요청 템플릿: 예시는 3행이고 열 수가 헤더와 같으며 회사 실제 값이 아니다."""
    assert len(dataset.examples) == 3
    assert all(len(row) == len(dataset.fields) for row in dataset.examples)
    assert all(row[-1] == "가상 데이터" for row in dataset.examples)
    assert dataset.upload_ready is False


def test_lead_time_template_has_the_four_timestamps() -> None:
    """KPI-01: 제조(작업지시 확정 ~ 포장 완료)·수주출하(수주 확정 ~ 출하 완료) 리드타임 시각."""
    required = {f.header for f in LEAD_TIMES.fields if f.required}
    assert {
        "수주 확정 시각",
        "작업지시 확정 시각",
        "포장 완료 시각",
        "출하 완료 시각",
    } <= required


def test_reverse_template_keys_are_unique_and_documented() -> None:
    """요청 템플릿 key·파일 이름이 겹치지 않고, 문서 목록에 없는 key가 있으면 검사가 실패한다."""
    keys = [d.key for d in DATASETS]
    assert len(keys) == len(set(keys))
    assert len({d.file_name for d in DATASETS}) == len(DATASETS)
    from data_requests.check_docs import DOC_FILES

    assert set(keys) == set(DOC_FILES)


def test_doc_check_fails_when_reverse_doc_missing(tmp_path: Path) -> None:
    """실패 경로: 역공학 요청 문서가 하나 없으면 문서-정의 검사가 그 파일을 알려 준다."""
    from data_requests.check_docs import check

    docs = _write_docs(tmp_path)
    (docs / "lead-times.md").unlink()
    assert check(docs) == ["lead-times.md: 문서가 없습니다."]


def test_company_examples_fill_every_placeholder() -> None:
    """HUB-01: 예시값 자리표는 설정된 회사의 예시값으로 모두 채워진다(자리표가 남지 않는다)."""
    from data_requests.examples import TOKEN, company_examples, localized, token_names
    from data_requests.markdown import field_table

    company = get_settings().company
    examples = company_examples(company)
    assert token_names() and token_names() <= set(examples)
    filled = localized(company)
    assert not token_names(filled)
    assert [d.key for d in filled] == [d.key for d in DATASETS]
    for spec in filled:
        assert not TOKEN.search(field_table(spec))
    # 채운 정의로 만든 엑셀에도 자리표가 없고 회사 예시값이 들어 있다
    by_key = {d.key: d for d in filled}
    sheet = load_workbook(io.BytesIO(build_template(by_key["equipment_plc"])))[EXAMPLE_SHEET]
    cells = [str(c.value) for row in sheet.iter_rows() for c in row if c.value is not None]
    assert examples["equipment_code"] in cells
    assert not any(TOKEN.search(cell) for cell in cells)


def test_company_without_examples_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HUB-01 실패 경로: 예시값이 없는 회사나 모자란 예시값으로는 만들지 않는다."""
    from data_requests import examples
    from data_requests.check_docs import check

    with pytest.raises(examples.ExampleError):
        examples.localized("no_such_company")
    assert check(_write_docs(tmp_path), company="no_such_company") == [
        "이 회사의 요청 템플릿 예시값이 없습니다."
    ]
    monkeypatch.setattr(examples, "company_examples", lambda company: {"equipment_code": "X"})
    with pytest.raises(examples.ExampleError):
        examples.localized(get_settings().company)
