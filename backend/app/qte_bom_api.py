"""BOM 생성(QTE-04)·규칙 원가(QTE-03) API. 업무 로직은 app/qte_bom.py.

권한: 조회는 QTE 읽기, 생성·산식 저장은 QTE 쓰기(admin, estimator).
원가(단가·금액)는 permissions.can_view_prices 역할(admin, production, estimator)만. BOM 응답에는
단가·금액을 넣지 않는다.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import (
    OVERHEAD_BASES,
    OVERHEAD_ROUNDINGS,
    OverheadBase,
    OverheadRounding,
    cost_structure,
    drawing_spec,
)
from app.config import Settings, get_settings
from app.db import get_db
from app.models import (
    BomTemplate,
    BomTemplateLine,
    CadFile,
    GeneratedBom,
    GeneratedBomLine,
    Item,
    Process,
    QuoteOptionPrice,
    RuleQuote,
    RuleQuoteLine,
    User,
)
from app.permissions import can_view_prices, require_permission
from app.qte_bom import (
    ConfigError,
    generate,
    latest_quote,
    recalculate,
    structure_kit,
    validate_formula,
)
from app.qte_cad import FILE_NOT_FOUND, _detail
from app.qte_cost import QuoteInputs, WorkInput
from app.qte_formula import FormulaError

router = APIRouter(prefix="/qte", tags=["qte"])

BOM_NOT_FOUND = "생성한 BOM이 없습니다."
LINE_NOT_FOUND = "표준 BOM 상세 줄을 찾을 수 없습니다."
PRICE_FORBIDDEN = "단가·원가는 관리자·생산·견적 역할만 볼 수 있습니다."
CONFIG_ERROR = "BOM·원가 설정값 형식이 올바르지 않습니다. 관리자에게 문의하세요."
NOT_QUOTE_STRUCTURE = "이 환경의 원가 계산은 견적별 입력(운반·설치, 관리비·이윤)을 쓰지 않습니다."
MAX_AMOUNT = Decimal("1000000000000")
BAD_WORK = "작업 종류 가운데 작업량 기준에 없는 것, 또는 두 번 넣은 것이 있습니다."

ReadUser = Annotated[CurrentUser, Depends(require_permission("QTE", "read"))]
WriteUser = Annotated[CurrentUser, Depends(require_permission("QTE", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def _num(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.normalize():f}"


class BomLineOut(BaseModel):
    line_no: int
    part: str
    item_code: str
    item_name: str
    material_grade: str | None
    unit: str
    quantity: str | None
    quantity_source: str
    system_quantity_formula: str | None
    system_volume_formula: str | None
    reference_formula: str | None
    volume_mm3: str | None
    density_g_cm3: str | None
    weight_kg: str | None
    process_code: str
    process_name: str
    missing: list[str]
    note: str | None
    template_line_id: int


class BomOut(BaseModel):
    id: int
    file_id: int
    file_name: str
    data_source: str
    status: str
    template_code: str | None
    template_version: int | None
    variables: dict[str, str | None]
    notes: list[str]
    created_at: datetime
    created_by: str
    lines: list[BomLineOut]
    prices_visible: bool
    quote_status: str | None


class QuoteLineOut(BaseModel):
    line_no: int
    kind: str
    target_code: str
    description: str
    basis_quantity: str | None
    basis_unit: str | None
    unit_price: str | None
    price_unit: str | None
    amount: str | None
    in_total: bool
    missing: list[str]
    notes: list[str]


class SelectionIn(BaseModel):
    """고른 가격 기준(옵션 등) 한 줄. 수량은 "수량 × 단가" 방식에서만 쓴다."""

    option_id: int = Field(ge=1)
    quantity: Decimal = Field(default=Decimal(1), gt=0, le=100_000)


class WorkIn(BaseModel):
    """제작 작업 한 줄: 작업 종류(작업량 기준의 코드), 인원, 일수."""

    work_type_code: str = Field(min_length=1, max_length=50)
    persons: Decimal = Field(ge=0, le=1000)
    days: Decimal = Field(ge=0, le=10_000)


class QuoteInputsIn(BaseModel):
    """견적 구조의 견적별 입력. 금액·비율은 Decimal(문자열로 보내도 된다)."""

    transport_amount: Decimal | None = Field(default=None, ge=0, le=MAX_AMOUNT)
    admin_percent: Decimal = Field(ge=0, le=100)
    profit_percent: Decimal = Field(ge=0, le=100)
    overhead_base: OverheadBase
    overhead_rounding: OverheadRounding
    selections: list[SelectionIn] = Field(default_factory=list, max_length=50)
    # 제작 작업량. 보내지 않으면(null) 작업량 기준의 제안값으로 계산한다
    work: list[WorkIn] | None = Field(default=None, max_length=50)


class ChoiceOut(BaseModel):
    code: str
    label: str


class QuoteOut(BaseModel):
    bom_id: int
    quote_id: int
    structure: str
    # 견적 구조에서 이 계산에 쓴 입력과 고를 수 있는 값. 공정 공수 구조에서는 비어 있다.
    inputs: dict[str, Any]
    overhead_bases: list[ChoiceOut]
    overhead_roundings: list[ChoiceOut]
    data_source: str
    status: str
    price_date: date
    subtotal_amount: str | None
    total_amount: str | None
    settings_snapshot: dict[str, Any]
    # 줄 메모(예: 외주 공정 지정 없음)가 하나라도 있으면 합계도 "확인 필요"
    needs_review: bool
    review_notes: list[str]
    lines: list[QuoteLineOut]


class FormulaIn(BaseModel):
    system_quantity_formula: str | None = Field(default=None, max_length=500)
    system_volume_formula: str | None = Field(default=None, max_length=500)


class TemplateLineOut(BaseModel):
    id: int
    template_code: str
    template_version: int
    part: str
    item_code: str
    unit: str
    base_quantity: str
    reference_formula: str | None
    system_quantity_formula: str | None
    system_volume_formula: str | None


def _bom_out(db: Session, bom: GeneratedBom, role: str) -> BomOut:
    cad_file = db.get(CadFile, bom.file_id)
    creator = db.get(User, bom.created_by)
    assert cad_file is not None and creator is not None
    template = db.get(BomTemplate, bom.template_id) if bom.template_id else None
    rows = db.execute(
        select(GeneratedBomLine, Item, Process, BomTemplateLine)
        .join(Item, Item.id == GeneratedBomLine.item_id)
        .join(Process, Process.id == GeneratedBomLine.main_process_id)
        .join(BomTemplateLine, BomTemplateLine.id == GeneratedBomLine.template_line_id)
        .where(GeneratedBomLine.bom_id == bom.id)
        .order_by(GeneratedBomLine.line_no)
    ).all()
    latest = latest_quote(db, bom.id)
    quote_status = latest.status if latest else None
    return BomOut(
        id=bom.id,
        file_id=bom.file_id,
        file_name=cad_file.file_name,
        data_source=bom.data_source,
        status=bom.status,
        template_code=template.template_code if template else None,
        template_version=template.version if template else None,
        variables=bom.variables,
        notes=bom.notes,
        created_at=bom.created_at,
        created_by=creator.display_name,
        lines=[
            BomLineOut(
                line_no=line.line_no,
                part=line.part,
                item_code=item.item_code,
                item_name=item.item_name,
                material_grade=item.material_grade,
                unit=line.unit,
                quantity=_num(line.quantity),
                quantity_source=line.quantity_source,
                system_quantity_formula=line.quantity_formula,
                system_volume_formula=template_line.system_volume_formula,
                reference_formula=template_line.quantity_formula,
                volume_mm3=_num(line.volume_mm3),
                density_g_cm3=_num(line.density_g_cm3),
                weight_kg=_num(line.weight_kg),
                process_code=process.process_code,
                process_name=process.process_name,
                missing=line.missing,
                note=line.note,
                template_line_id=template_line.id,
            )
            for line, item, process, template_line in rows
        ],
        prices_visible=can_view_prices(role),
        quote_status=quote_status,
    )


def _latest_bom(db: Session, file_id: int) -> GeneratedBom | None:
    return db.scalars(
        select(GeneratedBom)
        .where(GeneratedBom.file_id == file_id)
        .order_by(GeneratedBom.id.desc())
        .limit(1)
    ).first()


@router.post("/cad-files/{file_id}/bom", status_code=status.HTTP_201_CREATED)
def create_bom(
    file_id: int, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> BomOut:
    cad_file = db.get(CadFile, file_id, with_for_update=True)
    if cad_file is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=FILE_NOT_FOUND)
    detail = _detail(db, drawing_spec(settings), file_id)
    if not detail.bom_ready:
        missing = ", ".join(detail.missing_for_bom) or "도면 처리 완료"
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"BOM 생성 전에 확정할 Feature가 있습니다: {missing}",
        )
    try:
        bom = generate(db, settings, cad_file, current.user.id)
    except ConfigError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=CONFIG_ERROR
        ) from exc
    line_count = len(
        db.scalars(select(GeneratedBomLine.id).where(GeneratedBomLine.bom_id == bom.id)).all()
    )
    record_audit(
        db,
        AuditContext.from_request(request),
        action="qte_bom.generated",
        target_type="cad_file",
        target_id=file_id,
        actor_user_id=current.user.id,
        after={
            "bom_id": bom.id,
            "status": bom.status,
            "template_id": bom.template_id,
            "line_count": line_count,
        },
    )
    db.commit()
    db.refresh(bom)
    return _bom_out(db, bom, current.user.role)


@router.get("/cad-files/{file_id}/bom")
def get_bom(file_id: int, current: ReadUser, db: Db) -> BomOut:
    if db.get(CadFile, file_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=FILE_NOT_FOUND)
    bom = _latest_bom(db, file_id)
    if bom is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=BOM_NOT_FOUND)
    return _bom_out(db, bom, current.user.role)


def _choices(labels: dict[str, str]) -> list[ChoiceOut]:
    return [ChoiceOut(code=code, label=label) for code, label in labels.items()]


@router.get("/boms/{bom_id}/quote")
def get_quote(bom_id: int, current: ReadUser, db: Db) -> QuoteOut:
    # 권한 검사를 존재 확인보다 먼저 한다(권한 없는 역할에 BOM 존재 여부도 알려주지 않음)
    if not can_view_prices(current.user.role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=PRICE_FORBIDDEN)
    bom = db.get(GeneratedBom, bom_id)
    quote = latest_quote(db, bom_id)
    if bom is None or quote is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=BOM_NOT_FOUND)
    return _quote_out(db, bom, quote)


@router.put("/boms/{bom_id}/quote")
def recalculate_quote(
    bom_id: int,
    body: QuoteInputsIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> QuoteOut:
    """견적별 입력(운반·설치, 관리비·이윤)으로 원가를 다시 계산한다.

    앞 계산은 지우지 않고 새 행을 쌓는다.
    """
    if not can_view_prices(current.user.role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=PRICE_FORBIDDEN)
    bom = db.get(GeneratedBom, bom_id, with_for_update=True)
    if bom is None or latest_quote(db, bom_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=BOM_NOT_FOUND)
    if cost_structure(settings) != "quote_structure":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_QUOTE_STRUCTURE)
    kit = structure_kit(settings)
    inputs = QuoteInputs(
        transport_amount=body.transport_amount,
        admin_percent=body.admin_percent,
        profit_percent=body.profit_percent,
        overhead_base=body.overhead_base,
        overhead_rounding=body.overhead_rounding,
        selections=tuple((s.option_id, s.quantity) for s in body.selections),
        work=None
        if body.work is None
        else tuple(WorkInput(w.work_type_code, w.persons, w.days) for w in body.work),
    )
    if body.work is not None:
        codes = [w.work_type_code for w in body.work]
        standards = kit.work_standards(db, bom.data_source, active_only=False)
        known = {s.work_type_code for s in standards}
        if len(set(codes)) != len(codes) or set(codes) - known:
            raise HTTPException(status_code=422, detail=BAD_WORK)
    chosen = [s.option_id for s in body.selections]
    usable = set(
        db.scalars(
            select(QuoteOptionPrice.id).where(
                QuoteOptionPrice.id.in_(chosen),
                QuoteOptionPrice.data_source == bom.data_source,
                QuoteOptionPrice.is_active,
            )
        )
    )
    if len(set(chosen)) != len(chosen) or set(chosen) - usable:
        raise HTTPException(status_code=422, detail=kit.BAD_SELECTION)
    try:
        quote = recalculate(db, settings, bom, inputs)
    except ConfigError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=CONFIG_ERROR
        ) from exc
    record_audit(
        db,
        AuditContext.from_request(request),
        action="rule_quote.recalculated",
        target_type="generated_bom",
        target_id=bom_id,
        actor_user_id=current.user.id,
        # 금액·비율은 감사 로그에 남기지 않는다(원가 정보)
        after={
            "rule_quote_id": quote.id,
            "status": quote.status,
            "overhead_base": inputs.overhead_base,
            "overhead_rounding": inputs.overhead_rounding,
            "transport_entered": inputs.transport_amount is not None,
        },
    )
    db.commit()
    db.refresh(quote)
    return _quote_out(db, bom, quote)


def _quote_out(db: Session, bom: GeneratedBom, quote: RuleQuote) -> QuoteOut:
    bom_id = bom.id
    structured = quote.structure == "quote_structure"
    lines = db.scalars(
        select(RuleQuoteLine)
        .where(RuleQuoteLine.quote_id == quote.id)
        .order_by(RuleQuoteLine.line_no)
    ).all()
    review_notes = list(dict.fromkeys(note for line in lines for note in line.notes))
    return QuoteOut(
        bom_id=bom_id,
        quote_id=quote.id,
        structure=quote.structure,
        inputs=quote.inputs,
        overhead_bases=_choices(OVERHEAD_BASES) if structured else [],
        overhead_roundings=_choices(OVERHEAD_ROUNDINGS) if structured else [],
        needs_review=bool(review_notes),
        review_notes=review_notes,
        data_source=bom.data_source,
        status=quote.status,
        price_date=quote.price_date,
        subtotal_amount=_num(quote.subtotal_amount),
        total_amount=_num(quote.total_amount),
        settings_snapshot=quote.settings_snapshot,
        lines=[
            QuoteLineOut(
                line_no=line.line_no,
                kind=line.kind,
                target_code=line.target_code,
                description=line.description,
                basis_quantity=_num(line.basis_quantity),
                basis_unit=line.basis_unit,
                unit_price=_num(line.unit_price),
                price_unit=line.price_unit,
                amount=_num(line.amount),
                in_total=line.in_total,
                missing=line.missing,
                notes=line.notes,
            )
            for line in lines
        ],
    )


def _template_line_out(db: Session, line: BomTemplateLine) -> TemplateLineOut:
    template = db.get(BomTemplate, line.template_id)
    item = db.get(Item, line.item_id)
    assert template is not None and item is not None
    return TemplateLineOut(
        id=line.id,
        template_code=template.template_code,
        template_version=template.version,
        part=line.part,
        item_code=item.item_code,
        unit=line.unit,
        base_quantity=f"{line.base_quantity.normalize():f}",
        reference_formula=line.quantity_formula,
        system_quantity_formula=line.system_quantity_formula,
        system_volume_formula=line.system_volume_formula,
    )


@router.patch("/bom-template-lines/{line_id}/formulas")
def update_formulas(
    line_id: int,
    body: FormulaIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> TemplateLineOut:
    """시스템용 산식 저장(빈 값 = 산식 없음). 허용 목록 검사를 통과한 산식만 저장한다."""
    line = db.get(BomTemplateLine, line_id, with_for_update=True)
    if line is None or line.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=LINE_NOT_FOUND)
    try:
        quantity = validate_formula(settings, body.system_quantity_formula)
        volume = validate_formula(settings, body.system_volume_formula)
    except FormulaError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=CONFIG_ERROR
        ) from exc
    before = {
        "system_quantity_formula": line.system_quantity_formula,
        "system_volume_formula": line.system_volume_formula,
    }
    line.system_quantity_formula, line.system_volume_formula = quantity, volume
    record_audit(
        db,
        AuditContext.from_request(request),
        action="bom_template_line.formulas_updated",
        target_type="bom_template_line",
        target_id=line_id,
        actor_user_id=current.user.id,
        before=before,
        after={"system_quantity_formula": quantity, "system_volume_formula": volume},
    )
    db.commit()
    return _template_line_out(db, line)


@router.get("/bom-templates/{template_id}/lines")
def list_template_lines(
    template_id: int, current: ReadUser, db: Db, settings: AppSettings
) -> list[TemplateLineOut]:
    template = db.get(BomTemplate, template_id)
    if template is None or template.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=LINE_NOT_FOUND)
    lines = db.scalars(
        select(BomTemplateLine)
        .where(BomTemplateLine.template_id == template_id)
        .order_by(BomTemplateLine.id)
    ).all()
    return [_template_line_out(db, line) for line in lines]
