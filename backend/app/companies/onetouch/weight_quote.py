"""중량 단가 견적 계산 (QTE-03). DB를 읽지 않는 순수 계산이다.

실제 1차 샘플(2026-12-01)에서 본 이 회사의 견적 구조다(docs/onetouch/decisions.md 79번).
값은 여기에 없다.
규격별 단중과 kg당 단가는 호출하는 쪽이 넘긴다(기준정보 표는 구조 변경 설계안이 승인된 뒤에 만든다).

  중량 줄(각관·형강 부재)  줄 중량(kg) = 단중(kg/m) × 길이(mm) ÷ 1000 × 수량 → kg 단위로 반올림
                          금액 = 줄 중량 × (kg당 자재원가 + kg당 가공비 + 단가조정)
  개수 줄(볼트 세트·부속)  금액 = 수량 × (개당 자재원가 + 개당 가공비 + 단가조정)
  운반비 줄                금액 = 넣은 금액 그대로(차종·대수는 설명으로만 남긴다)
  차감 줄                  금액 = −넣은 금액(이미 준 자재처럼 합계에서 빼 주는 줄)
  합계 = 줄 금액의 합(부가세 별도)

값이 없는 항목은 0으로 치지 않는다. 그 줄의 금액과 합계는 None이고 무엇이 빠졌는지를 돌려준다.

[가정] 줄 중량의 반올림은 "kg 단위, 5 이상 올림"이다. 받은 견적의 줄 731개가 이 방식과 맞았으나
끝자리가 정확히 .5인 줄이 2개뿐이라 "짝수 쪽으로"와 구별되지 않았다(PM 질문 19).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

MM_PER_M = Decimal(1000)
# 줄 중량의 자릿수(kg 단위)와 반올림 [가정]
WEIGHT_QUANTUM = Decimal(1)
WEIGHT_ROUNDING = ROUND_HALF_UP


@dataclass(frozen=True)
class SpecRate:
    """규격 하나의 단중과 kg당 단가. None = 아직 없음(빠진 입력값)."""

    unit_weight_kg_per_m: Decimal | None = None
    material_cost_per_kg: Decimal | None = None
    processing_cost_per_kg: Decimal | None = None


@dataclass(frozen=True)
class MemberLine:
    """중량 줄: 규격, 길이(mm), 수량. 단가조정은 kg당 값이고 음수일 수 있다."""

    name: str
    spec_code: str
    length_mm: Decimal
    quantity: Decimal
    adjustment_per_kg: Decimal = Decimal(0)


@dataclass(frozen=True)
class UnitLine:
    """개수 줄: 볼트 세트·플레이트 같은 부속. 단가는 개(세트)당 값이다."""

    name: str
    quantity: Decimal
    material_cost_each: Decimal | None = None
    processing_cost_each: Decimal | None = None
    adjustment_each: Decimal = Decimal(0)


@dataclass(frozen=True)
class TransportLine:
    """운반비 줄. 금액을 아직 정하지 않았으면 None(빠진 입력값)."""

    description: str
    amount: Decimal | None = None


@dataclass(frozen=True)
class DeductionLine:
    """차감 줄: 금액을 빼 주는 줄(이미 준 자재 등). amount는 빼는 크기(양수)다."""

    description: str
    amount: Decimal | None = None


@dataclass(frozen=True)
class LineResult:
    kind: str  # member | unit | transport | deduction
    name: str
    spec_code: str | None = None
    length_mm: Decimal | None = None
    quantity: Decimal | None = None
    weight_kg: Decimal | None = None
    # kg당(중량 줄) 또는 개당(개수 줄) 판매 단가
    unit_price: Decimal | None = None
    material_amount: Decimal | None = None
    processing_amount: Decimal | None = None
    amount: Decimal | None = None
    missing: tuple[str, ...] = ()


@dataclass(frozen=True)
class QuoteResult:
    lines: tuple[LineResult, ...]
    # 중량을 계산한 줄의 합. 단중이 없는 줄이 하나라도 있으면 None
    total_weight_kg: Decimal | None
    material_total: Decimal | None
    processing_total: Decimal | None
    transport_total: Decimal | None
    # 차감 줄의 합(음수 또는 0)
    deduction_total: Decimal | None
    # 부가세 별도 합계. 빠진 입력값이 하나라도 있으면 None(0이나 일부 합을 돌려주지 않는다)
    total: Decimal | None
    missing_inputs: tuple[str, ...] = field(default_factory=tuple)


def line_weight(unit_weight_kg_per_m: Decimal, length_mm: Decimal, quantity: Decimal) -> Decimal:
    """줄 중량(kg). 단중 × 길이 × 수량을 kg 단위로 반올림한다."""
    exact = unit_weight_kg_per_m * length_mm / MM_PER_M * quantity
    return exact.quantize(WEIGHT_QUANTUM, rounding=WEIGHT_ROUNDING)


def _member(line: MemberLine, rates: Mapping[str, SpecRate]) -> LineResult:
    rate = rates.get(line.spec_code, SpecRate())
    missing = []
    if rate.unit_weight_kg_per_m is None:
        missing.append(f"단중: {line.spec_code}")
    if rate.material_cost_per_kg is None:
        missing.append(f"kg당 자재원가: {line.spec_code}")
    if rate.processing_cost_per_kg is None:
        missing.append(f"kg당 가공비: {line.spec_code}")
    weight = (
        None
        if rate.unit_weight_kg_per_m is None
        else line_weight(rate.unit_weight_kg_per_m, line.length_mm, line.quantity)
    )
    base = dict(
        kind="member",
        name=line.name,
        spec_code=line.spec_code,
        length_mm=line.length_mm,
        quantity=line.quantity,
        weight_kg=weight,
        missing=tuple(missing),
    )
    if weight is None or rate.material_cost_per_kg is None or rate.processing_cost_per_kg is None:
        return LineResult(**base)  # type: ignore[arg-type]
    unit_price = rate.material_cost_per_kg + rate.processing_cost_per_kg + line.adjustment_per_kg
    return LineResult(
        **base,  # type: ignore[arg-type]
        unit_price=unit_price,
        material_amount=weight * rate.material_cost_per_kg,
        processing_amount=weight * rate.processing_cost_per_kg,
        amount=weight * unit_price,
    )


def _unit(line: UnitLine) -> LineResult:
    missing = []
    if line.material_cost_each is None:
        missing.append(f"개당 자재원가: {line.name}")
    if line.processing_cost_each is None:
        missing.append(f"개당 가공비: {line.name}")
    if line.material_cost_each is None or line.processing_cost_each is None:
        return LineResult(
            kind="unit", name=line.name, quantity=line.quantity, missing=tuple(missing)
        )
    unit_price = line.material_cost_each + line.processing_cost_each + line.adjustment_each
    return LineResult(
        kind="unit",
        name=line.name,
        quantity=line.quantity,
        unit_price=unit_price,
        material_amount=line.quantity * line.material_cost_each,
        processing_amount=line.quantity * line.processing_cost_each,
        amount=line.quantity * unit_price,
    )


def _transport(line: TransportLine) -> LineResult:
    if line.amount is None:
        return LineResult(
            kind="transport", name=line.description, missing=(f"운반비: {line.description}",)
        )
    return LineResult(kind="transport", name=line.description, amount=line.amount)


def _deduction(line: DeductionLine) -> LineResult:
    if line.amount is None:
        return LineResult(
            kind="deduction", name=line.description, missing=(f"차감 금액: {line.description}",)
        )
    # 합계에서 빠지도록 줄 금액을 음수로 둔다(받은 견적서의 표기와 같다)
    return LineResult(kind="deduction", name=line.description, amount=-line.amount)


def _sum(values: Sequence[Decimal | None]) -> Decimal | None:
    """하나라도 None이면 None(빠진 값을 0으로 더하지 않는다). 줄이 없으면 0."""
    total = Decimal(0)
    for value in values:
        if value is None:
            return None
        total += value
    return total


def calculate(
    members: Sequence[MemberLine],
    units: Sequence[UnitLine],
    transports: Sequence[TransportLine],
    rates: Mapping[str, SpecRate],
    deductions: Sequence[DeductionLine] = (),
) -> QuoteResult:
    """중량 단가 견적 한 건. 줄의 순서는 중량 줄 → 개수 줄 → 운반비 줄 → 차감 줄이다."""
    member_results = [_member(line, rates) for line in members]
    unit_results = [_unit(line) for line in units]
    transport_results = [_transport(line) for line in transports]
    deduction_results = [_deduction(line) for line in deductions]
    lines = (*member_results, *unit_results, *transport_results, *deduction_results)
    missing: list[str] = []
    for line in lines:
        for item in line.missing:
            if item not in missing:
                missing.append(item)
    priced = [*member_results, *unit_results]
    return QuoteResult(
        lines=lines,
        total_weight_kg=_sum([line.weight_kg for line in member_results]),
        material_total=_sum([line.material_amount for line in priced]),
        processing_total=_sum([line.processing_amount for line in priced]),
        transport_total=_sum([line.amount for line in transport_results]),
        deduction_total=_sum([line.amount for line in deduction_results]),
        total=_sum([line.amount for line in lines]),
        missing_inputs=tuple(missing),
    )
