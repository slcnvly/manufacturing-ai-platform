"""견적 이력 보기·수정과 "시스템 계산 vs 최종 견적" 정확도 (QTE-05). ML분석 메뉴의 탭이 쓴다.

견적 이력 1건에 붙는 것: 이어진 도면 파일(여러 개), 최종 판 여부, 수주 여부,
실제 원가(자재비·외주비·인건비와 합계).
- 권한: 조회는 QTE 읽기, 수정은 QTE 쓰기. 금액(견적 금액·실제 원가)은 permissions.can_view_prices
  역할만 보고 고친다. 권한이 없는 역할이 금액 칸을 보내면 거부한다(다른 칸은 고칠 수 있다).
- 실제 원가의 합계: 내역 세 칸이 모두 있으면 그 합이다. 합계를 따로 보냈는데 합과 다르면 거부한다.
  내역이 다 있지 않으면 보낸 합계를 그대로 둔다(내역을 모르고 합계만 아는 건).
- 도면 연결: 회사가 적어 준 파일 이름을 그대로 남기고, 같은 이름의 도면이 시스템에 하나만 있으면
  그 도면에 잇는다.
- 정확도: 정답은 최종 판 또는 수주 표시가 있는 견적의 견적 금액이다(표시가 없는 건은 집계에서 뺀다).
  시스템 계산 = 이어진 도면의 가장 최근 원가 계산의 합계(완전한 계산만).
  오차율(%) = (시스템 계산 − 견적 금액) ÷ 견적 금액 × 100.
  오차율은 금액이 아니므로 QTE 읽기 역할이 모두 본다.
- 감사 로그에는 금액을 남기지 않는다(무엇을 바꿨는지만).
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.config import Settings, get_settings
from app.db import get_db
from app.models import (
    CadFile,
    Customer,
    GeneratedBom,
    ProductModel,
    QuoteHistory,
    QuoteHistoryDrawing,
    RuleQuote,
)
from app.permissions import can_view_prices, has_permission, require_permission
from app.qte_bom_api import MAX_AMOUNT, PRICE_FORBIDDEN
from app.quality_stats import RATE_STEP, percent

router = APIRouter(prefix="/qte", tags=["qte"])

HISTORY_NOT_FOUND = "견적 이력을 찾을 수 없습니다."
TOTAL_MISMATCH = "실제 원가의 합계가 자재비 + 외주비 + 인건비와 다릅니다."
DUPLICATE_DRAWING = "같은 도면 파일 이름을 두 번 적었습니다."
MAX_PAGE_SIZE = 200
MAX_DRAWINGS = 50
COST_FIELDS = (
    "actual_material_cost",
    "actual_outsourcing_cost",
    "actual_labor_cost",
    "actual_cost",
)
COST_PARTS = COST_FIELDS[:3]
# 오차율이 이 안에 든 건의 비율을 센다(%)
BANDS = (Decimal(5), Decimal(10))

Scope = Literal["all", "answers"]
CompareStatus = Literal["compared", "no_drawing", "no_calculation", "multiple", "zero_amount"]
COMPARE_LABELS: dict[str, str] = {
    "compared": "비교함",
    "no_drawing": "이어진 도면이 시스템에 없음",
    "no_calculation": "도면의 원가 계산이 없거나 불완전함",
    "multiple": "원가 계산이 있는 도면이 여러 개",
    "zero_amount": "견적 금액이 0",
}

ReadUser = Annotated[CurrentUser, Depends(require_permission("QTE", "read"))]
WriteUser = Annotated[CurrentUser, Depends(require_permission("QTE", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


class DrawingOut(BaseModel):
    file_name: str
    # 같은 이름의 도면이 시스템에 있으면 그 도면의 번호(없으면 이름만 남은 것)
    cad_file_id: int | None


class HistoryOut(BaseModel):
    id: int
    quote_no: str
    quote_date: date
    customer_name: str | None
    model_name: str | None
    drawing_no: str | None
    source_file_name: str | None
    is_final: bool | None
    is_ordered: bool | None
    drawings: list[DrawingOut]
    # 금액은 열람 권한이 없으면 null
    quote_amount: str | None
    actual_cost: str | None
    actual_material_cost: str | None
    actual_outsourcing_cost: str | None
    actual_labor_cost: str | None
    has_actual_cost: bool
    data_source: str
    updated_at: datetime


class HistoryPage(BaseModel):
    items: list[HistoryOut]
    total: int
    page: int
    page_size: int
    prices_visible: bool
    can_edit: bool


class HistoryIn(BaseModel):
    is_final: bool | None = None
    is_ordered: bool | None = None
    drawing_file_names: list[str] = Field(default_factory=list, max_length=MAX_DRAWINGS)
    actual_material_cost: Decimal | None = Field(default=None, ge=0, le=MAX_AMOUNT)
    actual_outsourcing_cost: Decimal | None = Field(default=None, ge=0, le=MAX_AMOUNT)
    actual_labor_cost: Decimal | None = Field(default=None, ge=0, le=MAX_AMOUNT)
    actual_cost: Decimal | None = Field(default=None, ge=0, le=MAX_AMOUNT)

    @field_validator("drawing_file_names")
    @classmethod
    def _names(cls, value: list[str]) -> list[str]:
        names = [name.strip() for name in value]
        if any(not name or len(name) > 500 for name in names):
            raise ValueError("도면 파일 이름은 1~500자로 적어 주세요.")
        return names


class AccuracyRow(BaseModel):
    id: int
    quote_no: str
    quote_date: date
    is_final: bool | None
    is_ordered: bool | None
    status: CompareStatus
    status_label: str
    drawing_file_name: str | None
    # 금액은 열람 권한이 없으면 null. 오차율은 금액이 아니다
    quote_amount: str | None
    system_amount: str | None
    error_percent: str | None


class AccuracySummary(BaseModel):
    # 최종 판 또는 수주 표시가 있는 견적
    answer_count: int
    compared_count: int
    # 평균 오차율(%) = |오차율|의 평균. 비교한 건이 없으면 null
    mean_abs_error_percent: str | None
    within_5_percent: str | None
    within_10_percent: str | None
    # 비교하지 못한 건의 사유별 수
    excluded: dict[str, int]
    # 표시가 없어 집계에서 뺀 견적
    unmarked_count: int


class AccuracyOut(BaseModel):
    summary: AccuracySummary
    items: list[AccuracyRow]
    prices_visible: bool
    data_kind: str


def _num(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.normalize():f}"


def match_cad_file(db: Session, file_name: str, data_source: str) -> int | None:
    """적어 준 이름(폴더가 붙어 있어도)과 파일 이름이 같은 도면이 하나뿐이면 그 도면."""
    base = file_name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not base:
        return None
    ids = db.scalars(
        select(CadFile.id)
        .where(func.lower(CadFile.file_name) == base.lower(), CadFile.data_source == data_source)
        .limit(2)
    ).all()
    return ids[0] if len(ids) == 1 else None


def set_drawings(db: Session, history: QuoteHistory, names: list[str]) -> bool:
    """이어진 도면을 names로 맞춘다(빠진 것은 떼고 새 것은 붙인다). 바뀌었으면 True."""
    current = {
        link.file_name: link
        for link in db.scalars(
            select(QuoteHistoryDrawing).where(QuoteHistoryDrawing.quote_history_id == history.id)
        )
    }
    changed = False
    for name, link in current.items():
        if name not in names:
            db.delete(link)
            changed = True
    for name in names:
        cad_file_id = match_cad_file(db, name, history.data_source)
        existing = current.get(name)
        if existing is None:
            db.add(
                QuoteHistoryDrawing(
                    quote_history_id=history.id, file_name=name, cad_file_id=cad_file_id
                )
            )
            changed = True
        elif existing.cad_file_id != cad_file_id:
            existing.cad_file_id = cad_file_id
            changed = True
    return changed


def resolve_costs(
    material: Decimal | None,
    outsourcing: Decimal | None,
    labor: Decimal | None,
    total: Decimal | None,
) -> Decimal | None:
    """실제 원가의 합계를 정한다. 내역이 다 있으면 그 합, 아니면 보낸 합계. 어긋나면 ValueError."""
    parts = (material, outsourcing, labor)
    if all(part is not None for part in parts):
        summed = sum((part for part in parts if part is not None), Decimal(0))
        if total is not None and total != summed:
            raise ValueError(TOTAL_MISMATCH)
        return summed
    return total


def _drawings(db: Session, history_ids: list[int]) -> dict[int, list[QuoteHistoryDrawing]]:
    found: dict[int, list[QuoteHistoryDrawing]] = {}
    if not history_ids:
        return found
    for link in db.scalars(
        select(QuoteHistoryDrawing)
        .where(QuoteHistoryDrawing.quote_history_id.in_(history_ids))
        .order_by(QuoteHistoryDrawing.id)
    ):
        found.setdefault(link.quote_history_id, []).append(link)
    return found


def _out(
    history: QuoteHistory,
    customer_name: str | None,
    model_name: str | None,
    links: list[QuoteHistoryDrawing],
    visible: bool,
) -> HistoryOut:
    def money(value: Decimal | None) -> str | None:
        return _num(value) if visible else None

    return HistoryOut(
        id=history.id,
        quote_no=history.quote_no,
        quote_date=history.quote_date,
        customer_name=customer_name,
        model_name=model_name,
        drawing_no=history.drawing_no,
        source_file_name=history.source_file_name,
        is_final=history.is_final,
        is_ordered=history.is_ordered,
        drawings=[DrawingOut(file_name=d.file_name, cad_file_id=d.cad_file_id) for d in links],
        quote_amount=money(history.quote_amount),
        actual_cost=money(history.actual_cost),
        actual_material_cost=money(history.actual_material_cost),
        actual_outsourcing_cost=money(history.actual_outsourcing_cost),
        actual_labor_cost=money(history.actual_labor_cost),
        has_actual_cost=history.actual_cost is not None,
        data_source=history.data_source,
        updated_at=history.updated_at,
    )


def _one(db: Session, history: QuoteHistory, visible: bool) -> HistoryOut:
    customer_name = (
        db.scalar(select(Customer.customer_name).where(Customer.id == history.customer_id))
        if history.customer_id is not None
        else None
    )
    model_name = (
        db.scalar(select(ProductModel.model_name).where(ProductModel.id == history.model_id))
        if history.model_id is not None
        else None
    )
    links = _drawings(db, [history.id]).get(history.id, [])
    return _out(history, customer_name, model_name, links, visible)


@router.get("/quote-history")
def list_quote_history(
    current: ReadUser,
    db: Db,
    settings: AppSettings,
    scope: Scope = "all",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> HistoryPage:
    """견적 이력. 최근 견적일 순. scope=answers면 최종 판 또는 수주 표시가 있는 건만."""
    conditions: list[Any] = [QuoteHistory.data_source == settings.data_kind]
    if scope == "answers":
        conditions.append(or_(QuoteHistory.is_final.is_(True), QuoteHistory.is_ordered.is_(True)))
    total = db.scalar(select(func.count()).select_from(QuoteHistory).where(*conditions)) or 0
    rows = db.execute(
        select(QuoteHistory, Customer.customer_name, ProductModel.model_name)
        .outerjoin(Customer, Customer.id == QuoteHistory.customer_id)
        .outerjoin(ProductModel, ProductModel.id == QuoteHistory.model_id)
        .where(*conditions)
        .order_by(QuoteHistory.quote_date.desc(), QuoteHistory.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    links = _drawings(db, [history.id for history, _, _ in rows])
    visible = can_view_prices(current.user.role)
    return HistoryPage(
        items=[
            _out(history, customer, model, links.get(history.id, []), visible)
            for history, customer, model in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
        prices_visible=visible,
        can_edit=has_permission(current.user.role, "QTE", "write"),
    )


@router.put("/quote-history/{history_id}")
def update_quote_history(
    history_id: int,
    body: HistoryIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> HistoryOut:
    """도면 연결·최종 판·수주 여부·실제 원가를 고친다(견적 번호·견적일·견적 금액은 그대로)."""
    visible = can_view_prices(current.user.role)
    sent_costs = [name for name in COST_FIELDS if name in body.model_fields_set]
    if sent_costs and not visible:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=PRICE_FORBIDDEN)
    if len(set(body.drawing_file_names)) != len(body.drawing_file_names):
        raise HTTPException(status_code=422, detail=DUPLICATE_DRAWING)
    history = db.get(QuoteHistory, history_id, with_for_update=True)
    if history is None or history.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=HISTORY_NOT_FOUND)

    before = {"is_final": history.is_final, "is_ordered": history.is_ordered}
    history.is_final = body.is_final
    history.is_ordered = body.is_ordered
    drawings_changed = set_drawings(db, history, body.drawing_file_names)
    costs_changed = False
    if visible and sent_costs:
        try:
            total = resolve_costs(
                body.actual_material_cost,
                body.actual_outsourcing_cost,
                body.actual_labor_cost,
                body.actual_cost,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        new_values = {
            "actual_material_cost": body.actual_material_cost,
            "actual_outsourcing_cost": body.actual_outsourcing_cost,
            "actual_labor_cost": body.actual_labor_cost,
            "actual_cost": total,
        }
        costs_changed = any(getattr(history, k) != v for k, v in new_values.items())
        for name, value in new_values.items():
            setattr(history, name, value)
    history.updated_at = db.execute(select(func.now())).scalar_one()
    db.flush()
    record_audit(
        db,
        AuditContext.from_request(request),
        action="quote_history.updated",
        target_type="quote_history",
        target_id=history.id,
        actor_user_id=current.user.id,
        before=before,
        after={
            "is_final": history.is_final,
            "is_ordered": history.is_ordered,
            "drawing_count": len(body.drawing_file_names),
            "drawings_changed": drawings_changed,
            "costs_changed": costs_changed,
        },
    )
    db.commit()
    db.refresh(history)
    return _one(db, history, visible)


# ---------------------------------------------------------------- 시스템 계산 vs 최종 견적


@dataclass(frozen=True)
class Comparison:
    history: QuoteHistory
    status: CompareStatus
    drawing_file_name: str | None
    system_amount: Decimal | None
    error_percent: Decimal | None


def _latest_complete_totals(db: Session, file_ids: set[int]) -> dict[int, Decimal]:
    """도면마다 가장 최근 BOM의 가장 최근 원가 계산이 완전하면 그 합계."""
    if not file_ids:
        return {}
    latest_bom: dict[int, int] = {
        file_id: bom_id
        for file_id, bom_id in db.execute(
            select(GeneratedBom.file_id, func.max(GeneratedBom.id))
            .where(GeneratedBom.file_id.in_(file_ids))
            .group_by(GeneratedBom.file_id)
        )
    }
    if not latest_bom:
        return {}
    latest_quote: dict[int, int] = {
        bom_id: quote_id
        for bom_id, quote_id in db.execute(
            select(RuleQuote.bom_id, func.max(RuleQuote.id))
            .where(RuleQuote.bom_id.in_(latest_bom.values()))
            .group_by(RuleQuote.bom_id)
        )
    }
    quotes = {
        quote.id: quote
        for quote in db.scalars(select(RuleQuote).where(RuleQuote.id.in_(latest_quote.values())))
    }
    totals: dict[int, Decimal] = {}
    for file_id, bom_id in latest_bom.items():
        quote = quotes.get(latest_quote.get(bom_id, -1))
        if quote is not None and quote.status == "complete" and quote.total_amount is not None:
            totals[file_id] = quote.total_amount
    return totals


def compare_answers(db: Session, data_kind: str) -> list[Comparison]:
    """최종 판 또는 수주 표시가 있는 견적마다 시스템 계산과 견준다."""
    answers = db.scalars(
        select(QuoteHistory)
        .where(
            QuoteHistory.data_source == data_kind,
            or_(QuoteHistory.is_final.is_(True), QuoteHistory.is_ordered.is_(True)),
        )
        .order_by(QuoteHistory.quote_date.desc(), QuoteHistory.id.desc())
    ).all()
    links = _drawings(db, [history.id for history in answers])
    file_ids = {
        link.cad_file_id
        for group in links.values()
        for link in group
        if link.cad_file_id is not None
    }
    totals = _latest_complete_totals(db, file_ids)
    result = []
    for history in answers:
        linked = [link for link in links.get(history.id, []) if link.cad_file_id is not None]
        calculated = [link for link in linked if link.cad_file_id in totals]
        state: CompareStatus
        if history.quote_amount == 0:
            state = "zero_amount"
        elif not linked:
            state = "no_drawing"
        elif not calculated:
            state = "no_calculation"
        elif len(calculated) > 1:
            state = "multiple"
        else:
            state = "compared"
        if state != "compared":
            result.append(Comparison(history, state, None, None, None))
            continue
        link = calculated[0]
        assert link.cad_file_id is not None
        system = totals[link.cad_file_id]
        error = (system - history.quote_amount) * 100 / history.quote_amount
        result.append(Comparison(history, state, link.file_name, system, error))
    return result


def summarize(comparisons: list[Comparison], unmarked_count: int) -> AccuracySummary:
    errors = [abs(c.error_percent) for c in comparisons if c.error_percent is not None]
    excluded: dict[str, int] = {}
    for comparison in comparisons:
        if comparison.status != "compared":
            excluded[comparison.status] = excluded.get(comparison.status, 0) + 1
    mean = (
        (sum(errors, Decimal(0)) / len(errors)).quantize(RATE_STEP, ROUND_HALF_UP)
        if errors
        else None
    )
    within = [percent(sum(1 for e in errors if e <= band), len(errors)) for band in BANDS]
    return AccuracySummary(
        answer_count=len(comparisons),
        compared_count=len(errors),
        mean_abs_error_percent=_num(mean),
        within_5_percent=_num(within[0]),
        within_10_percent=_num(within[1]),
        excluded=excluded,
        unmarked_count=unmarked_count,
    )


@router.get("/quote-accuracy")
def quote_accuracy(current: ReadUser, db: Db, settings: AppSettings) -> AccuracyOut:
    """시스템 계산과 최종 견적을 나란히. 최종 판·수주 표시가 있는 건만 집계한다."""
    comparisons = compare_answers(db, settings.data_kind)
    total = (
        db.scalar(
            select(func.count())
            .select_from(QuoteHistory)
            .where(QuoteHistory.data_source == settings.data_kind)
        )
        or 0
    )
    visible = can_view_prices(current.user.role)
    items = [
        AccuracyRow(
            id=c.history.id,
            quote_no=c.history.quote_no,
            quote_date=c.history.quote_date,
            is_final=c.history.is_final,
            is_ordered=c.history.is_ordered,
            status=c.status,
            status_label=COMPARE_LABELS[c.status],
            drawing_file_name=c.drawing_file_name,
            quote_amount=_num(c.history.quote_amount) if visible else None,
            system_amount=_num(c.system_amount) if visible else None,
            error_percent=(
                None
                if c.error_percent is None
                else _num(c.error_percent.quantize(RATE_STEP, ROUND_HALF_UP))
            ),
        )
        for c in comparisons
    ]
    return AccuracyOut(
        summary=summarize(comparisons, total - len(comparisons)),
        items=items,
        prices_visible=visible,
        data_kind=settings.data_kind,
    )
