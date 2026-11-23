"""견적 ML분석용 가상 학습 데이터 생성과 학습 명령 (QTE-05, QTE-06).

  docker compose exec backend python -m simulator.qte_ml train [--rows 600]

- **가상 데이터 환경에서만** 돈다. 실제 데이터 환경에는 학습 데이터가 없으므로 학습하지 않는다.
- 학습 데이터 = 가상 견적 이력: 가상 도면 값(내경·높이·두께·용량·재질·노즐 수·자켓·교반기)에서
  규칙 원가를 본뜬 식으로 원가를 만들고 잡음을 더한다(고정 시드, 같은 명령이면 같은 데이터).
  식의 단가·임률은 모두 지어낸 값이다. 시스템의 규칙 원가 계산(QTE-03)을 그대로 부르지는 않는다
  (한 건마다 BOM·단가가 DB에 있어야 해서 수백 건을 만들기에 무겁다) [가정].
- 모델과 설명 파일은 <ml_model_dir>/<회사>/synthetic/ 에 생긴다(커밋하지 않는다).
- 결과는 가상 데이터 기준이며 실제 견적 정확도가 아니다.
"""

import argparse
import json
import math
import random
import sys
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

SEED = 20261123
DEFAULT_ROWS = 600
NOISE_SIGMA = 0.04
# 아래는 모두 가상 값이다(실제 단가·임률이 아니다).
MATERIAL_PRICE_PER_KG = {"SUS304": 4200, "SUS304L": 4500, "SUS316": 6100, "SUS316L": 6400}
DENSITY_G_CM3 = 7.93
THICKNESSES = (4, 5, 6, 8, 10)
LABOR_PER_WELD_M = 85_000
LABOR_PER_NOZZLE = 120_000
JACKET_RATIO = 0.28
AGITATOR_COST = 1_800_000
INDIRECT_RATIO = 0.10


def synthetic_rows(count: int, seed: int = SEED) -> tuple[list[dict[str, Any]], list[Decimal]]:
    """가상 도면 값과 가상 원가(잡음 포함). 일부 줄은 값을 일부러 비운다(빠진 입력 연습용)."""
    rng = random.Random(seed)
    rows: list[dict[str, Any]] = []
    targets: list[Decimal] = []
    for _ in range(count):
        diameter = rng.randrange(800, 2001, 50)
        height = rng.randrange(1000, 2501, 50)
        thickness = rng.choice(THICKNESSES)
        material = rng.choice(list(MATERIAL_PRICE_PER_KG))
        nozzles = rng.randrange(2, 9)
        jacket = rng.random() < 0.35
        agitator = rng.random() < 0.45
        capacity = round(math.pi * (diameter / 2) ** 2 * height / 1_000_000)
        # 동체 + 경판 2장(원판으로 어림)의 판재 중량(kg)
        area_mm2 = math.pi * diameter * height + 2 * math.pi * (diameter / 2) ** 2 * 1.2
        weight = area_mm2 * thickness * DENSITY_G_CM3 / 1_000_000
        material_cost = weight * MATERIAL_PRICE_PER_KG[material]
        weld_m = (height + 2 * math.pi * diameter) / 1000
        labor = weld_m * LABOR_PER_WELD_M * (1 + thickness / 20) + nozzles * LABOR_PER_NOZZLE
        cost = material_cost + labor
        if jacket:
            cost *= 1 + JACKET_RATIO
        if agitator:
            cost += AGITATOR_COST
        cost *= 1 + INDIRECT_RATIO
        cost *= max(0.8, rng.gauss(1.0, NOISE_SIGMA))
        row: dict[str, Any] = {
            "material": material,
            "shell_inner_diameter_mm": Decimal(diameter),
            "shell_height_mm": Decimal(height),
            "shell_thickness_mm": Decimal(thickness),
            "capacity_l": Decimal(capacity),
            "nozzle_count": Decimal(nozzles),
            "has_jacket": "Y" if jacket else "N",
            "has_agitator": "Y" if agitator else "N",
        }
        # 실제 도면처럼 일부 값이 빠진 줄(용량·노즐 수는 자주 빠진다)
        if rng.random() < 0.15:
            row["capacity_l"] = None
        if rng.random() < 0.10:
            row["nozzle_count"] = None
        rows.append(row)
        targets.append(Decimal(str(cost)).quantize(Decimal(1), ROUND_HALF_UP))
    return rows, targets


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m simulator.qte_ml")
    sub = parser.add_subparsers(dest="command", required=True)
    train = sub.add_parser("train", help="가상 견적 이력으로 학습하고 모델 파일을 만든다")
    train.add_argument("--rows", type=int, default=DEFAULT_ROWS)
    args = parser.parse_args(argv)

    from app import qte_ml
    from app.config import get_settings

    settings = get_settings()
    if settings.data_kind != "synthetic":
        print(
            "가상 데이터 환경에서만 학습합니다(실제 환경에는 학습 데이터가 없습니다).",
            file=sys.stderr,
        )
        return 2
    rows, targets = synthetic_rows(args.rows)
    meta = qte_ml.train(
        rows,
        targets,
        qte_ml.model_dir(settings),
        data_kind="synthetic",
        source=f"가상 견적 이력 {args.rows}건(simulator.qte_ml, 시드 {SEED})",
        seed=SEED,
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
