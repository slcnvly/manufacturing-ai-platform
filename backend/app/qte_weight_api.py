"""중량 단가 견적 계산 API (QTE-03). 이 구조를 쓰는 회사에서만 열린다(없으면 404).

- 계산식은 회사 폴더의 모듈에 있다(회사 프로필의 weight_quote_module).
  이 파일은 입력 검증과 권한만 맡는다.
- 저장하지 않는다. 넣은 줄과 단가로 한 번 계산해 돌려줄 뿐이다(기준정보 표는 구조 변경 뒤에 만든다).
- 권한: QTE 읽기. 금액·단가는 permissions.can_view_prices 역할에만 돌려준다. 그 밖의 역할에는
  중량까지만 돌려주고, 넣은 단가는 계산에 쓰지 않는다.
- 값이 없는 항목은 0으로 치지 않는다. 금액·합계는 null이고 missing_inputs에 무엇이 빠졌는지 나온다.
"""

import importlib
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator

from app.auth_deps import CurrentUser
from app.company import profile_for
from app.config import Settings, get_settings
from app.permissions import can_view_prices, require_permission

router = APIRouter(prefix="/qte", tags=["qte"])

NOT_AVAILABLE = "이 회사는 중량 단가 견적을 쓰지 않습니다."
DUPLICATE_SPEC = "같은 규격이 단가에 두 번 있습니다."
MAX_LINES = 500

ReadUser = Annotated[CurrentUser, Depends(require_permission("QTE", "read"))]
AppSettings = Annotated[Settings, Depends(get_settings)]

Price = Annotated[Decimal | None, Field(default=None, ge=0, le=1_000_000_000)]
Adjustment = Annotated[Decimal, Field(default=Decimal(0), ge=-1_000_000_000, le=1_000_000_000)]
Quantity = Annotated[Decimal, Field(gt=0, le=10_000_000)]


def _text(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("값을 적어 주세요.")
    return value


class SpecRateIn(BaseModel):
    spec_code: str = Field(min_length=1, max_length=50)
    unit_weight_kg_per_m: Decimal | None = Field(default=None, gt=0, le=10_000)
    material_cost_per_kg: Price
    processing_cost_per_kg: Price

    _strip = field_validator("spec_code")(_text)


class MemberLineIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    spec_code: str = Field(min_length=1, max_length=50)
    length_mm: Decimal = Field(gt=0, le=100_000)
    quantity: Quantity
    adjustment_per_kg: Adjustment

    _strip = field_validator("name", "spec_code")(_text)


class UnitLineIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    quantity: Quantity
    material_cost_each: Price
    processing_cost_each: Price
    adjustment_each: Adjustment

    _strip = field_validator("name")(_text)


class TransportLineIn(BaseModel):
    description: str = Field(min_length=1, max_length=100)
    amount: Price

    _strip = field_validator("description")(_text)


class WeightQuoteIn(BaseModel):
    rates: list[SpecRateIn] = Field(default_factory=list, max_length=MAX_LINES)
    members: list[MemberLineIn] = Field(default_factory=list, max_length=MAX_LINES)
    units: list[UnitLineIn] = Field(default_factory=list, max_length=MAX_LINES)
    transports: list[TransportLineIn] = Field(default_factory=list, max_length=20)


class LineOut(BaseModel):
    kind: str
    name: str
    spec_code: str | None
    length_mm: Decimal | None
    quantity: Decimal | None
    weight_kg: Decimal | None
    unit_price: Decimal | None
    material_amount: Decimal | None
    processing_amount: Decimal | None
    amount: Decimal | None
    missing: list[str]


class WeightQuoteOut(BaseModel):
    data_kind: str
    # 금액을 볼 수 없는 역할이면 True이고 금액 칸은 모두 null이다
    prices_hidden: bool
    lines: list[LineOut]
    total_weight_kg: Decimal | None
    material_total: Decimal | None
    processing_total: Decimal | None
    transport_total: Decimal | None
    total: Decimal | None
    missing_inputs: list[str]


def _engine(settings: Settings) -> Any:
    module = profile_for(settings).weight_quote_module
    if not module:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_AVAILABLE)
    return importlib.import_module(module)


@router.post("/weight-quote/calculate")
def calculate_weight_quote(
    body: WeightQuoteIn, current: ReadUser, settings: AppSettings
) -> WeightQuoteOut:
    engine = _engine(settings)
    codes = [r.spec_code for r in body.rates]
    if len(set(codes)) != len(codes):
        raise HTTPException(status_code=422, detail=DUPLICATE_SPEC)
    visible = can_view_prices(current.user.role)
    rates = {
        r.spec_code: engine.SpecRate(
            unit_weight_kg_per_m=r.unit_weight_kg_per_m,
            material_cost_per_kg=r.material_cost_per_kg if visible else None,
            processing_cost_per_kg=r.processing_cost_per_kg if visible else None,
        )
        for r in body.rates
    }
    result = engine.calculate(
        [
            engine.MemberLine(m.name, m.spec_code, m.length_mm, m.quantity, m.adjustment_per_kg)
            for m in body.members
        ],
        [
            engine.UnitLine(
                u.name,
                u.quantity,
                u.material_cost_each if visible else None,
                u.processing_cost_each if visible else None,
                u.adjustment_each,
            )
            for u in body.units
        ],
        [
            engine.TransportLine(t.description, t.amount if visible else None)
            for t in body.transports
        ],
        rates,
    )

    def price(value: Decimal | None) -> Decimal | None:
        return value if visible else None

    return WeightQuoteOut(
        data_kind=settings.data_kind,
        prices_hidden=not visible,
        lines=[
            LineOut(
                kind=line.kind,
                name=line.name,
                spec_code=line.spec_code,
                length_mm=line.length_mm,
                quantity=line.quantity,
                weight_kg=line.weight_kg,
                unit_price=price(line.unit_price),
                material_amount=price(line.material_amount),
                processing_amount=price(line.processing_amount),
                amount=price(line.amount),
                # 금액을 볼 수 없는 역할에는 단가가 빠졌다는 안내도 하지 않는다(단중만 알린다)
                missing=[m for m in line.missing if visible or m.startswith("단중")],
            )
            for line in result.lines
        ],
        total_weight_kg=result.total_weight_kg,
        material_total=price(result.material_total),
        processing_total=price(result.processing_total),
        transport_total=price(result.transport_total),
        total=price(result.total),
        missing_inputs=[m for m in result.missing_inputs if visible or m.startswith("단중")],
    )
