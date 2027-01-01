"""라인별 상태 비트표를 받은 열 형식에서 공통 명령의 열 형식으로 바꾼다(REQ-IOT).

회사가 보낸 비트표(CSV)의 머리글은 `라인코드,워드,비트,마스크_HEX,코드명,설명문,알람`이고, 공통 명령
`python -m app.cli import-status-bits`가 받는 머리글은
`line_code,word,bit,code_name,description,is_alarm,effective_from`이다. 이 모듈은 그 사이만 잇는다.

  python -m app.companies.onetouch.status_bits --in <받은 CSV> --out <바꾼 CSV> \
      --effective-from YYYY-MM-DD
  python -m app.cli import-status-bits --file <바꾼 CSV>

- 받은 비트표의 내용은 저장소에 넣지 않는다. 서버에서 이 두 명령으로 DB에 넣는다.
- 적용 시작일은 받은 표에 없어 명령에서 받는다(표가 확정된 날. 뜻이 바뀐 새 표는 새 날짜로 쌓인다).
- 마스크는 옮기지 않는다(공통 명령이 비트에서 다시 계산한다).
- 알람 열은 "알람"이나 "Y"(받은 표의 표기)면 참, 비었으면 거짓이다.
- 형식이 틀린 줄이 하나라도 있으면 줄 번호와 함께 알리고 아무것도 쓰지 않는다.
"""

import argparse
import csv
import io
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

# 받은 열 → 공통 명령의 열
COLUMNS: tuple[tuple[str, str], ...] = (
    ("라인코드", "line_code"),
    ("워드", "word"),
    ("비트", "bit"),
    ("코드명", "code_name"),
    ("설명문", "description"),
)
ALARM_COLUMN = "알람"
ALARM_WORDS = ("알람", "Y")
OUT_HEADER = (*(name for _, name in COLUMNS), "is_alarm", "effective_from")


class BitTableError(ValueError):
    """비트표 형식 오류(고정 문구와 줄 번호만 담는다. 표의 내용을 담지 않는다)."""


def convert(text: str, effective_from: date) -> tuple[str, int]:
    """받은 열 형식의 CSV 글 → (공통 명령의 열 형식 CSV 글, 줄 수)."""
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    header = [name.strip() for name in reader.fieldnames or []]
    wanted = (*(source for source, _ in COLUMNS), ALARM_COLUMN)
    missing = [name for name in wanted if name not in header]
    if missing:
        raise BitTableError("머리글에 없는 열이 있습니다: " + ", ".join(missing))
    reader.fieldnames = header
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(OUT_HEADER)
    problems: list[str] = []
    count = 0
    for line_no, row in enumerate(reader, start=2):
        flag = (row.get(ALARM_COLUMN) or "").strip()
        if flag and flag not in ALARM_WORDS:
            words = "'이나 '".join(ALARM_WORDS)
            problems.append(f"{line_no}번째 줄: 알람 열은 비우거나 '{words}'이어야 합니다")
            continue
        writer.writerow(
            [
                *((row.get(source) or "").strip() for source, _ in COLUMNS),
                "true" if flag else "false",
                effective_from.isoformat(),
            ]
        )
        count += 1
    if problems:
        raise BitTableError("형식 오류가 있어 아무것도 쓰지 않았습니다.\n" + "\n".join(problems))
    if not count:
        raise BitTableError("바꿀 줄이 없습니다.")
    return out.getvalue(), count


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.companies.onetouch.status_bits",
        description="받은 비트표 CSV를 import-status-bits가 받는 열 형식으로 바꾼다",
    )
    parser.add_argument("--in", dest="source", required=True)
    parser.add_argument("--out", dest="target", required=True)
    parser.add_argument("--effective-from", required=True, type=date.fromisoformat)
    args = parser.parse_args(argv)
    try:
        text = Path(args.source).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        print("파일을 읽지 못했습니다(UTF-8 CSV인지 확인해 주세요).", file=sys.stderr)
        return 1
    try:
        converted, count = convert(text, args.effective_from)
    except BitTableError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    try:
        Path(args.target).write_text(converted, encoding="utf-8")
    except OSError:
        print("바꾼 파일을 쓰지 못했습니다.", file=sys.stderr)
        return 1
    print(f"비트표 {count}줄을 바꿨습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
