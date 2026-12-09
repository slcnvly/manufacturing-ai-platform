"""견적 구조 원가의 견적별 입력과 관리비·이윤 계산 (QTE-03). DB를 읽지 않는 순수 계산이다.

견적 구조(app.company.cost_structure == "quote_structure"):
  합계 = 본체 + 운반·설치 + 관리비 + 이윤 (옵션은 합계 밖)
  본체에 들어가는 줄의 구성은 회사 모듈이 정한다(회사 프로필의 cost_structure_module).
관리비·이윤 = 곱하는 바탕 × 비율(%) → 끝자리 처리. 바탕·비율·끝자리는 견적마다 고르고
기본값은 회사 프로필(QuoteOverheadDefaults)이다.
끝자리 처리는 관리비와 이윤 금액 각각에 적용한다 [가정].
"""

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from typing import Any

from app.company import OverheadBase, OverheadRounding, QuoteOverheadDefaults

_ROUNDING: dict[str, tuple[Decimal, str]] = {
    "floor_10000": (Decimal(10_000), ROUND_FLOOR),
    "ceil_1000000": (Decimal(1_000_000), ROUND_CEILING),
}


@dataclass(frozen=True)
class WorkInput:
    """제작 작업 한 줄: 작업 종류, 인원, 일수. 제작비 = 인원 × 일수 × 1인 1일 단가."""

    work_type_code: str
    persons: Decimal
    days: Decimal


@dataclass(frozen=True)
class QuoteInputs:
    """원가 계산 한 번에 쓴 견적별 입력. 계산 결과(rule_quotes.inputs)에 그대로 남긴다."""

    # 운반·설치 금액. None = 아직 넣지 않음(빠진 입력값). 없으면 0을 넣는다.
    transport_amount: Decimal | None
    admin_percent: Decimal
    profit_percent: Decimal
    overhead_base: OverheadBase
    overhead_rounding: OverheadRounding
    # 고른 가격 기준(옵션 등): (가격 기준 id, 수량). 수량은 "수량 × 단가" 방식에서만 쓴다.
    selections: tuple[tuple[int, Decimal], ...] = ()
    # 제작 작업량. None = 넣지 않음(작업량 기준의 제안값으로 계산한다), 값이 있으면 그 값만 쓴다.
    work: tuple[WorkInput, ...] | None = None

    @classmethod
    def defaults(cls, company: QuoteOverheadDefaults) -> "QuoteInputs":
        return cls(
            transport_amount=None,
            admin_percent=company.admin_percent,
            profit_percent=company.profit_percent,
            overhead_base=company.base,
            overhead_rounding=company.rounding,
        )

    def as_json(self) -> dict[str, Any]:
        return {
            "transport_amount": _text(self.transport_amount),
            "admin_percent": _text(self.admin_percent),
            "profit_percent": _text(self.profit_percent),
            "overhead_base": self.overhead_base,
            "overhead_rounding": self.overhead_rounding,
            "selections": [
                {"option_id": option_id, "quantity": _text(quantity)}
                for option_id, quantity in self.selections
            ],
            "work": None
            if self.work is None
            else [
                {
                    "work_type_code": w.work_type_code,
                    "persons": _text(w.persons),
                    "days": _text(w.days),
                }
                for w in self.work
            ],
        }


def _text(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.normalize():f}"


def overhead_basis(
    base: OverheadBase,
    *,
    body: Decimal | None,
    fabrication: Decimal | None,
    transport: Decimal | None,
) -> Decimal | None:
    """관리비·이윤을 곱하는 바탕 금액. 필요한 값이 하나라도 없으면 None(0으로 치지 않는다)."""
    if base == "body":
        return body
    if base == "fabrication":
        return fabrication
    return None if body is None or transport is None else body + transport


def overhead_amount(basis: Decimal, percent: Decimal, rounding: OverheadRounding) -> Decimal:
    """바탕 × 비율(%)에 끝자리 처리를 한 금액. "none"이면 계산값 그대로다(반올림은 호출한 쪽)."""
    amount = basis * percent / Decimal(100)
    if rounding == "none":
        return amount
    quantum, mode = _ROUNDING[rounding]
    return (amount / quantum).to_integral_value(rounding=mode) * quantum
