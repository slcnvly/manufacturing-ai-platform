"""납기·출하일 엑셀 양식의 읽기와 확정 (HUB-01). 양식의 머리글은 회사 프로필(delivery_form)에 있다.

수주 엑셀 올리기와 같은 흐름(올리기 → 미리보기 → 확정)을 쓴다. 한 줄 = 수주 하나이고, 확정하면
수주(HUB-02), 제작 건, 출하(DSH-04, KPI-01)를 함께 만든다.

규칙 [가정]:
- 수주일 = 수주번호 앞 8자리(등록일). 날짜가 아니면 그 줄은 오류다.
- 수주일이 납기나 출하일보다 뒤인 줄은 고치지도 막지도 않고 "날짜 확인 필요"로 알린다.
- 출하번호와 제품 LOT 번호는 수주번호와 같다(수주번호 하나로 관리하는 회사의 양식이다).
- 양식에는 날짜만 있다. 시각을 적는 칸에는 그날 정오(업무 시간대)를 넣어 날수가 어긋나지 않게 한다.
- 거래처는 이름으로 찾고, 없으면 만든다. 다른 표(품질·공정)의 값은 만들지 않는다.
"""

import logging
import re
from collections import defaultdict
from datetime import date, datetime, time
from decimal import Decimal
from io import BytesIO
from typing import Any
from zoneinfo import ZoneInfo

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.company import DeliveryForm
from app.models import Customer, Item, OrderImportBatch, ProductionOrder, SalesOrder, Shipment
from app.order_excel import (
    REQUIRED_MESSAGE,
    UNREADABLE_DETAIL,
    FileRejected,
    RowResult,
    SheetData,
    UploadLimits,
    _is_blank,
    _parse_code,
    _parse_date,
    _parse_decimal,
    _parse_text,
    display_value,
    normalize_header,
)
from app.order_import import Errors, ValidatedRow, _add
from app.trace import TIME_ZONE

logger = logging.getLogger(__name__)

# 머리글은 맨 위 몇 줄 안에서 찾는다(제목·설명 줄이 앞에 있는 양식)
HEADER_SEARCH_ROWS = 10
KG = "kg"
DATE_CHECK_NOTICE = "날짜 확인 필요: 수주일이 납기일이나 출하일보다 늦습니다."
ORDER_DAY_MESSAGE = "수주번호 앞 8자리가 날짜(YYYYMMDD)가 아닙니다."
_ORDER_NO = re.compile(r"(\d{8})-\S+")


def headers(form: DeliveryForm) -> tuple[str, ...]:
    return (
        form.order_no,
        form.customer,
        form.site,
        form.due_date,
        form.shipped_on,
        form.weight_kg,
    )


def is_delivery_row(form: DeliveryForm | None, raw_values: dict[str, Any]) -> bool:
    return form is not None and set(headers(form)) <= set(raw_values)


def read_delivery_sheet(
    content: bytes, form: DeliveryForm, limits: UploadLimits
) -> SheetData | None:
    """이 양식의 시트를 읽는다. 그 이름의 시트가 없으면 None(공통 템플릿으로 읽는다)."""
    try:
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl은 손상 파일에 여러 종류의 예외를 낸다
        logger.warning("delivery excel unreadable: %s", type(exc).__name__)
        raise FileRejected(UNREADABLE_DETAIL) from None
    try:
        for name in workbook.sheetnames:
            if normalize_header(name) == form.sheet_name:
                return _read(workbook[name].iter_rows(values_only=True), name, form, limits)
        return None
    except FileRejected:
        raise
    except Exception as exc:
        logger.warning("delivery excel unreadable: %s", type(exc).__name__)
        raise FileRejected(UNREADABLE_DETAIL) from None
    finally:
        workbook.close()


def _read(rows: Any, sheet_name: str, form: DeliveryForm, limits: UploadLimits) -> SheetData:
    needed = headers(form)
    positions: dict[str, int] | None = None
    found: list[tuple[int, dict[str, Any]]] = []
    for number, values in enumerate(rows, start=1):
        if positions is None:
            names = ["" if _is_blank(v) else normalize_header(v) for v in values]
            if set(needed) <= set(names):
                repeated = [h for h in needed if names.count(h) > 1]
                if repeated:
                    raise FileRejected("중복 컬럼: " + ", ".join(repeated))
                unknown = [n for n in names if n and n not in needed and n not in form.ignored]
                if unknown:
                    raise FileRejected("알 수 없는 컬럼: " + ", ".join(unknown))
                positions = {h: names.index(h) for h in needed}
            elif number >= HEADER_SEARCH_ROWS:
                break
            continue
        cells = {h: values[i] if i < len(values) else None for h, i in positions.items()}
        if all(_is_blank(v) for v in cells.values()):
            continue
        found.append((number, cells))
        if len(found) > limits.max_rows:
            raise FileRejected(f"데이터 행 수가 상한({limits.max_rows:,}행)을 넘습니다.")
    if positions is None:
        raise FileRejected("머리글을 찾지 못했습니다. 필요한 컬럼: " + ", ".join(needed))
    if not found:
        raise FileRejected("데이터 행이 없습니다.")
    return SheetData(sheet_name=sheet_name, rows=found)


def validate_delivery_row(cells: dict[str, Any], form: DeliveryForm) -> RowResult:
    result = RowResult(raw_values={h: display_value(v) for h, v in cells.items()}, values={})
    columns = (
        (form.order_no, "order_no", _parse_code, 50),
        (form.customer, "customer_name", _parse_text, 200),
        (form.site, "site_name", _parse_text, 200),
        (form.due_date, "due_date", _parse_date, None),
        (form.shipped_on, "shipped_on", _parse_date, None),
        (form.weight_kg, "quantity", _parse_decimal, None),
    )
    for header, field, parse, max_length in columns:
        parsed: Any
        parsed, error = parse(cells[header])
        if error is None and parsed is None:
            error = REQUIRED_MESSAGE
        elif max_length is not None and isinstance(parsed, str) and len(parsed) > max_length:
            error = f"{max_length}자 이하로 입력해 주세요."
        elif isinstance(parsed, Decimal) and parsed <= 0:
            error = "중량은 0보다 커야 합니다."
        if error is not None:
            result.add_error(header, error)
        elif isinstance(parsed, date):
            result.values[field] = parsed.isoformat()
        else:
            result.values[field] = str(parsed)
    order_no = result.values.get("order_no")
    if order_no is not None:
        ordered_on = _order_day(order_no)
        if ordered_on is None:
            result.add_error(form.order_no, ORDER_DAY_MESSAGE)
        else:
            result.values["order_date"] = ordered_on.isoformat()
            result.values["line_no"] = 1
    return result


def _order_day(order_no: str) -> date | None:
    found = _ORDER_NO.fullmatch(order_no)
    if found is None:
        return None
    try:
        return datetime.strptime(found[1], "%Y%m%d").date()
    except ValueError:
        return None


def notices(parsed: dict[str, Any] | None) -> list[str]:
    """미리보기에 보여 줄 알림(오류가 아니다)."""
    if parsed is None or "shipped_on" not in parsed:
        return []
    # ISO 날짜 글자는 글자 순서가 날짜 순서다
    late = parsed["order_date"] > min(parsed["due_date"], parsed["shipped_on"])
    return [DATE_CHECK_NOTICE] if late else []


def existing_errors(
    db: Session, rows: list[ValidatedRow], form: DeliveryForm, *, data_source: str
) -> Errors:
    """이미 있는 제작 건·출하와 번호가 겹치거나 쓸 수 없는 거래처인 줄을 오류로 표시한다."""
    errors: Errors = defaultdict(list)
    numbers = [r.values["order_no"] for r in rows if "order_no" in r.values]
    used = set(
        db.scalars(select(ProductionOrder.order_no).where(ProductionOrder.order_no.in_(numbers)))
    )
    for column in (Shipment.shipment_no, Shipment.product_lot_no):
        used |= set(db.scalars(select(column).where(column.in_(numbers))))
    names = {r.values["customer_name"] for r in rows if "customer_name" in r.values}
    known: dict[str, list[Customer]] = defaultdict(list)
    for customer in db.scalars(select(Customer).where(Customer.customer_name.in_(names))):
        known[customer.customer_name].append(customer)
    for row in rows:
        if row.values.get("order_no") in used:
            _add(errors, row.row_number, form.order_no, "이미 등록된 수주번호입니다.")
        same_name = known.get(row.values.get("customer_name", ""), [])
        if len(same_name) > 1:
            _add(errors, row.row_number, form.customer, "같은 이름의 거래처가 여러 곳입니다.")
        elif same_name and not same_name[0].is_active:
            _add(errors, row.row_number, form.customer, "사용 중지된 거래처입니다.")
        elif same_name and same_name[0].data_source != data_source:
            _add(errors, row.row_number, form.customer, "출처 등급이 다른 거래처입니다.")
    return errors


def _noon(value: str) -> datetime:
    return datetime.combine(date.fromisoformat(value), time(12), ZoneInfo(TIME_ZONE))


def save_rows(
    db: Session,
    batch: OrderImportBatch,
    rows: list[ValidatedRow],
    form: DeliveryForm,
    *,
    actor_id: int,
) -> None:
    """검증을 다시 통과한 줄을 저장한다. commit은 호출한 쪽이 한다."""
    item = db.scalars(select(Item).where(Item.item_code == form.item_code)).one_or_none()
    if item is None:
        item = Item(
            item_code=form.item_code,
            item_name=form.item_name,
            default_unit=KG,
            data_source=batch.data_source,
            created_by=actor_id,
        )
        db.add(item)
    names = {r.values["customer_name"] for r in rows}
    customers = {
        c.customer_name: c
        for c in db.scalars(select(Customer).where(Customer.customer_name.in_(names)))
    }
    # 코드는 이 묶음의 번호와 순번으로 만든다(양식에 거래처 코드가 없다)
    for number, name in enumerate(sorted(names - set(customers)), start=1):
        customers[name] = Customer(
            customer_code=f"C{batch.id:04d}-{number:03d}",
            customer_name=name,
            data_source=batch.data_source,
            created_by=actor_id,
        )
        db.add(customers[name])
    db.flush()
    orders = []
    for row in rows:
        values = row.values
        customer_id = customers[values["customer_name"]].id
        due = date.fromisoformat(values["due_date"])
        db.add(
            SalesOrder(
                order_no=values["order_no"],
                line_no=values["line_no"],
                order_date=date.fromisoformat(values["order_date"]),
                customer_id=customer_id,
                item_id=item.id,
                quantity=Decimal(values["quantity"]),
                unit=KG,
                due_date=due,
                remarks=values["site_name"],
                batch_id=batch.id,
                source_row_number=row.row_number,
                data_source=batch.data_source,
            )
        )
        order = ProductionOrder(
            order_no=values["order_no"],
            customer_id=customer_id,
            product_name=values["site_name"],
            order_confirmed_at=_noon(values["order_date"]),
            due_date=due,
            data_source=batch.data_source,
        )
        orders.append(order)
        db.add(order)
    db.flush()
    db.add_all(
        Shipment(
            shipment_no=order.order_no,
            product_lot_no=order.order_no,
            production_order_id=order.id,
            shipped_at=_noon(row.values["shipped_on"]),
            created_by=actor_id,
        )
        for order, row in zip(orders, rows, strict=True)
    )
    db.flush()
