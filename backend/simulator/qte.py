"""가상(synthetic) 표준 BOM 템플릿에 시스템용 산식을 채운다 (QTE-04 시연·테스트).

  python -m simulator.qte seed-formulas

- synthetic 환경(DATA_ENVIRONMENT=synthetic)의 synthetic 행에만 쓴다.
  reference·onetouch DB에서는 거부한다.
- 가상 양식(simulator/baseline.py)의 템플릿 VB-R1000을 확정한 뒤 실행한다.
- 산식은 가상 값이다. 실제 경동 산식이 아니다(원문 산식은 템플릿의 "수량 산식" 참고 메모).
"""

import argparse
import sys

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


def seed_formulas(db: Session, settings: Settings) -> int:
    """채운 줄 수. synthetic 환경이 아니면 ValueError."""
    if settings.data_environment != "synthetic":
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
    print(f"가상 산식을 채운 템플릿 상세 줄: {count}개")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
