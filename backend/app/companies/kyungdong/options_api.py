"""옵션·제어반 가격 기준 API (QTE-03, 견적 구조). 견적자동산출 메뉴의 탭이 쓴다.

권한: 조회는 QTE 읽기 + can_view_prices, 등록·수정은 QTE 쓰기 + can_view_prices.
지우는 기능은 없다. 쓰지 않는 줄은 is_active = false로 둔다.
감사 로그에는 금액을 남기지 않는다(무엇을 바꿨는지만).
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import cost_structure
from app.company_api import require_company_api
from app.config import Settings, get_settings
from app.db import get_db
from app.models import QuoteOptionPrice
from app.permissions import can_view_prices, require_permission
from app.qte_bom_api import MAX_AMOUNT, PRICE_FORBIDDEN

router = APIRouter(
    prefix="/qte", tags=["qte"], dependencies=[Depends(require_company_api(__name__))]
)

OPTION_NOT_FOUND = "옵션·제어반 가격 기준을 찾을 수 없습니다."
DUPLICATE_CODE = "같은 코드의 가격 기준이 이미 있습니다."
PERCENT_TOO_LARGE = "본체의 % 방식은 0~1000 사이로 입력해 주세요."
UNIT_REQUIRED = "수량 × 단가 방식은 단위를 적어 주세요."

Category = Literal["control_panel", "body_part", "option"]
Pricing = Literal["fixed", "per_unit", "percent_of_body"]
CATEGORY_LABELS: dict[str, str] = {
    "control_panel": "제어반",
    "body_part": "교반기·부속",
    "option": "추가 옵션(합계 밖)",
}
PRICING_LABELS: dict[str, str] = {
    "fixed": "정액",
    "per_unit": "수량 × 단가",
    "percent_of_body": "본체의 %",
}

ReadUser = Annotated[CurrentUser, Depends(require_permission("QTE", "read"))]
WriteUser = Annotated[CurrentUser, Depends(require_permission("QTE", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


class OptionPriceIn(BaseModel):
    code: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9가-힣_.\-]+$")
    name: str = Field(min_length=1, max_length=200)
    category: Category
    pricing: Pricing
    amount: Decimal = Field(ge=0, le=MAX_AMOUNT)
    unit: str | None = Field(default=None, max_length=20)
    condition: str | None = Field(default=None, max_length=500)
    is_active: bool = True

    @field_validator("unit", "condition")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        return _clean(value)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("이름을 적어 주세요.")
        return value


class OptionPriceOut(BaseModel):
    id: int
    code: str
    name: str
    category: str
    pricing: str
    amount: str
    unit: str | None
    condition: str | None
    is_active: bool
    data_source: str
    updated_at: datetime


class ChoiceOut(BaseModel):
    code: str
    label: str


class OptionPriceList(BaseModel):
    # 이 환경의 원가 계산이 견적 구조인가(아니면 화면이 이 탭을 보여 주지 않는다)
    enabled: bool
    items: list[OptionPriceOut]
    categories: list[ChoiceOut]
    pricings: list[ChoiceOut]


def _require_prices(current: CurrentUser) -> None:
    if not can_view_prices(current.user.role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=PRICE_FORBIDDEN)


def _out(option: QuoteOptionPrice) -> OptionPriceOut:
    return OptionPriceOut(
        id=option.id,
        code=option.code,
        name=option.name,
        category=option.category,
        pricing=option.pricing,
        amount=f"{option.amount.normalize():f}",
        unit=option.unit,
        condition=option.condition,
        is_active=option.is_active,
        data_source=option.data_source,
        updated_at=option.updated_at,
    )


def _check(body: OptionPriceIn) -> None:
    if body.pricing == "percent_of_body" and body.amount > 1000:
        raise HTTPException(status_code=422, detail=PERCENT_TOO_LARGE)
    if body.pricing == "per_unit" and not body.unit:
        raise HTTPException(status_code=422, detail=UNIT_REQUIRED)


def _audit_snapshot(option: QuoteOptionPrice) -> dict[str, object]:
    """감사 로그용(금액 제외)."""
    return {
        "code": option.code,
        "name": option.name,
        "category": option.category,
        "pricing": option.pricing,
        "is_active": option.is_active,
    }


@router.get("/option-prices")
def list_option_prices(current: ReadUser, db: Db, settings: AppSettings) -> OptionPriceList:
    _require_prices(current)
    rows = db.scalars(
        select(QuoteOptionPrice)
        .where(QuoteOptionPrice.data_source == settings.data_kind)
        .order_by(QuoteOptionPrice.category, QuoteOptionPrice.code)
    ).all()
    return OptionPriceList(
        enabled=cost_structure(settings) == "quote_structure",
        items=[_out(r) for r in rows],
        categories=[ChoiceOut(code=c, label=label) for c, label in CATEGORY_LABELS.items()],
        pricings=[ChoiceOut(code=c, label=label) for c, label in PRICING_LABELS.items()],
    )


@router.post("/option-prices", status_code=status.HTTP_201_CREATED)
def create_option_price(
    body: OptionPriceIn, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> OptionPriceOut:
    _require_prices(current)
    _check(body)
    if db.scalar(select(QuoteOptionPrice.id).where(QuoteOptionPrice.code == body.code)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE_CODE)
    option = QuoteOptionPrice(
        **body.model_dump(), data_source=settings.data_kind, created_by=current.user.id
    )
    db.add(option)
    db.flush()
    record_audit(
        db,
        AuditContext.from_request(request),
        action="quote_option_price.created",
        target_type="quote_option_price",
        target_id=option.id,
        actor_user_id=current.user.id,
        after=_audit_snapshot(option),
    )
    db.commit()
    db.refresh(option)
    return _out(option)


@router.put("/option-prices/{option_id}")
def update_option_price(
    option_id: int,
    body: OptionPriceIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> OptionPriceOut:
    """가격 기준을 고친다. 코드는 바꾸지 않는다(이미 계산에 쓰인 줄이 그 코드를 가리킨다)."""
    _require_prices(current)
    option = db.get(QuoteOptionPrice, option_id, with_for_update=True)
    if option is None or option.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=OPTION_NOT_FOUND)
    _check(body)
    if body.code != option.code:
        raise HTTPException(status_code=422, detail="코드는 바꿀 수 없습니다.")
    before = _audit_snapshot(option)
    amount_changed = option.amount != body.amount
    for name, value in body.model_dump(exclude={"code"}).items():
        setattr(option, name, value)
    option.updated_by = current.user.id
    option.updated_at = db.execute(select(func.now())).scalar_one()
    record_audit(
        db,
        AuditContext.from_request(request),
        action="quote_option_price.updated",
        target_type="quote_option_price",
        target_id=option.id,
        actor_user_id=current.user.id,
        before=before,
        after={**_audit_snapshot(option), "amount_changed": amount_changed},
    )
    db.commit()
    db.refresh(option)
    return _out(option)
