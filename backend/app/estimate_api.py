"""견적 작성 API (QTE-03): 추정값으로 견적이 끝까지 나오고, 사람이 확인·수정한 뒤 확정한다.

- 회사 견적 도구(app.estimate.kit_for)가 없는 회사에서는 404다.
- 견적은 금액 자료다. 모든 경로가 QTE 권한 + can_view_prices를 요구한다(읽기도 같다).
- 값이 없어도 합계를 낸다(없는 값은 0). 응답에는 늘 "추정 n건, 없음 n건 포함"이 함께 간다.
- 값을 고치면 "사람이 넣음"(확실)이 되고 알림이 사라지며 합계를 바로 다시 계산한다.
  누가 언제 무엇을 얼마에서 얼마로 바꿨는지는 estimate_value_edits에 남긴다
  (감사 로그에는 금액을 남기지 않는다).
- 확정 조건: 없음(빨강)은 값을 넣거나 "0이 맞음"을 하나씩 확인, 추정(노랑)은 "추천값 그대로 씀"을
  한꺼번에 확인할 수 있다. 확정한 판은 고치지 않는다(새 판을 만든다).
- 지우는 기능은 없다(고치는 중인 판에서 줄을 빼는 것만 있다).
"""

import io
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.already import AlreadyExists
from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.config import Settings, get_settings
from app.db import get_db
from app.estimate import (
    ORIGIN_LABELS,
    STATE_LABELS,
    BuildContext,
    BuildError,
    Cell,
    Cells,
    Column,
    Computed,
    Counts,
    EstimateKit,
    FirstStep,
    Section,
    ValueDraft,
    confirm_blockers,
    count_states,
    freeze,
    head_missing,
    kit_for,
    shown_missing,
    summary_text,
    thaw,
    won,
)
from app.estimate_recommend import Recommender
from app.list_summary import focus_conditions
from app.models import Customer, Estimate, EstimateValue, EstimateValueEdit, User
from app.numbering import next_day_number
from app.permissions import can_view_prices, require_permission
from app.trace import local_date

router = APIRouter(prefix="/qte", tags=["qte"])

NO_KIT = "이 회사에는 견적 작성 화면이 없습니다."
PRICE_FORBIDDEN = "견적 금액을 볼 수 있는 역할만 쓸 수 있습니다."
NOT_FOUND = "견적을 찾을 수 없습니다."
VALUE_NOT_FOUND = "값을 찾을 수 없습니다."
CONFIRMED = "확정한 견적은 고칠 수 없습니다. 새 판을 만들어 주세요."
NOT_CONFIRMED = "확정한 견적에서만 새 판을 만들 수 있습니다."
UNKNOWN_SOURCE = "이 회사에서 쓰지 않는 출처 종류입니다."
NOT_EDITABLE = "고칠 수 없는 칸입니다."
BAD_CHOICE = "고를 수 없는 값입니다."
NEGATIVE = "0 이상의 값을 넣어 주세요."
NEED_VALUE = "값을 넣어 주세요."
NOT_MISSING = '"0이 맞음"은 없음(빨강) 항목에서만 확인할 수 있습니다.'
NOT_ADDABLE = "줄을 더하거나 뺄 수 없는 묶음입니다."
NO_PRESETS = "기준표에서 고를 수 없는 묶음입니다."
UNKNOWN_PRESET = "기준표에 없는 값입니다. 다시 골라 주세요."
LINE_NOT_FOUND = "줄을 찾을 수 없습니다."
NUMBER_TAKEN = "다른 견적이 쓰고 있는 견적 번호입니다."
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_LINES = 500
# 같은 자료로 견적을 만드는 일을 차례로 하게 하는 advisory lock 번호(이 용도 전용 고정값)
CREATE_LOCK_KEY = 7_310_050

ReadUser = Annotated[CurrentUser, Depends(require_permission("QTE", "read"))]
WriteUser = Annotated[CurrentUser, Depends(require_permission("QTE", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def _kit(settings: Settings, current: CurrentUser) -> EstimateKit:
    kit = kit_for(settings)
    if kit is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NO_KIT)
    if not can_view_prices(current.user.role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=PRICE_FORBIDDEN)
    return kit


def _estimate(db: Session, settings: Settings, estimate_id: int, *, lock: bool = False) -> Estimate:
    row = db.get(Estimate, estimate_id, with_for_update=lock)
    if row is None or row.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
    return row


def _draft(db: Session, settings: Settings, estimate_id: int) -> Estimate:
    row = _estimate(db, settings, estimate_id, lock=True)
    if row.status != "draft":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CONFIRMED)
    return row


def _values(db: Session, estimate_id: int) -> list[EstimateValue]:
    return list(
        db.scalars(
            select(EstimateValue)
            .where(EstimateValue.estimate_id == estimate_id)
            .order_by(EstimateValue.line_sort, EstimateValue.line_key, EstimateValue.id)
        )
    )


def _cells(values: list[EstimateValue]) -> Cells:
    return Cells(
        Cell(v.section, v.line_key, v.line_sort, v.field, v.value, v.text_value, v.state)
        for v in values
    )


def _computed(kit: EstimateKit, row: Estimate, values: list[EstimateValue]) -> Computed:
    """이 견적의 금액. 확정한 견적은 확정할 때 저장한 값을 그대로 쓴다(다시 계산하지 않는다).

    작성 중인 견적과, 금액을 저장하기 전에 확정한 옛 견적은 값으로 계산한다.
    """
    if row.status == "confirmed" and row.confirmed_amounts:
        return thaw(row.confirmed_amounts)
    return kit.compute(_cells(values))


def _counts(values: list[EstimateValue]) -> Counts:
    return count_states((v.state, v.accepted) for v in values)


def _refresh(db: Session, kit: EstimateKit, row: Estimate, user_id: int) -> None:
    """값이 바뀐 뒤 합계와 건수를 다시 계산해 견적 행에 둔다."""
    db.flush()
    values = _values(db, row.id)
    computed = kit.compute(_cells(values))
    counts = _counts(values)
    row.total_amount = won(computed.total)
    row.estimated_count = counts.estimated
    row.missing_count = counts.missing
    row.updated_by = user_id
    row.updated_at = func.now()


def _audit(
    db: Session, request: Request, current: CurrentUser, action: str, row: Estimate, **more: Any
) -> None:
    # 감사 로그에는 금액을 남기지 않는다(금액은 estimate_value_edits에 있다)
    record_audit(
        db,
        AuditContext.from_request(request),
        action=action,
        target_type="estimate",
        target_id=row.id,
        actor_user_id=current.user.id,
        after={"estimate_no": row.estimate_no, "revision": row.revision, **more},
    )


# ---------------------------------------------------------------- 응답 모양


class ColumnOut(BaseModel):
    field: str
    label: str
    kind: str
    unit: str
    derived: bool
    readonly: bool
    choices: dict[str, str]
    width: int = 0
    # 회사 안에서만 보는 칸(인쇄와 견적서 엑셀에는 나오지 않는다)
    internal: bool = False
    allow_negative: bool = False


class SectionOut(BaseModel):
    key: str
    label: str
    hint: str
    addable: bool
    # 기준표에서 골라 넣을 수 있는 묶음인가
    has_presets: bool
    group_by: str
    columns: list[ColumnOut]


class HeadFieldOut(BaseModel):
    key: str
    label: str


class KitOut(BaseModel):
    head: list[HeadFieldOut]
    source_types: dict[str, str]
    sections: list[SectionOut]
    state_labels: dict[str, str]
    origin_labels: dict[str, str]
    methods: dict[str, str]
    document_title: str
    summary_first: bool
    history_days: int
    min_basis_count: int


class FirstStepOut(BaseModel):
    """이 견적보다 먼저 끝내야 하는 일(예: 부재 목록 확정)과 그 화면으로 가는 단추."""

    message: str
    link: str
    action: str


def first_step_out(step: FirstStep | None) -> FirstStepOut | None:
    if step is None:
        return None
    return FirstStepOut(message=step.message, link=step.link, action=step.action)


class SourceOut(BaseModel):
    source_id: int
    label: str
    detail: str
    first_step: FirstStepOut | None = None


class CellOut(BaseModel):
    id: int
    field: str
    kind: str
    value: Decimal | None
    text_value: str | None
    state: str
    origin: str
    reason: str | None
    basis: dict[str, Any] | None
    accepted: bool


class LineOut(BaseModel):
    line_key: str
    cells: list[CellOut]
    derived: dict[str, Decimal]
    amount: Decimal | None
    # 이 줄을 마지막으로 고친 사람(그 칸이 있는 묶음만)
    writer: str | None = None


class SectionLinesOut(BaseModel):
    key: str
    lines: list[LineOut]


class SummaryRowOut(BaseModel):
    key: str
    label: str
    amount: Decimal
    strong: bool


class CheckItemOut(BaseModel):
    no: int
    value_id: int
    section: str
    line_key: str
    field: str
    what: str
    state: str
    why: str
    current: str
    basis: str
    accepted: bool


class CheckGroupOut(BaseModel):
    """같은 종류·같은 이유의 확인 항목 묶음. 묶음 단위로 확인하거나 값을 한 번에 바꾼다."""

    no: int
    key: str
    what: str
    state: str
    why: str
    count: int
    value_ids: list[int]
    # 묶음의 값이 모두 같으면 그 값(다르면 "여러 값")
    current: str
    same_value: bool
    basis: str
    accepted: bool
    # 이 화면에서 값을 바꿀 수 있는 칸인가, 숫자·금액인가
    editable: bool
    kind: str
    items: list[CheckItemOut]


class HeadIn(BaseModel):
    customer_name: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    quote_date: date | None = None
    validity: str | None = Field(default=None, max_length=100)
    delivery: str | None = Field(default=None, max_length=100)
    delivery_place: str | None = Field(default=None, max_length=100)
    estimate_no: str | None = Field(default=None, min_length=1, max_length=40)


class HeadMissingOut(BaseModel):
    key: str
    label: str


class EstimateOut(BaseModel):
    validity: str | None = None
    delivery: str | None = None
    delivery_place: str | None = None
    groups: list[CheckGroupOut] | None = None
    id: int
    estimate_no: str
    revision: int
    source_type: str
    source_id: int | None
    source_label: str | None
    title: str
    customer_name: str | None
    quote_date: date
    status: str
    is_final: bool
    total_amount: Decimal
    # 처음에 추정이었던 칸 수(확인한 것 포함)와 그 가운데 아직 확인하지 않은 칸 수.
    # 화면의 "추정 n"은 뒤의 것이라 확인할 때마다 준다
    estimated_count: int
    open_estimated_count: int
    missing_count: int
    open_count: int
    summary_text: str
    notes: list[str]
    data_source: str
    created_at: datetime
    updated_at: datetime
    confirmed_at: datetime | None
    sections: list[SectionLinesOut] | None = None
    summary: list[SummaryRowOut] | None = None
    checklist: list[CheckItemOut] | None = None
    blockers: list[str] | None = None
    # 확정하려면 적어야 하는데 비어 있는 머리 칸(받는 곳, 유효기간 등).
    # 확인 목록에 빨강 "없음"으로 나온다
    head_missing: list[HeadMissingOut] | None = None
    # 미리보기로 보여 줄 도면 파일(source_id = 도면 파일 id)
    drawings: list[SourceOut] | None = None
    # 작업지시로 이어지려면 먼저 끝내야 하는 일(없으면 null)
    first_step: FirstStepOut | None = None


class EditOut(BaseModel):
    id: int
    line_key: str
    field: str
    action: str
    old_value: Decimal | None
    new_value: Decimal | None
    old_text: str | None
    new_text: str | None
    old_state: str | None
    user_name: str
    created_at: datetime
    # 무엇을 어떻게 고쳤는지 한 줄(예: "운반 · 금액: 없음 → 120,000 원")
    text: str = ""
    # 한 번에 바꾼 줄 수(한꺼번에 넣은 값은 한 줄로 모아 보여 준다).
    # 값 칸은 그 가운데 첫 줄의 것이다
    count: int = 1


def _number_text(value: Decimal | None, column: Column | None) -> str:
    if value is None:
        return "-"
    if column is not None and column.kind == "money":
        return f"{won(value):,}"
    return f"{value.normalize():f}"


def _value_text(value: EstimateValue, column: Column | None) -> str:
    if value.kind in ("text", "choice"):
        text = value.text_value or "-"
        return column.choices.get(text, text) if column is not None else text
    text = _number_text(value.value, column)
    if column is None or value.value is None:
        return text
    return f"{text} {column.unit}".strip()


def _basis_text(basis: dict[str, Any] | None) -> str:
    if not basis:
        return ""
    parts = [str(basis.get("method_label") or basis.get("method") or "")]
    if basis.get("count") is not None:
        parts.append(f"지난 견적 {basis['count']}건")
    if basis.get("min") is not None and basis.get("max") is not None:
        parts.append(f"범위 {basis['min']} ~ {basis['max']}")
    if basis.get("sources"):
        parts.append("견적 " + ", ".join(str(s) for s in basis["sources"]))
    if basis.get("note"):
        parts.append(str(basis["note"]))
    return " · ".join(p for p in parts if p)


def _line_names(values: list[EstimateValue]) -> dict[str, str]:
    """줄 이름: 그 줄의 name 칸 글자(없으면 줄 key)."""
    names: dict[str, str] = {}
    for value in values:
        if value.field == "name" and value.text_value:
            names[value.line_key] = value.text_value
    return names


def _checklist(kit: EstimateKit, values: list[EstimateValue]) -> list[CheckItemOut]:
    names = _line_names(values)
    items: list[CheckItemOut] = []
    for value in values:
        if value.state == "sure":
            continue
        section = kit.section(value.section)
        column = section.column(value.field) if section else None
        label = column.label if column else value.field
        line = names.get(value.line_key, "")
        items.append(
            CheckItemOut(
                no=len(items) + 1,
                value_id=value.id,
                section=value.section,
                line_key=value.line_key,
                field=value.field,
                what=" · ".join(p for p in ((section.label if section else ""), line, label) if p),
                state=value.state,
                why=value.reason or ORIGIN_LABELS.get(value.origin, value.origin),
                current=_value_text(value, column),
                basis=_basis_text(value.basis),
                accepted=value.accepted,
            )
        )
    return items


def _groups(kit: EstimateKit, values: list[EstimateValue]) -> list[CheckGroupOut]:
    """확인 항목을 같은 종류(묶음·칸)·같은 이유·같은 추천 자료끼리 묶는다."""
    items = {item.value_id: item for item in _checklist(kit, values)}
    names = _line_names(values)
    by_line: dict[str, dict[str, EstimateValue]] = {}
    for value in values:
        by_line.setdefault(value.line_key, {})[value.field] = value
    found: dict[str, list[EstimateValue]] = {}
    for value in values:
        if value.id in items:
            key = "|".join(
                (value.section, value.field, value.state, value.origin, value.reason or "")
            )
            found.setdefault(f"{key}|{value.rec_key or ''}", []).append(value)
    out: list[CheckGroupOut] = []
    for key, members in found.items():
        first = members[0]
        section = kit.section(first.section)
        column = section.column(first.field) if section else None
        texts = sorted({_value_text(v, column) for v in members})
        # 묶음 이름: 묶음 · (규격 같은 이름 칸의 값, 한 줄이면 줄 이름) · 칸
        label_field = section.group_label if section else ""
        named = by_line[first.line_key].get(label_field) if label_field else None
        name = named.text_value if named is not None else None
        if name is None and len(members) == 1:
            name = names.get(first.line_key)
        parts = (
            section.label if section else "",
            name or "",
            column.label if column else first.field,
        )
        out.append(
            CheckGroupOut(
                no=len(out) + 1,
                key=key,
                what=" · ".join(p for p in parts if p),
                state=first.state,
                why=items[first.id].why,
                count=len(members),
                value_ids=[v.id for v in members],
                current=texts[0] if len(texts) == 1 else "여러 값",
                same_value=len(texts) == 1,
                basis=items[first.id].basis,
                accepted=all(v.accepted for v in members),
                editable=column is not None and not column.derived and not column.readonly,
                kind=first.kind,
                items=[items[v.id] for v in members],
            )
        )
    return out


def _writers(db: Session, kit: EstimateKit, values: list[EstimateValue]) -> dict[str, str]:
    """고친 사람을 보이는 묶음의 줄 → 그 줄을 마지막으로 고친 사람의 이름."""
    shown = {s.key for s in kit.sections if any(c.writer for c in s.columns)}
    last: dict[str, EstimateValue] = {}
    for value in values:
        if value.section in shown and value.updated_by is not None:
            now = last.get(value.line_key)
            if now is None or value.updated_at > now.updated_at:
                last[value.line_key] = value
    if not last:
        return {}
    ids = {value.updated_by for value in last.values()}
    names = {u.id: u.display_name for u in db.scalars(select(User).where(User.id.in_(ids)))}
    return {key: names[value.updated_by] for key, value in last.items() if value.updated_by}


def _sections(
    kit: EstimateKit, values: list[EstimateValue], computed: Computed, writers: dict[str, str]
) -> list[Any]:
    out: list[SectionLinesOut] = []
    for section in kit.sections:
        lines: dict[str, LineOut] = {}
        for value in values:
            if value.section != section.key:
                continue
            line = lines.setdefault(
                value.line_key,
                LineOut(
                    line_key=value.line_key,
                    cells=[],
                    derived=dict(computed.derived.get(value.line_key, {})),
                    amount=computed.amounts.get(value.line_key),
                    writer=writers.get(value.line_key),
                ),
            )
            line.cells.append(
                CellOut(
                    id=value.id,
                    field=value.field,
                    kind=value.kind,
                    value=value.value,
                    text_value=value.text_value,
                    state=value.state,
                    origin=value.origin,
                    reason=value.reason,
                    basis=value.basis,
                    accepted=value.accepted,
                )
            )
        out.append(SectionLinesOut(key=section.key, lines=list(lines.values())))
    return out


def _blockers(
    kit: EstimateKit,
    row: Estimate,
    values: list[EstimateValue],
    missing_head: list[tuple[str, str]],
) -> list[str]:
    """확정을 막는 것: 확인하지 않은 값, 빈 머리 칸, 회사가 정한 줄의 조건."""
    extra = kit.line_blockers(_cells(values)) if kit.line_blockers else []
    return confirm_blockers(_counts(values), missing_head) + extra


def _out(db: Session, kit: EstimateKit, row: Estimate, *, detail: bool) -> EstimateOut:
    # 작성 중인 견적의 합계는 저장해 둔 값이 아니라 지금 규칙으로 계산한 값을 쓴다. 저장한 값은
    # 마지막으로 고친 때의 규칙으로 낸 것이라, 규칙이 바뀌면 목록과 상세의 합계가 달라진다.
    # 확정한 견적은 확정할 때 저장한 합계 그대로다.
    draft = row.status == "draft"
    values = _values(db, row.id) if detail or draft else []
    computed = _computed(kit, row, values) if detail or draft else None
    counts = (
        _counts(values)
        if detail or draft
        else Counts(row.estimated_count, row.missing_count, row.missing_count, 0)
    )
    # "없음"은 목록·견적서 머리·첫 화면이 같은 숫자를 쓴다(값의 없음 + 비어 있는 필수 머리 칸)
    missing_shown = shown_missing(kit.confirm_requires, row)
    out = EstimateOut(
        id=row.id,
        estimate_no=row.estimate_no,
        revision=row.revision,
        source_type=row.source_type,
        source_id=row.source_id,
        source_label=row.source_label,
        title=row.title,
        customer_name=row.customer_name,
        quote_date=row.quote_date,
        validity=row.validity,
        delivery=row.delivery,
        delivery_place=row.delivery_place,
        status=row.status,
        is_final=row.is_final,
        total_amount=won(computed.total) if draft and computed else row.total_amount,
        estimated_count=counts.estimated,
        open_estimated_count=counts.open_estimated,
        missing_count=missing_shown,
        open_count=counts.open_total,
        summary_text=summary_text(replace(counts, missing=missing_shown)),
        notes=list(row.notes),
        data_source=row.data_source,
        created_at=row.created_at,
        updated_at=row.updated_at,
        confirmed_at=row.confirmed_at,
    )
    if detail and computed is not None:
        out.sections = _sections(kit, values, computed, _writers(db, kit, values))
        out.summary = [
            SummaryRowOut(key=s.key, label=s.label, amount=won(s.amount), strong=s.strong)
            for s in computed.summary
        ]
        out.checklist = _checklist(kit, values)
        out.groups = _groups(kit, values)
        missing_head = head_missing(kit, row) if row.status == "draft" else []
        out.head_missing = [HeadMissingOut(key=key, label=label) for key, label in missing_head]
        out.blockers = _blockers(kit, row, values, missing_head) if row.status == "draft" else []
        files = kit.drawings(db, row.source_type, row.source_id) if kit.drawings else []
        out.drawings = [
            SourceOut(source_id=f.source_id, label=f.label, detail=f.detail) for f in files
        ]
        out.first_step = first_step_out(kit.first_step(db, row) if kit.first_step else None)
    return out


def _section_out(section: Section, presets: tuple[str, ...]) -> SectionOut:
    return SectionOut(
        key=section.key,
        label=section.label,
        hint=section.hint,
        addable=section.addable,
        has_presets=section.key in presets,
        group_by=section.group_by,
        columns=[
            ColumnOut(
                field=c.field,
                label=c.label,
                kind=c.kind,
                unit=c.unit,
                derived=c.derived,
                readonly=c.readonly,
                choices=dict(c.choices),
                width=c.width,
                internal=c.internal,
                allow_negative=c.allow_negative,
            )
            for c in section.columns
        ],
    )


# ---------------------------------------------------------------- 견적 도구, 출처


@router.get("/estimate-kit")
def get_kit(current: ReadUser, settings: AppSettings) -> KitOut:
    kit = _kit(settings, current)
    return KitOut(
        head=[HeadFieldOut(key=key, label=label) for key, label in kit.head],
        source_types=dict(kit.source_types),
        sections=[_section_out(s, kit.preset_sections) for s in kit.sections],
        state_labels=STATE_LABELS,
        origin_labels=ORIGIN_LABELS,
        methods=dict(kit.methods),
        document_title=kit.document_title,
        summary_first=kit.summary_first,
        history_days=settings.estimate_history_days,
        min_basis_count=settings.estimate_min_basis_count,
    )


@router.get("/estimate-sources")
def list_sources(
    source_type: str, current: ReadUser, db: Db, settings: AppSettings
) -> dict[str, list[SourceOut]]:
    """견적을 시작할 수 있는 출처(도면 파일, 현장 등) 목록."""
    kit = _kit(settings, current)
    if source_type not in kit.source_types:
        raise HTTPException(status_code=422, detail=UNKNOWN_SOURCE)
    options = kit.sources(db, settings, source_type) if kit.sources else []
    return {
        "items": [
            SourceOut(
                source_id=o.source_id,
                label=o.label,
                detail=o.detail,
                first_step=first_step_out(o.first_step),
            )
            for o in options
        ]
    }


# ---------------------------------------------------------------- 만들기, 목록, 조회


class EstimateIn(BaseModel):
    source_type: str = Field(min_length=1, max_length=20)
    source_id: int | None = None
    # 비우면 오늘(업무 시간대)
    quote_date: date | None = None
    # 같은 자료의 견적이 이미 있어도 새로 만든다(사람이 확인하고 고른 것)
    again: bool = False


def _ask_if_made(db: Session, settings: Settings, body: EstimateIn) -> None:
    """같은 자료로 만든 견적이 있으면 묻는다. 고치는 중인 것이 먼저, 그 안에서는 최근 것이다."""
    if body.source_id is None or body.again:
        return
    # 단추를 두 번 누르거나 두 사람이 함께 눌러도 하나만 생기게 같은 자료끼리 줄을 세운다
    key = func.hashtext(f"{body.source_type}:{body.source_id}")
    db.execute(select(func.pg_advisory_xact_lock(CREATE_LOCK_KEY, key)))
    made = db.scalars(
        select(Estimate)
        .where(
            Estimate.source_type == body.source_type,
            Estimate.source_id == body.source_id,
            Estimate.data_source == settings.data_kind,
        )
        .order_by(Estimate.status.desc(), Estimate.id.desc())
        .limit(1)
    ).one_or_none()
    if made is not None:
        state = "작성 중인" if made.status == "draft" else "확정한"
        raise AlreadyExists(
            f"이 자료로 {state} 견적 {made.estimate_no}이 이미 있습니다.", made.id, made.estimate_no
        )


def _add_values(db: Session, estimate_id: int, drafts: list[ValueDraft], user_id: int) -> None:
    for draft in drafts:
        db.add(
            EstimateValue(
                estimate_id=estimate_id,
                section=draft.section,
                line_key=draft.line_key[:80],
                line_sort=draft.line_sort,
                field=draft.field,
                kind=draft.kind,
                value=draft.value,
                text_value=None if draft.text_value is None else draft.text_value[:300],
                state=draft.state,
                origin=draft.origin,
                reason=None if draft.reason is None else draft.reason[:300],
                basis=draft.basis,
                rec_key=None if draft.rec_key is None else draft.rec_key[:200],
                rec_feature=draft.rec_feature,
                updated_by=user_id,
            )
        )


@router.post("/estimates", status_code=status.HTTP_201_CREATED)
def create_estimate(
    body: EstimateIn, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> EstimateOut:
    """출처 자료를 읽어 견적을 만든다. 읽은 값은 확실, 추천한 값은 추정, 근거 없는 값은 없음이다."""
    kit = _kit(settings, current)
    if body.source_type not in kit.source_types:
        raise HTTPException(status_code=422, detail=UNKNOWN_SOURCE)
    _ask_if_made(db, settings, body)
    today = db.execute(select(local_date(func.now()))).scalar_one()
    assert isinstance(today, date)
    on = body.quote_date or today
    try:
        built = kit.build(
            BuildContext(
                db=db,
                settings=settings,
                source_type=body.source_type,
                source_id=body.source_id,
                quote_date=on,
                recommender=Recommender(db, settings, on),
            )
        )
    except BuildError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    for attempt in range(5):
        row = Estimate(
            estimate_no=next_day_number(
                db, Estimate.estimate_no, settings.estimate_no_prefix, today, attempt
            ),
            source_type=body.source_type,
            source_id=body.source_id,
            source_label=None if built.source_label is None else built.source_label[:300],
            title=built.title[:200],
            customer_name=None if built.customer_name is None else built.customer_name[:200],
            quote_date=on,
            validity=built.validity,
            delivery=built.delivery,
            delivery_place=built.delivery_place,
            notes=built.notes,
            data_source=settings.data_kind,
            created_by=current.user.id,
        )
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
            break
        except IntegrityError:
            continue
    else:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="다시 시도해 주세요.")
    _add_values(db, row.id, built.values, current.user.id)
    _refresh(db, kit, row, current.user.id)
    _audit(
        db,
        request,
        current,
        "estimate.created",
        row,
        source_type=row.source_type,
        source_id=row.source_id,
        estimated_count=row.estimated_count,
        missing_count=row.missing_count,
    )
    db.commit()
    db.refresh(row)
    return _out(db, kit, row, detail=True)


@router.get("/estimates")
def list_estimates(
    current: ReadUser,
    db: Db,
    settings: AppSettings,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    focus: Annotated[str | None, Query(max_length=32)] = None,
) -> dict[str, list[EstimateOut]]:
    """견적 목록. 고치는 중인 것이 먼저, 그 안에서는 최근에 고친 것이 먼저다.

    focus는 화면 위 요약의 칸(app/list_summary.py)이다.
    """
    kit = _kit(settings, current)
    query = select(Estimate).where(
        Estimate.data_source == settings.data_kind,
        *focus_conditions("estimates", focus, db, settings),
    )
    if status_filter in ("draft", "confirmed"):
        query = query.where(Estimate.status == status_filter)
    rows = db.scalars(
        query.order_by(
            Estimate.status.desc(), Estimate.updated_at.desc(), Estimate.id.desc()
        ).limit(300)
    )
    return {"items": [_out(db, kit, row, detail=False) for row in rows]}


@router.get("/estimates/{estimate_id}")
def get_estimate(estimate_id: int, current: ReadUser, db: Db, settings: AppSettings) -> EstimateOut:
    kit = _kit(settings, current)
    return _out(db, kit, _estimate(db, settings, estimate_id), detail=True)


@router.get("/estimate-customers")
def list_customer_names(current: ReadUser, db: Db, settings: AppSettings) -> dict[str, list[str]]:
    """받는 곳으로 고를 수 있는 거래처 이름(쓰는 것만, 이 데이터 종류)."""
    _kit(settings, current)
    names = db.scalars(
        select(Customer.customer_name)
        .where(Customer.is_active.is_(True), Customer.data_source == settings.data_kind)
        .order_by(Customer.customer_name)
        .limit(2000)
    )
    return {"items": list(dict.fromkeys(names))}


@router.patch("/estimates/{estimate_id}")
def edit_head(
    estimate_id: int,
    body: HeadIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> EstimateOut:
    """견적서 머리 칸(받는 곳, 건명, 견적일, 유효기간, 납기, 인도 장소, 견적 번호)을 고친다.

    보낸 칸만 바뀐다. 빈 글자를 보내면 그 칸을 비운다(건명·견적 번호는 비울 수 없다).
    견적 번호는 이 견적의 모든 판에 함께 바뀌고, 다른 견적이 쓰는 번호면 409다.
    """
    kit = _kit(settings, current)
    row = _draft(db, settings, estimate_id)
    sent = body.model_fields_set
    changed: list[str] = []
    for name in ("customer_name", "validity", "delivery", "delivery_place"):
        if name in sent:
            text = (getattr(body, name) or "").strip() or None
            if getattr(row, name) != text:
                setattr(row, name, text)
                changed.append(name)
    if "title" in sent and body.title is not None and body.title.strip():
        if row.title != body.title.strip():
            row.title = body.title.strip()
            changed.append("title")
    if "quote_date" in sent and body.quote_date is not None and row.quote_date != body.quote_date:
        row.quote_date = body.quote_date
        changed.append("quote_date")
    number = (body.estimate_no or "").strip() if "estimate_no" in sent else ""
    if number and number != row.estimate_no:
        taken = db.scalar(select(Estimate.id).where(Estimate.estimate_no == number).limit(1))
        if taken is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NUMBER_TAKEN)
        db.execute(
            update(Estimate)
            .where(Estimate.estimate_no == row.estimate_no)
            .values(estimate_no=number)
        )
        db.refresh(row)
        changed.append("estimate_no")
    if changed:
        row.updated_by = current.user.id
        row.updated_at = func.now()
        _audit(db, request, current, "estimate.head_edited", row, fields=changed)
    db.commit()
    db.refresh(row)
    return _out(db, kit, row, detail=True)


@router.get("/estimates/{estimate_id}/edits")
def list_edits(
    estimate_id: int, current: ReadUser, db: Db, settings: AppSettings
) -> dict[str, list[EditOut]]:
    """고친 기록(누가 언제 무엇을 얼마에서 얼마로). 최근 것부터."""
    kit = _kit(settings, current)
    row = _estimate(db, settings, estimate_id)
    values = _values(db, row.id)
    names = _line_names(values)
    sections = {v.line_key: v.section for v in values}

    by_line: dict[str, dict[str, EstimateValue]] = {}
    for value in values:
        by_line.setdefault(value.line_key, {})[value.field] = value

    def parts_of(edit: EstimateValueEdit) -> tuple[str, str]:
        """(무엇을, 어떻게): "운반 금액", "없음 → 120,000 원"."""
        section = kit.section(sections.get(edit.line_key, ""))
        column = section.column(edit.field) if section else None
        what = " ".join(
            p for p in (names.get(edit.line_key, ""), column.label if column else "") if p
        )
        if edit.action in ("add_line", "remove_line"):
            return (section.label if section else "") or what, ""

        def shown(number: Decimal | None, text: str | None, state: str | None) -> str:
            if state == "missing":
                return "없음"
            if text is not None:
                return column.choices.get(text, text) if column else text
            body = _number_text(number, column)
            return f"{body} {column.unit}".strip() if column and number is not None else body

        if edit.action == "zero_ok":
            return what, "없음 → 해당 없음"
        if edit.action == "accept":
            return what, f"{shown(edit.new_value, edit.new_text, None)} 그대로"
        before = shown(edit.old_value, edit.old_text, edit.old_state)
        return what, f"{before} → {shown(edit.new_value, edit.new_text, None)}"

    def many_what(edits: list[EstimateValueEdit]) -> str:
        """한꺼번에 바꾼 여러 줄의 이름: 이름 칸 값(규격 등)이 같으면 그것, 아니면 묶음 이름."""
        first = edits[0]
        section = kit.section(sections.get(first.line_key, ""))
        column = section.column(first.field) if section else None
        label_field = section.group_label if section else ""
        shared = {
            named.text_value if (named := by_line.get(e.line_key, {}).get(label_field)) else None
            for e in edits
        }
        name = shared.pop() if len(shared) == 1 else None
        parts = (name or (section.label if section else ""), column.label if column else "")
        return " ".join(p for p in parts if p)

    rows = db.execute(
        select(EstimateValueEdit, User.display_name)
        .join(User, User.id == EstimateValueEdit.user_id)
        .where(EstimateValueEdit.estimate_id == row.id)
        .order_by(EstimateValueEdit.id.desc())
        .limit(500)
    ).all()
    # 한 번에 바꾼 값(같은 때, 같은 사람, 같은 칸, 같은 바뀜)은 한 줄로 모은다
    merged: dict[tuple[Any, ...], tuple[list[EstimateValueEdit], str, str]] = {}
    for edit, name in rows:
        _, how = parts_of(edit)
        key: tuple[Any, ...] = (
            edit.created_at,
            edit.user_id,
            edit.action,
            sections.get(edit.line_key, ""),
            edit.field,
            how,
        )
        if edit.action in ("add_line", "remove_line"):
            key = (edit.id,)
        merged.setdefault(key, ([], name, how))[0].append(edit)
    items = []
    for edits, name, how in merged.values():
        edit = edits[0]
        what = many_what(edits) + f" {len(edits)}줄" if len(edits) > 1 else parts_of(edit)[0]
        items.append(
            EditOut(
                id=edit.id,
                line_key=edit.line_key,
                field=edit.field,
                action=edit.action,
                old_value=edit.old_value,
                new_value=edit.new_value,
                old_text=edit.old_text,
                new_text=edit.new_text,
                old_state=edit.old_state,
                user_name=name,
                created_at=edit.created_at,
                text=f"{what}: {how}" if how else what,
                count=len(edits),
            )
        )
    return {"items": items}


# ---------------------------------------------------------------- 값 고치기


class ValueIn(BaseModel):
    value: Decimal | None = Field(default=None, max_digits=18, decimal_places=4)
    text_value: str | None = Field(default=None, max_length=300)


def _value(db: Session, row: Estimate, value_id: int) -> EstimateValue:
    value = db.get(EstimateValue, value_id, with_for_update=True)
    if value is None or value.estimate_id != row.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=VALUE_NOT_FOUND)
    return value


def _column(kit: EstimateKit, value: EstimateValue) -> Column:
    section = kit.section(value.section)
    column = section.column(value.field) if section else None
    if column is None or column.derived or column.readonly:
        raise HTTPException(status_code=422, detail=NOT_EDITABLE)
    return column


def _log(
    db: Session, value: EstimateValue, action: str, user_id: int, *, old: tuple[Any, Any, str]
) -> None:
    db.add(
        EstimateValueEdit(
            estimate_id=value.estimate_id,
            line_key=value.line_key,
            field=value.field,
            action=action,
            old_value=old[0],
            new_value=value.value,
            old_text=old[1],
            new_text=value.text_value,
            old_state=old[2],
            user_id=user_id,
        )
    )


def _set_human(value: EstimateValue, user_id: int) -> None:
    value.state = "sure"
    value.origin = "human"
    value.reason = None
    value.accepted = False
    value.updated_by = user_id
    value.updated_at = func.now()


@router.patch("/estimates/{estimate_id}/values/{value_id}")
def edit_value(
    estimate_id: int,
    value_id: int,
    body: ValueIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> EstimateOut:
    """칸 하나를 고친다. 고친 값은 "사람이 넣음"(확실)이 되고 합계를 다시 계산한다."""
    kit = _kit(settings, current)
    row = _draft(db, settings, estimate_id)
    value = _value(db, row, value_id)
    old = (value.value, value.text_value, value.state)
    _apply(kit, value, body, current.user.id)
    _log(db, value, "edit", current.user.id, old=old)
    _refresh(db, kit, row, current.user.id)
    _audit(
        db,
        request,
        current,
        "estimate.value_edited",
        row,
        line_key=value.line_key,
        field=value.field,
        old_state=old[2],
    )
    db.commit()
    db.refresh(row)
    return _out(db, kit, row, detail=True)


@router.post("/estimates/{estimate_id}/values/{value_id}/zero-ok")
def confirm_zero(
    estimate_id: int,
    value_id: int,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> EstimateOut:
    """없음(빨강) 항목 하나를 "0이 맞음"으로 확인한다(값 0, 사람이 넣음)."""
    kit = _kit(settings, current)
    row = _draft(db, settings, estimate_id)
    value = _value(db, row, value_id)
    _column(kit, value)
    if value.state != "missing" or value.kind not in ("number", "money"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_MISSING)
    old = (value.value, value.text_value, value.state)
    value.value = Decimal(0)
    _set_human(value, current.user.id)
    value.origin = "zero_ok"
    _log(db, value, "zero_ok", current.user.id, old=old)
    _refresh(db, kit, row, current.user.id)
    _audit(
        db,
        request,
        current,
        "estimate.zero_confirmed",
        row,
        line_key=value.line_key,
        field=value.field,
    )
    db.commit()
    db.refresh(row)
    return _out(db, kit, row, detail=True)


class AcceptIn(BaseModel):
    # 비우면 추정 전부, 주면 그 값들(확인 묶음 하나)만
    value_ids: list[int] | None = Field(default=None, max_length=5000)


class BulkIn(BaseModel):
    """확인 묶음 하나의 값을 한 번에 바꾼다(예: 같은 규격의 kg 단가)."""

    value_ids: list[int] = Field(min_length=1, max_length=5000)
    value: Decimal | None = Field(default=None, max_digits=18, decimal_places=4)
    text_value: str | None = Field(default=None, max_length=300)
    # 없음(빨강) 묶음을 "0이 맞음"으로 한 번에 확인한다
    zero_ok: bool = False


def _apply(kit: EstimateKit, value: EstimateValue, body: ValueIn, user_id: int) -> None:
    """칸 하나에 사람이 넣은 값을 적는다(고칠 수 없는 칸·틀린 값은 422)."""
    column = _column(kit, value)
    if value.kind in ("text", "choice"):
        text = (body.text_value or "").strip()
        if not text:
            raise HTTPException(status_code=422, detail=NEED_VALUE)
        if value.kind == "choice" and text not in column.choices:
            raise HTTPException(status_code=422, detail=BAD_CHOICE)
        value.text_value = text
    else:
        if body.value is None:
            raise HTTPException(status_code=422, detail=NEED_VALUE)
        if body.value < 0 and not column.allow_negative:
            raise HTTPException(status_code=422, detail=NEGATIVE)
        value.value = won(body.value) if value.kind == "money" else body.value
    _set_human(value, user_id)


@router.post("/estimates/{estimate_id}/values/bulk")
def edit_values(
    estimate_id: int,
    body: BulkIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> EstimateOut:
    """여러 칸에 같은 값을 한 번에 넣는다. 칸마다 기록이 남고, 하나라도 틀리면 모두 그대로다."""
    kit = _kit(settings, current)
    row = _draft(db, settings, estimate_id)
    for value_id in dict.fromkeys(body.value_ids):
        value = _value(db, row, value_id)
        old = (value.value, value.text_value, value.state)
        if body.zero_ok:
            _column(kit, value)
            if value.state != "missing" or value.kind not in ("number", "money"):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_MISSING)
            value.value = Decimal(0)
            _set_human(value, current.user.id)
            value.origin = "zero_ok"
        else:
            _apply(
                kit, value, ValueIn(value=body.value, text_value=body.text_value), current.user.id
            )
        _log(db, value, "zero_ok" if body.zero_ok else "edit", current.user.id, old=old)
    _refresh(db, kit, row, current.user.id)
    _audit(
        db, request, current, "estimate.values_edited", row, value_count=len(set(body.value_ids))
    )
    db.commit()
    db.refresh(row)
    return _out(db, kit, row, detail=True)


@router.post("/estimates/{estimate_id}/accept-estimated")
def accept_estimated(
    estimate_id: int,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
    body: AcceptIn | None = None,
) -> EstimateOut:
    """추정(노랑) 항목을 "추천값 그대로 씀"으로 확인한다(전부 또는 묶음 하나). 값은 그대로다."""
    kit = _kit(settings, current)
    row = _draft(db, settings, estimate_id)
    only = None if body is None or body.value_ids is None else set(body.value_ids)
    accepted = 0
    for value in _values(db, row.id):
        if only is not None and value.id not in only:
            continue
        if value.state == "estimated" and not value.accepted:
            value.accepted = True
            value.updated_by = current.user.id
            value.updated_at = func.now()
            _log(
                db,
                value,
                "accept",
                current.user.id,
                old=(value.value, value.text_value, value.state),
            )
            accepted += 1
    _refresh(db, kit, row, current.user.id)
    _audit(db, request, current, "estimate.estimated_accepted", row, accepted_count=accepted)
    db.commit()
    db.refresh(row)
    return _out(db, kit, row, detail=True)


# ---------------------------------------------------------------- 줄 더하기·빼기


class LineIn(BaseModel):
    section: str = Field(min_length=1, max_length=30)
    # 기준표에서 고른 것(GET …/presets의 key). 비우면 빈 줄
    preset: str | None = Field(default=None, max_length=80)


class PresetOut(BaseModel):
    key: str
    label: str
    amount: Decimal | None


def _presets(db: Session, settings: Settings, kit: EstimateKit, row: Estimate, key: str) -> Any:
    if kit.presets is None or key not in kit.preset_sections:
        raise HTTPException(status_code=422, detail=NO_PRESETS)
    return kit.presets(db, settings, key, row.quote_date)


@router.get("/estimates/{estimate_id}/presets")
def list_presets(
    estimate_id: int, section: str, current: ReadUser, db: Db, settings: AppSettings
) -> dict[str, list[PresetOut]]:
    """기준표에서 고를 수 있는 줄(견적일 기준)."""
    kit = _kit(settings, current)
    row = _estimate(db, settings, estimate_id)
    found = _presets(db, settings, kit, row, section)
    return {"items": [PresetOut(key=p.key, label=p.label, amount=p.amount) for p in found]}


class LineKeyIn(BaseModel):
    line_key: str = Field(min_length=1, max_length=80)


def _touched(value: EstimateValue) -> bool:
    """사람이 넣었거나 확인했거나 기준표에서 고른 값인가."""
    return value.accepted or value.origin in ("human", "zero_ok", "standard")


def _addable(kit: EstimateKit, key: str) -> Section:
    section = kit.section(key)
    if section is None or not section.addable or kit.new_line is None:
        raise HTTPException(status_code=422, detail=NOT_ADDABLE)
    return section


@router.post("/estimates/{estimate_id}/lines", status_code=status.HTTP_201_CREATED)
def add_line(
    estimate_id: int,
    body: LineIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> EstimateOut:
    kit = _kit(settings, current)
    row = _draft(db, settings, estimate_id)
    section = _addable(kit, body.section)
    assert kit.new_line is not None
    values = _values(db, row.id)
    used = {v.line_key for v in values}
    if len(used) >= MAX_LINES:
        raise HTTPException(status_code=422, detail="줄이 너무 많습니다.")
    number = 1
    drafts = kit.new_line(section.key, number)
    while drafts and drafts[0].line_key in used:
        number += 1
        drafts = kit.new_line(section.key, number)
    in_section = [v.line_sort for v in values if v.section == section.key]
    sort = max(in_section, default=drafts[0].line_sort if drafts else 0) + 1
    if body.preset is not None:
        found = _presets(db, settings, kit, row, section.key)
        chosen = next((p for p in found if p.key == body.preset), None)
        if chosen is None or kit.fill_preset is None:
            raise HTTPException(status_code=422, detail=UNKNOWN_PRESET)
        drafts = kit.fill_preset(drafts, chosen)
        # 아직 사람이 확인하지 않은 추천 줄은 고른 줄로 바꾼다(두 번 더해지지 않게)
        people = {v.line_key for v in values if v.section == section.key and _touched(v)}
        for value in values:
            if value.section == section.key and value.line_key not in people:
                db.delete(value)
    for draft in drafts:
        draft.line_sort = sort
    _add_values(db, row.id, drafts, current.user.id)
    if drafts:
        db.add(
            EstimateValueEdit(
                estimate_id=row.id,
                line_key=drafts[0].line_key[:80],
                field="-",
                action="add_line",
                user_id=current.user.id,
            )
        )
    _refresh(db, kit, row, current.user.id)
    _audit(db, request, current, "estimate.line_added", row, section=section.key)
    db.commit()
    db.refresh(row)
    return _out(db, kit, row, detail=True)


@router.post("/estimates/{estimate_id}/lines/remove")
def remove_line(
    estimate_id: int,
    body: LineKeyIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> EstimateOut:
    """고치는 중인 판에서 줄 하나를 뺀다(더하고 뺄 수 있는 묶음만). 뺀 사실은 기록에 남는다."""
    kit = _kit(settings, current)
    row = _draft(db, settings, estimate_id)
    line_key = body.line_key
    values = [v for v in _values(db, row.id) if v.line_key == line_key]
    if not values:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=LINE_NOT_FOUND)
    _addable(kit, values[0].section)
    name = next((v.text_value for v in values if v.field == "name"), None)
    for value in values:
        db.delete(value)
    db.add(
        EstimateValueEdit(
            estimate_id=row.id,
            line_key=line_key,
            field="-",
            action="remove_line",
            old_text=name,
            user_id=current.user.id,
        )
    )
    _refresh(db, kit, row, current.user.id)
    _audit(db, request, current, "estimate.line_removed", row, line_key=line_key)
    db.commit()
    db.refresh(row)
    return _out(db, kit, row, detail=True)


# ---------------------------------------------------------------- 확정, 새 판


@router.post("/estimates/{estimate_id}/confirm")
def confirm_estimate(
    estimate_id: int, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> EstimateOut:
    """확정한다. 확정한 판이 그 출처의 최종 견적이 되고, 값은 다음 추천의 자료가 된다."""
    kit = _kit(settings, current)
    row = _draft(db, settings, estimate_id)
    blockers = _blockers(kit, row, _values(db, row.id), head_missing(kit, row))
    if blockers:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=" ".join(blockers))
    db.execute(
        update(Estimate)
        .where(Estimate.estimate_no == row.estimate_no, Estimate.id != row.id)
        .values(is_final=False)
    )
    row.status = "confirmed"
    row.is_final = True
    row.confirmed_by = current.user.id
    row.confirmed_at = func.now()
    _refresh(db, kit, row, current.user.id)
    # 확정한 금액을 고정한다: 지금 계산한 줄 금액·합계 표·합계를 저장하고 뒤에는 이 값만 보여 준다
    row.confirmed_amounts = freeze(kit.compute(_cells(_values(db, row.id))))
    _audit(db, request, current, "estimate.confirmed", row)
    db.commit()
    db.refresh(row)
    return _out(db, kit, row, detail=True)


@router.post("/estimates/{estimate_id}/revise", status_code=status.HTTP_201_CREATED)
def revise_estimate(
    estimate_id: int, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> EstimateOut:
    """확정한 견적에서 새 판(고치는 중)을 만든다. 값과 상태를 그대로 옮긴다."""
    kit = _kit(settings, current)
    base = _estimate(db, settings, estimate_id, lock=True)
    if base.status != "confirmed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_CONFIRMED)
    # 고치는 중인 판이 이미 있으면 또 만들지 않는다. 화면은 그 판을 연다
    draft = db.scalars(
        select(Estimate)
        .where(Estimate.estimate_no == base.estimate_no, Estimate.status == "draft")
        .order_by(Estimate.revision.desc())
        .limit(1)
    ).one_or_none()
    if draft is not None:
        raise AlreadyExists(
            f"고치는 중인 판 {draft.revision}이 이미 있습니다.", draft.id, f"판 {draft.revision}"
        )
    revision = (
        db.scalar(
            select(func.max(Estimate.revision)).where(Estimate.estimate_no == base.estimate_no)
        )
        or base.revision
    ) + 1
    row = Estimate(
        estimate_no=base.estimate_no,
        revision=revision,
        source_type=base.source_type,
        source_id=base.source_id,
        source_label=base.source_label,
        title=base.title,
        customer_name=base.customer_name,
        quote_date=base.quote_date,
        validity=base.validity,
        delivery=base.delivery,
        delivery_place=base.delivery_place,
        notes=list(base.notes),
        data_source=base.data_source,
        created_by=current.user.id,
    )
    db.add(row)
    db.flush()
    for value in _values(db, base.id):
        db.add(
            EstimateValue(
                estimate_id=row.id,
                section=value.section,
                line_key=value.line_key,
                line_sort=value.line_sort,
                field=value.field,
                kind=value.kind,
                value=value.value,
                text_value=value.text_value,
                state=value.state,
                origin=value.origin,
                reason=value.reason,
                basis=value.basis,
                accepted=value.accepted,
                rec_key=value.rec_key,
                rec_feature=value.rec_feature,
                # 값을 그대로 옮긴 것이라 누가 넣었는지도 앞 판 그대로 둔다
                updated_by=value.updated_by,
                updated_at=value.updated_at,
            )
        )
    _refresh(db, kit, row, current.user.id)
    _audit(db, request, current, "estimate.revised", row, from_revision=base.revision)
    db.commit()
    db.refresh(row)
    return _out(db, kit, row, detail=True)


# ---------------------------------------------------------------- 내려받기


def _xlsx(book: Workbook, file_name: str) -> Response:
    buffer = io.BytesIO()
    book.save(buffer)
    return Response(
        content=buffer.getvalue(),
        media_type=XLSX_MIME,
        headers={"Content-Disposition": f'attachment; filename="{file_name}"'},
    )


@router.get("/estimates/{estimate_id}/checklist.xlsx")
def download_checklist(
    estimate_id: int, current: ReadUser, db: Db, settings: AppSettings
) -> Response:
    """확인 필요 사항 목록(엑셀): 번호, 무엇이, 상태, 왜, 지금 넣은 값, 근거."""
    kit = _kit(settings, current)
    row = _estimate(db, settings, estimate_id)
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "확인 필요 사항"
    sheet.append([f"{row.estimate_no} (판 {row.revision}) · {row.title}"])
    sheet.append(["번호", "무엇이", "상태", "왜 확실하지 않은지", "지금 넣은 값", "근거", "확인"])
    for cell in sheet[2]:
        cell.font = Font(bold=True)
    for item in _checklist(kit, _values(db, row.id)):
        sheet.append(
            [
                item.no,
                item.what,
                STATE_LABELS[item.state],
                item.why,
                item.current,
                item.basis,
                "추천값 그대로 씀" if item.accepted else "",
            ]
        )
    for letter, width in zip("ABCDEFG", (6, 40, 8, 44, 18, 60, 16), strict=True):
        sheet.column_dimensions[letter].width = width
    return _xlsx(book, f"checklist_{row.id}.xlsx")


@router.get("/estimates/{estimate_id}/document.xlsx")
def download_document(
    estimate_id: int, current: ReadUser, db: Db, settings: AppSettings
) -> Response:
    """견적서(엑셀): 회사 견적 도구가 정한 묶음 순서와 칸 이름 그대로. 금액은 원 단위 정수다."""
    kit = _kit(settings, current)
    row = _estimate(db, settings, estimate_id)
    values = _values(db, row.id)
    computed = _computed(kit, row, values)
    counts = replace(_counts(values), missing=shown_missing(kit.confirm_requires, row))
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = kit.document_title[:31]
    sheet.append([kit.document_title])
    sheet["A1"].font = Font(bold=True, size=14)
    final = "최종" if row.is_final else ("확정" if row.status == "confirmed" else "작성 중")
    for name, label in kit.head:
        if name == "estimate_no":
            sheet.append([label, f"{row.estimate_no} (판 {row.revision}, {final})"])
        elif name == "quote_date":
            sheet.append([label, row.quote_date.isoformat()])
        else:
            sheet.append([label, getattr(row, name) or ""])
    sheet.append([])
    by_line: dict[str, dict[str, EstimateValue]] = {}
    for value in values:
        by_line.setdefault(value.line_key, {})[value.field] = value
    for section in kit.sections:
        # "해당 없음(확인함)"인 줄은 견적서에 넣지 않는다(화면과 기록에는 남는다)
        keys = [
            k
            for k in dict.fromkeys(v.line_key for v in values if v.section == section.key)
            if not any(v.origin == "zero_ok" for v in by_line[k].values())
        ]
        if not keys:
            continue
        # 묶는 칸(구역 등)이 있으면 같은 값끼리 모으고 묶음마다 소계를 낸다
        zone_of = {
            k: (by_line[k][section.group_by].text_value or "")
            if section.group_by and section.group_by in by_line[k]
            else ""
            for k in keys
        }
        zones = list(dict.fromkeys(zone_of.values()))
        keys = [k for zone in zones for k in keys if zone_of[k] == zone]
        sheet.append([section.label])
        sheet.cell(row=sheet.max_row, column=1).font = Font(bold=True)
        columns = [c for c in section.columns if not c.internal]
        sheet.append([c.label + (f"({c.unit})" if c.unit else "") for c in columns])
        for cell in sheet[sheet.max_row]:
            cell.font = Font(bold=True)
        for key in keys:
            out: list[Any] = []
            for column in columns:
                if column.derived:
                    number = (
                        computed.amounts.get(key)
                        if column.field == "amount"
                        else computed.derived.get(key, {}).get(column.field)
                    )
                    out.append(None if number is None else number)
                    continue
                stored = by_line[key].get(column.field)
                if stored is None:
                    out.append(None)
                elif stored.kind in ("text", "choice"):
                    out.append(column.choices.get(stored.text_value or "", stored.text_value))
                else:
                    out.append(stored.value)
            sheet.append(out)
            for index, column in enumerate(columns, start=1):
                cell = sheet.cell(row=sheet.max_row, column=index)
                if column.kind in ("money", "number"):
                    cell.alignment = Alignment(horizontal="right")
                    cell.number_format = "#,##0" if column.kind == "money" else "#,##0.###"
            last = key == keys[-1] or zone_of[keys[keys.index(key) + 1]] != zone_of[key]
            if len(zones) > 1 and last:
                subtotal = sum(
                    (
                        computed.amounts.get(k, Decimal(0))
                        for k in keys
                        if zone_of[k] == zone_of[key]
                    ),
                    Decimal(0),
                )
                tail: list[Any] = [f"{zone_of[key] or '구역 없음'} 소계"]
                tail += [None] * (len(columns) - 2) + [won(subtotal)]
                sheet.append(tail)
                sheet.cell(row=sheet.max_row, column=1).font = Font(bold=True)
                amount_cell = sheet.cell(row=sheet.max_row, column=len(columns))
                amount_cell.number_format = "#,##0"
                amount_cell.font = Font(bold=True)
        sheet.append([])
    for item in computed.summary:
        sheet.append([item.label, won(item.amount)])
        amount = sheet.cell(row=sheet.max_row, column=2)
        amount.number_format = "#,##0"
        amount.alignment = Alignment(horizontal="right")
        if item.strong:
            sheet.cell(row=sheet.max_row, column=1).font = Font(bold=True)
            amount.font = Font(bold=True)
    if counts.open_estimated or counts.missing:
        sheet.append([summary_text(counts)])
    sheet.column_dimensions["A"].width = 34
    for letter in "BCDEFGH":
        sheet.column_dimensions[letter].width = 16
    return _xlsx(book, f"estimate_{row.id}.xlsx")
