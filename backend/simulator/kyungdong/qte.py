"""가상(synthetic) 표준 BOM 템플릿에 시스템용 산식을 채운다 (QTE-04 시연·테스트).

  python -m simulator.qte seed-formulas

- synthetic 환경(DATA_KIND=synthetic)의 synthetic 행에만 쓴다.
  실제 데이터(real) DB에서는 거부한다.
- 가상 양식(simulator/baseline.py)의 템플릿 VB-R1000을 확정한 뒤 실행한다.
- 산식은 가상 값이다. 실제 회사 산식이 아니다(원문 산식은 템플릿의 "수량 산식" 참고 메모).
"""

import argparse
import sys
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_engine
from app.models import BomTemplate, BomTemplateLine
from app.qte_bom import validate_formula

# (템플릿 코드, 부위) → (수량 산식, 부피 산식 mm³). None은 산식 없음(기준 수량 사용).
SYNTHETIC_FORMULAS: dict[tuple[str, str], tuple[str | None, str | None]] = {
    ("VB-R1000", "동체(Shell)"): (
        # 동체 전개 면적 ÷ 판재 1장 면적, 올림
        "ceil(pi * D * H / (plate_width * plate_length))",
        "pi * D * H * t",
    ),
    ("VB-R1000", "상부 경판"): (
        # 수량은 기준 수량(1장) 그대로 → 화면에 "산식 없음, 기준 수량 사용"
        None,
        "pi * (D / 2 + 50) * (D / 2 + 50) * t",
    ),
    ("VB-R1000", "노즐"): ("nozzle_count * 0.5", None),
}


# 가상 옵션·제어반 가격 기준(견적 구조). 모두 지어낸 값이다. 화면과 같은 API로 넣는다
# (simulator.quote_flow.ensure_options).
# 이름·조건 글은 화면에 나오므로 종류 표시를 넣지 않는다(2026-12-23 PM 결정).
# 구분은 코드의 V 접두어다.
SYNTHETIC_PANEL = "VO-CP-STD"
SYNTHETIC_AGITATOR = "VO-AG-01"
SYNTHETIC_LOADCELL = "VO-LC"
SYNTHETIC_OPTIONS: tuple[dict[str, str], ...] = (
    {
        "code": SYNTHETIC_PANEL,
        "name": "제어반(기본)",
        "category": "control_panel",
        "pricing": "fixed",
        "amount": "1500000",
        "condition": "인버터 1대, 조작반 1면 기준",
    },
    {
        "code": SYNTHETIC_AGITATOR,
        "name": "교반기",
        "category": "body_part",
        "pricing": "fixed",
        "amount": "2000000",
        "condition": "교반기가 있는 도면",
    },
    {
        "code": "VO-JK",
        "name": "자켓 추가",
        "category": "option",
        "pricing": "percent_of_body",
        "amount": "30",
        "condition": "자재·제작 금액의 30%",
    },
    {
        "code": SYNTHETIC_LOADCELL,
        "name": "로드셀",
        "category": "option",
        "pricing": "per_unit",
        "amount": "700000",
        "unit": "개",
        "condition": "다리 수만큼",
    },
)


# 가상 제작 작업량 기준(견적 구조). 모두 지어낸 값이다. 1인 1일 단가는 가상 양식의 임률
# (VP-CUT, VP-WELD)을 쓴다. 용량 1,500L를 경계로 일수가 다르고, 용량을 모를 때 쓰는 줄이 따로 있다.
SYNTHETIC_WORK_STANDARDS: tuple[dict[str, Any], ...] = tuple(
    {
        "work_type_code": code,
        "work_type_name": name,
        "product_family": family,
        "size_min": size_min,
        "size_max": size_max,
        "persons": persons,
        "days": days,
        "rate_code": rate_code,
        "sort_order": order,
    }
    for order, (code, name, rate_code, persons) in enumerate(
        (
            ("VW-CUT", "절단·벤딩", "VP-CUT", "1"),
            ("VW-WELD", "용접·조립", "VP-WELD", "2"),
        ),
        start=1,
    )
    for family, size_min, size_max, days in (
        ("반응기", None, "1500", "2" if code == "VW-CUT" else "4"),
        ("반응기", "1500", None, "3" if code == "VW-CUT" else "6"),
        (None, None, None, "2.5" if code == "VW-CUT" else "5"),
    )
)


def seed_formulas(db: Session, settings: Settings) -> int:
    """채운 줄 수. synthetic 환경이 아니면 ValueError."""
    if settings.data_kind != "synthetic":
        raise ValueError("synthetic 환경에서만 가상 산식을 채울 수 있습니다.")
    updated = 0
    for (template_code, part), (quantity, volume) in SYNTHETIC_FORMULAS.items():
        lines = db.scalars(
            select(BomTemplateLine)
            .join(BomTemplate, BomTemplate.id == BomTemplateLine.template_id)
            .where(
                BomTemplate.template_code == template_code,
                BomTemplateLine.part == part,
                BomTemplateLine.data_source == "synthetic",
            )
        ).all()
        for line in lines:
            line.system_quantity_formula = validate_formula(settings, quantity)
            line.system_volume_formula = validate_formula(settings, volume)
            updated += 1
    return updated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m simulator.qte")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("seed-formulas", help="가상 템플릿에 시스템용 산식 채우기")
    parser.parse_args(argv)
    settings = get_settings()
    with Session(get_engine()) as db:
        try:
            count = seed_formulas(db, settings)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        db.commit()
    print(f"산식을 채운 템플릿 상세 줄: {count}개")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
