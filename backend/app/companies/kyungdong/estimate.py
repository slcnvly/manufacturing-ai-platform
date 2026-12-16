"""견적 작성 도구 (QTE-03): 도면 BOM에서 견적서를 만든다.

견적서의 순서: 본체(원재료비, 구매품비, 제작비, 제어반) → 운반·설치 → 일반관리비 → 기업이윤 → 합계.
합계 표가 앞에 오고 명세(묶음별 줄)가 뒤에 온다.

값의 출처와 상태
- 원재료·구매품의 수량(중량): 도면 BOM의 값 = 확실. BOM이 구하지 못했으면 없음.
- 원재료·구매품 단가: 단가 기준에 있으면 확실. 없으면 구매품은 회사 구매품 단가표(이름·규격
  글자가 맞는 줄)의 대표 단가(추정, 비고가 이유. 단가가 빈 품목은 없음), 그다음 지난 견적의 값으로
  추천(추정), 그것도 없으면 없음.
- 제작비의 인원·일수: 회사 작업량 기준표에서 이 도면의 설비 종류·크기 구간에 맞는 줄이 있으면
  "회사 기준"(확실). 크기를 모르거나 그 크기의 줄이 없으면 지난 견적(용량이 가까운 건)으로 추천,
  없으면 기준의 "크기 모름" 줄 값(추정, 이유에 "기준표에 이 크기 값 없음"). 금액만 정해진
  작업(lot)은 인원 1 × 일수 1 × lot 금액(추정).
- 제작비의 하루 단가: 단가 기준의 임률(기준 줄의 임률 코드)이 있으면 확실, 없으면 추천 또는 없음.
- 제어반, 운반, 설치: 지난 견적으로 추천, 없으면 없음.
- 일반관리비·기업이윤 비율: 지난 견적으로 추천, 없으면 회사 기본값(추정). 바탕과 끝자리 규칙은
  회사 기본값(추정)이고 사람이 고른다.
- 도면에서 약하게 읽힌 값(신뢰도 낮음, 사람이 확인하지 않은 값): 추정으로 보여 준다. 여기서는 고치지
  않는다(도면 확인 화면에서 고치고 BOM을 다시 만든다).
추천 방법은 저장소 밖에서 실제 자료로 겨뤄 고른다(결과는 결정 기록). 값은 모두 DB와 설정에서 온다.
"""

import re
import unicodedata
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.companies.kyungdong.quote_structure import WorkMatch, match_work
from app.company import OVERHEAD_BASES, OVERHEAD_ROUNDINGS, drawing_spec, profile_for
from app.config import Settings
from app.estimate import (
    BuildContext,
    BuildError,
    Built,
    Cells,
    Column,
    Computed,
    EstimateKit,
    Section,
    SourceOption,
    SummaryRow,
    ValueDraft,
    won,
)
from app.estimate_recommend import Method, fill
from app.models import (
    BomTemplate,
    BomTemplateLine,
    CadFeature,
    CadFile,
    GeneratedBom,
    GeneratedBomLine,
    Item,
    ProductModel,
    QuotePartPrice,
    QuoteRate,
    QuoteWorkStandard,
)
from app.qte_bom import find_rate, is_purchase, price_per, unit_key
from app.qte_cost import overhead_amount, overhead_basis

SOURCE = "bom"

# 항목별 추천 방법. 저장소 밖에서 받은 견적서로 거래처 하나를 빼고 맞혀 본 결과로 골랐다
# (2026-12-08, 자료 수와 고른 이유는 결정 기록). 단가 두 항목은 겨룰 자료가 없어 [가정]이다.
METHODS: dict[str, Method] = {
    "원재료·구매품 단가": "latest",
    "제작 인원·일수": "nearest",
    "하루 단가": "latest",
    "제어반": "latest",
    "운반·설치": "median",
    "관리비·이윤 비율": "median",
}

_LINE = (
    Column("name", "품명", "text"),
    Column("quantity", "수량"),
    Column("unit", "단위", "text", readonly=True, width=64),
    Column("unit_price", "단가", "money", "원"),
    Column("amount", "금액", "money", "원", derived=True),
)

SECTIONS = (
    Section(
        "drawing",
        "도면에서 읽은 값",
        (
            Column("name", "항목", "text", readonly=True),
            Column("reading", "값", readonly=True),
            Column("reading_text", "값(글자)", "text", readonly=True),
        ),
        hint="약하게 읽힌 값입니다. 도면 확인 화면에서 고치고 BOM을 다시 만들면 수량이 바뀝니다.",
    ),
    Section("material", "원재료비", _LINE, addable=True),
    Section("purchase", "구매품비", _LINE, addable=True),
    Section(
        "fabrication",
        "제작비",
        (
            Column("name", "작업", "text"),
            Column("persons", "인원", unit="명"),
            Column("days", "일수", unit="일"),
            Column("day_rate", "하루 단가", "money", "원"),
            Column("amount", "금액", "money", "원", derived=True),
        ),
        addable=True,
        hint="금액 = 인원 × 일수 × 하루 단가",
    ),
    Section(
        "control",
        "제어반",
        (Column("name", "내용", "text"), Column("price", "금액", "money", "원")),
        addable=True,
    ),
    Section(
        "transport",
        "운반·설치",
        (Column("name", "내용", "text"), Column("price", "금액", "money", "원")),
        addable=True,
    ),
    Section(
        "overhead",
        "일반관리비·기업이윤",
        (
            Column("name", "내용", "text", readonly=True),
            Column("percent", "비율", unit="%"),
            Column("amount", "금액", "money", "원", derived=True),
        ),
    ),
    Section(
        "rule",
        "계산 규칙",
        (
            Column("name", "내용", "text", readonly=True),
            Column("base", "곱하는 바탕", "choice", choices=OVERHEAD_BASES),
            Column("rounding", "끝자리", "choice", choices=OVERHEAD_ROUNDINGS),
        ),
    ),
)

_SORT = {
    "drawing": 100,
    "material": 1000,
    "purchase": 3000,
    "fabrication": 5000,
    "control": 6000,
    "transport": 7000,
    "overhead": 8000,
    "rule": 9000,
}


def _text(section: str, key: str, sort: int, name: str, value: str) -> ValueDraft:
    return ValueDraft(section, key, sort, name, "text", text_value=value[:300])


def _drawing_values(context: BuildContext, file_id: int) -> list[ValueDraft]:
    """약하게 읽힌 도면 값만 줄로 만든다(확인한 값과 신뢰도가 높은 값은 넣지 않는다)."""
    spec = drawing_spec(context.settings)
    rows = {
        f.name: f
        for f in context.db.scalars(select(CadFeature).where(CadFeature.file_id == file_id))
    }
    out: list[ValueDraft] = []
    for index, definition in enumerate(spec.features):
        feature = rows.get(definition.name)
        if feature is None or feature.status != "suggested" or feature.confidence != "low":
            continue
        if feature.value_number is None and not feature.value_text:
            continue
        key, sort = f"drawing:{definition.name}", _SORT["drawing"] + index
        label = definition.label + (f"({definition.unit})" if definition.unit else "")
        out.append(_text("drawing", key, sort, "name", label))
        reason = "도면에서 약하게 읽힌 값입니다(신뢰도 낮음, 사람이 확인하지 않음)."
        if feature.value_number is not None:
            out.append(
                ValueDraft(
                    "drawing",
                    key,
                    sort,
                    "reading",
                    value=feature.value_number,
                    state="estimated",
                    origin="weak_read",
                    reason=reason,
                )
            )
        else:
            out.append(
                ValueDraft(
                    "drawing",
                    key,
                    sort,
                    "reading_text",
                    "text",
                    text_value=(feature.value_text or "")[:300],
                    state="estimated",
                    origin="weak_read",
                    reason=reason,
                )
            )
    return out


_NOT_WORD = re.compile(r"[^0-9A-Za-z가-힣]+")


def _squash(text: str) -> str:
    """견주기용 글자: 대문자, 글자·숫자만(빈칸·기호를 뺀다)."""
    return _NOT_WORD.sub("", unicodedata.normalize("NFKC", text)).upper()


def _part_price(parts: Sequence[QuotePartPrice], line_name: str) -> QuotePartPrice | None:
    """구매품 줄 이름에 회사 단가표의 글자(품목 이름 조각·도면 규격 글자)가 들어 있는 줄.

    여러 줄이 맞으면 가장 긴 글자로 맞은 줄(가장 구체적인 것). 두 글자 미만은 보지 않는다.
    """
    target = _squash(line_name)
    best: tuple[int, QuotePartPrice] | None = None
    for part in parts:
        for text in (part.name, *part.match_texts):
            squashed = _squash(text)
            if len(squashed) < 2 or squashed not in target:
                continue
            if best is None or len(squashed) > best[0]:
                best = (len(squashed), part)
    return None if best is None else best[1]


def _fill_part(price: ValueDraft, part: QuotePartPrice) -> None:
    """회사 단가표의 대표 단가(추정). 단가가 빈 품목은 없음으로 남긴다. 비고가 이유다."""
    memo = f" 비고: {part.memo}" if part.memo else ""
    if part.unit_price is None:
        price.state, price.origin = "missing", "none"
        price.reason = f"회사 단가표에 '{part.name}'의 단가가 비어 있습니다.{memo}"[:300]
        return
    price.value, price.state, price.origin = part.unit_price, "estimated", "standard"
    price.reason = (
        f"회사 단가표 '{part.name}'의 대표 단가입니다. 규격에 따라 다를 수 있습니다.{memo}"
    )[:300]


def _item_values(context: BuildContext, bom: GeneratedBom) -> list[ValueDraft]:
    settings, db = context.settings, context.db
    rows = db.execute(
        select(GeneratedBomLine, BomTemplateLine, Item)
        .join(BomTemplateLine, BomTemplateLine.id == GeneratedBomLine.template_line_id)
        .join(Item, Item.id == GeneratedBomLine.item_id)
        .where(GeneratedBomLine.bom_id == bom.id)
        .order_by(GeneratedBomLine.line_no)
    ).all()
    parts = list(
        db.scalars(
            select(QuotePartPrice).where(
                QuotePartPrice.data_source == bom.data_source, QuotePartPrice.is_active
            )
        )
    )
    out: list[ValueDraft] = []
    for line, template_line, item in rows:
        section = "purchase" if is_purchase(settings, item) else "material"
        key, sort = f"{section}:{line.line_no}", _SORT[section] + line.line_no
        rate = find_rate(
            db, settings.qte_rate_type_material, item.item_code, bom.data_source, context.quote_date
        )
        per = price_per(rate.price_unit) if rate is not None else None
        by_weight = per == "kg" or (rate is None and line.weight_kg is not None)
        quantity = line.weight_kg if by_weight else line.quantity
        unit = "kg" if by_weight else template_line.unit
        out.append(_text(section, key, sort, "name", f"{template_line.part} · {item.item_name}"))
        out.append(_text(section, key, sort, "unit", unit))
        # 저장하는 수량도 화면 자릿수로 맞춘다(화면·내려받기·계산이 같은 수량을 쓴다)
        if quantity is not None:
            quantity = shown_quantity(quantity)
        amount = ValueDraft(section, key, sort, "quantity", value=quantity)
        if quantity is None:
            amount.state, amount.origin = "missing", "none"
            amount.reason = "도면 BOM이 수량(중량)을 구하지 못했습니다(도면 값이 빠졌습니다)."
        out.append(amount)
        price = ValueDraft(
            section, key, sort, "unit_price", "money", rec_key=f"price|{item.item_code}|{unit}"
        )
        usable = rate is not None and (
            per == "kg" or (per is not None and unit_key(per) == unit_key(template_line.unit))
        )
        part = (
            _part_price(parts, f"{template_line.part} {item.item_name}")
            if section == "purchase" and not by_weight
            else None
        )
        if rate is not None and usable:
            price.value = rate.unit_price
        elif part is not None:
            _fill_part(price, part)
        else:
            fill(
                price,
                context.recommender.suggest([price.rec_key or ""], METHODS["원재료·구매품 단가"]),
                "단가 기준에 이 품목의 단가가 없고 지난 견적에도 없습니다.",
            )
        out.append(price)
    return out


def _capacity(context: BuildContext, bom: GeneratedBom) -> Decimal | None:
    name = drawing_spec(context.settings).size_variable
    text = bom.variables.get(name) if name else None
    return Decimal(text) if text else None


def _memo_note(standard: QuoteWorkStandard) -> str:
    return f" 비고: {standard.memo}" if standard.memo else ""


def _size_reason(found: WorkMatch) -> str:
    """회사 기준표 줄이 이 도면 크기의 값이 아닐 때의 이유(확인 목록에 보인다)."""
    if found.size is None:
        return '도면에서 용량을 읽지 못해 기준표의 "크기 모름" 줄을 썼습니다.'
    return f'기준표에 이 크기({found.size.normalize():f}L) 값이 없어 "크기 모름" 줄을 썼습니다.'


def _reason(text: str) -> str:
    return text[:300]


def _work_values(
    context: BuildContext, bom: GeneratedBom, size: Decimal | None
) -> list[ValueDraft]:
    """제작비 줄: 작업 종류마다 인원 × 일수 × 하루 단가.

    회사 기준표(작업량 기준)를 먼저 쓴다 [가정: 결정 기록].
    - 이 도면의 설비 종류·크기 구간에 맞는 줄(md): 인원·일수·하루 단가가 "회사 기준"(확실).
    - 크기를 모르거나 그 크기의 줄이 없어 "크기 모름" 줄을 쓴 경우: 전처럼 지난 견적(용량이 가까운
      건)으로 추천하고, 없으면 기준 줄의 값. 추정이고 이유에 "기준표에 이 크기 값 없음"을 적는다.
    - lot 줄(금액만 정해진 작업): 인원 1 × 일수 1 × lot 금액. 회사가 대표값만 준 것이라 늘 추정이고
      비고(값의 범위)를 이유로 보인다.
    """
    settings, db = context.settings, context.db
    out: list[ValueDraft] = []
    for index, found in enumerate(match_work(db, settings, bom), start=1):
        standard = found.standard
        code = standard.work_type_code
        key, sort = f"work:{code}"[:80], _SORT["fabrication"] + index
        lot = standard.pricing == "lot"
        label = standard.work_type_name + (" (lot)" if lot else "")
        out.append(_text("fabrication", key, sort, "name", label))
        labor = settings.qte_rate_type_labor
        rate = find_rate(db, labor, standard.rate_code, bom.data_source, context.quote_date)
        if lot:
            out += _lot_values(key, sort, standard, rate)
            continue
        for name, proposed in (("persons", standard.persons), ("days", standard.days)):
            draft = ValueDraft(
                "fabrication",
                key,
                sort,
                name,
                rec_key=f"work|{code}|{name}",
                rec_feature=size,
            )
            if found.sized:
                draft.value, draft.origin = proposed, "standard"
                out.append(draft)
                continue
            why = _size_reason(found)
            recommended = context.recommender.suggest(
                [draft.rec_key or ""],
                METHODS["제작 인원·일수"],
                feature=size,
                quantum=Decimal("0.5"),
            )
            if recommended is None:
                draft.value, draft.state, draft.origin = proposed, "estimated", "default"
                draft.reason = _reason(f"{why} 그 줄의 값입니다(지난 견적이 없습니다).")
            else:
                fill(draft, recommended)
                draft.reason = _reason(f"{why} {draft.reason or ''}".strip())
            out.append(draft)
        price = ValueDraft(
            "fabrication", key, sort, "day_rate", "money", rec_key=f"day_rate|{standard.rate_code}"
        )
        per = price_per(rate.price_unit) if rate is not None else None
        if rate is not None and per in ("md", "일"):
            price.value = rate.unit_price
            price.origin = "standard" if found.sized else "read"
        elif rate is not None and per == "h":
            price.value = won(rate.unit_price * settings.qte_labor_hours_per_day)
        else:
            fill(
                price,
                context.recommender.suggest([price.rec_key or ""], METHODS["하루 단가"]),
                "단가 기준에 이 작업의 임률이 없고 지난 견적에도 없습니다.",
            )
        out.append(price)
    return out


def _lot_values(
    key: str, sort: int, standard: QuoteWorkStandard, rate: QuoteRate | None
) -> list[ValueDraft]:
    """금액만 정해진 작업: 인원 1 × 일수 1 × lot 금액(모두 추정, 이유 = 회사 비고)."""
    why = _reason(
        "회사 기준표에 금액만 적힌 작업(lot)입니다. 이 견적에 맞는지 확인해 주세요."
        + _memo_note(standard)
    )
    out = [
        ValueDraft(
            "fabrication",
            key,
            sort,
            name,
            value=Decimal(1),
            state="estimated",
            origin="standard",
            reason=why,
        )
        for name in ("persons", "days")
    ]
    price = ValueDraft("fabrication", key, sort, "day_rate", "money")
    if rate is None:
        price.state, price.origin = "missing", "none"
        price.reason = "단가 기준에 이 작업의 lot 금액이 없습니다."
    else:
        price.value, price.state, price.origin, price.reason = (
            rate.unit_price,
            "estimated",
            "standard",
            why,
        )
    out.append(price)
    return out


def _amount_line(
    context: BuildContext,
    section: str,
    key: str,
    offset: int,
    label: str,
    rec_keys: list[str],
    method: Method,
    size: Decimal | None,
) -> list[ValueDraft]:
    sort = _SORT[section] + offset
    draft = ValueDraft(section, key, sort, "price", "money", rec_key=rec_keys[0], rec_feature=size)
    fill(draft, context.recommender.suggest(rec_keys, method, feature=size))
    return [_text(section, key, sort, "name", label), draft]


def _overhead_values(context: BuildContext) -> list[ValueDraft]:
    defaults = profile_for(context.settings).overhead_defaults
    out: list[ValueDraft] = []
    rows = (
        ("admin", "일반관리비", defaults.admin_percent),
        ("profit", "기업이윤", defaults.profit_percent),
    )
    for index, (key, label, percent) in enumerate(rows, start=1):
        sort = _SORT["overhead"] + index
        out.append(_text("overhead", key, sort, "name", label))
        draft = ValueDraft("overhead", key, sort, "percent", rec_key=f"percent|{key}")
        found = context.recommender.suggest(
            [draft.rec_key or ""], METHODS["관리비·이윤 비율"], quantum=Decimal("0.1")
        )
        if found is None:
            draft.value, draft.state, draft.origin = percent, "estimated", "default"
            draft.reason = "회사 기본 비율입니다(지난 견적이 없습니다)."
        else:
            fill(draft, found)
        out.append(draft)
    sort = _SORT["rule"]
    out.append(_text("rule", "rule", sort, "name", "일반관리비·기업이윤 계산"))
    for name, value in (("base", defaults.base), ("rounding", defaults.rounding)):
        out.append(
            ValueDraft(
                "rule",
                "rule",
                sort,
                name,
                "choice",
                text_value=value,
                state="estimated",
                origin="default",
                reason="회사 기본값입니다. 이 견적에 맞는지 확인해 주세요.",
            )
        )
    return out


def build(context: BuildContext) -> Built:
    db = context.db
    bom = db.get(GeneratedBom, context.source_id) if context.source_id is not None else None
    if (
        context.source_type != SOURCE
        or bom is None
        or bom.data_source != context.settings.data_kind
    ):
        raise BuildError("도면 BOM을 찾을 수 없습니다.")
    if bom.template_id is None:
        raise BuildError("표준 BOM이 없는 도면입니다. 먼저 도면 BOM을 만들어 주세요.")
    file = db.get(CadFile, bom.file_id)
    assert file is not None
    model = db.execute(
        select(ProductModel.model_code, ProductModel.model_name, ProductModel.product_family)
        .join(BomTemplate, BomTemplate.model_id == ProductModel.id)
        .where(BomTemplate.id == bom.template_id)
    ).first()
    family = model.product_family if model is not None and model.product_family else "*"
    size = _capacity(context, bom)
    values = _drawing_values(context, bom.file_id)
    values += _item_values(context, bom)
    work = _work_values(context, bom, size)
    values += work
    values += _amount_line(
        context,
        "control",
        "control:1",
        1,
        "제어반",
        [f"control|{family}", "control|*"],
        METHODS["제어반"],
        size,
    )
    values += _amount_line(
        context,
        "transport",
        "transport:1",
        1,
        "운반",
        [f"transport|{family}", "transport|*"],
        METHODS["운반·설치"],
        size,
    )
    values += _amount_line(
        context,
        "transport",
        "transport:2",
        2,
        "설치",
        [f"install|{family}", "install|*"],
        METHODS["운반·설치"],
        size,
    )
    values += _overhead_values(context)
    notes: list[str] = [str(n) for n in bom.notes][:20]
    if not work:
        notes.append(
            "맞는 작업량 기준이 없어 제작비 줄이 없습니다. 제작비 묶음에서 줄을 더해 주세요."
        )
    title = file.file_name if model is None else f"{model.model_name} ({model.model_code})"
    return Built(title=title, values=values, source_label=file.file_name, notes=notes)


# 수량(kg 등)은 소수 둘째 자리로 반올림한 값으로 금액을 계산한다. 화면이 수량을 소수 둘째
# 자리까지 보여 주므로, 보이는 수량 × 단가가 보이는 금액과 같아진다(사용자 결정 2026-12-14,
# PM 확인 필요 — docs/kyungdong/decisions-for-pm.md).
QUANTITY_STEP = Decimal("0.01")


def shown_quantity(quantity: Decimal) -> Decimal:
    """화면에 보이는 수량: 소수 둘째 자리 반올림(5 이상 올림)."""
    return quantity.quantize(QUANTITY_STEP, rounding=ROUND_HALF_UP)


def compute(cells: Cells) -> Computed:
    amounts: dict[str, Decimal] = {}
    totals: dict[str, Decimal] = {}
    for section in ("material", "purchase"):
        for key in cells.lines(section):
            # 금액 = 화면에 보이는 수량 × 단가. 수량을 먼저 화면 자릿수로 맞춘 뒤 곱한다
            quantity = shown_quantity(cells.number(key, "quantity"))
            amounts[key] = won(quantity * cells.number(key, "unit_price"))
        totals[section] = sum((amounts[k] for k in cells.lines(section)), Decimal(0))
    for key in cells.lines("fabrication"):
        amounts[key] = won(
            cells.number(key, "persons") * cells.number(key, "days") * cells.number(key, "day_rate")
        )
    totals["fabrication"] = sum((amounts[k] for k in cells.lines("fabrication")), Decimal(0))
    for section in ("control", "transport"):
        for key in cells.lines(section):
            amounts[key] = won(cells.number(key, "price"))
        totals[section] = sum((amounts[k] for k in cells.lines(section)), Decimal(0))
    body = totals["material"] + totals["purchase"] + totals["fabrication"] + totals["control"]
    base = cells.text("rule", "base")
    rounding = cells.text("rule", "rounding")
    basis = overhead_basis(
        base if base in OVERHEAD_BASES else "body_transport",  # type: ignore[arg-type]
        body=body,
        fabrication=totals["fabrication"],
        transport=totals["transport"],
    )
    assert basis is not None
    for key in ("admin", "profit"):
        amounts[key] = won(
            overhead_amount(
                basis,
                cells.number(key, "percent"),
                rounding if rounding in OVERHEAD_ROUNDINGS else "none",  # type: ignore[arg-type]
            )
        )
    total = body + totals["transport"] + amounts["admin"] + amounts["profit"]
    return Computed(
        amounts=amounts,
        summary=(
            SummaryRow("material", "원재료비", totals["material"]),
            SummaryRow("purchase", "구매품비", totals["purchase"]),
            SummaryRow("fabrication", "제작비", totals["fabrication"]),
            SummaryRow("control", "제어반", totals["control"]),
            SummaryRow("body", "본체 계", body, strong=True),
            SummaryRow("transport", "운반·설치", totals["transport"]),
            SummaryRow("admin", "일반관리비", amounts["admin"]),
            SummaryRow("profit", "기업이윤", amounts["profit"]),
            SummaryRow("total", "합계(부가세 별도)", total, strong=True),
        ),
        total=total,
    )


_NEW_LINES: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {
    "material": ("새 원재료", (("quantity", "number"), ("unit_price", "money"))),
    "purchase": ("새 구매품", (("quantity", "number"), ("unit_price", "money"))),
    "fabrication": ("새 작업", (("persons", "number"), ("days", "number"), ("day_rate", "money"))),
    "control": ("새 제어반 항목", (("price", "money"),)),
    "transport": ("새 운반·설치 항목", (("price", "money"),)),
}


def new_line(section: str, number: int) -> list[ValueDraft]:
    label, columns = _NEW_LINES[section]
    key, sort = f"{section}:new{number}", _SORT[section] + 900
    out = [ValueDraft(section, key, sort, "name", "text", text_value=f"{label} {number}")]
    out[0].origin = "human"
    if section in ("material", "purchase"):
        out.append(ValueDraft(section, key, sort, "unit", "text", text_value="식", origin="human"))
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
                reason="새로 더한 줄입니다. 값을 넣어 주세요.",
            )
        )
    return out


def sources(db: Session, settings: Settings, source_type: str) -> Sequence[SourceOption]:
    """도면마다 가장 최근의 BOM(표준 BOM이 있는 것). 최근 것부터."""
    rows = db.execute(
        select(GeneratedBom, CadFile.file_name)
        .join(CadFile, CadFile.id == GeneratedBom.file_id)
        .where(
            GeneratedBom.data_source == settings.data_kind, GeneratedBom.template_id.is_not(None)
        )
        .order_by(GeneratedBom.id.desc())
        .limit(500)
    ).all()
    seen: set[int] = set()
    out: list[SourceOption] = []
    for bom, file_name in rows:
        if bom.file_id in seen:
            continue
        seen.add(bom.file_id)
        state = "BOM 완성" if bom.status == "complete" else "BOM에 빠진 값 있음"
        out.append(SourceOption(bom.id, file_name, state))
    return out[:100]


def drawings(db: Session, source_type: str, source_id: int | None) -> Sequence[SourceOption]:
    """그 BOM을 만든 도면 파일."""
    bom = db.get(GeneratedBom, source_id) if source_id is not None else None
    file = db.get(CadFile, bom.file_id) if bom is not None else None
    return [] if file is None else [SourceOption(file.id, file.file_name)]


KIT = EstimateKit(
    source_types={SOURCE: "도면 BOM"},
    sections=SECTIONS,
    build=build,
    compute=compute,
    new_line=new_line,
    sources=sources,
    drawings=drawings,
    methods=dict(METHODS),
    document_title="견 적 서",
    summary_first=True,
)
