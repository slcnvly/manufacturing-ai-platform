"""견적 작성 도구 (QTE-03): 현장의 부재 목록에서 견적서를 만든다.

견적서의 순서: 부재 줄(품목/규격, 길이, 수량, 중량, kg 단가, 금액) → 볼트 → 운반비 → 네고 → 합계.
명세(부재 줄)가 앞에 오고 합계가 뒤에 온다.

값의 출처와 상태
- 길이·수량: 도면의 표에서 읽었거나 사람이 넣은 값 = 확실. 도면의 글자·치수에서 읽고 사람이 고치지
  않은 값 = 추정(약하게 읽힘). 줄을 새로 더하면 없음.
- 견적 규격: 줄에 사람이 고른 규격이 있으면 확실. 거래처 대응표로 바꾼 값이 가정 값이면 추정,
  두께 규칙으로 바꿨으면 회사 기준(바꿀 규격이 없으면 도면 규격을 두고 추정).
  여기서는 고치지 않는다(부재 목록 화면에서 고른다).
- 단중(kg/m): 규격의 단중 = 확실. 규격에 단중이 없으면 없음.
- kg 단가: 거래처의 단가 방식(등급/전용/협의)이 있으면 그것만 쓴다. 등급·전용 = 회사 기준(타공
  여부를 모르면 추정), 협의 = 늘 없음(추천하지 않고 사람이 넣는다). 방식이 없는 거래처는
  그 거래처의 단가(견적일 기준) = 확실 → 그 거래처·규격의 지난 견적 → 일반 단가 →
  같은 규격의 지난 견적 순서로 추정. 아무것도 없으면 없음.
- 볼트 세트: 단가는 개수 단가표(확실) 또는 지난 견적(추정), 수량은 지난 견적(부재 수가
  가까운 건)으로 추정, 없으면 없음.
- 운반비: 지난 견적(중량이 가까운 건, 같은 거래처 먼저)으로 추정, 없으면 없음.
  기준표(차종 × 지역)에서 고르면 회사 기준이다. 상차도는 금액 0의 "운반비 별도" 줄이다.
추천 방법은 저장소 밖에서 실제 자료로 겨뤄 고른다(결과는 결정 기록). 값은 모두 DB에서 온다.
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.companies.onetouch.weight_quote import line_weight
from app.config import Settings
from app.estimate import (
    BuildContext,
    BuildError,
    Built,
    Cells,
    Column,
    Computed,
    EstimateKit,
    FirstStep,
    Preset,
    Section,
    SourceOption,
    SummaryRow,
    ValueDraft,
    WorkError,
    WorkRequest,
    won,
)
from app.estimate_recommend import Method, fill
from app.models import (
    CadFile,
    Customer,
    EstimateValue,
    MemberList,
    MemberListLine,
    MemberSpec,
    ProductionOrder,
    Site,
    SiteDrawing,
    UnitPrice,
)
from app.price_terms import price_by_term, transport_rates
from app.qte_site_api import quote_spec_for, rate_for

SOURCE = "member_list"

# 항목별 추천 방법. 저장소 밖에서 받은 견적서로 거래처 하나를 빼고 맞혀 본 결과로 골랐다
# (2026-12-08, 자료 수와 고른 이유는 결정 기록). 볼트 두 항목은 자료가 모자라 [가정]이다.
METHODS: dict[str, Method] = {
    "kg 단가": "latest",
    "볼트 세트 수량": "nearest",
    "볼트 세트 단가": "latest",
    "운반비": "median",
}

# 그 줄을 마지막으로 고친 사람(화면에만 보이고 견적서에는 나가지 않는다)
_WRITER = Column("writer", "넣은 사람", "text", derived=True, internal=True, writer=True, width=90)

SECTIONS = (
    Section(
        "members",
        "부재",
        (
            Column("zone", "구역(동)", "text", width=56),
            Column("name", "품목", "text"),
            Column("spec", "규격", "text", readonly=True, width=176),
            Column("length", "길이", unit="mm", width=92),
            Column("quantity", "수량", unit="개", width=76),
            Column("unit_weight", "단중", unit="kg/m", width=64),
            Column("weight", "중량", unit="kg", derived=True),
            Column("unit_price", "kg 단가", "money", "원", width=100),
            Column("amount", "금액", "money", "원", derived=True),
        ),
        addable=True,
        hint="중량 = 단중 × 길이 × 수량(kg 반올림), 금액 = 중량 × kg 단가",
        group_by="zone",
        group_label="spec",
    ),
    Section(
        "bolts",
        "볼트",
        (
            Column("name", "품목", "text"),
            Column("quantity", "수량", unit="세트"),
            Column("unit_price", "단가", "money", "원"),
            Column("amount", "금액", "money", "원", derived=True),
        ),
        addable=True,
    ),
    Section(
        "transport",
        "운반비",
        (
            Column("name", "내용", "text"),
            Column("price", "기준 금액", "money", "원", internal=True),
            Column("adjust", "현장 조건 가감", "money", "원", allow_negative=True, internal=True),
            Column("reason", "가감 이유", "text", internal=True, width=160),
            _WRITER,
            Column("amount", "금액", "money", "원", derived=True),
        ),
        addable=True,
        hint="금액 = 기준 금액 + 현장 조건 가감. 더하거나 뺐으면 이유를 적어야 확정할 수 있습니다.",
    ),
    Section(
        "deduction",
        "네고",
        (
            Column("name", "내용", "text"),
            Column("price", "네고 금액", "money", "원"),
            Column("reason", "이유", "text", internal=True, width=200),
            _WRITER,
        ),
        addable=True,
        hint="합계에서 빼는 금액입니다. 이유를 적어야 확정할 수 있습니다.",
    ),
)

_SORT = {"members": 1000, "bolts": 6000, "transport": 7000, "deduction": 8000}
_WEAK_ORIGINS = frozenset({"text", "dimension"})


def _text(section: str, key: str, sort: int, name: str, value: str) -> ValueDraft:
    return ValueDraft(section, key, sort, name, "text", text_value=value[:300])


def _member_values(
    context: BuildContext, member_list: MemberList, customer: Customer
) -> tuple[list[ValueDraft], Decimal, Decimal]:
    """부재 줄의 값과 (부재 수량의 합, 중량의 합)."""
    db, kind = context.db, context.settings.data_kind
    rows = db.execute(
        select(MemberListLine, MemberSpec)
        .join(MemberSpec, MemberSpec.id == MemberListLine.spec_id)
        .where(MemberListLine.list_id == member_list.id)
        .order_by(MemberListLine.line_no)
    ).all()
    out: list[ValueDraft] = []
    count, weight = Decimal(0), Decimal(0)
    for line, drawing in rows:
        key, sort = f"member:{line.line_no}", _SORT["members"] + line.line_no
        # 구역(동)은 따로 둔다: 같은 구역끼리 묶어 소계를 낸다
        out.append(ValueDraft("members", key, sort, "zone", "text", text_value=line.zone))
        out.append(_text("members", key, sort, "name", line.name))
        # 견적 규격: 줄에 사람이 고른 값 → 거래처 대응표 → 도면 규격.
        # 목록을 확정하면 빈 줄에 대응표의 값이 채워지므로, 줄의 값이 대응표와 같으면 대응표로 본다
        spec = _text("members", key, sort, "spec", drawing.spec_code)
        target, mapping = quote_spec_for(db, kind, drawing, customer.id)
        chosen = db.get(MemberSpec, line.quote_spec_id) if line.quote_spec_id else None
        if chosen is not None and chosen.id != target.id:
            target = chosen
        elif mapping is not None:
            spec.state = "estimated" if mapping.is_assumed else "sure"
            spec.origin = "default" if mapping.is_assumed else "standard"
            spec.reason = mapping.note
        spec.text_value = target.spec_code
        out.append(spec)
        weak = line.origin in _WEAK_ORIGINS and not line.is_edited
        for field, value in (("length", line.length_mm), ("quantity", line.quantity)):
            draft = ValueDraft("members", key, sort, field, value=value)
            if weak:
                draft.state, draft.origin = "estimated", "weak_read"
                draft.reason = "도면의 글자·치수에서 읽은 값입니다(표에서 읽은 값이 아닙니다)."
            out.append(draft)
        unit_weight = ValueDraft(
            "members", key, sort, "unit_weight", value=target.unit_weight_kg_per_m
        )
        if target.unit_weight_kg_per_m is None:
            unit_weight.state, unit_weight.origin = "missing", "none"
            unit_weight.reason = f"규격 {target.spec_code}에 단중이 없습니다."
        else:
            weight += line_weight(target.unit_weight_kg_per_m, line.length_mm, line.quantity)
        out.append(unit_weight)
        count += line.quantity
        out.append(_price(context, key, sort, target, customer, line.is_punched))
    return out, count, weight


def _price(
    context: BuildContext,
    key: str,
    sort: int,
    spec: MemberSpec,
    customer: Customer,
    is_punched: bool | None,
) -> ValueDraft:
    db, kind = context.db, context.settings.data_kind
    own, wide = f"kg|{customer.customer_code}|{spec.spec_code}", f"kg|*|{spec.spec_code}"
    draft = ValueDraft("members", key, sort, "unit_price", "money", rec_key=own)
    term = price_by_term(db, kind, customer.id, spec.shape, is_punched, context.quote_date)
    if term is not None:
        draft.value, draft.reason = term.price, term.reason
        if term.price is None:
            draft.state, draft.origin = "missing", "none"
        elif term.punch_unknown:
            draft.state, draft.origin = "estimated", "default"
        else:
            draft.origin = "standard"
        return draft
    rate, source = rate_for(db, kind, spec.id, customer.id, context.quote_date)
    if rate is not None and source == "customer":
        draft.value = (
            rate.material_cost_per_kg + rate.processing_cost_per_kg + rate.adjustment_per_kg
        )
        return draft
    found = context.recommender.suggest([own], METHODS["kg 단가"])
    if found is not None:
        return fill(draft, found)
    if rate is not None:
        draft.value = (
            rate.material_cost_per_kg + rate.processing_cost_per_kg + rate.adjustment_per_kg
        )
        draft.state, draft.origin = "estimated", "default"
        draft.reason = "이 거래처와 정한 단가가 없어 일반 단가를 넣었습니다."
        return draft
    return fill(
        draft,
        context.recommender.suggest([wide], METHODS["kg 단가"]),
        "이 규격의 단가가 단가표에도 지난 견적에도 없습니다.",
    )


def _bolt_values(context: BuildContext, count: Decimal) -> list[ValueDraft]:
    db, kind = context.db, context.settings.data_kind
    latest = (
        select(UnitPrice.item_code, func.max(UnitPrice.valid_from).label("valid_from"))
        .where(
            UnitPrice.data_source == kind,
            UnitPrice.is_active.is_(True),
            UnitPrice.valid_from <= context.quote_date,
        )
        .group_by(UnitPrice.item_code)
        .subquery()
    )
    prices = list(
        db.scalars(
            select(UnitPrice)
            .join(
                latest,
                (UnitPrice.item_code == latest.c.item_code)
                & (UnitPrice.valid_from == latest.c.valid_from),
            )
            .where(UnitPrice.data_source == kind, UnitPrice.is_active.is_(True))
            .order_by(UnitPrice.item_code)
            .limit(20)
        )
    )
    items: list[tuple[str, str, Decimal | None]] = [
        (
            p.item_code,
            p.item_name,
            p.material_cost_each + p.processing_cost_each + p.adjustment_each,
        )
        for p in prices
    ] or [("*", "볼트 세트", None)]
    out: list[ValueDraft] = []
    for index, (code, name, each) in enumerate(items, start=1):
        key, sort = f"bolt:{code}"[:80], _SORT["bolts"] + index
        out.append(_text("bolts", key, sort, "name", name))
        quantity = ValueDraft(
            "bolts", key, sort, "quantity", rec_key=f"bolt_qty|{code}", rec_feature=count
        )
        fill(
            quantity,
            context.recommender.suggest(
                [quantity.rec_key or ""], METHODS["볼트 세트 수량"], feature=count
            ),
            "도면에 볼트 수량이 없고 지난 견적에도 없습니다.",
        )
        out.append(quantity)
        price = ValueDraft("bolts", key, sort, "unit_price", "money", rec_key=f"bolt_price|{code}")
        if each is not None:
            price.value = each
        else:
            fill(
                price, context.recommender.suggest([price.rec_key or ""], METHODS["볼트 세트 단가"])
            )
        out.append(price)
    return out


def _side_cells(section: str, key: str, sort: int) -> list[ValueDraft]:
    """운반비의 가감(처음은 0)과 이유, 네고의 이유. 이유는 비운 채로 둔다."""
    reason = ValueDraft(section, key, sort, "reason", "text", origin="default")
    if section != "transport":
        return [reason]
    adjust = ValueDraft(section, key, sort, "adjust", "money", Decimal(0), origin="default")
    return [adjust, reason]


def build(context: BuildContext) -> Built:
    db, kind = context.db, context.settings.data_kind
    member_list = db.get(MemberList, context.source_id) if context.source_id is not None else None
    if context.source_type != SOURCE or member_list is None or member_list.data_source != kind:
        raise BuildError("부재 목록을 찾을 수 없습니다.")
    site = db.get(Site, member_list.site_id)
    assert site is not None
    customer = db.get(Customer, site.customer_id)
    assert customer is not None
    values, count, weight = _member_values(context, member_list, customer)
    if not values:
        raise BuildError("부재 목록에 줄이 없습니다.")
    values += _bolt_values(context, count)
    sort = _SORT["transport"] + 1
    values.append(_text("transport", "transport:1", sort, "name", "운반비"))
    transport = ValueDraft(
        "transport",
        "transport:1",
        sort,
        "price",
        "money",
        rec_key=f"transport|{customer.customer_code}",
        rec_feature=weight,
    )
    fill(
        transport,
        context.recommender.suggest(
            [transport.rec_key or "", "transport|*"], METHODS["운반비"], feature=weight
        ),
    )
    values.append(transport)
    values += _side_cells("transport", "transport:1", sort)
    notes = [str(n) for n in member_list.notes][:20]
    if member_list.status != "confirmed":
        notes.append("부재 목록이 아직 확정 전입니다. 목록을 고치면 견적을 새로 만들어 주세요.")
    return Built(
        title=site.name,
        values=values,
        customer_name=customer.customer_name,
        source_label=f"{site.site_no} · 부재 목록 {member_list.id}",
        notes=notes,
    )


def compute(cells: Cells) -> Computed:
    amounts: dict[str, Decimal] = {}
    derived: dict[str, dict[str, Decimal]] = {}
    for key in cells.lines("members"):
        weight = line_weight(
            cells.number(key, "unit_weight"),
            cells.number(key, "length"),
            cells.number(key, "quantity"),
        )
        derived[key] = {"weight": weight}
        amounts[key] = won(weight * cells.number(key, "unit_price"))
    members = sum((amounts[k] for k in cells.lines("members")), Decimal(0))
    for key in cells.lines("bolts"):
        amounts[key] = won(cells.number(key, "quantity") * cells.number(key, "unit_price"))
    bolts = sum((amounts[k] for k in cells.lines("bolts")), Decimal(0))
    for section in ("transport", "deduction"):
        for key in cells.lines(section):
            amounts[key] = won(cells.number(key, "price") + cells.number(key, "adjust"))
    transport = sum((amounts[k] for k in cells.lines("transport")), Decimal(0))
    deduction = sum((amounts[k] for k in cells.lines("deduction")), Decimal(0))
    total = members + bolts + transport - deduction
    rows = [
        SummaryRow("members", "부재 계", members),
        SummaryRow("bolts", "볼트", bolts),
        SummaryRow("transport", "운반비", transport),
    ]
    if deduction:
        rows.append(SummaryRow("before", "네고 전 합계", total + deduction))
        rows.append(SummaryRow("deduction", "네고", -deduction))
    rows.append(SummaryRow("total", "합계(부가세 별도)", total, strong=True))
    return Computed(amounts=amounts, summary=tuple(rows), total=total, derived=derived)


_NEW_LINES: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {
    "members": (
        "새 부재",
        (
            ("length", "number"),
            ("quantity", "number"),
            ("unit_weight", "number"),
            ("unit_price", "money"),
        ),
    ),
    "bolts": ("새 볼트 품목", (("quantity", "number"), ("unit_price", "money"))),
    "transport": ("새 운반 항목", (("price", "money"),)),
    "deduction": ("네고", (("price", "money"),)),
}

# 상차도(거래처가 차를 부른다): 금액 없이 견적서에 한 줄로만 적는다
NO_TRANSPORT = Preset("none", "운반비 별도(상차도)", Decimal(0))


def presets(db: Session, settings: Settings, section: str, on: date) -> Sequence[Preset]:
    """운반비 기준표(차종 × 지역)와 상차도."""
    rates = transport_rates(db, settings.data_kind, on)
    return [
        *(Preset(f"rate:{r.id}", f"{r.region} {r.vehicle}", r.amount) for r in rates),
        NO_TRANSPORT,
    ]


def fill_preset(drafts: list[ValueDraft], chosen: Preset) -> list[ValueDraft]:
    for draft in drafts:
        if draft.field == "name":
            draft.text_value = chosen.label
        elif draft.field == "price":
            draft.value, draft.state, draft.origin = chosen.amount, "sure", "standard"
            draft.reason = None if chosen.key == NO_TRANSPORT.key else "운반비 기준표의 금액입니다."
    return drafts


NEED_ADJUST_REASON = "운반비를 더하거나 뺀 이유를 적어 주세요."
NEED_NEGO_REASON = "네고 이유를 적어 주세요."


def line_blockers(cells: Cells) -> list[str]:
    """금액을 사람이 바꾼 줄에는 이유가 있어야 확정할 수 있다."""
    found = []
    if any(
        cells.number(key, "adjust") and not cells.text(key, "reason")
        for key in cells.lines("transport")
    ):
        found.append(NEED_ADJUST_REASON)
    if any(
        cells.number(key, "price") and not cells.text(key, "reason")
        for key in cells.lines("deduction")
    ):
        found.append(NEED_NEGO_REASON)
    return found


def new_line(section: str, number: int) -> list[ValueDraft]:
    label, columns = _NEW_LINES[section]
    key, sort = f"{section}:new{number}", _SORT[section] + 900
    out = [ValueDraft(section, key, sort, "name", "text", text_value=f"{label} {number}")]
    out[0].origin = "human"
    if section == "members":
        out.append(ValueDraft(section, key, sort, "zone", "text", origin="human"))
        out.append(ValueDraft(section, key, sort, "spec", "text", text_value="-", origin="human"))
    for name, kind in columns:
        out.append(
            ValueDraft(
                section,
                key,
                sort,
                name,
                "money" if kind == "money" else "number",
                state="missing",
                origin="none",
                reason="도면에 없어 새로 더한 줄입니다. 값을 넣어 주세요.",
            )
        )
    if section in ("transport", "deduction"):
        out += _side_cells(section, key, sort)
    return out


def confirm_members(site_id: int) -> FirstStep:
    """부재 목록이 확정되지 않은 현장에서 먼저 할 일(그 현장의 부재 목록 화면으로 간다)."""
    return FirstStep(
        "부재 목록을 먼저 확정해 주세요", f"/qte-02?site={site_id}", "부재 목록 확정하기"
    )


def sources(db: Session, settings: Settings, source_type: str) -> Sequence[SourceOption]:
    """현장마다 가장 최근의 부재 목록(확정한 것이 있으면 그것). 최근 것부터."""
    rows = db.execute(
        select(MemberList, Site.site_no, Site.name)
        .join(Site, Site.id == MemberList.site_id)
        .where(MemberList.data_source == settings.data_kind)
        .order_by((MemberList.status == "confirmed").desc(), MemberList.id.desc())
        .limit(1000)
    ).all()
    worked = set(
        db.scalars(select(ProductionOrder.site_id).where(ProductionOrder.site_id.is_not(None)))
    )
    seen: set[int] = set()
    out: list[SourceOption] = []
    for member_list, site_no, site_name in rows:
        if member_list.site_id in seen:
            continue
        seen.add(member_list.site_id)
        confirmed = member_list.status == "confirmed"
        out.append(
            SourceOption(
                member_list.id,
                f"{site_no} · {site_name}",
                "부재 목록 확정" if confirmed else "부재 목록 고치는 중",
                first_step=(
                    None
                    if confirmed or member_list.site_id in worked
                    else confirm_members(member_list.site_id)
                ),
            )
        )
    out.sort(key=lambda o: -o.source_id)
    return out[:100]


def drawings(db: Session, source_type: str, source_id: int | None) -> Sequence[SourceOption]:
    """그 부재 목록의 현장에 올린 도면 파일(최근 것부터)."""
    member_list = db.get(MemberList, source_id) if source_id is not None else None
    if member_list is None:
        return []
    rows = db.execute(
        select(CadFile.id, CadFile.file_name)
        .join(SiteDrawing, SiteDrawing.cad_file_id == CadFile.id)
        .where(SiteDrawing.site_id == member_list.site_id)
        .order_by(SiteDrawing.id.desc())
        .limit(10)
    ).all()
    return [SourceOption(file_id, file_name) for file_id, file_name in rows]


WORK_NO_SITE = "이 견적의 현장 부재 목록을 찾을 수 없습니다."
WORK_NOT_CONFIRMED = "부재 목록을 확정한 뒤에 작업지시를 만들 수 있습니다."
WORK_ALREADY_MADE = "이 현장의 작업지시가 이미 있습니다."


def _site_of(db: Session, estimate: Any) -> tuple[MemberList, Site] | None:
    if estimate.source_type != SOURCE or estimate.source_id is None:
        return None
    member_list = db.get(MemberList, estimate.source_id)
    if member_list is None:
        return None
    site = db.get(Site, member_list.site_id)
    return None if site is None else (member_list, site)


def work_made(db: Session, estimate: Any) -> bool:
    """그 현장의 작업지시가 이미 있는가(판별 견적에서 만든 것도 센다)."""
    found = _site_of(db, estimate)
    if found is None:
        return False
    count = db.scalar(
        select(func.count())
        .select_from(ProductionOrder)
        .where(ProductionOrder.site_id == found[1].id)
    )
    return bool(count)


def first_step(db: Session, estimate: Any) -> FirstStep | None:
    """작업지시를 만들려면 부재 목록부터 확정해야 한다. 이미 작업지시가 있으면 알리지 않는다."""
    found = _site_of(db, estimate)
    if found is None or found[0].status == "confirmed" or work_made(db, estimate):
        return None
    return confirm_members(found[1].id)


def work_warnings(db: Session, estimate: Any) -> list[str]:
    """작업지시서는 부재 목록을 따른다. 견적서에서만 고친 길이·수량·줄이 있으면 먼저 알린다."""
    cells: dict[str, dict[str, Decimal | None]] = {}
    for row in db.scalars(
        select(EstimateValue).where(
            EstimateValue.estimate_id == estimate.id,
            EstimateValue.section == "members",
            EstimateValue.field.in_(("length", "quantity")),
        )
    ):
        cells.setdefault(row.line_key, {})[row.field] = row.value
    listed = {
        f"member:{line.line_no}": {"length": line.length_mm, "quantity": line.quantity}
        for line in db.scalars(
            select(MemberListLine).where(MemberListLine.list_id == estimate.source_id)
        )
    }
    changed = sum(1 for key in cells.keys() | listed.keys() if cells.get(key) != listed.get(key))
    if not changed:
        return []
    return [
        f"견적서에서 고친 부재가 {changed}줄 있어 부재 목록과 다릅니다. 작업지시서는 부재 목록을 "
        "따릅니다. 만들 수량이 바뀐 것이면 부재 목록을 고쳐 견적을 다시 내 주세요."
    ]


def to_work(request: WorkRequest) -> Sequence[Any]:
    """확정한 견적의 부재 목록을 구역 × 견적 규격으로 묶어 작업지시 건을 만든다."""
    from app.site_order_api import build_site_orders

    db, estimate = request.db, request.estimate
    found = _site_of(db, estimate)
    if found is None:
        raise WorkError(WORK_NO_SITE)
    member_list, _ = found
    if member_list.status != "confirmed":
        raise WorkError(WORK_NOT_CONFIRMED)
    # 같은 현장에 두 번 만들지 않게 현장 행을 잠근다
    site = db.get(Site, member_list.site_id, with_for_update=True)
    assert site is not None
    if work_made(db, estimate):
        raise WorkError(WORK_ALREADY_MADE)
    orders, _ = build_site_orders(
        db,
        request.settings,
        site,
        member_list.id,
        f"{estimate.estimate_no}-{estimate.revision}판",
        request.order_confirmed_at,
        request.due_date,
        request.planned_ship_date,
        estimate_id=estimate.id,
        sales_order_no=request.sales_order_no,
    )
    return orders


KIT = EstimateKit(
    to_work=to_work,
    work_made=work_made,
    first_step=first_step,
    site_source=SOURCE,
    source_types={SOURCE: "현장 부재 목록"},
    sections=SECTIONS,
    build=build,
    compute=compute,
    new_line=new_line,
    sources=sources,
    drawings=drawings,
    preset_sections=("transport",),
    presets=presets,
    fill_preset=fill_preset,
    line_blockers=line_blockers,
    work_warnings=work_warnings,
    methods=dict(METHODS),
    document_title="견 적 서",
)
