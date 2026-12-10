"""데이터 요청 엑셀 템플릿 생성기. 파일 이름 앞에 설정된 회사(COMPANY)의 표시 이름을 붙인다.

  python -m data_requests.templates --out .data-requests

시트 구성: 입력 시트(헤더 행만) + "작성예시"(synthetic 예시 행, "예시" 표시) + "필드 설명".
코드 열은 셀 서식을 텍스트(@)로 지정해 엑셀이 앞자리 0을 지우지 않게 한다.
생성 파일은 커밋하지 않는다(.gitignore). 정의는 data_requests/specs.py 한 곳에 있다.
"""

import argparse
import io
import sys
from collections.abc import Sequence
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.company import profile_for
from app.config import get_settings
from data_requests.examples import ExampleError, localized
from data_requests.specs import DATASETS, DatasetSpec

EXAMPLE_SHEET = "작성예시"
DESCRIPTION_SHEET = "필드 설명"
EXAMPLE_LABEL = "예시"
TEXT_FORMAT = "@"
# 텍스트 서식을 미리 지정해 두는 입력 행 수(열 서식과 함께 적용)
TEXT_FORMAT_ROWS = 1000
DESCRIPTION_HEADERS = (
    "헤더",
    "필수/선택",
    "데이터 유형",
    "단위",
    "식별자·연결 키",
    "관계",
    "예시",
    "누락 시 기능 영향",
    "확인할 업무 규칙",
    "표시",
)
EXAMPLE_NOTE = (
    "이 시트의 행은 작성 방법을 보여주는 synthetic(가상) 예시입니다. 실제 데이터가 아니며 "
    "업로드·분석에 쓰지 않습니다. 실제 데이터는 첫 번째 입력 시트에 적어 주세요."
)
ASSUMED_NOTE = (
    "이 템플릿의 헤더는 모두 [가정]이며 업로드 기능 개발 시 확정합니다(실제 양식 확인 후). "
    "기존 양식이 있으면 이 템플릿 대신 기존 양식 그대로 보내 주셔도 됩니다."
)

_HEADER_FONT = Font(bold=True)
_HEADER_FILL = PatternFill("solid", fgColor="DDEBF7")
_EXAMPLE_FILL = PatternFill("solid", fgColor="FFF2CC")


def _style_header(sheet: Worksheet, row: int, count: int) -> None:
    for column in range(1, count + 1):
        cell = sheet.cell(row=row, column=column)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="top")


def _set_widths(sheet: Worksheet, widths: Sequence[int]) -> None:
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width


def _text_format_columns(sheet: Worksheet, columns: Sequence[int], first_row: int) -> None:
    """열 서식과 입력 예정 셀 서식을 모두 텍스트로 지정한다."""
    for column in columns:
        letter = get_column_letter(column)
        sheet.column_dimensions[letter].number_format = TEXT_FORMAT
        for row in range(first_row, first_row + TEXT_FORMAT_ROWS):
            sheet.cell(row=row, column=column).number_format = TEXT_FORMAT


def code_column_indexes(spec: DatasetSpec) -> list[int]:
    """입력 시트 기준 코드 열 번호(1부터)."""
    return [index for index, field in enumerate(spec.fields, start=1) if field.is_code]


def build_template(spec: DatasetSpec) -> bytes:
    workbook = Workbook()
    headers = spec.headers()
    widths = [max(12, len(h) * 2 + 2) for h in headers]

    # 1) 입력 시트: 헤더 행만
    sheet = workbook.active
    assert sheet is not None
    sheet.title = spec.input_sheet
    sheet.append(headers)
    _style_header(sheet, 1, len(headers))
    _set_widths(sheet, widths)
    _text_format_columns(sheet, code_column_indexes(spec), first_row=2)
    sheet.freeze_panes = "A2"

    # 2) 작성예시: 안내 1행 + "구분" 열 + 헤더 + synthetic 예시 행
    example = workbook.create_sheet(EXAMPLE_SHEET)
    example.append([EXAMPLE_NOTE])
    example.cell(row=1, column=1).font = Font(bold=True, color="C00000")
    example.append(["구분", *headers])
    _style_header(example, 2, len(headers) + 1)
    for row in spec.examples:
        example.append([EXAMPLE_LABEL, *row])
    for row_index in range(3, 3 + len(spec.examples)):
        example.cell(row=row_index, column=1).fill = _EXAMPLE_FILL
        for column in code_column_indexes(spec):
            example.cell(row=row_index, column=column + 1).number_format = TEXT_FORMAT
    _set_widths(example, [8, *widths])
    example.freeze_panes = "B3"

    # 3) 필드 설명
    description = workbook.create_sheet(DESCRIPTION_SHEET)
    start = 1
    if not spec.upload_ready:
        description.append([ASSUMED_NOTE])
        description.cell(row=1, column=1).font = Font(bold=True, color="C00000")
        start = 2
    description.append([f"용도: {spec.purpose}"])
    description.append(list(DESCRIPTION_HEADERS))
    _style_header(description, start + 1, len(DESCRIPTION_HEADERS))
    for header, field in zip(headers, spec.fields, strict=True):
        description.append(
            [
                header,
                "필수" if field.required else "선택",
                field.dtype + (" — 텍스트 서식으로 입력(앞자리 0 보존)" if field.is_code else ""),
                field.unit,
                field.key,
                field.relation,
                field.example,
                field.impact,
                field.rule,
                field.mark,
            ]
        )
    _set_widths(description, [18, 9, 30, 10, 22, 24, 18, 36, 36, 8])

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def template_file_name(spec: DatasetSpec, company_name: str) -> str:
    return f"{company_name}_{spec.file_name}"


def write_templates(
    out_dir: Path, company_name: str, datasets: Sequence[DatasetSpec] = DATASETS
) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for spec in datasets:
        path = out_dir / template_file_name(spec, company_name)
        path.write_bytes(build_template(spec))
        written.append(path)
    return written


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m data_requests.templates")
    parser.add_argument("--out", type=Path, default=Path(".data-requests"))
    args = parser.parse_args(argv)
    profile = profile_for(get_settings())
    try:
        # 예시값은 설정된 회사의 것으로 채운다(회사 폴더의 request_examples.py)
        datasets = localized(profile.code)
    except ExampleError as exc:
        print(exc, file=sys.stderr)
        return 1
    for path in write_templates(args.out, profile.display_name, datasets):
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
