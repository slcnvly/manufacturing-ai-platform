"""문서-정의 일치 검사.

요청 문서 폴더(--docs)의 *.md 필드 표가 specs.py에서 생성한 표와 같은지 확인한다.

  python -m data_requests.check_docs --docs <요청 문서 폴더>           # 검사(다르면 종료 코드 1)
  python -m data_requests.check_docs --docs <요청 문서 폴더> --write   # 표를 다시 생성

예시값 자리표("{ex:이름}")는 문서 폴더의 회사(docs/<회사>/data-requests) 예시값으로 채워 견준다.
문서의 필드 표는 FIELDS_BEGIN / FIELDS_END 표식 사이에 둔다. 표식 사이는 직접 고치지 않는다.
CI(backend 작업)는 저장소 전체를 체크아웃한 러너에서 이 검사를 실행한다.
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from app.company import installed_companies
from data_requests.examples import ExampleError, localized
from data_requests.markdown import field_table
from data_requests.specs import DATASETS

FIELDS_BEGIN = (
    "<!-- fields:begin — specs.py에서 생성(python -m data_requests.check_docs --write) -->"
)
FIELDS_END = "<!-- fields:end -->"
DOC_FILES = {
    "cad": "cad.md",
    "orders": "orders.md",
    "bom": "bom.md",
    "quotes": "quotes.md",
    "processes": "processes.md",
    # 역공학 요청 템플릿(2026-11-21)
    "rates": "rates.md",
    "actual_costs": "actual-costs.md",
    "part_blocks": "part-blocks.md",
    "table_labels": "table-labels.md",
    "inventory": "inventory.md",
    "inbound": "inbound.md",
    "inbound_plans": "inbound-plans.md",
    "shipments": "shipments.md",
    "inspections": "inspections.md",
    "claims": "claims.md",
    "lead_times": "lead-times.md",
    "agent_documents": "agent-documents.md",
    "labeled_drawings": "labeled-drawings.md",
    "equipment_plc": "equipment-plc.md",
    "process_results": "process-results.md",
    "quality_standards": "quality-standards.md",
    "work_standards": "work-standards.md",
    "work_conditions": "work-conditions.md",
}


class MarkerError(Exception):
    """표식이 없거나 순서·개수가 잘못됐다."""


def _split(text: str) -> tuple[str, str, str]:
    if text.count(FIELDS_BEGIN) != 1 or text.count(FIELDS_END) != 1:
        raise MarkerError("필드 표 표식(fields:begin/end)이 정확히 한 쌍 있어야 합니다.")
    head, rest = text.split(FIELDS_BEGIN)
    body, tail = rest.split(FIELDS_END)
    if FIELDS_END in head:
        raise MarkerError("fields:end 표식이 fields:begin보다 앞에 있습니다.")
    return head, body, tail


def extract_table(text: str) -> str:
    return _split(text)[1].strip("\n") + "\n"


def replace_table(text: str, table: str) -> str:
    head, _, tail = _split(text)
    return f"{head}{FIELDS_BEGIN}\n{table}{FIELDS_END}{tail}"


def docs_company(docs_dir: Path) -> str | None:
    """요청 문서 폴더(docs/<회사>/data-requests)가 어느 회사 것인가. 회사 폴더가 아니면 None."""
    name = docs_dir.resolve().parent.name
    return name if name in installed_companies() else None


def check(docs_dir: Path, *, write: bool = False, company: str | None = None) -> list[str]:
    """company를 주면 예시값 자리표를 그 회사의 예시값으로 채운 표와 견준다."""
    problems: list[str] = []
    try:
        datasets = DATASETS if company is None else localized(company)
    except ExampleError as exc:
        return [str(exc)]
    by_key = {d.key: d for d in datasets}
    if set(by_key) != set(DOC_FILES):
        problems.append(f"정의({sorted(by_key)})와 문서 목록({sorted(DOC_FILES)})이 다릅니다.")
    for key, file_name in DOC_FILES.items():
        path = docs_dir / file_name
        if key not in by_key:
            continue
        if not path.is_file():
            problems.append(f"{file_name}: 문서가 없습니다.")
            continue
        text = path.read_text(encoding="utf-8")
        expected = field_table(by_key[key])
        try:
            current = extract_table(text)
        except MarkerError as exc:
            problems.append(f"{file_name}: {exc}")
            continue
        if current == expected:
            continue
        if write:
            path.write_text(replace_table(text, expected), encoding="utf-8")
        else:
            problems.append(
                f"{file_name}: 필드 표가 specs.py와 다릅니다. --write로 다시 생성하세요."
            )
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m data_requests.check_docs")
    parser.add_argument("--docs", type=Path, required=True, help="요청 문서 폴더 경로")
    parser.add_argument("--write", action="store_true", help="다른 표를 specs.py 기준으로 덮어씀")
    parser.add_argument(
        "--company", default=None, help="예시값을 채울 회사 코드(비우면 문서 폴더의 회사)"
    )
    args = parser.parse_args(argv)
    company = args.company or docs_company(args.docs)
    problems = check(args.docs, write=args.write, company=company)
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        return 1
    print(f"문서-정의 일치 검사 통과: {len(DOC_FILES)}개 문서")
    return 0


if __name__ == "__main__":
    sys.exit(main())
