"""이미 들어 있는 생성기 자료의 옛 표시를 지운다 (ADM-04, 2026-12-23 PM 결정).

생성기는 예전에 자료 이름에 "가상"을 넣었다. 생성기 코드를 고쳐도 이미 DB에 든 줄은 그대로라서,
이 명령이 글자 열에서 옛 낱말을 새 이름으로 바꾼다.

- **가상 데이터 환경에서만** 돈다(실제 환경에서는 거부한다).
- 바꾸는 것: 글자 열과 JSON 열 안의 글자. 먼저 짝(옛 글자 → 새 글자)을 차례로 바꾸고, 그래도 남은
  표시 낱말은 낱말만 지운다. 짝은 공통 생성기의 것(COMMON)과 회사 생성기의 것
  (simulator.<회사>.relabel 모듈의 PHRASES, 없으면 생략)이다.
- 바꾸지 않는 것: 내부 구분 값(data_source 같은 열의 값, 번호의 V 접두어), 계정·세션·로그인 기록,
  감사 로그(지난 일의 기록이라 고치지 않는다), 환경 표식, 설정, 파일 원본(바이트 열).
- `check`는 고치지 않고 남은 줄 수만 센다. `apply`는 한 트랜잭션으로 고친다(실패하면 모두 취소).

    python -m simulator.relabel check
    python -m simulator.relabel apply
"""

import argparse
import importlib
import json
import re
import sys
from collections.abc import Sequence
from typing import Any

from sqlalchemy import JSON, Engine, MetaData, String, Table, Text, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from simulator import estimate_history, eto, orders

# 표시 낱말(대소문자 가리지 않음). 화면 검사(e2e)가 보는 것과 같다
MARK = re.compile(r"가상|synthetic", re.IGNORECASE)

# 손대지 않는 표: 계정·세션·로그인 기록, 감사 로그, 환경 표식, 설정, migration 기록
SKIP_TABLES = frozenset(
    {
        "alembic_version",
        "users",
        "sessions",
        "login_attempts",
        "audit_logs",
        "system_environment",
        "system_settings",
    }
)
# 값이 내부 구분인 열(이름으로 고른다): 종류·출처·상태 같은 코드 값
SKIP_COLUMNS = frozenset({"data_source", "data_kind", "source_kind", "kind", "status", "state"})

# 공통 생성기의 옛 이름 → 새 이름(긴 것부터 바꾼다)
COMMON: tuple[tuple[str, str], ...] = (
    *((f"가상 고객사 {n}", name) for n, name in enumerate(eto.CUSTOMER_NAMES, start=1)),
    *((f"가상 공급처 {n}", name) for n, name in enumerate(eto.SUPPLIER_NAMES, start=1)),
    *((f"가상 외주처 {n}", name) for n, name in enumerate(eto.VENDOR_NAMES, start=1)),
    ("가상 검사자", eto.INSPECTOR_NAME),
    ("가상 클레임(생성기)", "고객 접수 내용 확인 중"),
    *((f"가상거래처 {name}", name) for _, name in orders.CUSTOMERS),
    ("(가상(synthetic) 데이터 기준)", ""),
    ("가상(synthetic) 데이터", "시험용 자료"),
    ("가상 데이터(생성기)", ""),
    ("가상 문서입니다. 실제 회사의 기준이 아닙니다.", ""),
    ("가상 문서입니다.", ""),
    ("가상 품목 ", ""),
    ("가상 거래처", estimate_history.HEAD_TEXT["customer_name"]),
    ("가상 값", estimate_history.TEXT_VALUE),
    ("가상 데이터", ""),
)
# 값 전체가 표시 낱말뿐이던 칸(견적 이력 생성기의 글자 값)에 넣는 말
ONLY_MARK = estimate_history.TEXT_VALUE

# 짝으로 바꾼 뒤에도 남은 낱말을 지우는 규칙(낱말과 바로 뒤의 빈칸·밑줄·붙임표)
_LEFTOVER = re.compile(r"\(?가상\)?[ _\-]?|\(?synthetic\)?[ _\-]?", re.IGNORECASE)


def company_phrases(company: str) -> tuple[tuple[str, str], ...]:
    """회사 생성기의 옛 이름 → 새 이름. 회사 폴더에 모듈이 없으면 빈 목록."""
    try:
        module = importlib.import_module(f"simulator.{company}.relabel")
    except ModuleNotFoundError:
        return ()
    return tuple(module.PHRASES)


def clean_text(text: str, phrases: Sequence[tuple[str, str]]) -> str:
    """글자 하나를 고친다: 짝을 긴 것부터 바꾸고, 남은 표시 낱말은 지운다."""
    if not MARK.search(text):
        return text
    if text.strip() == "가상":
        return ONLY_MARK
    for old, new in sorted(phrases, key=lambda pair: -len(pair[0])):
        text = text.replace(old, new)
    text = _LEFTOVER.sub("", text)
    return re.sub(r"[ \t]{2,}", " ", text).strip() if MARK.search(text) is None else text


def _clean_json(value: Any, phrases: Sequence[tuple[str, str]], path: str = "") -> Any:
    """JSON 값 안의 글자를 고친다. 내부 구분 값이 든 키(SKIP_COLUMNS)는 그대로 둔다."""
    if isinstance(value, str):
        return clean_text(value, phrases)
    if isinstance(value, list):
        return [_clean_json(item, phrases, path) for item in value]
    if isinstance(value, dict):
        return {
            key: item if key in SKIP_COLUMNS else _clean_json(item, phrases, key)
            for key, item in value.items()
        }
    return value


def _marked(value: Any) -> bool:
    if isinstance(value, str):
        return MARK.search(value) is not None
    if isinstance(value, list):
        return any(_marked(item) for item in value)
    if isinstance(value, dict):
        return any(_marked(item) for key, item in value.items() if key not in SKIP_COLUMNS)
    return False


def _text_columns(table: Table) -> list[Any]:
    return [
        column
        for column in table.columns
        if column.name not in SKIP_COLUMNS
        and not column.primary_key
        and isinstance(column.type, String | Text | JSON | JSONB)
    ]


def relabel(
    db: Session, engine: Engine, phrases: Sequence[tuple[str, str]], *, apply: bool
) -> dict[str, dict[str, int]]:
    """표마다 표시가 남은 줄 수(found)와 고친 뒤에도 남은 줄 수(left)를 돌려준다.

    apply가 거짓이면 아무것도 고치지 않는다(left = found).
    """
    meta = MetaData()
    meta.reflect(bind=engine)
    report: dict[str, dict[str, int]] = {}
    for table in sorted(meta.tables.values(), key=lambda t: t.name):
        keys = list(table.primary_key.columns)
        columns = _text_columns(table)
        if table.name in SKIP_TABLES or not keys or not columns:
            continue
        found = left = 0
        for row in db.execute(select(*keys, *columns)).mappings():
            changes: dict[str, Any] = {}
            still = False
            for column in columns:
                value = row[column.name]
                if value is None or not _marked(value):
                    continue
                new = (
                    clean_text(value, phrases)
                    if isinstance(value, str)
                    else _clean_json(value, phrases)
                )
                changes[column.name] = new
                still = still or _marked(new)
            if not changes:
                continue
            found += 1
            if not apply:
                left += 1
                continue
            left += int(still)
            same_row = (key == row[key.name] for key in keys)
            db.execute(update(table).where(*same_row).values(**changes))
        if found:
            report[table.name] = {"found": found, "left": left}
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m simulator.relabel")
    parser.add_argument("command", choices=("check", "apply"))
    args = parser.parse_args(argv)

    from app.config import get_settings
    from app.db import get_engine

    settings = get_settings()
    if settings.data_kind != "synthetic":
        print("가상 데이터 환경에서만 실행합니다.", file=sys.stderr)
        return 2
    phrases = (*COMMON, *company_phrases(settings.company))
    engine = get_engine()
    with Session(engine) as db, db.begin():
        report = relabel(db, engine, phrases, apply=args.command == "apply")
    print(
        json.dumps(
            {
                "command": args.command,
                "tables": report,
                "found": sum(t["found"] for t in report.values()),
                "left": sum(t["left"] for t in report.values()),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
