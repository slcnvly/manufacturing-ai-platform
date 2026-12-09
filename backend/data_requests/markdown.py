"""요청 문서(docs/<회사>/data-requests/*.md)에 넣을 필드 표를 specs.py에서 생성한다.

  python -m data_requests.markdown orders   # cad | orders | bom | quotes

필드 정의의 기준은 specs.py 한 곳이다. 정의를 바꾸면 이 명령으로 표를 다시 만들어 문서에 반영한다.
"""

import sys
from collections.abc import Sequence

from app.config import get_settings
from data_requests.examples import ExampleError, localized
from data_requests.specs import DATASETS, DatasetSpec

COLUMNS = (
    "헤더",
    "필수",
    "유형",
    "단위",
    "식별자·연결 키",
    "관계",
    "예시",
    "누락 시 기능 영향",
    "확인할 업무 규칙",
    "표시",
)


def _cell(value: str) -> str:
    return value.replace("|", "\\|")


def field_table(spec: DatasetSpec) -> str:
    lines = [
        "| " + " | ".join(COLUMNS) + " |",
        "|" + "---|" * len(COLUMNS),
    ]
    for header, field in zip(spec.headers(), spec.fields, strict=True):
        dtype = field.dtype + (" (텍스트 서식)" if field.is_code else "")
        values = (
            header,
            "필수" if field.required else "선택",
            dtype,
            field.unit,
            field.key,
            field.relation,
            field.example,
            field.impact,
            field.rule,
            field.mark,
        )
        lines.append("| " + " | ".join(_cell(v) for v in values) + " |")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    by_key = {d.key: d for d in DATASETS}
    if len(args) != 1 or args[0] not in by_key:
        print("사용법: python -m data_requests.markdown " + "|".join(by_key), file=sys.stderr)
        return 2
    try:
        # 예시값은 설정된 회사의 것으로 채운다(회사 폴더의 request_examples.py)
        filled = {d.key: d for d in localized(get_settings().company)}
    except ExampleError as exc:
        print(exc, file=sys.stderr)
        return 1
    sys.stdout.write(field_table(filled[args[0]]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
