"""가상 회사 기준표(QTE-03): 회사가 채워 보낸 3장짜리 견적자료 표와 같은 형식의 가상 표를 넣는다.

  python -m simulator.kyungdong.company_standards --login-id <관리자 아이디>

- 모두 지어낸 값이다(실제 회사의 작업량·단가가 아니다). 설비 종류·크기 구간은 가상 도면
  흐름(simulator.quote_flow)의 가상 반응기에 맞췄다: 용량 800L·1,500L는 "500L 이상 2,000L 미만",
  2,000L는 "2,000L 이상 10,000L 미만" 줄에 맞는다.
- 표를 엑셀로 만든 뒤, 화면의 "자료 요청 표 가져오기"와 같은 코드(읽기 → 검증 → 반영)로 ②·③만
  넣는다. 같은 값으로 다시 돌리면 바뀌는 것이 없다.
- 가상(synthetic) 환경에서만 돈다. 실제 데이터 DB에서는 거부한다.
- 넣은 행의 만든 사람(작업량 기준의 created_by)은 --login-id의 계정이다.

견적 화면에서 보이는 것(가상 반응기 도면으로 견적을 새로 만들면)
- ASSEMBLING·WELDING: 도면 용량의 구간 줄이 있어 인원·일수·하루 단가가 "회사 기준"
- POLISHING: "크기 모름" 줄만 있어 추정, 이유 "기준표에 이 크기 값이 없어 …"
- BENDING & PRESSING: 금액만 적힌 작업(lot) → 인원 1 × 일수 1 × lot 금액, 추정, 이유 = 비고

작업·품목·구입처 이름과 비고는 화면에 나오므로 종류 표시를 넣지 않는다(2026-12-23 PM 결정).
구입처 이름은 지어낸 것이고 실제 회사를 가리키지 않는다.
생성기 자료인지는 행의 data_source로 구분한다.
"""

import argparse
import sys
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.companies.kyungdong.request_form import (
    SHORT_PARTS,
    SHORT_WORK,
    build_workbook,
    parse_workbook,
    read_workbook,
)
from app.companies.kyungdong.request_import import Context, RowRejected, apply_row
from app.config import Settings, get_settings
from app.db import get_engine
from app.hub_baseline import upload_limits
from app.models import User

FAMILY = "반응기"
MIDDLE = "500L 이상 2,000L 미만"
LARGE = "2,000L 이상 10,000L 미만"
UNKNOWN = "(크기 모름)"


def _work(
    size: str,
    name: str,
    persons: int | None = None,
    days: int | None = None,
    rate: int | None = None,
    memo: str | None = None,
) -> dict[str, Any]:
    """② 한 줄(빈 값은 적지 않는다)."""
    row: dict[str, Any] = {"family": FAMILY, "size": size, "work_name": name}
    values = {"persons": persons, "days": days, "rate": rate, "memo": memo}
    row.update({key: value for key, value in values.items() if value is not None})
    return row


def rows() -> dict[str, list[dict[str, Any]]]:
    """회사가 노란 칸을 채운 것처럼 만든 가상 ②·③ 줄."""
    work: list[dict[str, Any]] = [
        _work(MIDDLE, "ASSEMBLING", 2, 4, 350_000, "일수 3~6일"),
        _work(LARGE, "ASSEMBLING", 2, 6, 380_000, "일수 5~9일"),
        _work(UNKNOWN, "ASSEMBLING", 2, 5, 350_000),
        _work(MIDDLE, "WELDING", 3, 8, 450_000),
        _work(LARGE, "WELDING", 3, 12, 480_000),
        # 크기 구간 줄이 없는 작업: 견적에서는 "기준표에 이 크기 값 없음"으로 추정
        _work(UNKNOWN, "POLISHING", 1, 3, 250_000),
        # 금액만 적힌 작업(lot): 인원·일수·단가가 비어 있고 비고에만 금액이 있다
        _work(
            UNKNOWN,
            "BENDING & PRESSING",
            memo="lot 400,000원 (범위 200,000~900,000원)",
        ),
    ]
    parts: list[dict[str, Any]] = [
        {
            "name": "사이트 글라스(투시창)",
            "spec": "SIGHT GLASS / LEVEL SIGHT GLASS",
            "count": 3,
            "price": 300_000,
            "vendor": "예솔테크",
            "memo": "Ø100 기준. Ø150 380,000원",
        },
        # 단가가 빈 품목: 견적에서 없음(빨간 칸)으로 남는다
        {
            "name": "베어링",
            "spec": "BEARING #6002ZZ",
            "count": 2,
            "memo": "규격마다 단가가 다르다",
        },
    ]
    return {SHORT_WORK: work, SHORT_PARTS: parts}


def seed(db: Session, settings: Settings, actor_id: int) -> dict[str, dict[str, int]]:
    """시트별 결과 수(insert·update·unchanged). 가상 환경이 아니면 ValueError."""
    if settings.data_kind != "synthetic":
        raise ValueError("synthetic 환경에서만 가상 회사 기준표를 넣을 수 있습니다.")
    data = read_workbook(build_workbook(rows()), upload_limits(settings))
    parse_workbook(data)
    ctx = Context(db, settings, "synthetic", actor_id)
    counts: dict[str, dict[str, int]] = {}
    for sheet in (SHORT_WORK, SHORT_PARTS):
        sheet_counts = counts.setdefault(sheet, {})
        for row in data.sheets[sheet]:
            if row.errors:
                raise ValueError(f"{sheet} {row.row_number}행: {row.errors[0]['message']}")
            try:
                outcome = apply_row(ctx, sheet, row.values)
            except RowRejected as exc:
                raise ValueError(f"{sheet} {row.row_number}행: {exc}") from None
            sheet_counts[outcome.action] = sheet_counts.get(outcome.action, 0) + 1
    return counts


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m simulator.kyungdong.company_standards")
    parser.add_argument("--login-id", required=True, help="넣은 사람으로 남길 관리자 계정")
    args = parser.parse_args(argv)
    settings = get_settings()
    with Session(get_engine()) as db:
        admin = User.login_id == args.login_id, User.is_active, User.role == "admin"
        actor = db.scalar(select(User.id).where(*admin))
        if actor is None:
            print("켜져 있는 관리자 계정을 찾을 수 없습니다.", file=sys.stderr)
            return 1
        try:
            counts = seed(db, settings, actor)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        db.commit()
    for sheet, result in counts.items():
        print(f"{sheet}: " + ", ".join(f"{k} {v}" for k, v in sorted(result.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
