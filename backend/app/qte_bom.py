"""BOM 생성(QTE-04)과 규칙 원가(QTE-03) 업무 로직. 라우터는 app/qte_bom_api.py.

BOM
- 템플릿: 도면의 모델 코드 Feature → 제품모델(같은 출처 등급) → 기준일에 유효한 최신 표준 BOM.
  없으면 상태 no_template("템플릿 없음").
- 수량: 템플릿 상세의 시스템용 산식(app/qte_formula.py).
  비면 기준 수량 + "산식 없음, 기준 수량 사용".
  양식 원문 산식(quantity_formula)은 참고 메모로만 보여주고 계산에 쓰지 않는다.
- 중량: 부피 산식(mm³) × 재질별 밀도(g/cm³, 설정) → kg.
  kg = mm³ × g/cm³ ÷ 1,000,000.

원가
- 자재: 17 단가(자재 유형, 대상 코드 = 자재 코드).
  단가 단위 원/kg이면 중량 × 단가, 원/<BOM 단위>면 수량 × 단가.
- 임률: BOM 줄의 주 공정마다 17 단가(임률 유형, 대상 코드 = 공정 코드) × 공정 표준 공수.
  원/md면 공수 ÷ 하루 공수(설정), 원/h면 공수 그대로.
- 외주: 외주 공정(설정 QTE_OUTSOURCED_PROCESS_CODES)마다 17 외주 가공 단가(대상 코드 = 공정 코드).
  외주 공정은 임률 대신 외주 가공비로 계산한다. 외주 공정이 없으면 0원 줄("외주 공정 없음").
- 간접비: 17 간접비율(%) × (자재 + 임률 + 외주 소계).
- 위는 "공정 공수" 구조다. 회사 설정이 "견적 구조"(app.company.cost_structure)면
  임률·외주·간접비 줄 대신 제작(작업 종류별 인원 × 일수 × 임률, 작업량 기준의 제안값을
  견적마다 고친다), 부속·제어반(옵션·제어반 가격 기준), 운반·설치(견적마다 넣는 금액),
  일반관리비, 기업이윤 줄을 만들고 추가 옵션은 합계 밖에 둔다(app/qte_cost.py). 소계 = 본체.
  입력을 바꿔 다시 계산하면 새 행으로 쌓는다(recalculate). 최신 계산 = latest_quote.
- 빠진 입력값은 0으로 계산하지 않는다. 그 줄은 금액 NULL + 사유, 하나라도 있으면 합계 NULL(불완전).
- 단가 선택: 기준일에 유효한 행 중 시작일이 가장 늦은 행(docs/decisions.md KD-1 [가정]).
- 금액 반올림: 줄 금액마다 설정 단위·방식으로 반올림, 합계는 반올림한 줄 금액의 합.
"""

import re
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.company import (
    OVERHEAD_BASES,
    OVERHEAD_ROUNDINGS,
    cost_structure,
    drawing_spec,
    process_map,
    profile_for,
    resolve_process,
)
from app.config import Settings
from app.models import (
    BomTemplate,
    BomTemplateLine,
    CadFeature,
    CadFile,
    GeneratedBom,
    GeneratedBomLine,
    Item,
    Process,
    ProductModel,
    QuoteOptionPrice,
    QuoteRate,
    QuoteWorkStandard,
    RuleQuote,
    RuleQuoteLine,
)
from app.qte_cost import QuoteInputs, WorkInput, overhead_amount, overhead_basis
from app.qte_formula import FormulaError, MissingVariables, evaluate, parse
from app.trace import local_date

# Feature 이름 → 산식 변수 이름은 회사 도면 정의에 있다(DrawingSpec.formula_variables).
NO_FORMULA_NOTE = "산식 없음, 기준 수량 사용"
NO_TEMPLATE_NOTE = "템플릿 없음: 이 모델의 표준 BOM이 없습니다."
MM3_PER_CM3 = Decimal("1000")
G_PER_KG = Decimal("1000")


class ConfigError(ValueError):
    """설정값(밀도·상수) 형식 오류. 메시지는 고정 문구."""


def parse_pairs(text: str, setting_name: str) -> dict[str, Decimal]:
    """ "이름=값,이름=값" → {이름: Decimal}. 값은 0 이상 유한 수."""
    pairs: dict[str, Decimal] = {}
    for part in text.split(","):
        if not part.strip():
            continue
        name, sep, raw = part.partition("=")
        name = name.strip()
        try:
            value = Decimal(raw.strip())
        except InvalidOperation:
            value = Decimal("NaN")
        if not sep or not name or not value.is_finite() or value < 0:
            raise ConfigError(f"설정 {setting_name} 형식이 올바르지 않습니다(이름=값).")
        pairs[name] = value
    return pairs


def material_key(material: str) -> str:
    key = re.sub(r"[\s\-.]", "", material).upper()
    return "SUS" + key[3:] if key.startswith("STS") else key


def densities(settings: Settings) -> dict[str, Decimal]:
    raw = parse_pairs(settings.qte_material_densities, "QTE_MATERIAL_DENSITIES")
    return {material_key(k): v for k, v in raw.items()}


def formula_constants(settings: Settings) -> dict[str, Decimal]:
    constants = parse_pairs(settings.qte_formula_constants, "QTE_FORMULA_CONSTANTS")
    # 도면 항목의 산식 변수 이름(회사 도면 정의)과 겹치는 상수 이름은 받지 않는다
    feature_names = frozenset(drawing_spec(settings).formula_variables.values())
    for name in constants:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) or name in feature_names:
            raise ConfigError("설정 QTE_FORMULA_CONSTANTS의 이름이 올바르지 않습니다.")
    return constants


def allowed_variable_names(settings: Settings) -> frozenset[str]:
    feature_names = drawing_spec(settings).formula_variables.values()
    return frozenset(feature_names) | frozenset(formula_constants(settings))


def validate_formula(settings: Settings, formula: str | None) -> str | None:
    """저장 전 검증. 빈 값은 None(산식 없음)."""
    if formula is None or not formula.strip():
        return None
    parse(formula, allowed_variable_names(settings), settings.qte_formula_max_length)
    return formula.strip()


def kg_from_volume(volume_mm3: Decimal, density_g_cm3: Decimal) -> Decimal:
    """mm³ × g/cm³ → kg (1 cm³ = 1,000 mm³, 1 kg = 1,000 g)."""
    return volume_mm3 / MM3_PER_CM3 * density_g_cm3 / G_PER_KG


def round_amount(settings: Settings, amount: Decimal) -> Decimal:
    return amount.quantize(settings.qte_amount_quantum, rounding=settings.qte_amount_rounding)


def price_per(price_unit: str | None) -> str | None:
    """ "원/kg" → "kg", "원 / MD" → "md", "%" → "%". 그 밖은 None."""
    if price_unit is None:
        return None
    text = re.sub(r"\s", "", price_unit).lower()
    if text == "%":
        return "%"
    if text.startswith("원/") and len(text) > 2:
        return text[2:]
    return None


# ---------------------------------------------------------------- 조회


def feature_variables(db: Session, settings: Settings, file_id: int) -> dict[str, Decimal | None]:
    """도면 항목 값 → 산식 변수(이름 대응은 회사 도면 정의의 formula_variables)."""
    names = drawing_spec(settings).formula_variables
    rows = db.scalars(select(CadFeature).where(CadFeature.file_id == file_id))
    values: dict[str, Decimal | None] = dict.fromkeys(names.values())
    for feature in rows:
        name = names.get(feature.name)
        if name is not None:
            values[name] = feature.value_number
    return values


def model_code_of(db: Session, file_id: int) -> str | None:
    return db.scalar(
        select(CadFeature.value_text).where(
            CadFeature.file_id == file_id, CadFeature.name == "model_code"
        )
    )


def find_template(
    db: Session, model_code: str | None, data_source: str, on: date
) -> BomTemplate | None:
    if not model_code:
        return None
    return db.scalars(
        select(BomTemplate)
        .join(ProductModel, ProductModel.id == BomTemplate.model_id)
        .where(
            ProductModel.model_code == model_code,
            ProductModel.data_source == data_source,
            BomTemplate.data_source == data_source,
            BomTemplate.valid_from <= on,
        )
        .order_by(BomTemplate.valid_from.desc(), BomTemplate.version.desc())
        .limit(1)
    ).first()


def find_rate(
    db: Session, rate_type: str, target_code: str, data_source: str, on: date
) -> QuoteRate | None:
    return db.scalars(
        select(QuoteRate)
        .where(
            QuoteRate.rate_type == rate_type,
            QuoteRate.target_code == target_code,
            QuoteRate.data_source == data_source,
            QuoteRate.valid_from <= on,
            (QuoteRate.valid_to.is_(None)) | (QuoteRate.valid_to >= on),
        )
        .order_by(QuoteRate.valid_from.desc(), QuoteRate.id.desc())
        .limit(1)
    ).first()


def indirect_rates(db: Session, settings: Settings, data_source: str, on: date) -> list[QuoteRate]:
    codes = db.scalars(
        select(QuoteRate.target_code)
        .where(
            QuoteRate.rate_type == settings.qte_rate_type_indirect,
            QuoteRate.data_source == data_source,
        )
        .distinct()
        .order_by(QuoteRate.target_code)
    ).all()
    found = [find_rate(db, settings.qte_rate_type_indirect, c, data_source, on) for c in codes]
    return [r for r in found if r is not None]


# ---------------------------------------------------------------- BOM


@dataclass
class _Line:
    template_line: BomTemplateLine
    item: Item
    quantity: Decimal | None = None
    source: str = "missing"
    volume: Decimal | None = None
    density: Decimal | None = None
    weight: Decimal | None = None
    missing: list[str] = field(default_factory=list)
    note: str | None = None


def _calc(
    settings: Settings, formula: str, variables: dict[str, Decimal | None], label: str
) -> tuple[Decimal | None, str | None]:
    try:
        value = evaluate(formula, variables, settings.qte_formula_max_length)
    except MissingVariables as exc:
        return None, f"빠진 입력값: {', '.join(exc.names)}({label})"
    except FormulaError as exc:
        return None, f"{label} 오류: {exc}"
    if value < 0:
        return None, f"{label} 결과가 음수입니다."
    return value, None


def _bom_line(
    settings: Settings,
    template_line: BomTemplateLine,
    item: Item,
    variables: dict[str, Decimal | None],
    density_table: dict[str, Decimal],
    drawing_material: str | None,
) -> _Line:
    line = _Line(template_line, item)
    if template_line.system_quantity_formula:
        line.quantity, problem = _calc(
            settings, template_line.system_quantity_formula, variables, "수량 산식"
        )
        if problem:
            line.missing.append(problem)
        else:
            line.source = "formula"
    else:
        line.quantity, line.source, line.note = template_line.base_quantity, "base", NO_FORMULA_NOTE
    if template_line.system_volume_formula:
        line.volume, problem = _calc(
            settings, template_line.system_volume_formula, variables, "부피 산식"
        )
        if problem:
            line.missing.append(problem)
        material = item.material_grade or drawing_material
        line.density = density_table.get(material_key(material)) if material else None
        if line.density is None:
            line.missing.append(f"빠진 입력값: 밀도(재질 {material or '없음'})")
        if line.volume is not None and line.density is not None:
            line.weight = kg_from_volume(line.volume, line.density)
    return line


def generate(
    db: Session,
    settings: Settings,
    cad_file: CadFile,
    user_id: int,
    inputs: QuoteInputs | None = None,
) -> GeneratedBom:
    """BOM과 규칙 원가를 만들어 저장한다(commit은 호출한 쪽).

    inputs는 견적 구조에서만 쓴다. 없으면 회사 기본값(운반·설치는 "넣지 않음")으로 계산한다.
    """
    on = db.execute(select(local_date(func.now()))).scalar_one()  # 업무 시간대의 오늘
    assert isinstance(on, date)
    variables: dict[str, Decimal | None] = {
        **feature_variables(db, settings, cad_file.id),
        **formula_constants(settings),
    }
    model_code = model_code_of(db, cad_file.id)
    template = find_template(db, model_code, cad_file.data_source, on)
    bom = GeneratedBom(
        file_id=cad_file.id,
        template_id=template.id if template else None,
        variables={k: None if v is None else str(v) for k, v in variables.items()},
        notes=[],
        data_source=cad_file.data_source,
        created_by=user_id,
        status="no_template",
    )
    db.add(bom)
    lines: list[_Line] = []
    if template is None:
        bom.notes = [NO_TEMPLATE_NOTE + (f" (모델 코드 {model_code})" if model_code else "")]
    else:
        drawing_material = db.scalar(
            select(CadFeature.value_text).where(
                CadFeature.file_id == cad_file.id, CadFeature.name == "material"
            )
        )
        table = densities(settings)
        rows = db.execute(
            select(BomTemplateLine, Item)
            .join(Item, Item.id == BomTemplateLine.item_id)
            .where(BomTemplateLine.template_id == template.id)
            .order_by(BomTemplateLine.id)
        ).all()
        lines = [
            _bom_line(settings, tl, item, variables, table, drawing_material) for tl, item in rows
        ]
        if not lines:
            bom.notes = ["템플릿에 상세 줄이 없습니다."]
        incomplete = not lines or any(line.quantity is None for line in lines)
        bom.status = "incomplete" if incomplete else "complete"
    db.flush()
    for number, line in enumerate(lines, start=1):
        db.add(
            GeneratedBomLine(
                bom_id=bom.id,
                line_no=number,
                template_line_id=line.template_line.id,
                part=line.template_line.part,
                item_id=line.item.id,
                unit=line.template_line.unit,
                quantity=line.quantity,
                quantity_source=line.source if line.quantity is not None else "missing",
                quantity_formula=line.template_line.system_quantity_formula,
                volume_mm3=line.volume,
                density_g_cm3=line.density,
                weight_kg=line.weight,
                main_process_id=line.template_line.main_process_id,
                missing=line.missing,
                note=line.note,
            )
        )
    _quote(db, settings, bom, lines, on, inputs)
    db.flush()
    return bom


# ---------------------------------------------------------------- 원가


# 같은 단위의 다른 표기(단가 단위와 표준 BOM 단위를 견줄 때만 쓴다)
UNIT_SYNONYMS = {"개": "ea", "매": "장"}


def unit_key(unit: str) -> str:
    key = unit.strip().lower()
    return UNIT_SYNONYMS.get(key, key)


def is_purchase(settings: Settings, item: Item) -> bool:
    """구매품(모터·밸브처럼 사 오는 것)인가: 자재 형태가 설정한 말로 시작한다."""
    prefix = settings.qte_purchase_form_prefix
    return bool(prefix) and (item.material_form or "").strip().startswith(prefix)


def _material_line(
    db: Session,
    settings: Settings,
    line: _Line,
    data_source: str,
    on: date,
    structure: str = "process_hours",
) -> dict[str, Any]:
    """자재 줄. 견적 구조에서는 구매품을 따로 센다(kind = purchase, 본체의 구매품비).

    단가 단위가 원/kg이면 중량 × 단가, 원/<표준 BOM 단위>(장·m·EA …)면 수량 × 단가다.
    "장" 단가를 kg당으로 바꾸지 않는다(장 수는 표준 BOM의 수량 산식이 낸다).
    """
    code = line.item.item_code
    purchase = structure == "quote_structure" and is_purchase(settings, line.item)
    out: dict[str, Any] = {
        "kind": "purchase" if purchase else "material",
        "target_code": code,
        "description": f"{line.template_line.part} · {line.item.item_name}"[:200],
        "missing": [],
    }
    rate = find_rate(db, settings.qte_rate_type_material, code, data_source, on)
    if rate is None:
        out["missing"].append(f"빠진 입력값: 자재 단가(17, {code})")
        out["basis_unit"] = line.template_line.unit
        out["basis_quantity"] = line.quantity
        return out
    out.update(rate_id=rate.id, unit_price=rate.unit_price, price_unit=rate.price_unit)
    per = price_per(rate.price_unit)
    if per == "kg":
        out.update(basis_quantity=line.weight, basis_unit="kg")
        if line.weight is None:
            out["missing"].append("빠진 입력값: 중량(부피 산식·밀도)")
    elif per is not None and unit_key(per) == unit_key(line.template_line.unit):
        out.update(basis_quantity=line.quantity, basis_unit=line.template_line.unit)
        if line.quantity is None:
            out["missing"].append("빠진 입력값: 수량")
    else:
        out["missing"].append(
            f"단가 단위({rate.price_unit})가 원/kg 또는 원/{line.template_line.unit}가 아닙니다."
        )
    if not out["missing"]:
        out["amount"] = round_amount(settings, out["basis_quantity"] * rate.unit_price)
    return out


def _process_label(settings: Settings, process: Process) -> str:
    """공정 이름. 회사 표준 공정에 대응되면 "양식 공정 → 표준 공정(코드)"로 보여준다."""
    standard = resolve_process(settings, process.process_code).standard
    if standard is None:
        return process.process_name
    return f"{process.process_name} → {standard.name}({standard.code})"


def _assumed_notes(settings: Settings, process: Process) -> list[str]:
    """임시 연결 [가정]로 계산한 공정 줄에 붙이는 "확인 필요" 메모."""
    resolved = resolve_process(settings, process.process_code)
    if not resolved.assumed or resolved.standard is None:
        return []
    return [
        f"[가정] {process.process_name}({process.process_code}) → "
        f"{resolved.standard.name}({resolved.standard.code}) 임시 연결로 계산했습니다(확인 필요)."
    ]


def _unmapped_process_line(process: Process) -> dict[str, Any]:
    """회사 표준 공정에 대응되지 않는 공정. 0원으로 넘기지 않고 빠진 입력값으로 남긴다."""
    return {
        "kind": "labor",
        "target_code": process.process_code,
        "description": f"공정 · {process.process_name} (표준 공정 대응 없음)"[:200],
        "missing": [
            f"빠진 입력값: 공정 대응 없음({process.process_code} {process.process_name}). "
            "회사 표준 공정에 대응되지 않아 계산하지 않았습니다(현업 확인 필요)."
        ],
    }


def _labor_line(
    db: Session, settings: Settings, process: Process, data_source: str, on: date
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "kind": "labor",
        "target_code": process.process_code,
        "description": f"임률 · {_process_label(settings, process)}"[:200],
        "missing": [],
        "notes": _assumed_notes(settings, process),
    }
    hours = process.standard_hours
    if hours is None:
        out["missing"].append(f"빠진 입력값: 표준 공수(08, {process.process_code})")
    rate = find_rate(db, settings.qte_rate_type_labor, process.process_code, data_source, on)
    if rate is None:
        out["missing"].append(f"빠진 입력값: 임률(17, {process.process_code})")
        out.update(basis_quantity=hours, basis_unit="h")
        return out
    out.update(rate_id=rate.id, unit_price=rate.unit_price, price_unit=rate.price_unit)
    per = price_per(rate.price_unit)
    if per == "md":
        basis = None if hours is None else hours / settings.qte_labor_hours_per_day
        out.update(basis_quantity=basis, basis_unit="md")
    elif per == "h":
        out.update(basis_quantity=hours, basis_unit="h")
    else:
        out["missing"].append(f"임률 단위({rate.price_unit})가 원/md 또는 원/h가 아닙니다.")
    if not out["missing"]:
        out["amount"] = round_amount(settings, out["basis_quantity"] * rate.unit_price)
    return out


def outsourced_process_codes(settings: Settings) -> frozenset[str]:
    """외주로 계산할 양식 공정코드: 설정값 + 회사 표준 공정의 외주 공정에 대응되는 공정코드."""
    by_setting = {c.strip() for c in settings.qte_outsourced_process_codes.split(",") if c.strip()}
    outsourced_standard = {p.code for p in profile_for(settings).standard_processes if p.outsourced}
    by_profile = {
        form_code
        for form_code, standard_code in process_map(settings).items()
        if standard_code in outsourced_standard
    }
    return frozenset(by_setting | by_profile)


# 외주 단가 단위: 제품 1대당 1회로 보는 단위 [가정]
PER_PRODUCT_UNITS = frozenset({"set", "lot", "회", "건", "대", "식", "ea"})
NO_OUTSOURCE = "외주 공정 없음"


def _outsource_lines(
    db: Session, settings: Settings, processes: list[Process], data_source: str, on: date
) -> list[dict[str, Any]]:
    """외주 가공비. 외주 공정이 없으면 0원 줄 1개("외주 공정 없음")."""
    if not processes:
        out: dict[str, Any] = {
            "kind": "outsource",
            "target_code": "-",
            "description": f"외주 가공 · {NO_OUTSOURCE}",
            "amount": round_amount(settings, Decimal(0)),
            "missing": [],
            "notes": [],
        }
        if not outsourced_process_codes(settings):
            count = db.scalar(
                select(func.count())
                .select_from(QuoteRate)
                .where(
                    QuoteRate.rate_type == settings.qte_rate_type_outsource,
                    QuoteRate.data_source == data_source,
                )
            )
            if count:
                out["notes"].append(
                    f"외주 공정 지정 없음(QTE_OUTSOURCED_PROCESS_CODES): 17 외주 단가 "
                    f"{count}건이 BOM 공정과 연결되지 않았습니다. "
                    "외주 공정이 있으면 원가가 낮게 나옵니다(확인 필요)."
                )
        return [out]
    rows = []
    for process in processes:
        row: dict[str, Any] = {
            "kind": "outsource",
            "target_code": process.process_code,
            "description": f"외주 가공 · {_process_label(settings, process)}"[:200],
            "missing": [],
            "notes": _assumed_notes(settings, process),
        }
        rate = find_rate(
            db, settings.qte_rate_type_outsource, process.process_code, data_source, on
        )
        if rate is None:
            row["missing"].append(f"빠진 입력값: 외주 가공 단가(17, {process.process_code})")
            rows.append(row)
            continue
        row.update(rate_id=rate.id, unit_price=rate.unit_price, price_unit=rate.price_unit)
        per = price_per(rate.price_unit)
        hours = process.standard_hours
        if per in PER_PRODUCT_UNITS:
            row.update(basis_quantity=Decimal(1), basis_unit=per)
        elif per == "md" or per == "h":
            if hours is None:
                row["missing"].append(f"빠진 입력값: 표준 공수(08, {process.process_code})")
            else:
                basis = hours / settings.qte_labor_hours_per_day if per == "md" else hours
                row.update(basis_quantity=basis, basis_unit=per)
        else:
            row["missing"].append(
                f"외주 단가 단위({rate.price_unit})를 계산할 수 없습니다(원/set·lot·회·건·md·h)."
            )
        if not row["missing"]:
            row["amount"] = round_amount(settings, row["basis_quantity"] * rate.unit_price)
        rows.append(row)
    return rows


def _direct_rows(
    db: Session, settings: Settings, lines: list[_Line], source: str, on: date
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(자재 줄, 임률·외주 줄). 두 구조가 함께 쓴다."""
    structure = cost_structure(settings)
    materials = [_material_line(db, settings, line, source, on, structure) for line in lines]
    rows: list[dict[str, Any]] = []
    process_ids = {line.template_line.main_process_id for line in lines}
    processes = (
        db.scalars(
            select(Process)
            .where(Process.id.in_(process_ids))
            .order_by(Process.sequence, Process.process_code)
        ).all()
        if process_ids
        else []
    )
    outsourced = outsourced_process_codes(settings)
    # 회사 표준 공정에 대응되지 않는 공정은 임률·외주 어느 쪽으로도 계산하지 않는다(빠진 입력값).
    unmapped = [
        p for p in processes if resolve_process(settings, p.process_code).status == "unmapped"
    ]
    mapped = [p for p in processes if p not in unmapped]
    rows += [
        _labor_line(db, settings, p, source, on) for p in mapped if p.process_code not in outsourced
    ]
    rows += [_unmapped_process_line(p) for p in unmapped]
    if lines:
        rows += _outsource_lines(
            db, settings, [p for p in mapped if p.process_code in outsourced], source, on
        )
    return materials, rows


def _sum(rows: list[dict[str, Any]]) -> Decimal | None:
    """줄 금액의 합. 금액 없는 줄이 하나라도 있으면 None(0으로 치지 않는다)."""
    if any(r.get("amount") is None for r in rows):
        return None
    return sum((r["amount"] for r in rows), Decimal(0))


def work_standards(
    db: Session, source: str, *, active_only: bool = True
) -> list[QuoteWorkStandard]:
    query = select(QuoteWorkStandard).where(QuoteWorkStandard.data_source == source)
    if active_only:
        query = query.where(QuoteWorkStandard.is_active)
    return list(db.scalars(query.order_by(QuoteWorkStandard.sort_order, QuoteWorkStandard.id)))


def suggest_work(db: Session, settings: Settings, bom: GeneratedBom) -> tuple[WorkInput, ...]:
    """작업량 기준에서 이 BOM에 맞는 제안값(작업 종류마다 한 줄).

    제품 종류 = 표준 BOM의 모델 제품군, 크기 = 회사 도면 정의가 정한 크기 값.
    제품 종류가 적힌 줄이 안 적힌 줄보다, 크기 구간이 있는 줄이 없는 줄보다 먼저다.
    크기를 모르면 구간이 없는 줄만 맞는다.
    """
    family = None
    if bom.template_id is not None:
        family = db.scalar(
            select(ProductModel.product_family)
            .join(BomTemplate, BomTemplate.model_id == ProductModel.id)
            .where(BomTemplate.id == bom.template_id)
        )
    # 제품 크기(표준 공수의 크기 구간을 고르는 값)로 보는 산식 변수는 회사 도면 정의가 정한다
    size_variable = drawing_spec(settings).size_variable
    size_text = bom.variables.get(size_variable) if size_variable else None
    size = Decimal(size_text) if size_text else None
    best: dict[str, tuple[tuple[bool, bool], QuoteWorkStandard]] = {}
    for row in work_standards(db, bom.data_source):
        if row.product_family is not None and row.product_family != family:
            continue
        bounded = row.size_min is not None or row.size_max is not None
        if bounded and (
            size is None
            or (row.size_min is not None and size < row.size_min)
            or (row.size_max is not None and size >= row.size_max)
        ):
            continue
        rank = (row.product_family is not None, bounded)
        if row.work_type_code not in best or rank > best[row.work_type_code][0]:
            best[row.work_type_code] = (rank, row)
    return tuple(WorkInput(code, row.persons, row.days) for code, (_rank, row) in best.items())


def _fabrication_rows(
    db: Session, settings: Settings, inputs: QuoteInputs, source: str, on: date, entered: bool
) -> list[dict[str, Any]]:
    """제작 줄: 작업 종류마다 인원 × 일수(md) × 1인 1일 단가(단가 기준의 임률)."""
    origin = "입력" if entered else "기준 제안"
    if not inputs.work:
        reason = "넣은 작업이 없습니다" if entered else "맞는 작업량 기준이 없습니다"
        return [
            {
                "kind": "fabrication",
                "target_code": "-",
                "description": "제작 · 작업량 없음",
                "missing": [f"빠진 입력값: 제작 작업량({reason})"],
            }
        ]
    known: dict[str, QuoteWorkStandard] = {}
    for standard in work_standards(db, source, active_only=False):
        known.setdefault(standard.work_type_code, standard)
    rows: list[dict[str, Any]] = []
    for work in inputs.work:
        reference = known.get(work.work_type_code)
        name = reference.work_type_name if reference else work.work_type_code
        row: dict[str, Any] = {
            "kind": "fabrication",
            "target_code": work.work_type_code,
            "description": f"제작 · {name} · {work.persons.normalize():f}명 × "
            f"{work.days.normalize():f}일({origin})"[:200],
            "basis_quantity": work.persons * work.days,
            "basis_unit": "md",
            "missing": [],
        }
        rows.append(row)
        if reference is None:
            row["missing"].append(
                f"빠진 입력값: 작업량 기준에 없는 작업 종류({work.work_type_code})"
            )
            continue
        rate = find_rate(db, settings.qte_rate_type_labor, reference.rate_code, source, on)
        if rate is None:
            row["missing"].append(f"빠진 입력값: 임률(17, {reference.rate_code})")
            continue
        row.update(rate_id=rate.id, unit_price=rate.unit_price, price_unit=rate.price_unit)
        per = price_per(rate.price_unit)
        if per == "md":
            amount = row["basis_quantity"] * rate.unit_price
        elif per == "h":
            amount = row["basis_quantity"] * settings.qte_labor_hours_per_day * rate.unit_price
        else:
            row["missing"].append(f"임률 단위({rate.price_unit})가 원/md 또는 원/h가 아닙니다.")
            continue
        row["amount"] = round_amount(settings, amount)
    return rows


OPTION_KIND = {"control_panel": "control_panel", "body_part": "purchase", "option": "option"}
OPTION_LABEL = {"control_panel": "제어반", "body_part": "부속", "option": "추가 옵션"}


def _option_rows(
    db: Session,
    settings: Settings,
    inputs: QuoteInputs,
    source: str,
    category: str,
    body: Decimal | None = None,
) -> list[dict[str, Any]]:
    """고른 옵션·제어반·부속 가운데 이 종류의 줄. 본체의 % 방식은 body가 있어야 계산한다."""
    rows: list[dict[str, Any]] = []
    for option_id, quantity in inputs.selections:
        option = db.get(QuoteOptionPrice, option_id)
        if option is None or option.data_source != source:
            if category == "option":  # 없는 기준은 한 번만(옵션 묶음에서) 알린다
                rows.append(
                    {
                        "kind": "option",
                        "target_code": str(option_id),
                        "description": "옵션·제어반 가격 기준을 찾을 수 없습니다",
                        "missing": [f"빠진 입력값: 옵션·제어반 가격 기준(id {option_id})"],
                    }
                )
            continue
        if option.category != category:
            continue
        row: dict[str, Any] = {
            "kind": OPTION_KIND[category],
            "target_code": option.code,
            "description": f"{OPTION_LABEL[category]} · {option.name}"[:200],
            "unit_price": option.amount,
            "in_total": category != "option",
            "missing": [],
            "notes": [] if option.is_active else ["쓰지 않는 가격 기준입니다(확인 필요)."],
        }
        if option.pricing == "fixed":
            row.update(price_unit="원", basis_quantity=Decimal(1), basis_unit="식")
            row["amount"] = round_amount(settings, option.amount)
        elif option.pricing == "per_unit":
            unit = option.unit or "개"
            row.update(price_unit=f"원/{unit}", basis_quantity=quantity, basis_unit=unit)
            row["amount"] = round_amount(settings, quantity * option.amount)
        else:  # percent_of_body
            row.update(price_unit="%", basis_quantity=body, basis_unit="원(본체)")
            if body is None:
                row["missing"].append("본체 금액이 불완전해 계산하지 않았습니다.")
            else:
                row["amount"] = round_amount(settings, body * option.amount / Decimal(100))
        rows.append(row)
    return rows


def _structured_rows(
    db: Session,
    settings: Settings,
    inputs: QuoteInputs,
    source: str,
    materials: list[dict[str, Any]],
    work: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], Decimal | None]:
    """견적 구조의 줄과 본체 금액.

    본체 = 자재 + 구매품 + 제작(작업 종류별 인원 × 일수 × 임률) + 부속 + 제어반.
    그 뒤에 운반·설치, 관리비, 이윤 줄. 추가 옵션은 맨 뒤에 따로(합계 밖).
    부속·제어반·옵션의 "본체의 %" 방식은 자재 + 구매품 + 제작 금액에 곱한다.
    """
    made = _sum(materials + work)
    parts = _option_rows(db, settings, inputs, source, "body_part", made)
    panels = _option_rows(db, settings, inputs, source, "control_panel", made)
    body = _sum(materials + work + parts + panels)
    transport: dict[str, Any] = {
        "kind": "transport",
        "target_code": "-",
        "description": "운반·설치",
        "missing": [],
    }
    if inputs.transport_amount is None:
        transport["missing"].append("빠진 입력값: 운반·설치 금액(없으면 0을 넣습니다)")
    else:
        transport["amount"] = round_amount(settings, inputs.transport_amount)
    rows = [*materials, *work, *parts, *panels, transport]
    basis = overhead_basis(
        inputs.overhead_base,
        body=body,
        fabrication=_sum(work),
        transport=transport.get("amount"),
    )
    base_label = OVERHEAD_BASES[inputs.overhead_base]
    for kind, label, percent in (
        ("admin", "일반관리비", inputs.admin_percent),
        ("profit", "기업이윤", inputs.profit_percent),
    ):
        if percent == 0:  # 비율 0 = 그 줄이 없는 견적
            continue
        row: dict[str, Any] = {
            "kind": kind,
            "target_code": "-",
            "description": f"{label} · {OVERHEAD_ROUNDINGS[inputs.overhead_rounding]}",
            "unit_price": percent,
            "price_unit": "%",
            "basis_quantity": basis,
            "basis_unit": f"원({base_label})",
            "missing": [],
        }
        if basis is None:
            row["missing"].append(f"곱하는 바탕({base_label})이 불완전해 계산하지 않았습니다.")
        else:
            row["amount"] = round_amount(
                settings, overhead_amount(basis, percent, inputs.overhead_rounding)
            )
        rows.append(row)
    rows += _option_rows(db, settings, inputs, source, "option", made)
    return rows, body


def default_inputs(settings: Settings) -> QuoteInputs:
    return QuoteInputs.defaults(profile_for(settings).overhead_defaults)


def latest_quote(db: Session, bom_id: int) -> RuleQuote | None:
    """그 BOM의 가장 최근 원가 계산."""
    return db.scalars(
        select(RuleQuote).where(RuleQuote.bom_id == bom_id).order_by(RuleQuote.id.desc()).limit(1)
    ).first()


def recalculate(
    db: Session, settings: Settings, bom: GeneratedBom, inputs: QuoteInputs
) -> RuleQuote:
    """저장된 BOM 줄로 원가를 다시 계산해 새 행으로 쌓는다(앞 계산은 그대로 둔다)."""
    on = db.execute(select(local_date(func.now()))).scalar_one()  # 업무 시간대의 오늘
    assert isinstance(on, date)
    rows = db.execute(
        select(GeneratedBomLine, BomTemplateLine, Item)
        .join(BomTemplateLine, BomTemplateLine.id == GeneratedBomLine.template_line_id)
        .join(Item, Item.id == GeneratedBomLine.item_id)
        .where(GeneratedBomLine.bom_id == bom.id)
        .order_by(GeneratedBomLine.line_no)
    ).all()
    lines = [
        _Line(template_line, item, quantity=line.quantity, weight=line.weight_kg)
        for line, template_line, item in rows
    ]
    return _quote(db, settings, bom, lines, on, inputs)


def _quote(
    db: Session,
    settings: Settings,
    bom: GeneratedBom,
    lines: list[_Line],
    on: date,
    inputs: QuoteInputs | None = None,
) -> RuleQuote:
    source = bom.data_source
    structure = cost_structure(settings)
    used_inputs: dict[str, Any] = {}
    if structure == "quote_structure":
        # 견적 구조: 제작비는 공정 표준 공수가 아니라 작업 종류별 인원 × 일수로 계산한다
        inputs = inputs or default_inputs(settings)
        entered = inputs.work is not None
        rows: list[dict[str, Any]] = []
        subtotal: Decimal | None = None
        if lines:
            materials = [
                _material_line(db, settings, line, source, on, structure) for line in lines
            ]
            if not entered:
                inputs = replace(inputs, work=suggest_work(db, settings, bom))
            work = _fabrication_rows(db, settings, inputs, source, on, entered)
            rows, subtotal = _structured_rows(db, settings, inputs, source, materials, work)
        used_inputs = {**inputs.as_json(), "work_source": "entered" if entered else "suggested"}
        return _save_quote(db, settings, bom, on, structure, used_inputs, rows, subtotal)
    materials, work = _direct_rows(db, settings, lines, source, on)
    rows = materials + work
    direct_complete = bool(rows) and all(r.get("amount") is not None for r in rows)
    subtotal = sum((r["amount"] for r in rows), Decimal(0)) if direct_complete else None
    if lines:
        for rate in indirect_rates(db, settings, source, on):
            out: dict[str, Any] = {
                "kind": "indirect",
                "target_code": rate.target_code,
                "description": f"간접비 · {rate.target_name or rate.target_code}"[:200],
                "rate_id": rate.id,
                "unit_price": rate.unit_price,
                "price_unit": rate.price_unit,
                "basis_quantity": subtotal,
                "basis_unit": "원(소계)",
                "missing": [],
            }
            if price_per(rate.price_unit) != "%":
                out["missing"].append(f"간접비율 단위({rate.price_unit})가 %가 아닙니다.")
            elif subtotal is None:
                out["missing"].append("소계가 불완전해 계산하지 않았습니다.")
            else:
                out["amount"] = round_amount(settings, subtotal * rate.unit_price / Decimal(100))
            rows.append(out)
    return _save_quote(db, settings, bom, on, structure, used_inputs, rows, subtotal)


def _save_quote(
    db: Session,
    settings: Settings,
    bom: GeneratedBom,
    on: date,
    structure: str,
    inputs: dict[str, Any],
    rows: list[dict[str, Any]],
    subtotal: Decimal | None,
) -> RuleQuote:
    """합계는 합계에 넣는 줄(in_total)만 더한다. 그 줄 가운데 금액 없는 줄이 있으면 불완전."""
    counted = [r for r in rows if r.get("in_total", True)]
    complete = bool(counted) and all(r.get("amount") is not None for r in counted)
    quote = RuleQuote(
        bom_id=bom.id,
        status="complete" if complete else "incomplete",
        price_date=on,
        structure=structure,
        inputs=inputs,
        subtotal_amount=subtotal,
        total_amount=sum((r["amount"] for r in counted), Decimal(0)) if complete else None,
        settings_snapshot=settings_snapshot(settings),
    )
    db.add(quote)
    db.flush()
    for number, row in enumerate(rows, start=1):
        db.add(
            RuleQuoteLine(
                quote_id=quote.id,
                line_no=number,
                kind=row["kind"],
                target_code=row["target_code"][:100],
                description=row["description"],
                basis_quantity=row.get("basis_quantity"),
                basis_unit=row.get("basis_unit"),
                rate_id=row.get("rate_id"),
                unit_price=row.get("unit_price"),
                price_unit=row.get("price_unit"),
                amount=row.get("amount"),
                in_total=row.get("in_total", True),
                missing=row["missing"],
                notes=row.get("notes", []),
            )
        )
    return quote


def settings_snapshot(settings: Settings) -> dict[str, Any]:
    return {
        "cost_structure": cost_structure(settings),
        "amount_quantum": str(settings.qte_amount_quantum),
        "amount_rounding": settings.qte_amount_rounding,
        "labor_hours_per_day": str(settings.qte_labor_hours_per_day),
        "material_densities": settings.qte_material_densities,
        "formula_constants": settings.qte_formula_constants,
        "outsourced_process_codes": sorted(outsourced_process_codes(settings)),
        # 회사 표준 공정이 있을 때만: 계산에 쓴 양식 공정코드 → 표준 공정 대응표
        **(
            {"process_map": process_map(settings)}
            if profile_for(settings).standard_processes
            else {}
        ),
    }
