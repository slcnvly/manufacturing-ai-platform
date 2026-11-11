"""기초데이터 양식 업로드의 검증·확정 업무 로직 (HUB-01, KD-1). 라우터는 app/hub_baseline.py.

- 미리보기: 시트별 형식 검증 → 파일 안 키 중복 → 참조(같은 파일의 정상 행 ∪ DB 확정 행)
  → DB와 비교해
  신규·변경·동일 판정. 오류(확정 불가)와 경고(확정 가능)를 나눈다.
- 확정: 시트 단위. 요청한 시트를 확정 순서(SHEET_ORDER)대로 한 transaction에서 처리한다.
  각 시트는 DB 기준으로 참조를 다시 검사(참조 행 FOR SHARE)한 뒤 저장한다.
  오류 행 제외 확정은 reference 환경 배치에만 허용하고, 제외한 행은 사유(오류)와 함께 남긴다.
  기존 행과 키가 같으면 바뀐 값만 갱신하고 변경 전후를 업로드 행에 기록한다.
- 위치(04) ↔ 공정(08)은 두 단계: 위치는 공정 연결 없이 먼저 넣고, 공정 확정 후 연결한다.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.baseline_form import (
    BOM_LINES,
    BOM_TEMPLATES,
    CODE_LIST_SHEET,
    DRAWINGS,
    LOCATIONS,
    MATERIALS,
    MODELS,
    PARTNERS,
    PROCESSES,
    QUOTE_RATES,
    QUOTES,
    SHEET_BY_NAME,
    SHEET_ORDER,
    SHEETS,
    FormColumn,
    FormRow,
    SheetSpec,
    WorkbookData,
    key_of,
    validate_form_row,
)
from app.models import (
    BaselineImportBatch,
    BaselineImportRow,
    BaselineImportSheet,
    BomTemplate,
    BomTemplateLine,
    CodeValue,
    Customer,
    Drawing,
    DrawingOrderLink,
    DrawingRevision,
    Item,
    Location,
    Process,
    ProductModel,
    QuoteHistory,
    QuoteRate,
)

# 양식 확정을 직렬화하는 advisory lock 번호(이 용도 전용 고정값)
BASELINE_CONFIRM_LOCK_KEY = 7_310_003

Key = tuple[Any, ...]

# 외래키로 저장하는 코드 필드: 필드 → (모델 속성, 참조 대상 시트)
FK_FIELDS: dict[str, dict[str, tuple[str, str]]] = {
    PROCESSES: {"work_center_code": ("work_center_id", LOCATIONS)},
    MATERIALS: {
        "primary_supplier_code": ("primary_supplier_id", PARTNERS),
        "default_location_code": ("default_location_id", LOCATIONS),
    },
    BOM_TEMPLATES: {"model_code": ("model_id", MODELS)},
    BOM_LINES: {
        "material_code": ("item_id", MATERIALS),
        "main_process_code": ("main_process_id", PROCESSES),
    },
    DRAWINGS: {"model_code": ("model_id", MODELS)},
    QUOTES: {"customer_code": ("customer_id", PARTNERS), "model_code": ("model_id", MODELS)},
}
# 키에서 오는 필드(모델 속성이 아님)
KEY_ONLY_FIELDS: dict[str, frozenset[str]] = {
    BOM_LINES: frozenset({"template_code", "version"}),
    DRAWINGS: frozenset({"drawing_no", "revision", "order_no"}),
}

OVERLAP_WARNING = (
    "같은 단가 유형·대상의 유효 기간이 다른 행과 겹칩니다. "
    "기준일 단가는 시작일이 가장 늦은 행을 씁니다 [가정]."
)
SOURCE_MISMATCH = "출처 등급이 다른 기존 행과 키가 같습니다."


# ---------------------------------------------------------------- 값 변환·비교


def _column(spec: SheetSpec, field_name: str) -> FormColumn:
    for column in spec.columns:
        if column.field == field_name:
            return column
    raise KeyError(field_name)


def _to_python(column: FormColumn, value: Any) -> Any:
    if value is None:
        return None
    if column.kind == "decimal":
        return Decimal(str(value))
    if column.kind == "date":
        return date.fromisoformat(str(value))
    if column.kind == "int":
        return int(value)
    if column.kind == "yn":
        return bool(value)
    return str(value)


def _norm(column: FormColumn, value: Any) -> str | None:
    """비교·표시용 문자열. 같은 값이면 같은 문자열이 되게 한다(6과 6.0 등)."""
    if value is None:
        return None
    if column.kind == "decimal":
        return f"{Decimal(str(value)).normalize():f}"
    if column.kind == "date":
        return value.isoformat() if isinstance(value, date) else str(value)
    if column.kind == "yn":
        return "Y" if value else "N"
    return str(value)


# ---------------------------------------------------------------- DB 참조 키


@dataclass
class Maps:
    """참조 대상 시트별 DB 확정 키 → id (출처 등급이 같은 행만)."""

    ids: dict[str, dict[Key, int]] = field(default_factory=dict)

    def codes(self, sheet: str) -> dict[int, Key]:
        return {v: k for k, v in self.ids.get(sheet, {}).items()}


def _lock(stmt: Any, lock: bool) -> Any:
    return stmt.with_for_update(read=True) if lock else stmt


def build_maps(db: Session, data_source: str, *, lock: bool) -> Maps:
    """참조 대상 키를 읽는다. lock=True(확정 시)이면 FOR SHARE로 잠가 확정 중 변경을 막는다."""

    def rows(stmt: Any) -> list[Any]:
        return list(db.execute(_lock(stmt, lock).execution_options(populate_existing=True)))

    maps = Maps()
    maps.ids[PARTNERS] = {
        (code,): id_
        for id_, code in rows(
            select(Customer.id, Customer.customer_code).where(
                Customer.data_source == data_source, Customer.is_active.is_(True)
            )
        )
    }
    maps.ids[LOCATIONS] = {
        (code,): id_
        for id_, code in rows(
            select(Location.id, Location.location_code).where(Location.data_source == data_source)
        )
    }
    maps.ids[PROCESSES] = {
        (code,): id_
        for id_, code in rows(
            select(Process.id, Process.process_code).where(Process.data_source == data_source)
        )
    }
    maps.ids[MATERIALS] = {
        (code,): id_
        for id_, code in rows(
            select(Item.id, Item.item_code).where(
                Item.data_source == data_source, Item.is_active.is_(True)
            )
        )
    }
    maps.ids[MODELS] = {
        (code,): id_
        for id_, code in rows(
            select(ProductModel.id, ProductModel.model_code).where(
                ProductModel.data_source == data_source
            )
        )
    }
    maps.ids[BOM_TEMPLATES] = {
        (code, version): id_
        for id_, code, version in rows(
            select(BomTemplate.id, BomTemplate.template_code, BomTemplate.version).where(
                BomTemplate.data_source == data_source
            )
        )
    }
    maps.ids[DRAWINGS] = {
        (code,): id_
        for id_, code in rows(
            select(Drawing.id, Drawing.drawing_no).where(Drawing.data_source == data_source)
        )
    }
    return maps


def db_code_lists(db: Session, data_source: str) -> dict[str, list[str]]:
    lists: dict[str, list[str]] = defaultdict(list)
    for group, value in db.execute(
        select(CodeValue.group_name, CodeValue.value)
        .where(CodeValue.data_source == data_source, CodeValue.is_active.is_(True))
        .order_by(CodeValue.group_name, CodeValue.sort_order)
    ):
        lists[group].append(value)
    return dict(lists)


# ---------------------------------------------------------------- 기존 행 읽기·비교


def _existing(db: Session, sheet: str, keys: set[Key]) -> dict[Key, Any]:
    """키 → 기존 ORM 객체(20 시트는 (Revision 또는 None, 링크 존재 여부))."""
    if not keys:
        return {}
    first = {k[0] for k in keys}
    if sheet == PARTNERS:
        return {
            (c.customer_code,): c
            for c in db.scalars(select(Customer).where(Customer.customer_code.in_(first)))
        }
    if sheet == LOCATIONS:
        return {
            (o.location_code,): o
            for o in db.scalars(select(Location).where(Location.location_code.in_(first)))
        }
    if sheet == PROCESSES:
        return {
            (o.process_code,): o
            for o in db.scalars(select(Process).where(Process.process_code.in_(first)))
        }
    if sheet == MATERIALS:
        return {
            (o.item_code,): o for o in db.scalars(select(Item).where(Item.item_code.in_(first)))
        }
    if sheet == MODELS:
        return {
            (o.model_code,): o
            for o in db.scalars(select(ProductModel).where(ProductModel.model_code.in_(first)))
        }
    if sheet == BOM_TEMPLATES:
        return {
            (o.template_code, o.version): o
            for o in db.scalars(select(BomTemplate).where(BomTemplate.template_code.in_(first)))
        }
    if sheet == BOM_LINES:
        found: dict[Key, Any] = {}
        for line, template_code, version, item_code in db.execute(
            select(BomTemplateLine, BomTemplate.template_code, BomTemplate.version, Item.item_code)
            .join(BomTemplate, BomTemplate.id == BomTemplateLine.template_id)
            .join(Item, Item.id == BomTemplateLine.item_id)
            .where(BomTemplate.template_code.in_(first))
        ):
            found[(template_code, version, line.part, item_code)] = line
        return found
    if sheet == QUOTE_RATES:
        return {
            (o.rate_type, o.target_code, o.valid_from.isoformat()): o
            for o in db.scalars(select(QuoteRate).where(QuoteRate.rate_type.in_(first)))
        }
    if sheet == DRAWINGS:
        revisions: dict[tuple[str, str], DrawingRevision] = {}
        for revision, drawing_no in db.execute(
            select(DrawingRevision, Drawing.drawing_no)
            .join(Drawing, Drawing.id == DrawingRevision.drawing_id)
            .where(Drawing.drawing_no.in_(first))
        ):
            revisions[(drawing_no, revision.revision)] = revision
        links = {
            (rev_id, order_no)
            for rev_id, order_no in db.execute(
                select(DrawingOrderLink.revision_id, DrawingOrderLink.order_no).where(
                    DrawingOrderLink.revision_id.in_([r.id for r in revisions.values()])
                )
            )
        }
        result: dict[Key, Any] = {}
        for key in keys:
            revision_obj = revisions.get((key[0], key[1]))
            if revision_obj is not None:
                result[key] = (revision_obj, key[2] == "" or (revision_obj.id, key[2]) in links)
        return result
    if sheet == QUOTES:
        return {
            (o.quote_no,): o
            for o in db.scalars(select(QuoteHistory).where(QuoteHistory.quote_no.in_(first)))
        }
    raise KeyError(sheet)


def _current(spec: SheetSpec, key: Key, existing: Any, maps: Maps) -> dict[str, str | None]:
    """기존 행의 값을 양식 필드 이름으로(비교용 문자열)."""
    obj = existing
    link_exists = True
    if spec.name == DRAWINGS:
        obj, link_exists = existing
    fks = FK_FIELDS.get(spec.name, {})
    key_fields = dict(zip(spec.key, key, strict=True))
    current: dict[str, str | None] = {}
    for column in spec.read_columns:
        name = column.field
        assert name is not None
        if name in KEY_ONLY_FIELDS.get(spec.name, frozenset()):
            value: Any = key_fields.get(name)
            if spec.name == DRAWINGS and name == "order_no":
                value = (value or None) if link_exists else None
        elif name in fks:
            attr, target = fks[name]
            target_id = getattr(obj, attr)
            code = maps.codes(target).get(target_id) if target_id is not None else None
            value = code[0] if code else None
        else:
            value = getattr(obj, name)
        current[name] = _norm(column, value)
    return current


def _diff(
    spec: SheetSpec, values: dict[str, Any], current: dict[str, str | None]
) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    for column in spec.read_columns:
        assert column.field is not None
        after = _norm(column, values.get(column.field))
        before = current.get(column.field)
        if after != before:
            changes[column.header] = {"before": before, "after": after}
    return changes


# ---------------------------------------------------------------- 미리보기 검증


@dataclass
class SheetResult:
    name: str
    rows: list[FormRow]


def _ref_key(values: dict[str, Any], fields: tuple[str, ...]) -> Key | None:
    if any(values.get(f) is None for f in fields):
        return None
    return tuple(values[f] for f in fields)


def _ref_message(target: str, key: Key, soft: bool, sheet: str) -> str:
    code = " / ".join(str(k) for k in key)
    message = f"{target} 시트(정상 행)나 DB에 없는 코드입니다: {code}"
    if soft and sheet == LOCATIONS:
        message += " (공정 확정 후 연결합니다)"
    return message


def _check_refs(
    spec: SheetSpec, rows: Iterable[FormRow], available: Callable[[str], set[Key]]
) -> None:
    for ref in spec.refs:
        keys = available(ref.target)
        for row in rows:
            key = _ref_key(row.values, ref.fields)
            if key is None or key in keys:
                continue
            message = _ref_message(ref.target, key, ref.soft, spec.name)
            if ref.soft:
                row.warn(ref.header, message)
            else:
                row.error(ref.header, message)


def _duplicate_keys(spec: SheetSpec, rows: list[FormRow]) -> None:
    by_key: dict[Key, list[FormRow]] = defaultdict(list)
    for row in rows:
        key = key_of(spec, row.values)
        if key is not None:
            by_key[key].append(row)
    headers = ", ".join(spec.header_of(f) for f in spec.key)
    for duplicated in (g for g in by_key.values() if len(g) > 1):
        numbers = ", ".join(str(r.row_number) for r in duplicated)
        for row in duplicated:
            row.error(None, f"파일 안에서 키({headers})가 겹칩니다(엑셀 행 {numbers}).")


def _latest_conflicts(rows: list[FormRow]) -> None:
    """20 시트: 같은 도면에서 서로 다른 Rev 둘 이상을 최신으로 표시하면 오류."""
    latest: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        if row.values.get("is_latest") is True and "drawing_no" in row.values:
            latest[row.values["drawing_no"]].add(str(row.values.get("revision")))
    for row in rows:
        drawing_no = row.values.get("drawing_no")
        if row.values.get("is_latest") is True and len(latest.get(str(drawing_no), set())) > 1:
            row.error("최신 Rev", "같은 도면에서 최신 Rev가 둘 이상입니다.")


def _overlap_warnings(db: Session, rows: list[FormRow], data_source: str) -> None:
    """17 시트: 같은 (단가 유형, 대상 코드)의 유효 기간 겹침은 경고."""
    groups: dict[tuple[str, str], list[tuple[str, str | None, FormRow | None]]] = defaultdict(list)
    file_keys: set[Key] = set()
    for row in rows:
        v = row.values
        if row.errors or "valid_from" not in v:
            continue
        groups[(v["rate_type"], v["target_code"])].append((v["valid_from"], v.get("valid_to"), row))
        file_keys.add((v["rate_type"], v["target_code"], v["valid_from"]))
    if not groups:
        return
    for rate in db.scalars(
        select(QuoteRate).where(
            QuoteRate.data_source == data_source,
            QuoteRate.rate_type.in_({k[0] for k in groups}),
        )
    ):
        start = rate.valid_from.isoformat()
        if (rate.rate_type, rate.target_code, start) in file_keys:
            continue  # 이번 파일로 갱신되는 행
        group = groups.get((rate.rate_type, rate.target_code))
        if group is not None:
            end = rate.valid_to.isoformat() if rate.valid_to else None
            group.append((start, end, None))
    for periods in groups.values():
        for i, (start, end, owner) in enumerate(periods):
            if owner is None:
                continue
            for j, (other_start, other_end, _) in enumerate(periods):
                if i == j:
                    continue
                if (end is None or other_start <= end) and (
                    other_end is None or start <= other_end
                ):
                    owner.warn("유효 시작일", OVERLAP_WARNING)
                    break


def _plan_actions(
    db: Session, spec: SheetSpec, rows: list[FormRow], maps: Maps, data_source: str
) -> None:
    keyed = {k: r for r in rows if not r.errors and (k := key_of(spec, r.values)) is not None}
    existing = _existing(db, spec.name, set(keyed))
    for key, row in keyed.items():
        found = existing.get(key)
        if found is None:
            row.action, row.changes = "insert", None
            continue
        obj = found[0] if spec.name == DRAWINGS else found
        if obj.data_source != data_source:
            row.error(None, SOURCE_MISMATCH)
            continue
        changes = _diff(spec, row.values, _current(spec, key, found, maps))
        row.action = "update" if changes else "unchanged"
        row.changes = changes or None


def _code_list_rows(db: Session, data: WorkbookData, data_source: str) -> list[FormRow]:
    assert data.code_lists is not None
    existing = db_code_lists(db, data_source)
    result: list[FormRow] = []
    for group, values in data.code_lists.items():
        row = FormRow(
            data.code_list_columns.get(group, 0),
            {"그룹": group, "값": ", ".join(values)},
            {"group": group, "values": values},
        )
        if not values:
            row.warn("값", "값이 없는 그룹입니다.")
        before = existing.get(group)
        if before is None:
            row.action = "insert"
        elif before == values:
            row.action = "unchanged"
        else:
            row.action = "update"
            row.changes = {"값": {"before": ", ".join(before), "after": ", ".join(values)}}
        result.append(row)
    return result


def validate_workbook(db: Session, data: WorkbookData, data_source: str) -> list[SheetResult]:
    """미리보기 검증. 결과는 확정 순서(SHEET_ORDER)."""
    code_lists = data.code_lists if data.code_lists is not None else db_code_lists(db, data_source)
    results: dict[str, SheetResult] = {}
    if data.code_lists is not None:
        results[CODE_LIST_SHEET] = SheetResult(
            CODE_LIST_SHEET, _code_list_rows(db, data, data_source)
        )
    for spec in SHEETS:
        sheet = data.sheets.get(spec.name)
        if sheet is None:
            continue
        rows = [validate_form_row(spec, n, cells, code_lists) for n, cells in sheet.rows]
        _duplicate_keys(spec, rows)
        if spec.name == DRAWINGS:
            _latest_conflicts(rows)
        results[spec.name] = SheetResult(spec.name, rows)

    def keys(name: str) -> set[Key]:
        result = results.get(name)
        if result is None:
            return set()
        spec = SHEET_BY_NAME[name]
        return {k for r in result.rows if not r.errors and (k := key_of(spec, r.values))}

    maps = build_maps(db, data_source, lock=False)
    # 참조 대상 시트가 먼저 처리되므로(확정 순서) 대상의 참조 오류까지 반영된 정상 행 키를 쓴다.
    for spec in SHEETS:
        result = results.get(spec.name)
        if result is None:
            continue

        def available(target: str) -> set[Key]:
            file_keys = keys(target)
            if target == DRAWINGS:
                file_keys = {k[:1] for k in file_keys}
            return set(maps.ids.get(target, {})) | file_keys

        _check_refs(spec, result.rows, available)
        if spec.name == QUOTE_RATES:
            _overlap_warnings(db, result.rows, data_source)
        _plan_actions(db, spec, result.rows, maps, data_source)
    return [results[name] for name in SHEET_ORDER if name in results]


# ---------------------------------------------------------------- 확정


class SheetHasErrors(Exception):
    def __init__(self, sheet: str) -> None:
        super().__init__(sheet)
        self.sheet = sheet


@dataclass
class RevalidationFailure:
    sheet: str
    # 엑셀 행 번호 → 새 오류
    errors: dict[int, list[dict[str, str | None]]]


@dataclass
class ConfirmOutcome:
    confirmed: list[str] = field(default_factory=list)
    failure: RevalidationFailure | None = None
    counts: dict[str, dict[str, int]] = field(default_factory=dict)


def _stored_rows(db: Session, batch_id: int, sheet: str) -> list[BaselineImportRow]:
    return list(
        db.scalars(
            select(BaselineImportRow)
            .where(BaselineImportRow.batch_id == batch_id, BaselineImportRow.sheet_name == sheet)
            .order_by(BaselineImportRow.row_number)
        )
    )


def _set_fields(
    spec: SheetSpec, obj: Any, values: dict[str, Any], maps: Maps, skip: frozenset[str]
) -> None:
    fks = FK_FIELDS.get(spec.name, {})
    for column in spec.read_columns:
        name = column.field
        assert name is not None
        if name in skip:
            continue
        value = values.get(name)
        if name in fks:
            attr, target = fks[name]
            setattr(obj, attr, maps.ids[target].get((value,)) if value is not None else None)
        else:
            setattr(obj, name, _to_python(column, value))


def _apply_row(
    db: Session,
    spec: SheetSpec,
    values: dict[str, Any],
    existing: Any,
    maps: Maps,
    batch: BaselineImportBatch,
) -> None:
    common = {"data_source": batch.data_source, "source_batch_id": batch.id}
    name = spec.name
    if name == DRAWINGS:
        _apply_drawing(db, spec, values, existing, maps, batch)
        return
    if existing is None:
        if name == PARTNERS:
            obj: Any = Customer(**common_without_batch(common))
        elif name == LOCATIONS:
            obj = Location(**common)
        elif name == PROCESSES:
            obj = Process(**common)
        elif name == MATERIALS:
            obj = Item(**common_without_batch(common))
        elif name == MODELS:
            obj = ProductModel(**common)
        elif name == BOM_TEMPLATES:
            obj = BomTemplate(**common)
        elif name == BOM_LINES:
            obj = BomTemplateLine(**common)
        elif name == QUOTE_RATES:
            obj = QuoteRate(**common)
        else:
            obj = QuoteHistory(**common)
        db.add(obj)
    else:
        obj = existing
        if hasattr(obj, "source_batch_id"):
            obj.source_batch_id = batch.id
        if hasattr(obj, "updated_at"):
            obj.updated_at = func.now()
    _set_fields(spec, obj, values, maps, KEY_ONLY_FIELDS.get(name, frozenset()))
    if name == BOM_LINES:
        obj.template_id = maps.ids[BOM_TEMPLATES][(values["template_code"], values["version"])]
    if name == LOCATIONS:
        code = values.get("related_process_code")
        obj.related_process_id = maps.ids[PROCESSES].get((code,)) if code else None


def common_without_batch(common: dict[str, Any]) -> dict[str, Any]:
    """customers·items에는 source_batch_id 열이 없다(기존 테이블)."""
    return {k: v for k, v in common.items() if k != "source_batch_id"}


def _apply_drawing(
    db: Session,
    spec: SheetSpec,
    values: dict[str, Any],
    existing: Any,
    maps: Maps,
    batch: BaselineImportBatch,
) -> None:
    common = {"data_source": batch.data_source, "source_batch_id": batch.id}
    drawing_no = values["drawing_no"]
    drawing_id = maps.ids[DRAWINGS].get((drawing_no,))
    if drawing_id is None:
        drawing = Drawing(drawing_no=drawing_no, **common)
        db.add(drawing)
        db.flush()
        drawing_id = drawing.id
        maps.ids[DRAWINGS][(drawing_no,)] = drawing_id
    if existing is not None:
        revision: DrawingRevision = existing[0]
        revision.source_batch_id = batch.id
        revision.updated_at = func.now()
    else:
        revision = db.scalars(
            select(DrawingRevision).where(
                DrawingRevision.drawing_id == drawing_id,
                DrawingRevision.revision == values["revision"],
            )
        ).one_or_none() or DrawingRevision(
            drawing_id=drawing_id, revision=values["revision"], **common
        )
        db.add(revision)
    _set_fields(spec, revision, values, maps, KEY_ONLY_FIELDS[DRAWINGS] | {"is_latest"})
    is_latest = values.get("is_latest") is True
    if is_latest:
        db.flush()
        db.execute(
            update(DrawingRevision)
            .where(DrawingRevision.drawing_id == drawing_id, DrawingRevision.id != revision.id)
            .values(is_latest=False)
            .execution_options(synchronize_session="fetch")
        )
    revision.is_latest = is_latest
    db.flush()
    order_no = values.get("order_no")
    if order_no:
        exists = db.scalar(
            select(DrawingOrderLink.id).where(
                DrawingOrderLink.revision_id == revision.id, DrawingOrderLink.order_no == order_no
            )
        )
        if exists is None:
            db.add(DrawingOrderLink(revision_id=revision.id, order_no=order_no, **common))


def _apply_code_list(db: Session, values: dict[str, Any], batch: BaselineImportBatch) -> None:
    group = values["group"]
    wanted: list[str] = values["values"]
    existing = {
        c.value: c
        for c in db.scalars(
            select(CodeValue).where(
                CodeValue.group_name == group, CodeValue.data_source == batch.data_source
            )
        )
    }
    for order, value in enumerate(wanted, start=1):
        code = existing.get(value)
        if code is None:
            db.add(
                CodeValue(
                    group_name=group,
                    value=value,
                    sort_order=order,
                    data_source=batch.data_source,
                    source_batch_id=batch.id,
                )
            )
        elif code.sort_order != order or not code.is_active:
            code.sort_order, code.is_active = order, True
            code.source_batch_id, code.updated_at = batch.id, func.now()
    for value, code in existing.items():
        if value not in wanted and code.is_active:
            code.is_active = False
            code.source_batch_id, code.updated_at = batch.id, func.now()


def link_locations(db: Session, data_source: str) -> None:
    """위치(04)의 관련 공정 코드를 확정된 공정과 연결한다(두 단계 확정의 두 번째 단계)."""
    db.execute(
        text(
            "UPDATE locations l SET related_process_id = p.id, updated_at = now() "
            "FROM processes p WHERE l.related_process_code = p.process_code "
            "AND l.data_source = :ds AND p.data_source = :ds "
            "AND l.related_process_id IS DISTINCT FROM p.id"
        ),
        {"ds": data_source},
    )


def _confirm_sheet(
    db: Session,
    batch: BaselineImportBatch,
    sheet: BaselineImportSheet,
    *,
    exclude: bool,
    actor_id: int,
) -> RevalidationFailure | None:
    stored = _stored_rows(db, batch.id, sheet.sheet_name)
    if not exclude and any(not r.is_valid for r in stored):
        raise SheetHasErrors(sheet.sheet_name)
    maps = build_maps(db, batch.data_source, lock=True)
    candidates = [r for r in stored if r.is_valid and not r.excluded]

    new_errors: dict[int, list[dict[str, str | None]]] = {}
    if sheet.sheet_name != CODE_LIST_SHEET:
        spec = SHEET_BY_NAME[sheet.sheet_name]
        rows = [FormRow(r.row_number, r.raw_values, dict(r.parsed or {})) for r in candidates]

        def available(target: str) -> set[Key]:
            return set(maps.ids.get(target, {}))

        _check_refs(spec, rows, available)
        new_errors = {r.row_number: r.errors for r in rows if r.errors}
        if new_errors and not exclude:
            return RevalidationFailure(sheet.sheet_name, new_errors)
        keyed = {
            k: r
            for r in candidates
            if r.row_number not in new_errors and (k := key_of(spec, r.parsed or {})) is not None
        }
        existing = _existing(db, spec.name, set(keyed))
        for key, stored_row in keyed.items():
            values = dict(stored_row.parsed or {})
            found = existing.get(key)
            if found is not None:
                obj = found[0] if spec.name == DRAWINGS else found
                if obj.data_source != batch.data_source:
                    new_errors[stored_row.row_number] = [
                        {"field": None, "message": SOURCE_MISMATCH}
                    ]
                    if not exclude:
                        return RevalidationFailure(sheet.sheet_name, new_errors)
                    continue
                changes = _diff(spec, values, _current(spec, key, found, maps))
                stored_row.action = "update" if changes else "unchanged"
                stored_row.changes = changes or None
                if changes:
                    _apply_row(db, spec, values, found, maps, batch)
            else:
                stored_row.action, stored_row.changes = "insert", None
                _apply_row(db, spec, values, None, maps, batch)
            db.flush()
    else:
        for stored_row in candidates:
            if stored_row.action != "unchanged":
                _apply_code_list(db, dict(stored_row.parsed or {}), batch)
        db.flush()

    for stored_row in stored:
        if stored_row.row_number in new_errors:
            stored_row.errors = [*stored_row.errors, *new_errors[stored_row.row_number]]
            stored_row.is_valid = False
            stored_row.action, stored_row.changes = None, None
        if not stored_row.is_valid:
            stored_row.excluded = True
    sheet.status = "confirmed"
    sheet.confirmed_by = actor_id
    sheet.confirmed_at = func.now()
    _recount(sheet, stored)
    if sheet.sheet_name in (LOCATIONS, PROCESSES):
        db.flush()
        link_locations(db, batch.data_source)
    return None


def _recount(sheet: BaselineImportSheet, stored: list[BaselineImportRow]) -> None:
    sheet.total_rows = len(stored)
    sheet.error_rows = sum(1 for r in stored if not r.is_valid)
    sheet.warning_rows = sum(1 for r in stored if r.warnings)
    sheet.insert_rows = sum(1 for r in stored if r.is_valid and r.action == "insert")
    sheet.update_rows = sum(1 for r in stored if r.is_valid and r.action == "update")
    sheet.unchanged_rows = sum(1 for r in stored if r.is_valid and r.action == "unchanged")
    sheet.excluded_rows = sum(1 for r in stored if r.excluded)


def confirm_sheets(
    db: Session,
    batch: BaselineImportBatch,
    sheets: list[BaselineImportSheet],
    *,
    exclude: bool,
    actor_id: int,
) -> ConfirmOutcome:
    """시트들을 확정 순서대로 확정한다. 호출한 쪽이 lock·상태 확인과 commit/rollback을 한다."""
    outcome = ConfirmOutcome()
    by_name = {s.sheet_name: s for s in sheets}
    for name in SHEET_ORDER:
        sheet = by_name.get(name)
        if sheet is None:
            continue
        failure = _confirm_sheet(db, batch, sheet, exclude=exclude, actor_id=actor_id)
        if failure is not None:
            outcome.failure = failure
            return outcome
        outcome.confirmed.append(name)
        outcome.counts[name] = {
            "insert": sheet.insert_rows,
            "update": sheet.update_rows,
            "unchanged": sheet.unchanged_rows,
            "excluded": sheet.excluded_rows,
        }
    return outcome


def record_revalidation_errors(db: Session, batch_id: int, failure: RevalidationFailure) -> None:
    """재검증 실패(오류 행 제외 없음): rollback 후 새 오류를 행에 기록해 미리보기 상태로 둔다."""
    stored = _stored_rows(db, batch_id, failure.sheet)
    for row in stored:
        errors = failure.errors.get(row.row_number)
        if errors:
            row.errors = [*row.errors, *errors]
            row.is_valid = False
            row.action, row.changes = None, None
    sheet = db.scalars(
        select(BaselineImportSheet).where(
            BaselineImportSheet.batch_id == batch_id,
            BaselineImportSheet.sheet_name == failure.sheet,
        )
    ).one()
    _recount(sheet, stored)
