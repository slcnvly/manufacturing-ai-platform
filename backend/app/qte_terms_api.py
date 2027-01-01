"""견적 기준정보 API (QTE-03): 거래처의 단가 방식, 등급 단가, 두께 바꾸기, 운반비 기준표.

현장 단위 견적을 쓰는 회사에서만 열린다(없으면 404).

- 저장(POST)은 같은 열쇠(예: 등급·종류·타공·시작일)의 줄이 있으면 값만 바꾸고, 없으면 더한다.
  지우는 기능은 없다. 안 쓰는 줄은 새 시작일의 줄로 바꾸거나 "안 씀"으로 둔다.
- 단가와 금액은 조회·저장 모두 permissions.can_view_prices 역할만(없으면 403).
  두께 규칙은 금액이 아니라 QTE 읽기·쓰기 권한으로 본다.
- 감사 로그에는 무엇을 바꿨는지만 남기고 단가·금액은 남기지 않는다.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    Customer,
    CustomerPriceTerm,
    GradeRate,
    ThicknessRule,
    TransportRate,
)
from app.qte_site_api import (
    AppSettings,
    Code,
    Db,
    ReadUser,
    WriteUser,
    _audit,
    _commit,
    _customer,
    _engine,
    _now,
    _price_role,
)

router = APIRouter(prefix="/qte", tags=["qte"])

Grade = Annotated[str, Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9가-힣+\-]+$")]
Word = Annotated[str, Field(min_length=1, max_length=50, pattern=r"^\S(.*\S)?$")]
Thick = Annotated[Decimal, Field(gt=0, le=100, max_digits=6, decimal_places=3)]
Price = Annotated[Decimal, Field(gt=0, le=1_000_000)]
Shape = Literal["square_tube", "c_channel"]


def _save(
    db: Session,
    settings: Settings,
    request: Request,
    current: Any,
    model: Any,
    key: dict[str, Any],
    values: dict[str, Any],
    shown: dict[str, Any],
) -> Any:
    """같은 열쇠의 줄이 있으면 값을 바꾸고 없으면 더한다. shown = 감사 로그에 남길 것(금액 없이)."""
    where = [
        getattr(model, name).is_(None) if value is None else getattr(model, name) == value
        for name, value in key.items()
    ]
    row = db.scalar(
        select(model).where(model.data_source == settings.data_kind, *where).with_for_update()
    )
    name = model.__tablename__.removesuffix("s")
    action = "created" if row is None else "updated"
    if row is None:
        row = model(data_source=settings.data_kind, created_by=current.user.id, **key, **values)
        db.add(row)
    else:
        for field, value in values.items():
            setattr(row, field, value)
        row.updated_by = current.user.id
        row.updated_at = _now(db)
    db.flush()
    _audit(db, request, current, f"{name}.{action}", name, row.id, after=shown)
    _commit(db)
    return row


def _codes(db: Session, settings: Settings) -> dict[int, str]:
    rows = db.execute(
        select(Customer.id, Customer.customer_code).where(
            Customer.data_source == settings.data_kind
        )
    )
    return {row.id: row.customer_code for row in rows}


# ---------------------------------------------------------------- 거래처의 단가 방식


class PriceTermIn(BaseModel):
    customer_code: Code
    valid_from: date
    method: Literal["grade", "own", "negotiate"]
    grade: Grade | None = None

    @model_validator(mode="after")
    def _grade(self) -> "PriceTermIn":
        if (self.method == "grade") != (self.grade is not None):
            raise ValueError("등급 방식일 때만 등급을 적습니다.")
        return self


class PriceTermOut(BaseModel):
    id: int
    customer_code: str
    valid_from: date
    method: str
    grade: str | None


def _term_out(row: CustomerPriceTerm, codes: dict[int, str]) -> PriceTermOut:
    return PriceTermOut(
        id=row.id,
        customer_code=codes[row.customer_id],
        valid_from=row.valid_from,
        method=row.method,
        grade=row.grade,
    )


@router.get("/price-terms")
def list_price_terms(
    current: ReadUser, db: Db, settings: AppSettings
) -> dict[str, list[PriceTermOut]]:
    _engine(settings)
    _price_role(current)
    codes = _codes(db, settings)
    rows = db.scalars(
        select(CustomerPriceTerm)
        .where(CustomerPriceTerm.data_source == settings.data_kind)
        .order_by(CustomerPriceTerm.customer_id, CustomerPriceTerm.valid_from.desc())
    )
    return {"items": [_term_out(r, codes) for r in rows]}


@router.post("/price-terms")
def save_price_term(
    body: PriceTermIn, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> PriceTermOut:
    _engine(settings)
    _price_role(current)
    customer = _customer(db, settings.data_kind, body.customer_code)
    assert customer is not None
    row = _save(
        db,
        settings,
        request,
        current,
        CustomerPriceTerm,
        {"customer_id": customer.id, "valid_from": body.valid_from},
        {"method": body.method, "grade": body.grade},
        body.model_dump(mode="json"),
    )
    return _term_out(row, {customer.id: customer.customer_code})


# ---------------------------------------------------------------- 등급 단가


class GradeRateIn(BaseModel):
    # 등급이나 거래처 가운데 하나만 적는다
    grade: Grade | None = None
    customer_code: Code | None = None
    shape: Shape
    is_punched: bool
    valid_from: date
    price_per_kg: Price

    @model_validator(mode="after")
    def _one_owner(self) -> "GradeRateIn":
        if (self.grade is None) == (self.customer_code is None):
            raise ValueError("등급과 거래처 가운데 하나만 적어 주세요.")
        return self


class GradeRateOut(GradeRateIn):
    id: int


def _rate_out(row: GradeRate, codes: dict[int, str]) -> GradeRateOut:
    return GradeRateOut(
        id=row.id,
        grade=row.grade,
        customer_code=None if row.customer_id is None else codes[row.customer_id],
        shape=row.shape,
        is_punched=row.is_punched,
        valid_from=row.valid_from,
        price_per_kg=row.price_per_kg,
    )


@router.get("/grade-rates")
def list_grade_rates(
    current: ReadUser, db: Db, settings: AppSettings
) -> dict[str, list[GradeRateOut]]:
    _engine(settings)
    _price_role(current)
    codes = _codes(db, settings)
    rows = db.scalars(
        select(GradeRate)
        .where(GradeRate.data_source == settings.data_kind)
        .order_by(
            GradeRate.grade,
            GradeRate.customer_id,
            GradeRate.valid_from.desc(),
            GradeRate.shape,
            GradeRate.is_punched.desc(),
        )
    )
    return {"items": [_rate_out(r, codes) for r in rows]}


@router.post("/grade-rates")
def save_grade_rate(
    body: GradeRateIn, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> GradeRateOut:
    _engine(settings)
    _price_role(current)
    customer = _customer(db, settings.data_kind, body.customer_code)
    row = _save(
        db,
        settings,
        request,
        current,
        GradeRate,
        {
            "grade": body.grade,
            "customer_id": None if customer is None else customer.id,
            "shape": body.shape,
            "is_punched": body.is_punched,
            "valid_from": body.valid_from,
        },
        {"price_per_kg": body.price_per_kg},
        body.model_dump(mode="json", exclude={"price_per_kg"}),
    )
    return _rate_out(row, {} if customer is None else {customer.id: customer.customer_code})


# ---------------------------------------------------------------- 두께 바꾸기


class ThicknessRuleIn(BaseModel):
    # 비우면 모든 거래처에 쓰는 기본 규칙
    customer_code: Code | None = None
    drawing_thickness: Thick
    quote_thickness: Thick
    is_active: bool = True


class ThicknessRuleOut(ThicknessRuleIn):
    id: int


def _thickness_out(row: ThicknessRule, codes: dict[int, str]) -> ThicknessRuleOut:
    return ThicknessRuleOut(
        id=row.id,
        customer_code=None if row.customer_id is None else codes[row.customer_id],
        drawing_thickness=row.drawing_thickness,
        quote_thickness=row.quote_thickness,
        is_active=row.is_active,
    )


@router.get("/thickness-rules")
def list_thickness_rules(
    current: ReadUser, db: Db, settings: AppSettings
) -> dict[str, list[ThicknessRuleOut]]:
    _engine(settings)
    codes = _codes(db, settings)
    rows = db.scalars(
        select(ThicknessRule)
        .where(ThicknessRule.data_source == settings.data_kind)
        .order_by(
            ThicknessRule.customer_id.is_not(None),
            ThicknessRule.customer_id,
            ThicknessRule.drawing_thickness,
        )
    )
    return {"items": [_thickness_out(r, codes) for r in rows]}


@router.post("/thickness-rules")
def save_thickness_rule(
    body: ThicknessRuleIn, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> ThicknessRuleOut:
    _engine(settings)
    customer = _customer(db, settings.data_kind, body.customer_code)
    row = _save(
        db,
        settings,
        request,
        current,
        ThicknessRule,
        {
            "customer_id": None if customer is None else customer.id,
            "drawing_thickness": body.drawing_thickness,
        },
        {"quote_thickness": body.quote_thickness, "is_active": body.is_active},
        body.model_dump(mode="json"),
    )
    return _thickness_out(row, {} if customer is None else {customer.id: customer.customer_code})


# ---------------------------------------------------------------- 운반비 기준표


class TransportRateIn(BaseModel):
    vehicle: Word
    region: Word
    valid_from: date
    amount: Annotated[Decimal, Field(ge=0, le=1_000_000_000)]
    is_active: bool = True


class TransportRateOut(TransportRateIn):
    id: int


def _transport_out(row: TransportRate) -> TransportRateOut:
    return TransportRateOut(
        id=row.id,
        vehicle=row.vehicle,
        region=row.region,
        valid_from=row.valid_from,
        amount=row.amount,
        is_active=row.is_active,
    )


@router.get("/transport-rates")
def list_transport_rates(
    current: ReadUser, db: Db, settings: AppSettings
) -> dict[str, list[TransportRateOut]]:
    _engine(settings)
    _price_role(current)
    rows = db.scalars(
        select(TransportRate)
        .where(TransportRate.data_source == settings.data_kind)
        .order_by(TransportRate.region, TransportRate.vehicle, TransportRate.valid_from.desc())
    )
    return {"items": [_transport_out(r) for r in rows]}


@router.post("/transport-rates")
def save_transport_rate(
    body: TransportRateIn, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> TransportRateOut:
    _engine(settings)
    _price_role(current)
    row = _save(
        db,
        settings,
        request,
        current,
        TransportRate,
        {"vehicle": body.vehicle, "region": body.region, "valid_from": body.valid_from},
        {"amount": body.amount, "is_active": body.is_active},
        body.model_dump(mode="json", exclude={"amount"}),
    )
    return _transport_out(row)
