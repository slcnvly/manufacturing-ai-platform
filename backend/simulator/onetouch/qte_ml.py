"""견적 ML분석용 가상 학습 데이터 생성과 학습 명령(이 회사 전용) (QTE-05, QTE-06).

  python -m simulator.qte_ml train [--rows 400]

- **가상 데이터 환경에서만** 돈다. 실제 데이터 환경에는 학습 데이터가 없으므로 학습하지 않는다.
- 학습 데이터 = 가상 도면 값(재질·두께·절단 길이·단면 치수·홀·슬롯 수)을 만들고 **시스템의 규칙
  원가 계산(app.qte_bom.generate)을 그대로 불러** 원가를 얻는다. 그래서 가상 표준 BOM·단가가 먼저
  있어야 한다(scripts/dev.sh quote-flow가 넣는다).
- 계산에 쓴 가상 도면·BOM·원가는 저장하지 않는다(한 transaction 안에서 만들고 되돌린다).
- 실제 원가가 없으므로 "가상 실제 원가" = 규칙 원가 × 잡음(평균 1, 표준편차 4%, 고정 시드)을
  정답으로 쓴다 [가정]. 오차율은 이 잡음의 크기를 재는 것에 가깝고 실제 견적 정확도가 아니다
  (계획서 33쪽의 "견적 산출 정확도 ±5% 이내"를 달성했다는 뜻이 아니다).
"""

import argparse
import json
import random
import sys
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.company import drawing_spec
from app.config import Settings
from simulator.onetouch.cad import SHAPES
from simulator.onetouch.quote_flow import model_code

SEED = 20261129
DEFAULT_ROWS = 400
NOISE_SIGMA = 0.04
# 아래는 모두 가상 도면 값의 범위다(실제 제품 치수가 아니다).
MATERIALS = ("SS400", "SUS304")
THICKNESSES = ("1.2", "1.6", "2", "2.3", "3.2")
SECTIONS = ((41, 41), (41, 21), (50, 50), (75, 45), (100, 50))


class NoBaselineError(RuntimeError):
    """가상 표준 BOM·단가나 사용자 계정이 없어 규칙 원가를 계산할 수 없다."""


def synthetic_specs(count: int, seed: int = SEED) -> list[dict[str, Any]]:
    """가상 도면 값. 일부 줄은 홀·슬롯 수를 일부러 비운다(도면에 적히지 않은 경우)."""
    rng = random.Random(seed)  # noqa: S311 (가상 데이터, 보안 용도 아님)
    shapes = sorted(SHAPES)
    rows: list[dict[str, Any]] = []
    for _ in range(count):
        width, height = rng.choice(SECTIONS)
        shape = rng.choice(shapes)
        row: dict[str, Any] = {
            "model_code": model_code(shape),
            "profile_shape": SHAPES[shape][0],
            "material": rng.choice(MATERIALS),
            "thickness_mm": Decimal(rng.choice(THICKNESSES)),
            "cut_length_mm": Decimal(rng.randrange(1200, 9001, 300)),
            "section_width_mm": Decimal(width),
            "section_height_mm": Decimal(height),
            "hole_count": Decimal(rng.randrange(0, 41)),
            "slot_count": Decimal(rng.randrange(0, 13)),
        }
        if rng.random() < 0.1:
            row["hole_count"] = None
        if rng.random() < 0.1:
            row["slot_count"] = None
        rows.append(row)
    return rows


def rule_cost(
    db: Session, settings: Settings, user_id: int, number: int, row: dict[str, Any]
) -> Decimal | None:
    """가상 도면 한 건의 규칙 원가 합계. 시스템 계산을 그대로 부른다. 계산이 불완전하면 None."""
    from app.models import CadFeature, CadFile
    from app.qte_bom import generate, latest_quote

    cad_file = CadFile(
        file_name=f"ml-synthetic-{number:05d}.dxf",
        file_size=0,
        file_sha256=f"ml-synthetic-{number:05d}".ljust(64, "0"),
        file_format="dxf",
        data_source="synthetic",
        uploaded_by=user_id,
    )
    db.add(cad_file)
    db.flush()
    for name, value in row.items():
        if value is None:
            continue
        db.add(
            CadFeature(
                file_id=cad_file.id,
                name=name,
                value_text=str(value),
                value_number=value if isinstance(value, Decimal) else None,
                source="manual",
                confidence="high",
                evidence=[],
                candidates=[],
                status="confirmed",
            )
        )
    db.flush()
    bom = generate(db, settings, cad_file, user_id)
    quote = latest_quote(db, bom.id)
    if quote is None or quote.status != "complete":
        return None
    return quote.total_amount


def synthetic_rows(
    db: Session, settings: Settings, count: int, seed: int = SEED
) -> tuple[list[dict[str, Any]], list[Decimal], int]:
    """(가상 도면 값, 가상 실제 원가, 규칙 원가가 나오지 않아 뺀 건수). DB에는 남기지 않는다."""
    from app.models import BomTemplate, User

    if settings.data_kind != "synthetic":
        raise ValueError("가상 데이터 환경에서만 가상 학습 데이터를 만듭니다.")
    user_id = db.scalar(select(User.id).order_by(User.id).limit(1))
    has_template = db.scalar(select(BomTemplate.id).limit(1))
    if user_id is None or has_template is None:
        raise NoBaselineError
    noise = random.Random(seed + 1)  # noqa: S311
    rows: list[dict[str, Any]] = []
    targets: list[Decimal] = []
    skipped = 0
    try:
        for number, row in enumerate(synthetic_specs(count, seed), start=1):
            factor = max(0.8, noise.gauss(1.0, NOISE_SIGMA))  # 뺀 건에서도 뽑아 순서를 고정한다
            cost = rule_cost(db, settings, user_id, number, row)
            if cost is None:
                skipped += 1
                continue
            rows.append(row)
            targets.append((cost * Decimal(str(factor))).quantize(Decimal(1), ROUND_HALF_UP))
    finally:
        db.rollback()
    return rows, targets, skipped


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m simulator.qte_ml")
    sub = parser.add_subparsers(dest="command", required=True)
    train = sub.add_parser("train", help="가상 견적 이력으로 학습하고 모델 파일을 만든다")
    train.add_argument("--rows", type=int, default=DEFAULT_ROWS)
    args = parser.parse_args(argv)

    from app import qte_ml
    from app.config import get_settings
    from app.db import get_engine

    settings = get_settings()
    if settings.data_kind != "synthetic":
        print(
            "가상 데이터 환경에서만 학습합니다(실제 환경에는 학습 데이터가 없습니다).",
            file=sys.stderr,
        )
        return 2
    try:
        with Session(get_engine()) as db:
            rows, targets, skipped = synthetic_rows(db, settings, args.rows)
    except NoBaselineError:
        print(
            "가상 표준 BOM·단가 또는 사용자 계정이 없습니다. 먼저 가상 견적 흐름을 만드세요"
            "(scripts/dev.sh quote-flow).",
            file=sys.stderr,
        )
        return 1
    meta = qte_ml.train(
        rows,
        targets,
        qte_ml.model_dir(settings),
        data_kind="synthetic",
        source=(
            f"가상 견적 이력 {len(rows)}건(시스템 규칙 원가 계산 × 잡음 {NOISE_SIGMA:.0%}, "
            f"시드 {SEED}, 규칙 원가가 나오지 않은 {skipped}건 제외)"
        ),
        seed=SEED,
        spec=drawing_spec(settings),
    )
    print(
        json.dumps(
            {
                k: meta[k]
                for k in ("rows_train", "rows_valid", "mape_percent", "within_5_percent", "source")
            },
            ensure_ascii=False,
        )
    )
    print("가상 데이터로 학습한 모델입니다. 실제 정확도가 아닙니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
