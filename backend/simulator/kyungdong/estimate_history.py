"""가상 견적 이력에 넣을 가상 값(QTE-03). 실제 견적의 값이 아니다(임의로 정한 둥근 숫자)."""

from decimal import Decimal

from simulator.estimate_history import main_with

# (묶음, 칸) → 없음 칸에 넣을 가상 값
VALUES: dict[tuple[str, str], Decimal] = {
    ("material", "unit_price"): Decimal("5000"),
    ("purchase", "unit_price"): Decimal("150000"),
    ("fabrication", "day_rate"): Decimal("250000"),
    ("control", "price"): Decimal("8000000"),
    ("transport", "price"): Decimal("1500000"),
}


def main(argv: list[str] | None = None) -> int:
    return main_with(VALUES, argv)
