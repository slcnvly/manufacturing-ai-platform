"""견적 구조 원가의 줄 계산(이 회사 전용, QTE-03).

합계 = 본체 + 운반·설치 + 관리비 + 이윤 (추가 옵션은 합계 밖).
본체 = 자재 + 구매품 + 제작(작업 종류별 인원 × 일수 × 임률) + 부속 + 제어반.
공통 원가 계산(app/qte_bom.py)이 회사 프로필의 cost_structure_module로 이 모듈을 읽어 부른다
(app.qte_bom.structure_kit). 공통 쪽은 줄을 저장하고 합계를 내는 일만 한다.
"""

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.company import OVERHEAD_BASES, OVERHEAD_ROUNDINGS, drawing_spec
from app.config import Settings
from app.models import (
    BomTemplate,
    GeneratedBom,
    ProductModel,
    QuoteOptionPrice,
    QuoteWorkStandard,
)
from app.qte_bom import (
    STRUCTURE_QUOTE,
    Line,
    default_inputs,
    find_rate,
    material_line,
    price_per,
    round_amount,
    sum_amounts,
)
from app.qte_cost import QuoteInputs, WorkInput, overhead_amount, overhead_basis

BAD_SELECTION = "고른 옵션·제어반 가운데 없거나 쓰지 않는 것, 또는 두 번 고른 것이 있습니다."

# 견적서의 금액 구성: (코드, 이름, 원가 줄 종류, 본체 안의 항목인가)
BREAKDOWN_SECTIONS: tuple[tuple[str, str, str, bool], ...] = (
    ("material", "원재료비", "material", True),
    ("purchase", "구매품·부속", "purchase", True),
    ("fabrication", "제작비", "fabrication", True),
    ("control_panel", "제어반", "control_panel", True),
    ("transport", "운반·설치", "transport", False),
    ("admin", "일반관리비", "admin", False),
    ("profit", "기업이윤", "profit", False),
)

# 원가 줄 종류의 이름(이 구조에서만 나오는 종류)
KIND_NAMES: dict[str, str] = {
    "purchase": "구매품·부속",
    "fabrication": "제작(작업)",
    "control_panel": "제어반",
    "transport": "운반·설치",
    "admin": "일반관리비",
    "profit": "기업이윤",
    "option": "추가 옵션(합계 밖)",
}


def work_standards(
    db: Session, source: str, *, active_only: bool = True
) -> list[QuoteWorkStandard]:
    query = select(QuoteWorkStandard).where(QuoteWorkStandard.data_source == source)
    if active_only:
        query = query.where(QuoteWorkStandard.is_active)
    return list(db.scalars(query.order_by(QuoteWorkStandard.sort_order, QuoteWorkStandard.id)))


@dataclass(frozen=True)
class WorkMatch:
    """작업 종류 하나에 고른 작업량 기준 줄과, 그 줄이 이 도면의 크기에 맞는 값인가.

    sized: 크기 구간이 있는 줄이 도면의 크기(용량)에 맞았다. False면 크기를 모르거나 그 크기의
    줄이 없어 구간 없는 줄("크기 모름")을 쓴 것이다.
    """

    standard: QuoteWorkStandard
    sized: bool
    size: Decimal | None


def bom_family_and_size(
    db: Session, settings: Settings, bom: GeneratedBom
) -> tuple[str | None, Decimal | None]:
    """제품 종류 = 표준 BOM의 모델 제품군, 크기 = 회사 도면 정의가 정한 크기 값(용량 L)."""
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
    return family, (Decimal(size_text) if size_text else None)


def match_work(db: Session, settings: Settings, bom: GeneratedBom) -> list[WorkMatch]:
    """작업량 기준에서 이 BOM에 맞는 줄(작업 종류마다 하나, 기준의 순서대로).

    제품 종류가 적힌 줄이 안 적힌 줄보다, 크기 구간이 있는 줄이 없는 줄보다 먼저다.
    크기를 모르면 구간이 없는 줄만 맞는다. 쓰지 않음(후보) 줄은 보지 않는다.
    """
    family, size = bom_family_and_size(db, settings, bom)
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
    return [WorkMatch(row, rank[1], size) for rank, row in best.values()]


def suggest_work(db: Session, settings: Settings, bom: GeneratedBom) -> tuple[WorkInput, ...]:
    """작업량 기준에서 이 BOM에 맞는 제안값(작업 종류마다 한 줄). 고르는 규칙은 match_work."""
    return tuple(
        WorkInput(m.standard.work_type_code, m.standard.persons, m.standard.days)
        for m in match_work(db, settings, bom)
    )


def _standard_for(
    db: Session, settings: Settings, bom: GeneratedBom | None, source: str
) -> dict[str, QuoteWorkStandard]:
    """작업 종류 → 이 BOM에 맞는 기준 줄(맞는 줄이 없으면 그 작업 종류의 첫 줄).

    임률 코드가 줄마다 다를 수 있어(회사 기준표는 설비 종류·크기 구간마다 하루 단가가 다르다)
    이 BOM의 제품 종류·크기에 맞는 줄의 임률을 쓴다.
    """
    known: dict[str, QuoteWorkStandard] = {}
    if bom is not None:
        for found in match_work(db, settings, bom):
            known[found.standard.work_type_code] = found.standard
    for standard in work_standards(db, source, active_only=False):
        known.setdefault(standard.work_type_code, standard)
    return known


def _fabrication_rows(
    db: Session,
    settings: Settings,
    inputs: QuoteInputs,
    source: str,
    on: date,
    entered: bool,
    bom: GeneratedBom | None = None,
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
    known = _standard_for(db, settings, bom, source)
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
        # 원/lot = 금액만 정해진 작업(인원 1 × 일수 1 × 그 금액), 원/일 = 원/md(옛 가져오기)
        if per in ("md", "일", "lot"):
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
    made = sum_amounts(materials + work)
    parts = _option_rows(db, settings, inputs, source, "body_part", made)
    panels = _option_rows(db, settings, inputs, source, "control_panel", made)
    body = sum_amounts(materials + work + parts + panels)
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
        fabrication=sum_amounts(work),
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


def quote_rows(
    db: Session,
    settings: Settings,
    bom: GeneratedBom,
    lines: list[Line],
    on: date,
    inputs: QuoteInputs | None,
) -> tuple[list[dict[str, Any]], Decimal | None, dict[str, Any]]:
    """견적 구조 원가의 줄, 본체 금액(소계), 계산에 쓴 입력값.

    제작비는 공정 표준 공수가 아니라 작업 종류별 인원 × 일수로 계산한다.
    """
    source = bom.data_source
    inputs = inputs or default_inputs(settings)
    entered = inputs.work is not None
    rows: list[dict[str, Any]] = []
    subtotal: Decimal | None = None
    if lines:
        materials = [
            material_line(db, settings, line, source, on, STRUCTURE_QUOTE) for line in lines
        ]
        if not entered:
            inputs = replace(inputs, work=suggest_work(db, settings, bom))
        work = _fabrication_rows(db, settings, inputs, source, on, entered, bom)
        rows, subtotal = _structured_rows(db, settings, inputs, source, materials, work)
    used_inputs = {**inputs.as_json(), "work_source": "entered" if entered else "suggested"}
    return rows, subtotal, used_inputs
