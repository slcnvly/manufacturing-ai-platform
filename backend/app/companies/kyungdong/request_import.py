"""자료 요청 표의 줄을 시스템에 넣는다 (HUB-01, QTE-03, QTE-05).

구조와 형식 검증은 request_form.py(같은 폴더). 시트 → 넣는 곳 [가정: 결정 기록 60번]
- ① 견적-도면 짝 → 견적 이력의 도면 연결·최종 판·수주 여부. 열쇠는 견적 파일 이름이다
  (견적 번호는 다른 견적에서 복사된 채 남은 경우가 있어 열쇠로 쓰지 않는다).
  견적 이력에 없는 견적은 새로 만든다. 그때 견적일과 견적 합계(표 ⑤)가 있어야 한다.
- ② 자재 구매 단가 → 단가 기준의 자재 단가(유효 시작일 = 기준 연-월의 1일).
  이름이 품목 코드나 품목 이름과 같으면 그 코드로, 아니면 적힌 이름 그대로 넣는다
  (그 단가는 품목에 이어 주기 전에는 계산에 쓰이지 않는다).
- ③ 제작 작업량 → 작업량 기준에 "쓰지 않음" 상태의 후보 줄로(출처 견적을 남긴다).
  건별 값에서 크기 구간별 기준을 정하는 일은 사람이 작업량 기준 탭에서 한다.
- ④ 옵션·제어반 가격 → 옵션·제어반 가격 기준(정액).
  "지금은 다른 금액"이라고 답한 줄은 쓰지 않음으로 넣는다.
- ⑤ 실제 원가 → 견적 이력의 실제 원가(자재비·외주비·인건비, 합계).
- ⑥ 도면 20개 확인 → 도면 확인표 정답.
줄인 표(3장) [가정: 결정 기록 61번]
- ① 견적과 도면 짝 → 견적 이력(위 ①과 같다. 견적 합계는 숨긴 칸에서 읽는다).
- ② 제작 작업량 기준 → 작업량 기준(설비 종류 × 크기 구간 × 작업 종류).
  보통 값을 적은 줄은 쓰는 기준, 견적서 값만 있는 줄은 쓰지 않음 상태의 후보.
  하루 단가는 단가 기준의 임률(원/md)로 넣는다. 임률 코드는 줄마다 따로다(같은 작업도
  설비 종류·크기 구간마다 단가가 다르다). 기준 연-월 칸이 없으므로 가장 최근 단가와 같으면
  그대로 두고 다르면 오늘부터의 단가로 쌓는다.
  비고에 "lot ○○원"만 있는 작업은 lot 줄(인원 1 × 일수 1 × lot 금액, 견적에서는 늘 추정)
  [가정: 결정 기록].
- ③ 단가 없는 구매품·제어반 → 구매품 단가표(품목 이름이 열쇠, 규격 글자·구매처·비고 함께).
  단가를 비우고 비고만 적은 줄도 넣는다(견적에서 그 품목은 없음으로 남는다).
✎ 칸이 빈 줄(답 없음)은 아무것도 바꾸지 않는다. 답이 있는 칸만 덮어쓴다
(빈 칸으로 기존 값을 지우지 않는다).
미리보기는 같은 반영 코드를 savepoint 안에서 돌린 뒤 되돌려서 만든다
(미리보기와 확정이 다른 길을 타지 않는다).
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.companies.kyungdong.request_form import (
    ALL_SHEET_ORDER,
    ANSWERS,
    COSTS,
    OPTIONS,
    PAIRS,
    RATES,
    SHORT_PAIRS,
    SHORT_PARTS,
    SHORT_WORK,
    WORK,
    RequestRow,
    RequestWorkbook,
    file_seed,
    num_text,
)
from app.config import Settings
from app.models import (
    CadDrawingAnswer,
    Item,
    QuoteHistory,
    QuoteOptionPrice,
    QuotePartPrice,
    QuoteRate,
    QuoteWorkStandard,
)
from app.qte_history_api import match_cad_file, resolve_costs, set_drawings
from app.trace import local_date

REQUEST_CONFIRM_LOCK_KEY = 7_310_004
RATE_BASIS = "자료 요청 표"
DUPLICATE_HISTORY = "같은 견적 파일 이름의 견적 이력이 여러 건이라 어느 건인지 정할 수 없습니다."
HISTORY_NEEDS_SEED = (
    "견적 이력에 없는 견적입니다. 새로 만들려면 견적일과 견적 합계(표 ⑤)가 있어야 합니다."
)
CONFLICT = "다른 자료와 겹쳐 넣지 못했습니다."

Changes = dict[str, dict[str, str | None]]


class RowRejected(Exception):
    """줄 하나를 넣을 수 없다(사용자에게 보여 줄 문구)."""


@dataclass
class Context:
    db: Session
    settings: Settings
    data_source: str
    actor_id: int
    # 미리보기에서는 None(배치가 아직 없다)
    batch_id: int | None = None


@dataclass
class Outcome:
    action: str
    changes: Changes = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


UNCHANGED = "unchanged"


def _decimal(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


def _show(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "예" if value else "아니요"
    if isinstance(value, Decimal):
        return num_text(value)
    return str(value)


def _set(target: Any, name: str, value: Any, label: str, changes: Changes) -> None:
    """값이 다르면 바꾸고 변경 전후를 적는다."""
    before = getattr(target, name)
    if before != value:
        changes[label] = {"before": _show(before), "after": _show(value)}
        setattr(target, name, value)


def attach_seeds(data: RequestWorkbook) -> None:
    """①·③·⑤의 줄에 견적 이력을 새로 만들 때 쓸 값(견적 번호·견적일·견적 합계)을 붙인다.

    같은 견적 파일의 값을 세 시트에서 모은다(견적 합계는 표 ⑤에만 있다).
    """
    seeds: dict[str, dict[str, Any]] = {}
    for name in (COSTS, PAIRS, WORK):
        for row in data.sheets.get(name, []):
            file_name = row.values.get("file_name")
            if not file_name:
                continue
            seed = seeds.setdefault(
                file_name, {"quote_no": None, "quote_date": None, "quote_amount": None}
            )
            for key in seed:
                if seed[key] is None and row.values.get(key) is not None:
                    seed[key] = row.values[key]
    for name in (COSTS, PAIRS, WORK):
        for row in data.sheets.get(name, []):
            if row.values.get("file_name"):
                row.values["seed"] = seeds[row.values["file_name"]]


def _history(ctx: Context, values: dict[str, Any]) -> tuple[QuoteHistory, bool]:
    """견적 파일 이름으로 견적 이력을 찾고, 없으면 만든다. (이력, 새로 만들었는가)"""
    file_name = values["file_name"]
    found = ctx.db.scalars(
        select(QuoteHistory)
        .where(
            QuoteHistory.source_file_name == file_name,
            QuoteHistory.data_source == ctx.data_source,
        )
        .limit(2)
        .with_for_update()
    ).all()
    if len(found) > 1:
        raise RowRejected(DUPLICATE_HISTORY)
    if found:
        return found[0], False
    seed = values.get("seed") or {}
    if seed.get("quote_date") is None or seed.get("quote_amount") is None:
        raise RowRejected(HISTORY_NEEDS_SEED)
    quote_no = seed.get("quote_no")
    taken = quote_no is None or ctx.db.scalar(
        select(QuoteHistory.id).where(QuoteHistory.quote_no == quote_no)
    )
    if taken:
        # 견적 번호가 없거나 다른 견적이 이미 쓰고 있다: 파일 이름에서 만든 대신 번호를 쓴다
        quote_no = file_seed(file_name)
        if ctx.db.scalar(select(QuoteHistory.id).where(QuoteHistory.quote_no == quote_no)):
            raise RowRejected(DUPLICATE_HISTORY)
    history = QuoteHistory(
        quote_no=quote_no,
        quote_date=date.fromisoformat(seed["quote_date"]),
        quote_amount=Decimal(seed["quote_amount"]),
        source_file_name=file_name,
        data_source=ctx.data_source,
        source_batch_id=ctx.batch_id,
    )
    ctx.db.add(history)
    ctx.db.flush()
    return history, True


def _touch(ctx: Context, target: Any) -> None:
    target.updated_at = ctx.db.execute(select(func.now())).scalar_one()


def _result(created: bool, changes: Changes, warnings: list[str] | None = None) -> Outcome:
    action = "insert" if created else ("update" if changes else UNCHANGED)
    return Outcome(action, changes, warnings or [])


def _apply_pairs(ctx: Context, values: dict[str, Any]) -> Outcome:
    history, created = _history(ctx, values)
    changes: Changes = {}
    for name, label in (("is_final", "최종 판"), ("is_ordered", "수주")):
        if values[name] is not None:
            _set(history, name, values[name], label, changes)
    if values["memo"] is not None:
        _set(history, "remarks", values["memo"], "메모", changes)
    if values["drawings"] and set_drawings(ctx.db, history, values["drawings"]):
        changes["이어진 도면"] = {"before": None, "after": f"{len(values['drawings'])}개"}
    if changes and not created:
        _touch(ctx, history)
    ctx.db.flush()
    return _result(created, changes)


def _apply_costs(ctx: Context, values: dict[str, Any]) -> Outcome:
    history, created = _history(ctx, values)
    parts = [_decimal(values[k]) for k in ("material", "outsourcing", "labor")]
    try:
        total = resolve_costs(parts[0], parts[1], parts[2], _decimal(values["total"]))
    except ValueError as exc:
        raise RowRejected(str(exc)) from None
    changes: Changes = {}
    labels = (
        ("actual_material_cost", "자재비", parts[0]),
        ("actual_outsourcing_cost", "외주비", parts[1]),
        ("actual_labor_cost", "인건비", parts[2]),
        ("actual_cost", "실제 원가 합계", total),
    )
    for name, label, value in labels:
        if value is not None:
            _set(history, name, value, label, changes)
    if changes and not created:
        _touch(ctx, history)
    ctx.db.flush()
    return _result(created, changes)


def _apply_rates(ctx: Context, values: dict[str, Any]) -> Outcome:
    name = values["name"]
    codes = ctx.db.scalars(
        select(Item.item_code)
        .where(
            or_(Item.item_code == name, Item.item_name == name),
            Item.data_source == ctx.data_source,
        )
        .limit(2)
    ).all()
    warnings = []
    if len(codes) == 1:
        target_code = codes[0]
    else:
        target_code = name
        warnings.append(
            "품목 코드나 품목 이름과 같지 않아 적힌 이름 그대로 넣습니다. "
            "품목에 이어 주기 전에는 원가 계산에 쓰이지 않습니다."
        )
    unit = values["unit"]
    price_unit = unit if unit.startswith("원/") else f"원/{unit}"
    valid_from = date.fromisoformat(values["month"])
    rate_type = ctx.settings.qte_rate_type_material
    rate = ctx.db.scalars(
        select(QuoteRate)
        .where(
            QuoteRate.rate_type == rate_type,
            QuoteRate.target_code == target_code,
            QuoteRate.valid_from == valid_from,
        )
        .with_for_update()
    ).one_or_none()
    price = Decimal(values["price"])
    if rate is None:
        ctx.db.add(
            QuoteRate(
                rate_type=rate_type,
                target_code=target_code,
                target_name=name,
                unit_price=price,
                price_unit=price_unit,
                valid_from=valid_from,
                basis=RATE_BASIS,
                data_source=ctx.data_source,
                source_batch_id=ctx.batch_id,
            )
        )
        ctx.db.flush()
        return _result(True, {}, warnings)
    if rate.data_source != ctx.data_source:
        raise RowRejected("출처 등급이 다른 기존 단가와 열쇠가 같습니다.")
    changes: Changes = {}
    _set(rate, "unit_price", price, "단가", changes)
    _set(rate, "price_unit", price_unit, "단위", changes)
    if changes:
        _touch(ctx, rate)
    ctx.db.flush()
    return _result(False, changes, warnings)


def _apply_work(ctx: Context, values: dict[str, Any]) -> Outcome:
    history, created = _history(ctx, values)
    changes: Changes = {}
    added = 0
    warnings = []
    for item in values["work"]:
        persons, days = Decimal(item["persons"]), Decimal(item["days"])
        row = ctx.db.scalars(
            select(QuoteWorkStandard)
            .where(
                QuoteWorkStandard.source_quote_history_id == history.id,
                QuoteWorkStandard.work_type_code == item["code"],
            )
            .with_for_update()
        ).first()
        if row is not None:
            _set(row, "persons", persons, f"{item['name']} 인원", changes)
            _set(row, "days", days, f"{item['name']} 일수", changes)
            continue
        rate_code = ctx.db.scalar(
            select(QuoteWorkStandard.rate_code)
            .where(
                QuoteWorkStandard.work_type_code == item["code"],
                QuoteWorkStandard.data_source == ctx.data_source,
            )
            .order_by(QuoteWorkStandard.id)
            .limit(1)
        )
        if rate_code is None:
            rate_code = item["code"]
            warnings.append(
                f"{item['name']}: 1인 1일 단가의 코드를 모릅니다. 작업량 기준 탭에서 이어 주세요."
            )
        ctx.db.add(
            QuoteWorkStandard(
                work_type_code=item["code"],
                work_type_name=item["name"],
                persons=persons,
                days=days,
                rate_code=rate_code,
                source_quote_history_id=history.id,
                is_active=False,
                data_source=ctx.data_source,
                created_by=ctx.actor_id,
            )
        )
        added += 1
    if added:
        changes["작업량 기준 후보"] = {"before": None, "after": f"{added}줄(쓰지 않음 상태)"}
    ctx.db.flush()
    return _result(created, changes, warnings)


def option_code(values: dict[str, Any]) -> str:
    key = "|".join(str(values.get(k) or "") for k in ("category", "name", "file_name"))
    return "REQ-" + hashlib.sha256(key.encode()).hexdigest()[:12]


def _apply_options(ctx: Context, values: dict[str, Any]) -> Outcome:
    code = option_code(values)
    active = values["same_amount"] is not False
    warnings = []
    if not active:
        warnings.append(
            "지금은 다른 금액이라고 답한 줄입니다. 쓰지 않음으로 넣습니다. "
            "새 금액은 옵션·제어반 가격 탭에서 넣어 주세요."
        )
    option = ctx.db.scalars(
        select(QuoteOptionPrice).where(QuoteOptionPrice.code == code).with_for_update()
    ).one_or_none()
    if option is None:
        ctx.db.add(
            QuoteOptionPrice(
                code=code,
                name=values["name"],
                category=values["category"],
                pricing="fixed",
                amount=Decimal(values["amount"]),
                condition=values["basis"],
                is_active=active,
                data_source=ctx.data_source,
                created_by=ctx.actor_id,
            )
        )
        ctx.db.flush()
        return _result(True, {}, warnings)
    if option.data_source != ctx.data_source:
        raise RowRejected("출처 등급이 다른 기존 가격 기준과 코드가 같습니다.")
    changes: Changes = {}
    if values["basis"] is not None:
        _set(option, "condition", values["basis"], "정하는 기준", changes)
    if values["same_amount"] is not None:
        _set(option, "is_active", active, "사용", changes)
    if changes:
        option.updated_by = ctx.actor_id
        _touch(ctx, option)
    ctx.db.flush()
    return _result(False, changes, warnings)


def _apply_answers(ctx: Context, values: dict[str, Any]) -> Outcome:
    answer = ctx.db.scalars(
        select(CadDrawingAnswer)
        .where(
            CadDrawingAnswer.drawing_file == values["drawing_file"],
            CadDrawingAnswer.feature_label == values["feature_label"],
        )
        .with_for_update()
    ).one_or_none()
    fields = {
        "correct_side": values["side"],
        "correct_value": values["correct_value"],
        "memo": values["memo"],
        "rule_value": values["rule_value"],
        "vision_value": values["vision_value"],
    }
    if answer is None:
        ctx.db.add(
            CadDrawingAnswer(
                drawing_file=values["drawing_file"],
                feature_label=values["feature_label"],
                cad_file_id=match_cad_file(ctx.db, values["drawing_file"], ctx.data_source),
                data_source=ctx.data_source,
                source_batch_id=ctx.batch_id,
                **fields,
            )
        )
        ctx.db.flush()
        return _result(True, {})
    if answer.data_source != ctx.data_source:
        raise RowRejected("출처 등급이 다른 기존 정답과 열쇠가 같습니다.")
    changes: Changes = {}
    labels = {"correct_side": "맞는 쪽", "correct_value": "맞는 값", "memo": "메모"}
    for name, label in labels.items():
        _set(answer, name, fields[name], label, changes)
    if changes:
        _touch(ctx, answer)
    ctx.db.flush()
    return _result(False, changes)


def _set_rate(
    ctx: Context,
    rate_type: str,
    target_code: str,
    target_name: str,
    price: Decimal,
    price_unit: str,
    remarks: str | None,
    changes: Changes,
    label: str,
) -> None:
    """줄인 표의 단가(기준 연-월 칸이 없다).

    가장 최근 단가와 같으면 그대로 두고, 다르면 오늘부터의 단가로 쌓는다(오늘 것이 있으면 고친다).
    """
    latest = ctx.db.scalars(
        select(QuoteRate)
        .where(
            QuoteRate.rate_type == rate_type,
            QuoteRate.target_code == target_code,
            QuoteRate.data_source == ctx.data_source,
        )
        .order_by(QuoteRate.valid_from.desc(), QuoteRate.id.desc())
        .limit(1)
        .with_for_update()
    ).first()
    if latest is not None and latest.unit_price == price and latest.price_unit == price_unit:
        if remarks is not None and latest.remarks != remarks:
            _set(latest, "remarks", remarks, f"{label} 메모", changes)
            _touch(ctx, latest)
        return
    today = ctx.db.execute(select(local_date(func.now()))).scalar_one()
    before = None if latest is None else _show(latest.unit_price)
    if latest is not None and latest.valid_from == today:
        latest.unit_price, latest.price_unit, latest.remarks = price, price_unit, remarks
        _touch(ctx, latest)
    else:
        ctx.db.add(
            QuoteRate(
                rate_type=rate_type,
                target_code=target_code,
                target_name=target_name,
                unit_price=price,
                price_unit=price_unit,
                valid_from=today,
                basis=RATE_BASIS,
                remarks=remarks,
                data_source=ctx.data_source,
                source_batch_id=ctx.batch_id,
            )
        )
    changes[label] = {"before": before, "after": _show(price)}


def standard_rate_code(values: dict[str, Any]) -> str:
    """작업량 기준 한 줄의 임률 대상 코드. 같은 작업이라도 설비 종류·크기 구간마다 하루 단가가 달라
    줄마다 따로 둔다(작업 코드 + 설비 종류·크기 구간·방식의 해시)."""
    key = "|".join(
        str(values.get(name) or "")
        for name in ("work_code", "family", "size_min", "size_max", "pricing")
    )
    return f"{values['work_code']}-{hashlib.sha256(key.encode()).hexdigest()[:8].upper()}"


def _apply_short_work(ctx: Context, values: dict[str, Any]) -> Outcome:
    """설비 종류 × 크기 구간 × 작업 종류 한 줄 → 작업량 기준 한 줄(하루 단가는 그 줄의 임률로).

    lot 줄(금액만 정해진 작업)은 인원 1 × 일수 1 × lot 금액으로 넣는다(견적에서는 늘 추정).
    """
    code = values["work_code"]
    pricing = values.get("pricing") or "md"
    rate_code = standard_rate_code(values)
    size_min, size_max = _decimal(values["size_min"]), _decimal(values["size_max"])
    query = select(QuoteWorkStandard).where(
        QuoteWorkStandard.data_source == ctx.data_source,
        QuoteWorkStandard.work_type_code == code,
        QuoteWorkStandard.product_family == values["family"],
        QuoteWorkStandard.source_quote_history_id.is_(None),
        QuoteWorkStandard.size_min.is_(None)
        if size_min is None
        else QuoteWorkStandard.size_min == size_min,
        QuoteWorkStandard.size_max.is_(None)
        if size_max is None
        else QuoteWorkStandard.size_max == size_max,
    )
    row = ctx.db.scalars(query.order_by(QuoteWorkStandard.id).limit(1).with_for_update()).first()
    changes: Changes = {}
    warnings = []
    if values["rate"] is not None:
        _set_rate(
            ctx,
            ctx.settings.qte_rate_type_labor,
            rate_code,
            f"{values['work_name']} ({values['family']} · {values['size'] or '크기 모름'})"[:200],
            Decimal(values["rate"]),
            # 하루 단가는 원/md(1인 1일)로 둔다. 견적·원가 계산이 md와 h만 읽는다
            "원/lot" if pricing == "lot" else "원/md",
            values.get("memo"),
            changes,
            "lot 금액" if pricing == "lot" else "하루 단가",
        )
    else:
        warnings.append(
            "하루 단가가 없습니다. 이 작업의 제작비는 단가를 넣기 전에는 계산되지 않습니다."
        )
    if pricing == "lot":
        warnings.append(
            "금액만 적힌 작업(lot)입니다. "
            "견적에서는 인원 1 × 일수 1 × lot 금액의 추정으로 보입니다."
        )
    if not values["confirmed"]:
        warnings.append(
            "견적서 값만 있는 줄입니다. 쓰지 않음 상태의 후보로 넣습니다"
            "(보통 값을 적으면 바로 쓰는 기준이 됩니다)."
        )
    persons, days = Decimal(values["persons"]), Decimal(values["days"])
    if row is None:
        ctx.db.add(
            QuoteWorkStandard(
                work_type_code=code,
                work_type_name=values["work_name"],
                product_family=values["family"],
                size_min=size_min,
                size_max=size_max,
                persons=persons,
                days=days,
                rate_code=rate_code,
                pricing=pricing,
                memo=values.get("memo"),
                is_active=values["confirmed"],
                data_source=ctx.data_source,
                created_by=ctx.actor_id,
            )
        )
        ctx.db.flush()
        return _result(True, {}, warnings)
    before = dict(changes)
    _set(row, "persons", persons, "인원", changes)
    _set(row, "days", days, "일수", changes)
    _set(row, "pricing", pricing, "방식", changes)
    _set(row, "rate_code", rate_code, "임률 코드", changes)
    if values.get("memo") is not None:
        _set(row, "memo", values["memo"], "비고", changes)
    # 보통 값을 받은 줄은 쓰는 기준으로 올린다. 이미 쓰고 있는 기준을 후보로 내리지는 않는다
    if values["confirmed"]:
        _set(row, "is_active", True, "사용", changes)
    if changes != before:
        row.updated_by = ctx.actor_id
        _touch(ctx, row)
    ctx.db.flush()
    return _result(False, changes, warnings)


def _apply_short_parts(ctx: Context, values: dict[str, Any]) -> Outcome:
    """단가가 없던 구매품·제어반 한 줄 → 구매품 단가표 한 줄(품목 이름이 열쇠).

    견적은 도면 BOM의 구매품 줄 이름에 이 줄의 글자(품목 이름 조각·규격 글자)가 들어 있으면
    대표 단가를 추정으로 채우고 비고를 이유로 보인다. 단가가 빈 줄은 그 품목을 없음으로 남긴다.
    """
    name = values["name"]
    price = _decimal(values["price"])
    texts = list(values.get("match_texts") or [])
    warnings = []
    if price is None:
        warnings.append("단가가 비어 있습니다. 견적에서 이 품목은 없음(빨간 칸)으로 남습니다.")
    row = ctx.db.scalars(
        select(QuotePartPrice)
        .where(QuotePartPrice.name == name, QuotePartPrice.data_source == ctx.data_source)
        .with_for_update()
    ).first()
    if row is None:
        ctx.db.add(
            QuotePartPrice(
                name=name,
                match_texts=texts,
                unit_price=price,
                price_unit="원/개",
                vendor=values.get("vendor"),
                memo=values.get("memo"),
                data_source=ctx.data_source,
                source_batch_id=ctx.batch_id,
            )
        )
        ctx.db.flush()
        return _result(True, {}, warnings)
    changes: Changes = {}
    # 빈 칸으로 있던 단가를 지우지 않는다(답이 있는 칸만 덮어쓴다)
    if price is not None:
        _set(row, "unit_price", price, "단가", changes)
    if texts:
        _set(row, "match_texts", texts, "규격 글자", changes)
    for key, label in (("vendor", "구매처"), ("memo", "비고")):
        if values.get(key) is not None:
            _set(row, key, values[key], label, changes)
    if changes:
        row.source_batch_id = ctx.batch_id
        _touch(ctx, row)
    ctx.db.flush()
    return _result(False, changes, warnings)


_APPLY: dict[str, Callable[[Context, dict[str, Any]], Outcome]] = {
    SHORT_PAIRS: _apply_pairs,
    SHORT_WORK: _apply_short_work,
    SHORT_PARTS: _apply_short_parts,
    PAIRS: _apply_pairs,
    RATES: _apply_rates,
    WORK: _apply_work,
    OPTIONS: _apply_options,
    COSTS: _apply_costs,
    ANSWERS: _apply_answers,
}


def apply_row(ctx: Context, sheet: str, values: dict[str, Any]) -> Outcome:
    """줄 하나를 넣는다. 답이 없는 줄은 아무것도 하지 않는다. 넣을 수 없으면 RowRejected.

    줄마다 savepoint를 쓴다: 실패한 줄이 앞의 줄을 망가뜨리지 않는다.
    """
    if not values.get("answered"):
        return Outcome(UNCHANGED)
    savepoint = ctx.db.begin_nested()
    try:
        outcome = _APPLY[sheet](ctx, values)
        savepoint.commit()
    except RowRejected:
        savepoint.rollback()
        raise
    except IntegrityError:
        savepoint.rollback()
        raise RowRejected(CONFLICT) from None
    return outcome


def preview(ctx: Context, data: RequestWorkbook) -> None:
    """형식 검증을 통과한 줄을 넣어 보고(되돌린다) 줄마다 action·changes·오류·경고를 채운다."""
    outer = ctx.db.begin_nested()
    try:
        for name in ALL_SHEET_ORDER:
            for row in data.sheets.get(name, []):
                if row.errors:
                    continue
                _preview_row(ctx, name, row)
    finally:
        outer.rollback()
        ctx.db.expire_all()


def _preview_row(ctx: Context, sheet: str, row: RequestRow) -> None:
    try:
        outcome = apply_row(ctx, sheet, row.values)
    except RowRejected as exc:
        row.error(None, str(exc))
        return
    row.action = outcome.action
    row.changes = outcome.changes or None
    for message in outcome.warnings:
        row.warn(None, message)
