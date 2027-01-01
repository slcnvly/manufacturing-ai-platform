"""현장 단위 견적(중량 단가)의 기준정보와 단가표로 하는 견적 계산 API (QTE-03).

이 구조를 쓰는 회사(회사 프로필의 weight_quote_module)에서만 열린다. 없으면 모두 404다.

- 현장, 부재 규격·단중, 도면 규격 → 견적 규격 대응표: 조회 QTE 읽기, 등록·수정 QTE 쓰기.
- kg 단가·개수 단가: 조회·등록·수정 모두 permissions.can_view_prices 역할만(없으면 403).
- 계산(POST /qte/site-quotes/calculate): 부재 줄의 규격을 대응표로 바꾸고, 견적일자에 맞는
  거래처 단가를 먼저 찾고 없으면 일반 단가를 쓴다("협의 단가 없음"으로 표시).
  단가가 없으면 0이 아니라 빠진 입력값이다. 저장하지 않는다(견적 저장은 다음 migration에서).
- 지우는 기능은 없다. 쓰지 않는 줄은 is_active = false 또는 적용 종료일로 닫는다.
"""

import importlib
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import profile_for
from app.config import Settings, get_settings
from app.db import get_db
from app.models import Customer, MemberSpec, Site, SpecMapping, UnitPrice, WeightRate
from app.permissions import can_view_prices, require_permission
from app.price_terms import price_by_term, thickness_for

router = APIRouter(prefix="/qte", tags=["qte"])

NOT_AVAILABLE = "이 회사는 현장 단위 견적을 쓰지 않습니다."
PRICE_FORBIDDEN = "단가를 볼 수 있는 권한이 없습니다."
NOT_FOUND = "찾을 수 없습니다."
DUPLICATE = "같은 값이 이미 있습니다."
CUSTOMER_NOT_FOUND = "거래처를 찾을 수 없습니다."
SPEC_NOT_FOUND = "규격을 찾을 수 없습니다."
SAME_SPEC = "도면 규격과 견적 규격이 같습니다."
NO_CUSTOMER_RATE = "협의 단가 없음(일반 단가 사용)"
DIRECT_PRICE = "직접 입력한 단가(단가표를 쓰지 않음)"
PRICE_NOTES = frozenset({NO_CUSTOMER_RATE, DIRECT_PRICE})
DIRECT_SPLIT_BOTH = "직접 입력을 나눠 넣을 때는 자재원가와 가공비를 둘 다 넣어 주세요."
DIRECT_ONE_WAY = "직접 입력은 한 값이나 자재·가공 나눠 넣기 가운데 하나만 쓸 수 있습니다."
MAX_LINES = 500

ReadUser = Annotated[CurrentUser, Depends(require_permission("QTE", "read"))]
WriteUser = Annotated[CurrentUser, Depends(require_permission("QTE", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

Code = Annotated[str, Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9가-힣_.*×xX\-]+$")]
Money = Annotated[Decimal, Field(ge=0, le=1_000_000_000)]
Adjustment = Annotated[Decimal, Field(ge=-1_000_000_000, le=1_000_000_000)]
Quantity = Annotated[Decimal, Field(gt=0, le=10_000_000)]


def _text(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("값을 적어 주세요.")
    return value


def _engine(settings: Settings) -> Any:
    module = profile_for(settings).weight_quote_module
    if not module:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_AVAILABLE)
    return importlib.import_module(module)


def _price_role(current: CurrentUser) -> None:
    if not can_view_prices(current.user.role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=PRICE_FORBIDDEN)


def _now(db: Session) -> datetime:
    return db.execute(select(func.now())).scalar_one()


def _customer(db: Session, kind: str, code: str | None) -> Customer | None:
    if code is None:
        return None
    row = db.scalar(
        select(Customer).where(Customer.customer_code == code, Customer.data_source == kind)
    )
    if row is None:
        raise HTTPException(status_code=422, detail=CUSTOMER_NOT_FOUND)
    return row


def _spec(db: Session, kind: str, code: str) -> MemberSpec:
    row = db.scalar(
        select(MemberSpec).where(MemberSpec.spec_code == code, MemberSpec.data_source == kind)
    )
    if row is None:
        raise HTTPException(status_code=422, detail=f"{SPEC_NOT_FOUND} ({code})")
    return row


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE) from None


def _audit(
    db: Session,
    request: Request,
    current: CurrentUser,
    action: str,
    target: str,
    target_id: int,
    *,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    record_audit(
        db,
        AuditContext.from_request(request),
        action=action,
        target_type=target,
        target_id=target_id,
        actor_user_id=current.user.id,
        before=before,
        after=after,
    )


def _num(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.normalize():f}"


# ---------------------------------------------------------------- 현장


class SiteIn(BaseModel):
    customer_code: Code
    name: str = Field(min_length=1, max_length=200)
    first_seen_on: date

    _strip = field_validator("name")(_text)


class SiteOut(BaseModel):
    id: int
    site_no: str
    customer_code: str
    customer_name: str
    name: str
    first_seen_on: date
    data_source: str


def site_number(db: Session, customer: Customer, on: date) -> str:
    """현장 번호: 거래처 코드 + 연월(YYMM) + 그 거래처·달의 순번. 우리가 만든다."""
    prefix = f"{customer.customer_code}-{on:%y%m}-"
    count = db.scalar(select(func.count()).select_from(Site).where(Site.site_no.like(f"{prefix}%")))
    return f"{prefix}{(count or 0) + 1:03d}"


def _site_out(row: Site, customer: Customer) -> SiteOut:
    return SiteOut(
        id=row.id,
        site_no=row.site_no,
        customer_code=customer.customer_code,
        customer_name=customer.customer_name,
        name=row.name,
        first_seen_on=row.first_seen_on,
        data_source=row.data_source,
    )


@router.get("/sites")
def list_sites(current: ReadUser, db: Db, settings: AppSettings) -> dict[str, list[SiteOut]]:
    _engine(settings)
    rows = db.execute(
        select(Site, Customer)
        .join(Customer, Customer.id == Site.customer_id)
        .where(Site.data_source == settings.data_kind)
        .order_by(Site.site_no)
    ).all()
    return {"items": [_site_out(site, customer) for site, customer in rows]}


@router.post("/sites", status_code=status.HTTP_201_CREATED)
def create_site(
    body: SiteIn, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> SiteOut:
    _engine(settings)
    customer = _customer(db, settings.data_kind, body.customer_code)
    assert customer is not None
    # 같은 거래처·같은 달의 순번이 겹치지 않게 거래처 행을 잠근다
    db.execute(select(Customer.id).where(Customer.id == customer.id).with_for_update())
    row = Site(
        site_no=site_number(db, customer, body.first_seen_on),
        customer_id=customer.id,
        name=body.name,
        first_seen_on=body.first_seen_on,
        data_source=settings.data_kind,
        created_by=current.user.id,
    )
    db.add(row)
    db.flush()
    _audit(
        db,
        request,
        current,
        "site.created",
        "site",
        row.id,
        after={"site_no": row.site_no, "customer_code": customer.customer_code, "name": row.name},
    )
    _commit(db)
    db.refresh(row)
    return _site_out(row, customer)


# ---------------------------------------------------------------- 부재 규격


class MemberSpecIn(BaseModel):
    spec_code: Code
    shape: Literal["square_tube", "c_channel"]
    height: Decimal = Field(gt=0, le=10_000)
    width: Decimal = Field(gt=0, le=10_000)
    thickness: Decimal = Field(gt=0, le=1_000)
    unit_weight_kg_per_m: Decimal | None = Field(default=None, gt=0, le=10_000)
    is_active: bool = True


class MemberSpecOut(MemberSpecIn):
    id: int
    data_source: str


def _spec_snapshot(row: MemberSpec) -> dict[str, Any]:
    return {
        "spec_code": row.spec_code,
        "shape": row.shape,
        "height": _num(row.height),
        "width": _num(row.width),
        "thickness": _num(row.thickness),
        "unit_weight_kg_per_m": _num(row.unit_weight_kg_per_m),
        "is_active": row.is_active,
    }


def _spec_out(row: MemberSpec) -> MemberSpecOut:
    return MemberSpecOut(
        id=row.id,
        spec_code=row.spec_code,
        shape="c_channel" if row.shape == "c_channel" else "square_tube",
        height=row.height,
        width=row.width,
        thickness=row.thickness,
        unit_weight_kg_per_m=row.unit_weight_kg_per_m,
        is_active=row.is_active,
        data_source=row.data_source,
    )


@router.get("/member-specs")
def list_member_specs(
    current: ReadUser, db: Db, settings: AppSettings
) -> dict[str, list[MemberSpecOut]]:
    _engine(settings)
    rows = db.scalars(
        select(MemberSpec)
        .where(MemberSpec.data_source == settings.data_kind)
        .order_by(MemberSpec.spec_code)
    )
    return {"items": [_spec_out(r) for r in rows]}


@router.post("/member-specs", status_code=status.HTTP_201_CREATED)
def create_member_spec(
    body: MemberSpecIn, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> MemberSpecOut:
    _engine(settings)
    row = MemberSpec(
        **body.model_dump(), data_source=settings.data_kind, created_by=current.user.id
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE) from None
    _audit(
        db,
        request,
        current,
        "member_spec.created",
        "member_spec",
        row.id,
        after=_spec_snapshot(row),
    )
    _commit(db)
    db.refresh(row)
    return _spec_out(row)


@router.put("/member-specs/{spec_id}")
def update_member_spec(
    spec_id: int,
    body: MemberSpecIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> MemberSpecOut:
    _engine(settings)
    row = db.get(MemberSpec, spec_id, with_for_update=True)
    if row is None or row.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
    before = _spec_snapshot(row)
    for name, value in body.model_dump().items():
        setattr(row, name, value)
    row.updated_by = current.user.id
    row.updated_at = _now(db)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE) from None
    _audit(
        db,
        request,
        current,
        "member_spec.updated",
        "member_spec",
        row.id,
        before=before,
        after=_spec_snapshot(row),
    )
    _commit(db)
    db.refresh(row)
    return _spec_out(row)


# ---------------------------------------------------------------- 대응표


class SpecMappingIn(BaseModel):
    # 대응표는 거래처별이다(모든 거래처에 쓰는 줄은 두지 않는다)
    customer_code: Code
    drawing_spec_code: Code
    quote_spec_code: Code
    is_assumed: bool = True
    note: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _different(self) -> "SpecMappingIn":
        if self.drawing_spec_code == self.quote_spec_code:
            raise ValueError(SAME_SPEC)
        return self


class SpecMappingOut(BaseModel):
    id: int
    customer_code: str | None
    drawing_spec_code: str
    quote_spec_code: str
    is_assumed: bool
    note: str | None
    data_source: str


def _mapping_out(db: Session, row: SpecMapping) -> SpecMappingOut:
    customer = db.get(Customer, row.customer_id) if row.customer_id is not None else None
    drawing = db.get(MemberSpec, row.drawing_spec_id)
    quote = db.get(MemberSpec, row.quote_spec_id)
    assert drawing is not None and quote is not None
    return SpecMappingOut(
        id=row.id,
        customer_code=None if customer is None else customer.customer_code,
        drawing_spec_code=drawing.spec_code,
        quote_spec_code=quote.spec_code,
        is_assumed=row.is_assumed,
        note=row.note,
        data_source=row.data_source,
    )


def _mapping_snapshot(out: SpecMappingOut) -> dict[str, Any]:
    return out.model_dump(exclude={"id", "data_source"})


@router.get("/spec-mappings")
def list_spec_mappings(
    current: ReadUser, db: Db, settings: AppSettings
) -> dict[str, list[SpecMappingOut]]:
    _engine(settings)
    rows = db.scalars(
        select(SpecMapping)
        .where(SpecMapping.data_source == settings.data_kind)
        .order_by(SpecMapping.id)
    )
    return {"items": [_mapping_out(db, r) for r in rows]}


def _apply_mapping(db: Session, kind: str, row: SpecMapping, body: SpecMappingIn) -> None:
    customer = _customer(db, kind, body.customer_code)
    row.customer_id = None if customer is None else customer.id
    row.drawing_spec_id = _spec(db, kind, body.drawing_spec_code).id
    row.quote_spec_id = _spec(db, kind, body.quote_spec_code).id
    row.is_assumed = body.is_assumed
    row.note = (body.note or "").strip() or None


@router.post("/spec-mappings", status_code=status.HTTP_201_CREATED)
def create_spec_mapping(
    body: SpecMappingIn, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> SpecMappingOut:
    _engine(settings)
    row = SpecMapping(data_source=settings.data_kind, created_by=current.user.id)
    _apply_mapping(db, settings.data_kind, row, body)
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE) from None
    out = _mapping_out(db, row)
    _audit(
        db,
        request,
        current,
        "spec_mapping.created",
        "spec_mapping",
        row.id,
        after=_mapping_snapshot(out),
    )
    _commit(db)
    return out


@router.put("/spec-mappings/{mapping_id}")
def update_spec_mapping(
    mapping_id: int,
    body: SpecMappingIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> SpecMappingOut:
    _engine(settings)
    row = db.get(SpecMapping, mapping_id, with_for_update=True)
    if row is None or row.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
    before = _mapping_snapshot(_mapping_out(db, row))
    _apply_mapping(db, settings.data_kind, row, body)
    row.updated_by = current.user.id
    row.updated_at = _now(db)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE) from None
    out = _mapping_out(db, row)
    _audit(
        db,
        request,
        current,
        "spec_mapping.updated",
        "spec_mapping",
        row.id,
        before=before,
        after=_mapping_snapshot(out),
    )
    _commit(db)
    return out


# ---------------------------------------------------------------- kg 단가(거래처 × 기간)


class WeightRateIn(BaseModel):
    spec_code: Code
    # 비우면 일반 단가
    customer_code: Code | None = None
    valid_from: date
    valid_to: date | None = None
    material_cost_per_kg: Money
    processing_cost_per_kg: Money
    adjustment_per_kg: Adjustment = Decimal(0)

    @model_validator(mode="after")
    def _range(self) -> "WeightRateIn":
        if self.valid_to is not None and self.valid_to < self.valid_from:
            raise ValueError("적용 종료일이 시작일보다 앞섭니다.")
        return self


class WeightRateOut(WeightRateIn):
    id: int
    data_source: str


def _rate_out(db: Session, row: WeightRate) -> WeightRateOut:
    spec = db.get(MemberSpec, row.spec_id)
    customer = db.get(Customer, row.customer_id) if row.customer_id is not None else None
    assert spec is not None
    return WeightRateOut(
        id=row.id,
        spec_code=spec.spec_code,
        customer_code=None if customer is None else customer.customer_code,
        valid_from=row.valid_from,
        valid_to=row.valid_to,
        material_cost_per_kg=row.material_cost_per_kg,
        processing_cost_per_kg=row.processing_cost_per_kg,
        adjustment_per_kg=row.adjustment_per_kg,
        data_source=row.data_source,
    )


def _rate_snapshot(out: WeightRateOut) -> dict[str, Any]:
    # 감사 로그에는 단가 값을 남기지 않는다(무엇을 고쳤는지만)
    return {
        "spec_code": out.spec_code,
        "customer_code": out.customer_code,
        "valid_from": out.valid_from.isoformat(),
        "valid_to": None if out.valid_to is None else out.valid_to.isoformat(),
    }


def _apply_rate(db: Session, kind: str, row: WeightRate, body: WeightRateIn) -> None:
    customer = _customer(db, kind, body.customer_code)
    row.spec_id = _spec(db, kind, body.spec_code).id
    row.customer_id = None if customer is None else customer.id
    row.valid_from = body.valid_from
    row.valid_to = body.valid_to
    row.material_cost_per_kg = body.material_cost_per_kg
    row.processing_cost_per_kg = body.processing_cost_per_kg
    row.adjustment_per_kg = body.adjustment_per_kg


@router.get("/weight-rates")
def list_weight_rates(
    current: ReadUser, db: Db, settings: AppSettings
) -> dict[str, list[WeightRateOut]]:
    _engine(settings)
    _price_role(current)
    rows = db.scalars(
        select(WeightRate)
        .where(WeightRate.data_source == settings.data_kind)
        .order_by(WeightRate.spec_id, WeightRate.customer_id, WeightRate.valid_from)
    )
    return {"items": [_rate_out(db, r) for r in rows]}


@router.post("/weight-rates", status_code=status.HTTP_201_CREATED)
def create_weight_rate(
    body: WeightRateIn, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> WeightRateOut:
    _engine(settings)
    _price_role(current)
    row = WeightRate(data_source=settings.data_kind, created_by=current.user.id)
    _apply_rate(db, settings.data_kind, row, body)
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE) from None
    out = _rate_out(db, row)
    _audit(
        db,
        request,
        current,
        "weight_rate.created",
        "weight_rate",
        row.id,
        after=_rate_snapshot(out),
    )
    _commit(db)
    return out


@router.put("/weight-rates/{rate_id}")
def update_weight_rate(
    rate_id: int,
    body: WeightRateIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> WeightRateOut:
    _engine(settings)
    _price_role(current)
    row = db.get(WeightRate, rate_id, with_for_update=True)
    if row is None or row.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
    before = _rate_snapshot(_rate_out(db, row))
    _apply_rate(db, settings.data_kind, row, body)
    row.updated_by = current.user.id
    row.updated_at = _now(db)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE) from None
    out = _rate_out(db, row)
    _audit(
        db,
        request,
        current,
        "weight_rate.updated",
        "weight_rate",
        row.id,
        before=before,
        after=_rate_snapshot(out),
    )
    _commit(db)
    return out


# ---------------------------------------------------------------- 개수 단가


class UnitPriceIn(BaseModel):
    item_code: Code
    item_name: str = Field(min_length=1, max_length=100)
    valid_from: date
    material_cost_each: Money
    processing_cost_each: Money
    adjustment_each: Adjustment = Decimal(0)
    is_active: bool = True

    _strip = field_validator("item_name")(_text)


class UnitPriceOut(UnitPriceIn):
    id: int
    data_source: str


def _unit_out(row: UnitPrice) -> UnitPriceOut:
    return UnitPriceOut(
        id=row.id,
        item_code=row.item_code,
        item_name=row.item_name,
        valid_from=row.valid_from,
        material_cost_each=row.material_cost_each,
        processing_cost_each=row.processing_cost_each,
        adjustment_each=row.adjustment_each,
        is_active=row.is_active,
        data_source=row.data_source,
    )


def _unit_snapshot(row: UnitPrice) -> dict[str, Any]:
    return {
        "item_code": row.item_code,
        "item_name": row.item_name,
        "valid_from": row.valid_from.isoformat(),
        "is_active": row.is_active,
    }


@router.get("/unit-prices")
def list_unit_prices(
    current: ReadUser, db: Db, settings: AppSettings
) -> dict[str, list[UnitPriceOut]]:
    _engine(settings)
    _price_role(current)
    rows = db.scalars(
        select(UnitPrice)
        .where(UnitPrice.data_source == settings.data_kind)
        .order_by(UnitPrice.item_code, UnitPrice.valid_from)
    )
    return {"items": [_unit_out(r) for r in rows]}


@router.post("/unit-prices", status_code=status.HTTP_201_CREATED)
def create_unit_price(
    body: UnitPriceIn, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> UnitPriceOut:
    _engine(settings)
    _price_role(current)
    row = UnitPrice(**body.model_dump(), data_source=settings.data_kind, created_by=current.user.id)
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE) from None
    _audit(
        db, request, current, "unit_price.created", "unit_price", row.id, after=_unit_snapshot(row)
    )
    _commit(db)
    db.refresh(row)
    return _unit_out(row)


@router.put("/unit-prices/{price_id}")
def update_unit_price(
    price_id: int,
    body: UnitPriceIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> UnitPriceOut:
    _engine(settings)
    _price_role(current)
    row = db.get(UnitPrice, price_id, with_for_update=True)
    if row is None or row.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
    before = _unit_snapshot(row)
    for name, value in body.model_dump().items():
        setattr(row, name, value)
    row.updated_by = current.user.id
    row.updated_at = _now(db)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE) from None
    _audit(
        db,
        request,
        current,
        "unit_price.updated",
        "unit_price",
        row.id,
        before=before,
        after=_unit_snapshot(row),
    )
    _commit(db)
    db.refresh(row)
    return _unit_out(row)


# ---------------------------------------------------------------- 단가표로 하는 견적 계산


@dataclass(frozen=True)
class SpecChange:
    """도면 규격이 견적 규격으로 바뀐 까닭. is_assumed = 사람이 확인해야 하는 바꿈."""

    is_assumed: bool
    note: str


def quote_spec_for(
    db: Session, kind: str, drawing: MemberSpec, customer_id: int | None
) -> tuple[MemberSpec, SpecChange | None]:
    """도면 규격 → 견적 규격. 거래처를 모르면 그대로.

    순서: 그 거래처의 대응표(규격 하나하나) → 두께 규칙(거래처 줄 → 기본 줄) → 도면 규격 그대로.
    거래처가 없는 옛 대응표 줄(customer_id NULL)은 쓰지 않는다. 바꿀 두께의 규격이 등록되지
    않았으면 도면 규격을 두고 그 까닭을 돌려준다(사람이 확인한다).
    """
    if customer_id is None:
        return drawing, None
    mapping = db.scalar(
        select(SpecMapping).where(
            SpecMapping.data_source == kind,
            SpecMapping.drawing_spec_id == drawing.id,
            SpecMapping.customer_id == customer_id,
        )
    )
    if mapping is not None:
        target = db.get(MemberSpec, mapping.quote_spec_id)
        assert target is not None
        basis = "거래처 대응표(가정 값)" if mapping.is_assumed else "거래처 대응표"
        return target, SpecChange(
            mapping.is_assumed, f"도면 규격 {drawing.spec_code}을(를) {basis}로 바꾼 값입니다."
        )
    thickness = thickness_for(db, kind, drawing, customer_id)
    if thickness is None:
        return drawing, None
    change = f"도면 {_num(drawing.thickness)}T → 견적 {_num(thickness.quote_thickness)}T"
    if thickness.spec is None:
        return drawing, SpecChange(
            True, f"{change}로 바꿔야 하지만 그 두께의 규격이 등록되지 않았습니다."
        )
    return thickness.spec, SpecChange(False, f"{change}(두께 규칙)")


def rate_for(
    db: Session, kind: str, spec_id: int, customer_id: int | None, on: date
) -> tuple[WeightRate | None, str | None]:
    """견적일자에 맞는 kg 단가. 거래처 단가 → 일반 단가 순서. 돌려주는 둘째 값은 출처다."""
    for owner, source in ((customer_id, "customer"), (None, "general")):
        if owner is None and source == "customer":
            continue
        condition = (
            WeightRate.customer_id.is_(None) if owner is None else WeightRate.customer_id == owner
        )
        row = db.scalar(
            select(WeightRate)
            .where(
                WeightRate.data_source == kind,
                WeightRate.spec_id == spec_id,
                condition,
                WeightRate.valid_from <= on,
                (WeightRate.valid_to.is_(None)) | (WeightRate.valid_to >= on),
            )
            .order_by(WeightRate.valid_from.desc())
            .limit(1)
        )
        if row is not None:
            return row, source
    return None, None


def check_direct_price(
    single: Decimal | None, material: Decimal | None, processing: Decimal | None
) -> None:
    """직접 입력 단가: 한 값이거나, 자재·가공 둘 다이거나, 없거나."""
    if (material is None) != (processing is None):
        raise ValueError(DIRECT_SPLIT_BOTH)
    if single is not None and material is not None:
        raise ValueError(DIRECT_ONE_WAY)


class QuoteMemberIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    # 도면에 적힌 규격(대응표로 견적 규격을 찾는다)
    spec_code: Code
    length_mm: Decimal = Field(gt=0, le=100_000)
    quantity: Quantity
    adjustment_per_kg: Adjustment = Decimal(0)
    # 사람이 직접 넣은 kg당 판매 단가. 있으면 단가표 대신 쓴다(자재·가공 구분 없이 한 값)
    direct_price_per_kg: Money | None = None
    # 직접 입력을 자재원가와 가공비로 나눠 넣을 때(둘 다 넣는다. 한 값과 함께 넣을 수 없다)
    direct_material_per_kg: Money | None = None
    direct_processing_per_kg: Money | None = None
    # 견적에 쓰는 규격(부재 줄에 저장한 것). 비우면 거래처 대응표로 찾는다
    quote_spec_code: Code | None = None
    # 타공 여부(등급 단가가 타공과 무타공을 나눈다). 모르면 비운다
    is_punched: bool | None = None

    _strip = field_validator("name")(_text)

    @model_validator(mode="after")
    def _direct(self) -> "QuoteMemberIn":
        check_direct_price(
            self.direct_price_per_kg, self.direct_material_per_kg, self.direct_processing_per_kg
        )
        return self


class QuoteUnitIn(BaseModel):
    item_code: Code
    quantity: Quantity


class QuoteAmountIn(BaseModel):
    description: str = Field(min_length=1, max_length=100)
    amount: Decimal | None = Field(default=None, ge=0, le=1_000_000_000)

    _strip = field_validator("description")(_text)


class SiteQuoteIn(BaseModel):
    customer_code: Code | None = None
    quote_date: date
    members: list[QuoteMemberIn] = Field(default_factory=list, max_length=MAX_LINES)
    units: list[QuoteUnitIn] = Field(default_factory=list, max_length=MAX_LINES)
    transports: list[QuoteAmountIn] = Field(default_factory=list, max_length=20)
    deductions: list[QuoteAmountIn] = Field(default_factory=list, max_length=20)


class SiteQuoteLineOut(BaseModel):
    kind: str
    name: str
    # 도면 규격과 견적에 쓴 규격(대응표로 바뀌었으면 서로 다르다)
    drawing_spec_code: str | None = None
    quote_spec_code: str | None = None
    mapping_assumed: bool | None = None
    # customer = 거래처(협의) 단가, grade = 등급이나 거래처의 방식으로 정한 단가,
    # general = 일반 단가, direct = 직접 입력, null = 단가 없음
    rate_source: str | None = None
    length_mm: Decimal | None = None
    quantity: Decimal | None = None
    weight_kg: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None
    missing: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class SiteQuoteOut(BaseModel):
    data_kind: str
    prices_hidden: bool
    lines: list[SiteQuoteLineOut]
    total_weight_kg: Decimal | None
    material_total: Decimal | None
    processing_total: Decimal | None
    transport_total: Decimal | None
    deduction_total: Decimal | None
    total: Decimal | None
    missing_inputs: list[str]
    notes: list[str]


@router.post("/site-quotes/calculate")
def calculate_site_quote(
    body: SiteQuoteIn, current: ReadUser, db: Db, settings: AppSettings
) -> SiteQuoteOut:
    return compute_site_quote(db, settings, body, visible=can_view_prices(current.user.role))


def compute_site_quote(
    db: Session, settings: Settings, body: SiteQuoteIn, *, visible: bool
) -> SiteQuoteOut:
    """단가표로 견적 한 건을 계산한다(저장하지 않는다). 계산 API와 견적 저장이 함께 쓴다."""
    engine = _engine(settings)
    kind = settings.data_kind
    customer = _customer(db, kind, body.customer_code)
    customer_id = None if customer is None else customer.id
    rates: dict[str, Any] = {}
    members = []
    extras: list[dict[str, Any]] = []
    # 금액을 볼 수 없는 역할에는 보내지 않는 안내
    price_notes = set(PRICE_NOTES)
    for index, m in enumerate(body.members):
        drawing = _spec(db, kind, m.spec_code)
        target, mapping = quote_spec_for(db, kind, drawing, customer_id)
        chosen_by_person = False
        if m.quote_spec_code is not None and m.quote_spec_code != target.spec_code:
            # 줄에 저장한 견적 규격이 대응표의 값과 다르다 → 사람이 고른 것
            target, mapping, chosen_by_person = _spec(db, kind, m.quote_spec_code), None, True
        rate, source = rate_for(db, kind, target.id, customer_id, body.quote_date)
        term = (
            None
            if customer_id is None
            else price_by_term(db, kind, customer_id, target.shape, m.is_punched, body.quote_date)
        )
        if term is not None:
            price_notes.add(term.reason)
        notes = []
        if mapping is not None:
            notes.append(
                f"도면 규격 {drawing.spec_code} → 견적 규격 {target.spec_code}"
                if target.id != drawing.id
                else mapping.note
            )
        elif chosen_by_person and target.id != drawing.id:
            notes.append(
                f"도면 규격 {drawing.spec_code} → 견적 규격 {target.spec_code}(사람이 고름)"
            )
        # 같은 규격이라도 줄마다 조정이 다를 수 있어 줄 번호를 열쇠에 붙인다
        key = f"{target.spec_code}#{index}"
        if m.direct_price_per_kg is not None or m.direct_material_per_kg is not None:
            # 직접 입력: 단가표를 쓰지 않는다. 한 값이면 자재 쪽에 넣고 가공비는 0으로 둔다
            source = "direct"
            notes.append(DIRECT_PRICE)
            if m.direct_price_per_kg is not None:
                material, processing = m.direct_price_per_kg, Decimal(0)
            else:
                assert m.direct_material_per_kg is not None
                assert m.direct_processing_per_kg is not None
                material, processing = m.direct_material_per_kg, m.direct_processing_per_kg
            rates[key] = engine.SpecRate(
                unit_weight_kg_per_m=target.unit_weight_kg_per_m,
                material_cost_per_kg=material if visible else None,
                processing_cost_per_kg=processing if visible else None,
            )
            adjustment = m.adjustment_per_kg
        elif term is not None:
            # 거래처의 방식(등급, 전용, 협의)으로 정한다. 협의면 값이 없어 빠진 입력값이다.
            # 판매 단가 한 값이라 자재 쪽에 넣고 가공비는 0으로 둔다
            source = "grade" if term.price is not None else None
            notes.append(term.reason)
            known = visible and term.price is not None
            rates[key] = engine.SpecRate(
                unit_weight_kg_per_m=target.unit_weight_kg_per_m,
                material_cost_per_kg=term.price if known else None,
                processing_cost_per_kg=Decimal(0) if known else None,
            )
            adjustment = m.adjustment_per_kg
        else:
            if source == "general" and customer_id is not None:
                notes.append(NO_CUSTOMER_RATE)
            rates[key] = engine.SpecRate(
                unit_weight_kg_per_m=target.unit_weight_kg_per_m,
                material_cost_per_kg=rate.material_cost_per_kg if rate and visible else None,
                processing_cost_per_kg=rate.processing_cost_per_kg if rate and visible else None,
            )
            adjustment = m.adjustment_per_kg + (rate.adjustment_per_kg if rate else Decimal(0))
        members.append(engine.MemberLine(m.name, key, m.length_mm, m.quantity, adjustment))
        extras.append(
            {
                "drawing_spec_code": drawing.spec_code,
                "quote_spec_code": target.spec_code,
                "mapping_assumed": None if mapping is None else mapping.is_assumed,
                "rate_source": source,
                "notes": notes,
            }
        )
    units = []
    for u in body.units:
        price = db.scalar(
            select(UnitPrice)
            .where(
                UnitPrice.data_source == kind,
                UnitPrice.item_code == u.item_code,
                UnitPrice.is_active.is_(True),
                UnitPrice.valid_from <= body.quote_date,
            )
            .order_by(UnitPrice.valid_from.desc())
            .limit(1)
        )
        name = u.item_code if price is None else price.item_name
        units.append(
            engine.UnitLine(
                name,
                u.quantity,
                price.material_cost_each if price and visible else None,
                price.processing_cost_each if price and visible else None,
                price.adjustment_each if price else Decimal(0),
            )
        )
        extras.append({"notes": []})
    result = engine.calculate(
        members,
        units,
        [
            engine.TransportLine(t.description, t.amount if visible else None)
            for t in body.transports
        ],
        rates,
        [
            engine.DeductionLine(d.description, d.amount if visible else None)
            for d in body.deductions
        ],
    )

    def price_value(value: Decimal | None) -> Decimal | None:
        return value if visible else None

    def clean(items: Any) -> list[str]:
        # 금액을 볼 수 없는 역할에는 단중만 알린다. 줄 번호 열쇠는 규격 코드로 되돌린다
        return [i.split("#")[0] for i in items if visible or i.startswith("단중")]

    lines = []
    for index, line in enumerate(result.lines):
        extra = extras[index] if index < len(extras) else {"notes": []}
        lines.append(
            SiteQuoteLineOut(
                kind=line.kind,
                name=line.name,
                drawing_spec_code=extra.get("drawing_spec_code"),
                quote_spec_code=extra.get("quote_spec_code"),
                mapping_assumed=extra.get("mapping_assumed"),
                rate_source=extra.get("rate_source") if visible else None,
                length_mm=line.length_mm,
                quantity=line.quantity,
                weight_kg=line.weight_kg,
                unit_price=price_value(line.unit_price),
                amount=price_value(line.amount),
                missing=clean(line.missing),
                notes=[n for n in extra["notes"] if visible or n not in price_notes],
            )
        )
    all_notes: list[str] = []
    for out in lines:
        for note in out.notes:
            if note not in all_notes:
                all_notes.append(note)
    missing: list[str] = []
    for item in clean(result.missing_inputs):
        if item not in missing:
            missing.append(item)
    return SiteQuoteOut(
        data_kind=kind,
        prices_hidden=not visible,
        lines=lines,
        total_weight_kg=result.total_weight_kg,
        material_total=price_value(result.material_total),
        processing_total=price_value(result.processing_total),
        transport_total=price_value(result.transport_total),
        deduction_total=price_value(result.deduction_total),
        total=price_value(result.total),
        missing_inputs=missing,
        notes=all_notes,
    )
