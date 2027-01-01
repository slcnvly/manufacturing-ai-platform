"""현장의 부재 목록과 견적 저장 API (QTE-02, QTE-03). 이 구조를 쓰는 회사에서만 열린다(없으면 404).

- 부재 목록: 고치는 중(draft) → 확정(confirmed). 확정한 목록은 고치지 않는다(새 판을 만든다).
  조회 QTE 읽기, 등록·수정·확정 QTE 쓰기. 금액이 없는 자료다.
- 견적: 확정한 부재 목록 + 단가표(app.qte_site_api.compute_site_quote)로 계산해 한 판으로 저장한다.
  저장할 때의 줄과 합계를 그대로 남긴다. 만들기·최종 표시는 QTE 쓰기 + can_view_prices.
  조회는 QTE 읽기이고 금액은 can_view_prices 역할에만 나간다.
- 빠진 입력값이 있어도 저장한다(합계 없음, is_complete = false). 0으로 채우지 않는다.
- 지우는 기능은 없다.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.config import Settings, get_settings
from app.db import get_db
from app.models import (
    Customer,
    MemberList,
    MemberListLine,
    MemberSpec,
    Site,
    SiteQuote,
    SiteQuoteLine,
)
from app.permissions import can_view_prices, require_permission
from app.qte_site_api import (
    MAX_LINES,
    PRICE_FORBIDDEN,
    SPEC_NOT_FOUND,
    Adjustment,
    Code,
    Money,
    QuoteAmountIn,
    QuoteMemberIn,
    QuoteUnitIn,
    SiteQuoteIn,
    _engine,
    check_direct_price,
    compute_site_quote,
    quote_spec_for,
)

router = APIRouter(prefix="/qte", tags=["qte"])

SITE_NOT_FOUND = "현장을 찾을 수 없습니다."
LIST_NOT_FOUND = "부재 목록을 찾을 수 없습니다."
QUOTE_NOT_FOUND = "견적을 찾을 수 없습니다."
LIST_CONFIRMED = "확정한 부재 목록은 고칠 수 없습니다. 새 목록을 만들어 주세요."
LIST_NOT_CONFIRMED = "확정한 부재 목록으로만 견적을 만들 수 있습니다."
LIST_OTHER_SITE = "이 현장의 부재 목록이 아닙니다."
UNKNOWN_LINE = "부재 목록에 없는 줄 번호입니다."
# 도면에서 자동으로 나온 줄의 출처
AUTO_ORIGINS = frozenset({"table", "text", "dimension"})

ReadUser = Annotated[CurrentUser, Depends(require_permission("QTE", "read"))]
WriteUser = Annotated[CurrentUser, Depends(require_permission("QTE", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def _text(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("값을 적어 주세요.")
    return value


def _site(db: Session, settings: Settings, site_id: int) -> Site:
    _engine(settings)
    row = db.get(Site, site_id)
    if row is None or row.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=SITE_NOT_FOUND)
    return row


def _member_list(
    db: Session, settings: Settings, list_id: int, *, lock: bool = False
) -> MemberList:
    _engine(settings)
    row = db.get(MemberList, list_id, with_for_update=lock)
    if row is None or row.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=LIST_NOT_FOUND)
    return row


def _audit(
    db: Session,
    request: Request,
    current: CurrentUser,
    action: str,
    target: str,
    target_id: int,
    after: dict[str, Any],
) -> None:
    record_audit(
        db,
        AuditContext.from_request(request),
        action=action,
        target_type=target,
        target_id=target_id,
        actor_user_id=current.user.id,
        after=after,
    )


# ---------------------------------------------------------------- 부재 목록


class MemberLineIn(BaseModel):
    zone: str | None = Field(default=None, max_length=50)
    name: str = Field(min_length=1, max_length=100)
    # 도면에 적힌 규격
    spec_code: Code
    length_mm: Decimal = Field(gt=0, le=100_000)
    quantity: Decimal = Field(gt=0, le=10_000_000)
    is_punched: bool | None = None
    # 고치기 전의 줄 번호(초안에서 온 줄). 없으면 사람이 새로 넣은 줄이다
    from_line_no: int | None = Field(default=None, ge=1)
    # 새로 넣는 줄을 어떻게 넣었는가: manual = 한 줄씩 넣음, paste = 표에서 붙여 넣음
    entered_by: Literal["manual", "paste"] = "manual"
    # 견적에 쓰는 규격을 사람이 고른 것. 비우면 거래처 대응표의 값(없으면 도면 규격)
    quote_spec_code: Code | None = None

    _strip = field_validator("name")(_text)

    @field_validator("zone")
    @classmethod
    def _zone(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


class MemberListIn(BaseModel):
    lines: list[MemberLineIn] = Field(min_length=1, max_length=MAX_LINES)


class MemberLineOut(BaseModel):
    line_no: int
    zone: str | None
    name: str
    spec_code: str
    length_mm: Decimal
    quantity: Decimal
    is_punched: bool | None
    basis: str | None
    # 출처: table 표 / text 글자 / dimension 치수 / manual 사람
    origin: str
    is_edited: bool
    cad_file_id: int | None
    # 견적에 쓰는 규격: 줄에 저장한 값, 없으면 기본값(대응표를 거친 값, 대응표에 없으면 도면 규격)
    quote_spec_code: str
    # 기본값이 도면 규격과 다른가(거래처 대응표나 두께 규칙으로 바뀜)
    mapping_applied: bool
    quote_spec_default: str
    # 줄에 견적 규격이 저장돼 있는가(사람이 골랐거나 확정할 때 채움)
    quote_spec_saved: bool


class MemberListOut(BaseModel):
    id: int
    site_id: int
    source: str
    rule_version: str | None
    status: str
    confirmed_at: datetime | None
    created_at: datetime
    line_count: int
    edited_count: int
    # 자동으로 나온 줄(표·글자·치수) 수와 그 가운데 사람이 고치지 않고 남은 줄 수.
    # 확정한 목록에서 auto_kept_count / (초안의 자동 줄 수)가 "자동이 도움이 된 정도"다
    auto_count: int
    auto_kept_count: int
    notes: list[str]
    edited_at: datetime | None
    data_source: str
    lines: list[MemberLineOut] | None = None


def _lines(db: Session, list_id: int) -> list[tuple[MemberListLine, MemberSpec]]:
    rows = db.execute(
        select(MemberListLine, MemberSpec)
        .join(MemberSpec, MemberSpec.id == MemberListLine.spec_id)
        .where(MemberListLine.list_id == list_id)
        .order_by(MemberListLine.line_no)
    ).all()
    return [(line, spec) for line, spec in rows]


def _list_out(db: Session, row: MemberList, *, with_lines: bool) -> MemberListOut:
    lines = _lines(db, row.id)
    out: list[MemberLineOut] | None = None
    if with_lines:
        site = db.get(Site, row.site_id)
        assert site is not None
        mapped: dict[int, tuple[str, bool]] = {}
        chosen: dict[int, str] = {}
        out = []
        for line, spec in lines:
            if spec.id not in mapped:
                target, _ = quote_spec_for(db, row.data_source, spec, site.customer_id)
                mapped[spec.id] = (target.spec_code, target.id != spec.id)
            if line.quote_spec_id is not None and line.quote_spec_id not in chosen:
                stored = db.get(MemberSpec, line.quote_spec_id)
                assert stored is not None
                chosen[line.quote_spec_id] = stored.spec_code
            quote_code = (
                chosen[line.quote_spec_id] if line.quote_spec_id is not None else mapped[spec.id][0]
            )
            out.append(
                MemberLineOut(
                    line_no=line.line_no,
                    zone=line.zone,
                    name=line.name,
                    spec_code=spec.spec_code,
                    length_mm=line.length_mm,
                    quantity=line.quantity,
                    is_punched=line.is_punched,
                    basis=line.basis,
                    origin=line.origin,
                    is_edited=line.is_edited,
                    cad_file_id=line.cad_file_id,
                    quote_spec_code=quote_code,
                    mapping_applied=mapped[spec.id][1],
                    quote_spec_default=mapped[spec.id][0],
                    quote_spec_saved=line.quote_spec_id is not None,
                )
            )
    auto = [line for line, _ in lines if line.origin in AUTO_ORIGINS]
    return MemberListOut(
        id=row.id,
        site_id=row.site_id,
        source=row.source,
        rule_version=row.rule_version,
        status=row.status,
        confirmed_at=row.confirmed_at,
        created_at=row.created_at,
        line_count=len(lines),
        edited_count=sum(
            1 for line, _ in lines if line.is_edited or line.origin not in AUTO_ORIGINS
        ),
        auto_count=len(auto),
        auto_kept_count=sum(1 for line in auto if not line.is_edited),
        notes=[str(note) for note in row.notes or []],
        edited_at=row.edited_at,
        data_source=row.data_source,
        lines=out,
    )


def _put_lines(
    db: Session,
    kind: str,
    list_id: int,
    lines: list[MemberLineIn],
    before: dict[int, MemberListLine] | None = None,
) -> None:
    """줄을 넣는다. before(고치기 전의 줄)가 있으면 from_line_no 로 이어 출처를 남긴다.

    값이 그대로면 출처·근거를 그대로 두고, 달라졌으면 "고침"으로 표시한다.
    이어지지 않는 줄은 사람이 넣은 줄이다.
    """
    before = before or {}
    specs: dict[str, int] = {}
    codes = {line.spec_code for line in lines} | {
        line.quote_spec_code for line in lines if line.quote_spec_code
    }
    for code in codes:
        spec_id = db.scalar(
            select(MemberSpec.id).where(
                MemberSpec.spec_code == code, MemberSpec.data_source == kind
            )
        )
        if spec_id is None:
            raise HTTPException(status_code=422, detail=f"{SPEC_NOT_FOUND} ({code})")
        specs[code] = spec_id
    used: set[int] = set()
    for number, line in enumerate(lines, start=1):
        new = MemberListLine(
            list_id=list_id,
            line_no=number,
            zone=line.zone,
            name=line.name,
            spec_id=specs[line.spec_code],
            length_mm=line.length_mm,
            quantity=line.quantity,
            is_punched=line.is_punched,
            origin=line.entered_by,
            quote_spec_id=specs[line.quote_spec_code] if line.quote_spec_code else None,
        )
        old = None
        if line.from_line_no is not None and line.from_line_no not in used:
            old = before.get(line.from_line_no)
        if line.from_line_no is not None and old is None:
            raise HTTPException(status_code=422, detail=f"{UNKNOWN_LINE} ({line.from_line_no})")
        if old is not None:
            assert line.from_line_no is not None
            used.add(line.from_line_no)
            same = (old.zone, old.name, old.spec_id, old.is_punched) == (
                new.zone,
                new.name,
                new.spec_id,
                new.is_punched,
            ) and (old.length_mm, old.quantity, old.quote_spec_id) == (
                new.length_mm,
                new.quantity,
                new.quote_spec_id,
            )
            new.origin = old.origin
            new.basis = old.basis
            new.cad_file_id = old.cad_file_id
            new.is_edited = old.is_edited or (not same and old.origin in AUTO_ORIGINS)
        db.add(new)


@router.get("/sites/{site_id}/member-lists")
def list_member_lists(
    site_id: int, current: ReadUser, db: Db, settings: AppSettings
) -> dict[str, list[MemberListOut]]:
    site = _site(db, settings, site_id)
    rows = db.scalars(
        select(MemberList).where(MemberList.site_id == site.id).order_by(MemberList.id)
    )
    return {"items": [_list_out(db, r, with_lines=False) for r in rows]}


@router.post("/sites/{site_id}/member-lists", status_code=status.HTTP_201_CREATED)
def create_member_list(
    site_id: int,
    body: MemberListIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> MemberListOut:
    site = _site(db, settings, site_id)
    row = MemberList(
        site_id=site.id,
        source="manual",
        data_source=settings.data_kind,
        created_by=current.user.id,
    )
    db.add(row)
    db.flush()
    _put_lines(db, settings.data_kind, row.id, body.lines)
    db.flush()
    _audit(
        db,
        request,
        current,
        "member_list.created",
        "member_list",
        row.id,
        {"site_no": site.site_no, "source": row.source, "line_count": len(body.lines)},
    )
    db.commit()
    db.refresh(row)
    return _list_out(db, row, with_lines=True)


@router.get("/member-lists/{list_id}")
def get_member_list(
    list_id: int, current: ReadUser, db: Db, settings: AppSettings
) -> MemberListOut:
    return _list_out(db, _member_list(db, settings, list_id), with_lines=True)


@router.put("/member-lists/{list_id}")
def replace_member_list_lines(
    list_id: int,
    body: MemberListIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> MemberListOut:
    row = _member_list(db, settings, list_id, lock=True)
    if row.status != "draft":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=LIST_CONFIRMED)
    before: dict[int, MemberListLine] = {}
    for line, _ in _lines(db, row.id):
        before[line.line_no] = line
        db.expunge(line)
    db.execute(delete(MemberListLine).where(MemberListLine.list_id == row.id))
    _put_lines(db, settings.data_kind, row.id, body.lines, before)
    row.edited_at = db.execute(select(func.now())).scalar_one()
    db.flush()
    _audit(
        db,
        request,
        current,
        "member_list.lines_replaced",
        "member_list",
        row.id,
        {"line_count": len(body.lines)},
    )
    db.commit()
    db.refresh(row)
    return _list_out(db, row, with_lines=True)


@router.post("/member-lists/{list_id}/confirm")
def confirm_member_list(
    list_id: int, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> MemberListOut:
    row = _member_list(db, settings, list_id, lock=True)
    if row.status != "draft":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=LIST_CONFIRMED)
    # 견적 규격이 빈 줄은 지금의 기본값(거래처 대응표 → 도면 규격)으로 채운다.
    # 확정 뒤에 대응표가 바뀌어도 이 목록의 견적 규격은 그대로다.
    site = db.get(Site, row.site_id)
    assert site is not None
    for line, spec in _lines(db, row.id):
        if line.quote_spec_id is None:
            target, _ = quote_spec_for(db, row.data_source, spec, site.customer_id)
            line.quote_spec_id = target.id
    row.status = "confirmed"
    row.confirmed_by = current.user.id
    row.confirmed_at = db.execute(select(func.now())).scalar_one()
    _audit(
        db,
        request,
        current,
        "member_list.confirmed",
        "member_list",
        row.id,
        {"status": "confirmed"},
    )
    db.commit()
    db.refresh(row)
    return _list_out(db, row, with_lines=True)


# ---------------------------------------------------------------- 견적


class LineAdjustmentIn(BaseModel):
    line_no: int = Field(ge=1)
    adjustment_per_kg: Adjustment = Decimal(0)
    # 직접 넣은 kg당 판매 단가(있으면 단가표 대신 쓴다)
    direct_price_per_kg: Money | None = None
    # 나눠 넣을 때(둘 다)
    direct_material_per_kg: Money | None = None
    direct_processing_per_kg: Money | None = None

    @model_validator(mode="after")
    def _direct(self) -> "LineAdjustmentIn":
        check_direct_price(
            self.direct_price_per_kg, self.direct_material_per_kg, self.direct_processing_per_kg
        )
        return self


def _direct_of(rows: dict[int, LineAdjustmentIn], line_no: int, name: str) -> Decimal | None:
    row = rows.get(line_no)
    value: Decimal | None = None if row is None else getattr(row, name)
    return value


class SiteQuoteCreateIn(BaseModel):
    quote_date: date
    member_list_id: int
    # 부재 줄마다 더하는 kg당 조정(없으면 0). 단가표의 조정에 더해진다
    adjustments: list[LineAdjustmentIn] = Field(default_factory=list, max_length=MAX_LINES)
    units: list[QuoteUnitIn] = Field(default_factory=list, max_length=MAX_LINES)
    transports: list[QuoteAmountIn] = Field(default_factory=list, max_length=20)
    deductions: list[QuoteAmountIn] = Field(default_factory=list, max_length=20)


class SavedLineOut(BaseModel):
    line_no: int
    kind: str
    name: str
    drawing_spec_code: str | None
    quote_spec_code: str | None
    rate_source: str | None
    length_mm: Decimal | None
    quantity: Decimal | None
    weight_kg: Decimal | None
    unit_price: Decimal | None
    amount: Decimal | None


class SavedQuoteOut(BaseModel):
    id: int
    site_id: int
    site_no: str
    revision: int
    quote_date: date
    member_list_id: int
    is_complete: bool
    is_final: bool
    prices_hidden: bool
    total_weight_kg: Decimal | None
    total: Decimal | None
    missing_inputs: list[str]
    notes: list[str]
    created_at: datetime
    data_source: str
    lines: list[SavedLineOut] | None = None


def _quote_out(
    db: Session, row: SiteQuote, site: Site, *, visible: bool, with_lines: bool
) -> SavedQuoteOut:
    lines = None
    if with_lines:
        saved = db.scalars(
            select(SiteQuoteLine)
            .where(SiteQuoteLine.quote_id == row.id)
            .order_by(SiteQuoteLine.line_no)
        )
        lines = [
            SavedLineOut(
                line_no=line.line_no,
                kind=line.kind,
                name=line.name,
                drawing_spec_code=line.drawing_spec_code,
                quote_spec_code=line.quote_spec_code,
                rate_source=line.rate_source if visible else None,
                length_mm=line.length_mm,
                quantity=line.quantity,
                weight_kg=line.weight_kg,
                unit_price=line.unit_price if visible else None,
                amount=line.amount if visible else None,
            )
            for line in saved
        ]
    return SavedQuoteOut(
        id=row.id,
        site_id=row.site_id,
        site_no=site.site_no,
        revision=row.revision,
        quote_date=row.quote_date,
        member_list_id=row.member_list_id,
        is_complete=row.is_complete,
        is_final=row.is_final,
        prices_hidden=not visible,
        total_weight_kg=row.total_weight_kg,
        total=row.total if visible else None,
        # 금액을 볼 수 없는 역할에는 단중이 빠졌다는 것만 알린다
        missing_inputs=[m for m in row.missing_inputs if visible or m.startswith("단중")],
        notes=[n for n in row.notes if visible or "단가" not in n],
        created_at=row.created_at,
        data_source=row.data_source,
        lines=lines,
    )


def _price_role(current: CurrentUser) -> None:
    if not can_view_prices(current.user.role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=PRICE_FORBIDDEN)


@router.get("/sites/{site_id}/quotes")
def list_site_quotes(
    site_id: int, current: ReadUser, db: Db, settings: AppSettings
) -> dict[str, list[SavedQuoteOut]]:
    site = _site(db, settings, site_id)
    visible = can_view_prices(current.user.role)
    rows = db.scalars(
        select(SiteQuote).where(SiteQuote.site_id == site.id).order_by(SiteQuote.revision)
    )
    return {"items": [_quote_out(db, r, site, visible=visible, with_lines=False) for r in rows]}


@router.post("/sites/{site_id}/quotes", status_code=status.HTTP_201_CREATED)
def create_site_quote(
    site_id: int,
    body: SiteQuoteCreateIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> SavedQuoteOut:
    site = _site(db, settings, site_id)
    _price_role(current)
    member_list = _member_list(db, settings, body.member_list_id)
    if member_list.site_id != site.id:
        raise HTTPException(status_code=422, detail=LIST_OTHER_SITE)
    if member_list.status != "confirmed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=LIST_NOT_CONFIRMED)
    lines = _lines(db, member_list.id)
    # 줄에 저장한 견적 규격(확정할 때 채운다)
    quote_codes: dict[int, str] = {}
    for member, _ in lines:
        if member.quote_spec_id is not None and member.quote_spec_id not in quote_codes:
            stored = db.get(MemberSpec, member.quote_spec_id)
            assert stored is not None
            quote_codes[member.quote_spec_id] = stored.spec_code
    adjustments = {a.line_no: a.adjustment_per_kg for a in body.adjustments}
    direct = {a.line_no: a for a in body.adjustments}
    if set(adjustments) - {line.line_no for line, _ in lines}:
        raise HTTPException(status_code=422, detail=UNKNOWN_LINE)
    customer = db.get(Customer, site.customer_id)
    assert customer is not None
    result = compute_site_quote(
        db,
        settings,
        SiteQuoteIn(
            customer_code=customer.customer_code,
            quote_date=body.quote_date,
            members=[
                QuoteMemberIn(
                    name=line.name if line.zone is None else f"{line.zone} - {line.name}"[:100],
                    spec_code=spec.spec_code,
                    length_mm=line.length_mm,
                    quantity=line.quantity,
                    adjustment_per_kg=adjustments.get(line.line_no, Decimal(0)),
                    direct_price_per_kg=_direct_of(direct, line.line_no, "direct_price_per_kg"),
                    direct_material_per_kg=_direct_of(
                        direct, line.line_no, "direct_material_per_kg"
                    ),
                    direct_processing_per_kg=_direct_of(
                        direct, line.line_no, "direct_processing_per_kg"
                    ),
                    quote_spec_code=quote_codes.get(line.quote_spec_id or 0),
                    is_punched=line.is_punched,
                )
                for line, spec in lines
            ],
            units=body.units,
            transports=body.transports,
            deductions=body.deductions,
        ),
        visible=True,
    )
    # 같은 현장의 판 번호가 겹치지 않게 현장 행을 잠근다
    db.execute(select(Site.id).where(Site.id == site.id).with_for_update())
    revision = (
        db.scalar(select(func.max(SiteQuote.revision)).where(SiteQuote.site_id == site.id)) or 0
    ) + 1
    row = SiteQuote(
        site_id=site.id,
        revision=revision,
        quote_date=body.quote_date,
        member_list_id=member_list.id,
        total_weight_kg=result.total_weight_kg,
        total=result.total,
        is_complete=result.total is not None and not result.missing_inputs,
        missing_inputs=result.missing_inputs,
        notes=result.notes,
        data_source=settings.data_kind,
        created_by=current.user.id,
    )
    db.add(row)
    db.flush()
    for number, line in enumerate(result.lines, start=1):
        db.add(
            SiteQuoteLine(
                quote_id=row.id,
                line_no=number,
                kind=line.kind,
                name=line.name[:100],
                drawing_spec_code=line.drawing_spec_code,
                quote_spec_code=line.quote_spec_code,
                rate_source=line.rate_source,
                length_mm=line.length_mm,
                quantity=line.quantity,
                weight_kg=line.weight_kg,
                unit_price=line.unit_price,
                amount=line.amount,
            )
        )
    # 감사 로그에는 금액을 남기지 않는다
    _audit(
        db,
        request,
        current,
        "site_quote.created",
        "site_quote",
        row.id,
        {
            "site_no": site.site_no,
            "revision": revision,
            "member_list_id": member_list.id,
            "line_count": len(result.lines),
            "is_complete": row.is_complete,
        },
    )
    db.commit()
    db.refresh(row)
    return _quote_out(db, row, site, visible=True, with_lines=True)


def _quote(db: Session, settings: Settings, quote_id: int, *, lock: bool = False) -> SiteQuote:
    _engine(settings)
    row = db.get(SiteQuote, quote_id, with_for_update=lock)
    if row is None or row.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=QUOTE_NOT_FOUND)
    return row


@router.get("/site-quotes/{quote_id}")
def get_site_quote(
    quote_id: int, current: ReadUser, db: Db, settings: AppSettings
) -> SavedQuoteOut:
    row = _quote(db, settings, quote_id)
    site = db.get(Site, row.site_id)
    assert site is not None
    return _quote_out(db, row, site, visible=can_view_prices(current.user.role), with_lines=True)


@router.post("/site-quotes/{quote_id}/final")
def mark_final_quote(
    quote_id: int, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> SavedQuoteOut:
    """이 판을 그 현장의 최종 견적으로 표시한다(같은 현장의 다른 판은 최종에서 내린다)."""
    _price_role(current)
    row = _quote(db, settings, quote_id, lock=True)
    site = db.get(Site, row.site_id)
    assert site is not None
    db.execute(
        update(SiteQuote)
        .where(SiteQuote.site_id == row.site_id, SiteQuote.id != row.id)
        .values(is_final=False)
    )
    row.is_final = True
    _audit(
        db,
        request,
        current,
        "site_quote.marked_final",
        "site_quote",
        row.id,
        {"site_no": site.site_no, "revision": row.revision},
    )
    db.commit()
    db.refresh(row)
    return _quote_out(db, row, site, visible=True, with_lines=True)
