"""수주 업로드 검증·확정 업무 로직 (HUB-01). 라우터는 app/hub_orders.py.

- 업로드: 파일 검사 → 행 형식 검증 → 파일 안 중복 → 기준정보(품목·거래처)·단위 → 확정 수주와 키 중복
  → 배치(미리보기)·행·원본 저장. 오류 행이 있어도 미리보기는 저장하지만 확정은 할 수 없다.
- 확정: 하나의 transaction에서 다시 검증한 뒤 저장한다
  (미리보기 이후 다른 배치 확정, 기준정보 변경 대비).
  확정 작업은 advisory lock으로 직렬화하고, 참조하는 품목·거래처 행은 FOR SHARE로 잠가
  확정 중 비활성화를 막는다. sales_orders (order_no, line_no) 고유 제약이 마지막 방어선이다.
  재검증 오류가 나면 수주를 저장하지 않고, 오류를 행에 기록해 배치를 미리보기 상태로 둔다.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, insert, select, update
from sqlalchemy.orm import Session

from app.company import DeliveryForm
from app.models import Customer, Item, OrderImportBatch, OrderImportRow, SalesOrder, Site

# 수주 확정을 직렬화하는 advisory lock 번호(이 용도 전용 고정값. 7_310_001은 관리자 보호용).
ORDER_CONFIRM_LOCK_KEY = 7_310_002

Errors = dict[int, list[dict[str, str | None]]]


@dataclass
class ValidatedRow:
    row_number: int
    raw_values: dict[str, str]
    values: dict[str, Any]
    errors: list[dict[str, str | None]]


def _add(errors: Errors, row_number: int, header: str | None, message: str) -> None:
    errors[row_number].append({"field": header, "message": message})


def duplicate_key_errors_in_file(rows: Iterable[ValidatedRow]) -> Errors:
    """파일 안에서 (수주번호, 행번호)가 겹치는 모든 행을 오류로 표시한다."""
    by_key: dict[tuple[str, int], list[int]] = defaultdict(list)
    for row in rows:
        key = _key(row.values)
        if key is not None:
            by_key[key].append(row.row_number)
    errors: Errors = defaultdict(list)
    for (order_no, line_no), numbers in by_key.items():
        if len(numbers) > 1:
            others = ", ".join(str(n) for n in numbers)
            for number in numbers:
                _add(
                    errors,
                    number,
                    "행번호",
                    f"파일 안에서 수주번호 {order_no}, 행번호 {line_no}가 중복됩니다"
                    f"(엑셀 행 {others}).",
                )
    return errors


def _key(values: dict[str, Any]) -> tuple[str, int] | None:
    order_no = values.get("order_no")
    line_no = values.get("line_no")
    if order_no is None or line_no is None:
        return None
    return str(order_no), int(line_no)


def reference_errors(
    db: Session,
    rows: list[ValidatedRow],
    *,
    data_source: str,
    lock: bool,
) -> Errors:
    """기준정보(존재·활성·출처 등급)와 단위를 검사하고, 통과하면 values에 id와 단위를 채운다.

    lock=True(확정 시)이면 참조하는 품목·거래처 행을 FOR SHARE로 잠근다.
    """
    errors: Errors = defaultdict(list)
    customer_codes = {r.values["customer_code"] for r in rows if "customer_code" in r.values}
    item_codes = {r.values["item_code"] for r in rows if "item_code" in r.values}

    customer_stmt = select(Customer).where(Customer.customer_code.in_(customer_codes))
    item_stmt = select(Item).where(Item.item_code.in_(item_codes))
    if lock:
        customer_stmt = customer_stmt.with_for_update(read=True)
        item_stmt = item_stmt.with_for_update(read=True)
    # populate_existing: 같은 세션에 남아 있는 예전 값이 아니라 DB의 현재 값으로 판단한다.
    customers = {
        c.customer_code: c
        for c in db.scalars(customer_stmt.execution_options(populate_existing=True))
    }
    items = {
        i.item_code: i for i in db.scalars(item_stmt.execution_options(populate_existing=True))
    }

    for row in rows:
        code = row.values.get("customer_code")
        if code is not None:
            customer = customers.get(code)
            if customer is None:
                _add(
                    errors, row.row_number, "거래처코드", f"등록되지 않은 거래처코드입니다: {code}"
                )
            elif not customer.is_active:
                _add(errors, row.row_number, "거래처코드", f"사용 중지된 거래처코드입니다: {code}")
            elif customer.data_source != data_source:
                _add(errors, row.row_number, "거래처코드", "출처 등급이 다른 거래처입니다.")
            else:
                row.values["customer_id"] = customer.id

        code = row.values.get("item_code")
        if code is None:
            continue
        item = items.get(code)
        if item is None:
            _add(errors, row.row_number, "품목코드", f"등록되지 않은 품목코드입니다: {code}")
        elif not item.is_active:
            _add(errors, row.row_number, "품목코드", f"사용 중지된 품목코드입니다: {code}")
        elif item.data_source != data_source:
            _add(errors, row.row_number, "품목코드", "출처 등급이 다른 품목입니다.")
        else:
            row.values["item_id"] = item.id
            # 단위가 비어 있으면 품목 기본 단위, 다르면 오류(단위 환산 규칙 미정) [가정]
            unit = row.values.get("unit")
            if unit is None:
                row.values["resolved_unit"] = item.default_unit
            elif unit != item.default_unit:
                _add(
                    errors,
                    row.row_number,
                    "단위",
                    f"품목 기본 단위({item.default_unit})와 다릅니다. "
                    "V0.5는 단위 환산을 하지 않습니다.",
                )
            else:
                row.values["resolved_unit"] = unit
    return errors


def confirmed_key_errors(db: Session, rows: list[ValidatedRow]) -> Errors:
    """이미 확정된 수주와 (수주번호, 행번호)가 겹치는 행을 오류로 표시한다."""
    errors: Errors = defaultdict(list)
    keys = {k: r.row_number for r in rows if (k := _key(r.values)) is not None}
    order_nos = {order_no for order_no, _ in keys}
    if not order_nos:
        return errors
    existing = db.execute(
        select(SalesOrder.order_no, SalesOrder.line_no, SalesOrder.batch_id).where(
            SalesOrder.order_no.in_(order_nos)
        )
    ).all()
    for order_no, line_no, batch_id in existing:
        number = keys.get((order_no, line_no))
        if number is not None:
            _add(
                errors,
                number,
                "행번호",
                f"이미 확정된 수주입니다(수주번호 {order_no}, 행번호 {line_no}, 배치 #{batch_id}).",
            )
    return errors


def merge_errors(rows: list[ValidatedRow], *error_maps: Errors) -> None:
    for error_map in error_maps:
        for row in rows:
            row.errors.extend(error_map.get(row.row_number, []))


def stored_rows(db: Session, batch_id: int) -> list[OrderImportRow]:
    return list(
        db.scalars(
            select(OrderImportRow)
            .where(OrderImportRow.batch_id == batch_id)
            .order_by(OrderImportRow.row_number)
        )
    )


@dataclass
class ConfirmResult:
    confirmed: bool
    saved_rows: int
    new_error_rows: int


def confirm_batch(
    db: Session, batch: OrderImportBatch, *, actor_id: int, form: DeliveryForm | None = None
) -> ConfirmResult:
    """확정 재검증과 저장. form = 이 회사가 함께 받는 납기·출하일 양식(app/order_delivery.py).

    호출한 쪽이 lock·상태 확인을 끝낸 뒤 부르고, commit도 호출한 쪽이 한다.
    """
    from app import order_delivery  # 서로 부르는 모듈이라 여기서 읽는다

    stored = stored_rows(db, batch.id)
    if form is None or not stored or not order_delivery.is_delivery_row(form, stored[0].raw_values):
        form = None
    rows = [ValidatedRow(r.row_number, r.raw_values, dict(r.parsed or {}), []) for r in stored]
    merge_errors(
        rows,
        reference_errors(db, rows, data_source=batch.data_source, lock=True),
        confirmed_key_errors(db, rows),
    )
    if form is not None:
        merge_errors(
            rows, order_delivery.existing_errors(db, rows, form, data_source=batch.data_source)
        )
    failed = {r.row_number: r.errors for r in rows if r.errors}
    if failed:
        for stored_row in stored:
            new_errors = failed.get(stored_row.row_number)
            if new_errors:
                stored_row.errors = [*stored_row.errors, *new_errors]
                stored_row.is_valid = False
        error_rows = sum(1 for r in stored if not r.is_valid)
        batch.error_rows = error_rows
        batch.valid_rows = batch.total_rows - error_rows
        batch.status = "preview"
        return ConfirmResult(confirmed=False, saved_rows=0, new_error_rows=len(failed))

    if form is not None:
        order_delivery.save_rows(db, batch, rows, form, actor_id=actor_id)
    else:
        db.execute(
            insert(SalesOrder),
            [
                {
                    "order_no": r.values["order_no"],
                    "line_no": r.values["line_no"],
                    "order_date": date.fromisoformat(r.values["order_date"]),
                    "customer_id": r.values["customer_id"],
                    "item_id": r.values["item_id"],
                    "quantity": Decimal(r.values["quantity"]),
                    "unit": r.values["resolved_unit"],
                    "unit_price": _decimal_or_none(r.values.get("unit_price")),
                    "due_date": _date_or_none(r.values.get("due_date")),
                    "drawing_no": r.values.get("drawing_no"),
                    "quote_no": r.values.get("quote_no"),
                    "remarks": r.values.get("remarks"),
                    "batch_id": batch.id,
                    "source_row_number": r.row_number,
                    "data_source": batch.data_source,
                }
                for r in rows
            ],
        )
        _link_sites(db, batch)
    db.execute(
        update(OrderImportBatch)
        .where(OrderImportBatch.id == batch.id)
        .values(status="confirmed", confirmed_by=actor_id, confirmed_at=func.now())
        .execution_options(synchronize_session="fetch")
    )
    return ConfirmResult(confirmed=True, saved_rows=len(rows), new_error_rows=0)


def _link_sites(db: Session, batch: OrderImportBatch) -> None:
    """비고 칸이 같은 거래처의 현장 이름과 똑같으면 그 현장의 수주로 표시한다.

    [가정] 양식에 현장 칸이 따로 없어 비고를 본다. 이름이 같은 현장이 여럿이면 잇지 않는다
    (작업지시를 만들 때 사람이 고른다).
    """
    pairs = {
        (order.customer_id, order.remarks)
        for order in db.scalars(select(SalesOrder).where(SalesOrder.batch_id == batch.id))
        if order.remarks
    }
    for customer_id, name in pairs:
        sites = db.scalars(
            select(Site.id).where(
                Site.customer_id == customer_id,
                Site.name == name,
                Site.data_source == batch.data_source,
            )
        ).all()
        if len(sites) == 1:
            db.execute(
                update(SalesOrder)
                .where(
                    SalesOrder.batch_id == batch.id,
                    SalesOrder.customer_id == customer_id,
                    SalesOrder.remarks == name,
                )
                .values(site_id=sites[0])
            )


def _decimal_or_none(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


def _date_or_none(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)
