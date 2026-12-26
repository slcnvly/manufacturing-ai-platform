"""현장의 작업지시 줄과 출하 줄 API (PRC-01, SHP-01).

현장 단위 견적 구조를 쓰는 회사에서만 열린다(없으면 404).

- 최종 견적 → 작업지시: 그 견적의 부재 목록을 구역 × 규격으로 묶어 작업지시 건을 만든다.
  수주번호는 고른 수주(엑셀로 올린 것)의 번호이고, 고르지 않았으면 현장 번호다. 만들면 바로
  작업지시번호가 매겨져 현장 화면의 대기에 나온다. 한 건의 줄은 부재 줄(이름·길이·수량)이다.
  규격은 견적 규격(거래처별 대응표를 거친 것)이다. 계획 수량은 줄 수량의 합이다.
- 작업지시 줄: 다발 번호와 "만들었음"을 고친다.
- 출하 줄(송장): 출하 한 건에 줄을 통째로 넣는다. 그 출하의 작업지시가 현장 것이어야 한다.
- 금액이 없는 자료다. 감사 로그에는 건수만 남긴다. 지우는 기능은 없다.
"""

import re
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.config import Settings, get_settings
from app.db import get_db
from app.estimate import WorkError
from app.models import (
    Estimate,
    MemberList,
    MemberListLine,
    MemberSpec,
    ProductionOrder,
    SalesOrder,
    Shipment,
    ShipmentLine,
    Site,
    SiteQuote,
    WorkOrderLine,
)
from app.numbering import number_work_order
from app.permissions import require_permission
from app.qte_site_api import MAX_LINES, SPEC_NOT_FOUND, Code, _engine, quote_spec_for
from app.trace import local_date

router = APIRouter(tags=["site-orders"])

QUOTE_NOT_FOUND = "견적을 찾을 수 없습니다."
SITE_NOT_FOUND = "현장을 찾을 수 없습니다."
NOT_FINAL = "최종으로 표시한 견적으로만 작업지시를 만들 수 있습니다."
ALREADY_MADE = "이 현장의 작업지시가 이미 있습니다."
FUTURE = "수주 확정 시각이 지금보다 뒤입니다."
LINE_NOT_FOUND = "작업지시 줄을 찾을 수 없습니다."
SHIPMENT_NOT_FOUND = "출하를 찾을 수 없습니다."
NOT_SITE_SHIPMENT = "현장의 작업지시에서 나온 출하에만 출하 줄을 넣을 수 있습니다."
NUMBER_FAILED = "작업지시번호를 만들지 못했습니다. 다시 시도해 주세요."
SALES_ORDER_NOT_FREE = (
    "이 현장에 쓸 수 없는 수주입니다. 거래처가 다르거나 이미 작업지시가 있습니다."
)
NO_ZONE = "구역 없음"

PrcRead = Annotated[CurrentUser, Depends(require_permission("PRC", "read"))]
PrcWrite = Annotated[CurrentUser, Depends(require_permission("PRC", "write"))]
ShpRead = Annotated[CurrentUser, Depends(require_permission("SHP", "read"))]
ShpWrite = Annotated[CurrentUser, Depends(require_permission("SHP", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


class WorkOrdersIn(BaseModel):
    order_confirmed_at: datetime
    due_date: date | None = None
    planned_ship_date: date | None = None


class WorkOrderLineOut(BaseModel):
    id: int
    line_no: int
    name: str
    length_mm: Decimal
    quantity: Decimal
    bundle_no: str | None
    is_produced: bool


class SiteWorkOrderOut(BaseModel):
    id: int
    order_no: str
    work_order_seq: int
    zone: str | None
    spec_code: str | None
    product_name: str
    planned_quantity: Decimal | None
    due_date: date | None
    planned_ship_date: date | None
    work_order_no: str | None
    lines: list[WorkOrderLineOut]


def _work_orders(db: Session, site: Site) -> list[SiteWorkOrderOut]:
    rows = db.scalars(
        select(ProductionOrder)
        .where(ProductionOrder.site_id == site.id)
        .order_by(ProductionOrder.work_order_seq)
    )
    out = []
    for order in rows:
        spec = db.get(MemberSpec, order.spec_id) if order.spec_id is not None else None
        lines = db.scalars(
            select(WorkOrderLine)
            .where(WorkOrderLine.production_order_id == order.id)
            .order_by(WorkOrderLine.line_no)
        )
        out.append(
            SiteWorkOrderOut(
                id=order.id,
                order_no=order.order_no,
                work_order_seq=order.work_order_seq,
                zone=order.zone,
                spec_code=None if spec is None else spec.spec_code,
                product_name=order.product_name,
                planned_quantity=order.planned_quantity,
                due_date=order.due_date,
                planned_ship_date=order.planned_ship_date,
                work_order_no=order.work_order_no,
                lines=[
                    WorkOrderLineOut(
                        id=line.id,
                        line_no=line.line_no,
                        name=line.name,
                        length_mm=line.length_mm,
                        quantity=line.quantity,
                        bundle_no=line.bundle_no,
                        is_produced=line.is_produced,
                    )
                    for line in lines
                ],
            )
        )
    return out


def _site(db: Session, settings: Settings, site_id: int) -> Site:
    _engine(settings)
    row = db.get(Site, site_id)
    if row is None or row.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=SITE_NOT_FOUND)
    return row


class SiteWorkOrdersOut(BaseModel):
    items: list[SiteWorkOrderOut]
    # 작업지시를 만든 견적의 판과 지금 최종인 판. 다르면 견적이 개정된 것이다
    # (자동으로 다시 만들지 않는다)
    made_from_revision: int | None
    final_revision: int | None
    quote_revised: bool


QUOTE_REVISION = re.compile(r"-(\d+)판$")


def _site_work_orders(db: Session, site: Site) -> SiteWorkOrdersOut:
    items = _work_orders(db, site)
    made = None
    source: Estimate | None = None
    if items:
        order = db.get(ProductionOrder, items[0].id)
        assert order is not None
        found = QUOTE_REVISION.search(order.quote_no or "")
        made = int(found.group(1)) if found else None
        source = db.get(Estimate, order.estimate_id) if order.estimate_id is not None else None
    if source is not None:
        # 견적 작성 화면의 확정 견적으로 만든 건: 그 견적번호의 최종 판과 견준다
        final = db.scalar(
            select(Estimate.revision).where(
                Estimate.estimate_no == source.estimate_no, Estimate.is_final.is_(True)
            )
        )
    else:
        final = db.scalar(
            select(SiteQuote.revision).where(
                SiteQuote.site_id == site.id, SiteQuote.is_final.is_(True)
            )
        )
    return SiteWorkOrdersOut(
        items=items,
        made_from_revision=made,
        final_revision=final,
        quote_revised=bool(items) and made is not None and final is not None and made != final,
    )


@router.get("/prc/sites/{site_id}/work-orders")
def list_site_work_orders(
    site_id: int, current: PrcRead, db: Db, settings: AppSettings
) -> SiteWorkOrdersOut:
    return _site_work_orders(db, _site(db, settings, site_id))


@router.post("/prc/site-quotes/{quote_id}/work-orders", status_code=status.HTTP_201_CREATED)
def create_site_work_orders(
    quote_id: int,
    body: WorkOrdersIn,
    request: Request,
    current: PrcWrite,
    db: Db,
    settings: AppSettings,
) -> SiteWorkOrdersOut:
    """최종 견적의 부재 목록으로 작업지시 건(구역 × 규격)과 줄을 만든다."""
    _engine(settings)
    quote = db.get(SiteQuote, quote_id)
    if quote is None or quote.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=QUOTE_NOT_FOUND)
    if not quote.is_final:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_FINAL)
    if body.order_confirmed_at > datetime.now(UTC):
        raise HTTPException(status_code=422, detail=FUTURE)
    # 같은 현장에 두 번 만들지 않게 현장 행을 잠근다
    site = db.get(Site, quote.site_id, with_for_update=True)
    assert site is not None
    exists = db.scalar(
        select(func.count()).select_from(ProductionOrder).where(ProductionOrder.site_id == site.id)
    )
    if exists:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=ALREADY_MADE)
    try:
        orders, line_count = build_site_orders(
            db,
            settings,
            site,
            quote.member_list_id,
            f"{site.site_no}-{quote.revision}판",
            body.order_confirmed_at,
            body.due_date,
            body.planned_ship_date,
        )
    except WorkError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
    record_audit(
        db,
        AuditContext.from_request(request),
        action="site_work_orders.created",
        target_type="site",
        target_id=site.id,
        actor_user_id=current.user.id,
        after={
            "site_no": site.site_no,
            "quote_revision": quote.revision,
            "work_order_count": len(orders),
            "line_count": line_count,
        },
    )
    db.commit()
    return _site_work_orders(db, site)


def open_sales_orders(db: Session, settings: Settings, site: Site) -> list[SalesOrder]:
    """이 현장의 작업지시로 이을 수 있는 수주 줄: 같은 거래처이고 아직 작업지시가 없는 것.

    이 현장의 수주로 표시된 것이 앞에, 그다음은 최근 수주 순서다. 다른 현장의 것은 뺀다.
    """
    used = exists().where(ProductionOrder.order_no == SalesOrder.order_no)
    return list(
        db.scalars(
            select(SalesOrder)
            .where(
                SalesOrder.customer_id == site.customer_id,
                SalesOrder.data_source == settings.data_kind,
                or_(SalesOrder.site_id.is_(None), SalesOrder.site_id == site.id),
                ~used,
            )
            .order_by(
                SalesOrder.site_id.is_(None),
                SalesOrder.order_date.desc(),
                SalesOrder.order_no,
                SalesOrder.line_no,
            )
        )
    )


def _take_sales_order(
    db: Session, settings: Settings, site: Site, order_no: str
) -> list[SalesOrder]:
    """고른 수주를 이 현장의 것으로 표시하고 그 줄을 준다."""
    rows = [r for r in open_sales_orders(db, settings, site) if r.order_no == order_no]
    if not rows:
        raise WorkError(SALES_ORDER_NOT_FREE)
    for row in rows:
        row.site_id = site.id
    return rows


def build_site_orders(
    db: Session,
    settings: Settings,
    site: Site,
    member_list_id: int,
    quote_no: str,
    order_confirmed_at: datetime,
    due_date: date | None,
    planned_ship_date: date | None,
    estimate_id: int | None = None,
    sales_order_no: str | None = None,
) -> tuple[list[ProductionOrder], int]:
    """부재 목록을 구역 × 견적 규격으로 묶어 작업지시 건과 줄을 만든다 → (만든 건, 부재 줄 수).

    - 만들면 바로 확정한다(작업지시번호를 매긴다). 그래야 현장 화면의 대기에 나온다.
    - sales_order_no를 주면 그 수주(엑셀로 올린 것)의 번호·도면번호를 쓰고, 납기를 비웠으면 수주의
      납기를 쓴다. 주지 않으면 현장 번호가 수주번호 자리다. 쓸 수 없는 수주면 WorkError.
    현장 행을 잠그고 "이미 있음"을 확인하는 것은 부르는 쪽이 한다.
    """
    order_no, drawing_no = site.site_no, None
    if sales_order_no is not None:
        sales = _take_sales_order(db, settings, site, sales_order_no)
        order_no = sales_order_no
        drawing_no = next((row.drawing_no for row in sales if row.drawing_no), None)
        due_date = due_date or min((r.due_date for r in sales if r.due_date), default=None)
    now = datetime.now(UTC)
    day: date = db.scalar(select(local_date(func.now())))  # type: ignore[assignment]
    member_list = db.get(MemberList, member_list_id)
    assert member_list is not None
    rows = db.execute(
        select(MemberListLine, MemberSpec)
        .join(MemberSpec, MemberSpec.id == MemberListLine.spec_id)
        .where(MemberListLine.list_id == member_list.id)
        .order_by(MemberListLine.line_no)
    ).all()
    groups: dict[tuple[str | None, int], list[MemberListLine]] = {}
    specs: dict[int, MemberSpec] = {}
    for line, drawing in rows:
        # 줄에 저장한 견적 규격(확정할 때 채운다)을 쓰고, 없으면 거래처 대응표로 찾는다
        stored = db.get(MemberSpec, line.quote_spec_id) if line.quote_spec_id else None
        target = stored or quote_spec_for(db, settings.data_kind, drawing, site.customer_id)[0]
        specs[target.id] = target
        groups.setdefault((line.zone, target.id), []).append(line)
    made: list[ProductionOrder] = []
    for seq, ((zone, spec_id), lines) in enumerate(groups.items(), start=1):
        order = ProductionOrder(
            order_no=order_no,
            work_order_seq=seq,
            planned_quantity=sum((line.quantity for line in lines), Decimal(0)),
            customer_id=site.customer_id,
            product_name=f"{zone or NO_ZONE} · {specs[spec_id].spec_code}"[:200],
            quote_no=quote_no[:50],
            drawing_no=drawing_no,
            order_confirmed_at=order_confirmed_at,
            work_order_confirmed_at=now,
            due_date=due_date,
            planned_ship_date=planned_ship_date,
            site_id=site.id,
            zone=zone,
            spec_id=spec_id,
            estimate_id=estimate_id,
            data_source=settings.data_kind,
        )
        db.add(order)
        db.flush()
        if not number_work_order(db, order, settings.work_order_prefix, day):
            raise WorkError(NUMBER_FAILED)
        made.append(order)
        for number, line in enumerate(lines, start=1):
            db.add(
                WorkOrderLine(
                    production_order_id=order.id,
                    line_no=number,
                    name=line.name,
                    length_mm=line.length_mm,
                    quantity=line.quantity,
                )
            )
    db.flush()
    return made, len(rows)


class WorkOrderLinePatch(BaseModel):
    bundle_no: str | None = Field(default=None, max_length=50)
    is_produced: bool

    @field_validator("bundle_no")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


@router.patch("/prc/work-order-lines/{line_id}")
def update_work_order_line(
    line_id: int,
    body: WorkOrderLinePatch,
    request: Request,
    current: PrcWrite,
    db: Db,
    settings: AppSettings,
) -> WorkOrderLineOut:
    _engine(settings)
    line = db.get(WorkOrderLine, line_id, with_for_update=True)
    order = None if line is None else db.get(ProductionOrder, line.production_order_id)
    if line is None or order is None or order.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=LINE_NOT_FOUND)
    before = {"bundle_no": line.bundle_no, "is_produced": line.is_produced}
    line.bundle_no = body.bundle_no
    line.is_produced = body.is_produced
    record_audit(
        db,
        AuditContext.from_request(request),
        action="work_order_line.updated",
        target_type="work_order_line",
        target_id=line.id,
        actor_user_id=current.user.id,
        before=before,
        after={"bundle_no": line.bundle_no, "is_produced": line.is_produced},
    )
    db.commit()
    return WorkOrderLineOut(
        id=line.id,
        line_no=line.line_no,
        name=line.name,
        length_mm=line.length_mm,
        quantity=line.quantity,
        bundle_no=line.bundle_no,
        is_produced=line.is_produced,
    )


# ---------------------------------------------------------------- 출하 줄(송장)


class ShipmentLineIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    spec_code: Code | None = None
    length_mm: Decimal = Field(gt=0, le=100_000)
    quantity: Decimal = Field(gt=0, le=10_000_000)
    bundle_no: str | None = Field(default=None, max_length=50)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("값을 적어 주세요.")
        return value


class ShipmentLinesIn(BaseModel):
    lines: list[ShipmentLineIn] = Field(min_length=1, max_length=MAX_LINES)


class ShipmentLineOut(BaseModel):
    line_no: int
    name: str
    spec_code: str | None
    length_mm: Decimal
    quantity: Decimal
    bundle_no: str | None


def _shipment(db: Session, settings: Settings, shipment_id: int) -> Shipment:
    _engine(settings)
    row = db.get(Shipment, shipment_id)
    order = None if row is None else db.get(ProductionOrder, row.production_order_id)
    if row is None or order is None or order.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=SHIPMENT_NOT_FOUND)
    if order.site_id is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_SITE_SHIPMENT)
    return row


def _shipment_lines(db: Session, shipment_id: int) -> list[ShipmentLineOut]:
    rows = db.execute(
        select(ShipmentLine, MemberSpec.spec_code)
        .outerjoin(MemberSpec, MemberSpec.id == ShipmentLine.spec_id)
        .where(ShipmentLine.shipment_id == shipment_id)
        .order_by(ShipmentLine.line_no)
    ).all()
    return [
        ShipmentLineOut(
            line_no=line.line_no,
            name=line.name,
            spec_code=code,
            length_mm=line.length_mm,
            quantity=line.quantity,
            bundle_no=line.bundle_no,
        )
        for line, code in rows
    ]


@router.get("/shp/shipments/{shipment_id}/lines")
def list_shipment_lines(
    shipment_id: int, current: ShpRead, db: Db, settings: AppSettings
) -> dict[str, list[ShipmentLineOut]]:
    shipment = _shipment(db, settings, shipment_id)
    return {"items": _shipment_lines(db, shipment.id)}


@router.put("/shp/shipments/{shipment_id}/lines")
def replace_shipment_lines(
    shipment_id: int,
    body: ShipmentLinesIn,
    request: Request,
    current: ShpWrite,
    db: Db,
    settings: AppSettings,
) -> dict[str, list[ShipmentLineOut]]:
    shipment = _shipment(db, settings, shipment_id)
    spec_ids: dict[str, int] = {}
    for code in {line.spec_code for line in body.lines if line.spec_code}:
        spec_id = db.scalar(
            select(MemberSpec.id).where(
                MemberSpec.spec_code == code, MemberSpec.data_source == settings.data_kind
            )
        )
        if spec_id is None:
            raise HTTPException(status_code=422, detail=f"{SPEC_NOT_FOUND} ({code})")
        spec_ids[code] = spec_id
    db.execute(delete(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id))
    for number, line in enumerate(body.lines, start=1):
        db.add(
            ShipmentLine(
                shipment_id=shipment.id,
                line_no=number,
                name=line.name,
                spec_id=spec_ids.get(line.spec_code) if line.spec_code else None,
                length_mm=line.length_mm,
                quantity=line.quantity,
                bundle_no=(line.bundle_no or "").strip() or None,
            )
        )
    db.flush()
    after: dict[str, Any] = {"shipment_no": shipment.shipment_no, "line_count": len(body.lines)}
    record_audit(
        db,
        AuditContext.from_request(request),
        action="shipment_lines.replaced",
        target_type="shipment",
        target_id=shipment.id,
        actor_user_id=current.user.id,
        after=after,
    )
    db.commit()
    return {"items": _shipment_lines(db, shipment.id)}
