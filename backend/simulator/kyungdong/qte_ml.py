"""견적 ML분석용 가상 학습 데이터 생성과 학습 명령 (QTE-05, QTE-06).

  docker compose exec backend python -m simulator.qte_ml train [--rows 600]

- **가상 데이터 환경에서만** 돈다. 실제 데이터 환경에는 학습 데이터가 없으므로 학습하지 않는다.
- 학습 데이터 = 가상 견적 이력: 가상 도면 값(내경·높이·두께·용량·재질·노즐 수·자켓·교반기)을 만들고
  **시스템의 규칙 원가 계산(QTE-03·QTE-04, app.qte_bom.generate)을 그대로 불러** 원가를 얻는다
  (사용자 결정 2026-11-23: 본뜬 식 폐기). 그래서 DB에 가상 표준 BOM·단가가 먼저 있어야 한다
  (`scripts/dev.sh quote-flow`가 넣는다).
- 계산에 쓴 가상 도면·BOM·원가는 저장하지 않는다(한 transaction 안에서 만들고 되돌린다).
- 규칙 원가가 나오지 않은 건(빠진 입력값)은 학습에서 뺀다(0으로 채우지 않는다).
- 실제 원가가 없으므로 "가상 실제 원가" = 규칙 원가 × 잡음(평균 1, 표준편차 4%, 고정 시드)을
  정답으로 쓴다 [가정]. 따라서 오차율은 이 잡음의 크기를 재는 것에 가깝고 실제 견적 정확도가 아니다.
- 모델과 설명 파일은 <ml_model_dir>/<회사>/synthetic/ 에 생긴다(커밋하지 않는다).
"""

import argparse
import json
import math
import random
import sys
from collections.abc import Sequence
from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.company import drawing_spec
from app.config import Settings

SEED = 20261123
DEFAULT_ROWS = 600
NOISE_SIGMA = 0.04
# 아래는 모두 가상 도면 값의 범위다(실제 제품 치수가 아니다).
MATERIALS = ("SUS304", "SUS304L", "SUS316", "SUS316L")
THICKNESSES = (4, 5, 6, 8, 10)
MODEL_CODE = "VM-R1000"  # 가상 기초데이터 양식(simulator/baseline.py)의 모델
SYNTHETIC_TRANSPORT = Decimal(500_000)  # 가상 운반·설치 금액(견적 구조에서만 쓰인다)


class NoBaselineError(RuntimeError):
    """가상 표준 BOM·단가나 사용자 계정이 없어 규칙 원가를 계산할 수 없다."""


def synthetic_specs(count: int, seed: int = SEED) -> list[dict[str, Any]]:
    """가상 도면 값. 일부 줄은 값을 일부러 비운다(실제 도면처럼 용량·노즐 수가 자주 빠진다)."""
    rng = random.Random(seed)
    rows: list[dict[str, Any]] = []
    for _ in range(count):
        diameter = rng.randrange(800, 2001, 50)
        height = rng.randrange(1000, 2501, 50)
        capacity = round(math.pi * (diameter / 2) ** 2 * height / 1_000_000)
        row: dict[str, Any] = {
            "material": rng.choice(MATERIALS),
            "shell_inner_diameter_mm": Decimal(diameter),
            "shell_height_mm": Decimal(height),
            "shell_thickness_mm": Decimal(rng.choice(THICKNESSES)),
            "capacity_l": Decimal(capacity),
            "nozzle_count": Decimal(rng.randrange(2, 9)),
            "has_jacket": "Y" if rng.random() < 0.35 else "N",
            "has_agitator": "Y" if rng.random() < 0.45 else "N",
        }
        if rng.random() < 0.15:
            row["capacity_l"] = None
        if rng.random() < 0.10:
            row["nozzle_count"] = None
        rows.append(row)
    return rows


def rule_cost(
    db: Session, settings: Settings, user_id: int, number: int, row: dict[str, Any]
) -> Decimal | None:
    """가상 도면 한 건의 규칙 원가 합계. 시스템 계산을 그대로 부른다. 계산이 불완전하면 None."""
    from app.models import CadFeature, CadFile, QuoteOptionPrice
    from app.qte_bom import default_inputs, generate, latest_quote
    from simulator.kyungdong.qte import SYNTHETIC_AGITATOR, SYNTHETIC_PANEL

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
    values = {**row, "model_code": MODEL_CODE}
    for name, value in values.items():
        if value is None:
            continue
        number_value = value if isinstance(value, Decimal) else None
        db.add(
            CadFeature(
                file_id=cad_file.id,
                name=name,
                value_text=str(value),
                value_number=number_value,
                source="manual",
                confidence="high",
                evidence=[],
                candidates=[],
                status="confirmed",
            )
        )
    db.flush()
    # 견적 구조에서는 견적별 입력이 있어야 합계가 나온다(가상 운반·설치 금액 + 회사 기본 비율)
    # 가상 견적 흐름과 같은 규칙: 제어반은 늘, 교반기는 교반기가 있는 도면에만(가격 기준이 있을 때)
    codes = [SYNTHETIC_PANEL] + ([SYNTHETIC_AGITATOR] if row.get("has_agitator") == "Y" else [])
    found = dict(
        db.execute(
            select(QuoteOptionPrice.code, QuoteOptionPrice.id).where(
                QuoteOptionPrice.code.in_(codes), QuoteOptionPrice.is_active
            )
        ).all()
    )
    inputs = replace(
        default_inputs(settings),
        transport_amount=SYNTHETIC_TRANSPORT,
        selections=tuple((found[code], Decimal(1)) for code in codes if code in found),
    )
    bom = generate(db, settings, cad_file, user_id, inputs)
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
    noise = random.Random(seed + 1)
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
            # 화면의 "학습 데이터" 줄에 나온다. 종류 표시는 넣지 않는다(2026-12-23 PM 결정).
            # 모델 파일의 data_kind는 그대로 남는다
            f"시스템 규칙 원가 계산으로 만든 견적 이력 {len(rows)}건(잡음 {NOISE_SIGMA:.0%}, "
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
