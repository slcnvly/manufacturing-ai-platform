"""주문 한 건이 지금 어디까지 왔는가와 다음에 할 일 (QTE-01~03, HUB-01, PRC-01, SHP-01, SHP-03).

현장 단위 견적 구조를 쓰는 회사에서만 열린다(없으면 404). 한 건 = 현장 하나.
- 단계 여덟: 도면 → 부재 목록 → 견적 → 수주 → 작업지시 → 생산 → 검사 → 출하. 저장된 자료만 보고
  정한다(단계를 따로 저장하지 않는다). 단계마다 그 화면의 주소가 있다.
- 다음에 할 일 하나(next)와, 다른 길이 있으면 함께 준다(also).
- 금액은 주지 않는다(금액을 볼 수 없는 역할도 본다).
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.company import CompanyProfile, InspectionType, final_process_code, profile_for
from app.config import Settings, get_settings
from app.db import get_db
from app.estimate import kit_for
from app.field_work import latest_inspections
from app.models import (
    CadJob,
    Customer,
    Estimate,
    FieldJob,
    Inspection,
    MaterialLot,
    MaterialUsage,
    MemberList,
    MemberListLine,
    ProductionOrder,
    SalesOrder,
    Shipment,
    Site,
    SiteDrawing,
    SiteQuote,
)
from app.permissions import has_action, has_permission, require_permission
from app.process_routes import processes_for_order
from app.site_order_api import open_sales_orders
from app.trace import inspection_gaps, order_finished, shipment_checks

router = APIRouter(prefix="/flow", tags=["flow"])

User = Annotated[CurrentUser, Depends(require_permission("PRC", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

NO_CASE = "이 번호의 주문을 찾을 수 없습니다."
NOT_USED = "현장 단위 견적 구조를 쓰지 않는 회사입니다."

StepState = Literal["done", "now", "todo", "skipped"]


class CaseStep(BaseModel):
    key: str
    label: str
    state: StepState
    detail: str
    link: str


class CaseLink(BaseModel):
    label: str
    link: str
    # 내 역할이 할 수 있는 일인가(아니면 화면은 단추 대신 글로만 보인다)
    can_act: bool = True


class CaseCheck(BaseModel):
    code: str
    name: str
    # 가장 최근 결과. 아직 검사하지 않았으면 null
    result: Literal["pass", "fail"] | None


class CaseOrder(BaseModel):
    id: int
    order_no: str
    work_order_no: str | None
    product_name: str
    planned_quantity: Decimal | None
    due_date: date | None
    product_lot_no: str | None
    shipped: bool
    checks: list[CaseCheck]


class CaseSales(BaseModel):
    order_no: str
    due_date: date | None
    lines: int
    quantity: Decimal
    remarks: str | None
    # 이 현장의 수주로 표시된 것
    linked: bool


class CaseLot(BaseModel):
    lot_no: str
    material_grade: str
    spec: str
    result: Literal["pass", "fail"] | None


class CaseOut(BaseModel):
    site_id: int
    site_no: str
    title: str
    customer_name: str
    steps: list[CaseStep]
    next: CaseLink | None
    # 기다리는 일이 있으면 그 말(그동안 next는 없다). 화면은 끝날 때까지 다시 읽는다
    waiting: str | None
    also: list[CaseLink]
    orders: list[CaseOrder]
    # 작업지시를 만들 때 고를 수 있는 수주(아직 작업지시가 없는 같은 거래처의 것)
    sales_orders: list[CaseSales]
    # 작업지시를 만든 뒤 들어왔고 아직 쓰지 않은 원자재
    new_lots: list[CaseLot]


def _q(text: str) -> str:
    return quote(text, safe="")


def _find_site(
    db: Session, settings: Settings, site: int | None, estimate: int | None, order: str | None
) -> Site | None:
    kit = kit_for(settings)
    site_id = site
    if site_id is None and estimate is not None and kit is not None and kit.site_source:
        site_id = db.scalar(
            select(MemberList.site_id)
            .join(Estimate, Estimate.source_id == MemberList.id)
            .where(Estimate.id == estimate, Estimate.source_type == kit.site_source)
        )
    if site_id is None and order:
        site_id = db.scalar(
            select(ProductionOrder.site_id)
            .where(
                or_(ProductionOrder.order_no == order, ProductionOrder.work_order_no == order),
                ProductionOrder.site_id.is_not(None),
            )
            .limit(1)
        ) or db.scalar(
            select(SalesOrder.site_id)
            .where(SalesOrder.order_no == order, SalesOrder.site_id.is_not(None))
            .limit(1)
        )
    found = db.get(Site, site_id) if site_id is not None else None
    return found if found is not None and found.data_source == settings.data_kind else None


def _estimate_of(db: Session, settings: Settings, lists: list[MemberList]) -> Estimate | None:
    """이 현장의 견적: 최종 판이 있으면 그것, 없으면 가장 최근 것."""
    kit = kit_for(settings)
    if kit is None or not kit.site_source or not lists:
        return None
    return db.scalars(
        select(Estimate)
        .where(
            Estimate.source_type == kit.site_source,
            Estimate.source_id.in_([m.id for m in lists]),
            Estimate.data_source == settings.data_kind,
        )
        .order_by(Estimate.is_final.desc(), Estimate.id.desc())
        .limit(1)
    ).one_or_none()


def _reading(db: Session, site_id: int) -> bool:
    """이 현장의 도면 가운데 아직 읽고 있는 것이 있는가."""
    job = db.scalar(
        select(CadJob.id)
        .join(SiteDrawing, SiteDrawing.cad_file_id == CadJob.file_id)
        .where(SiteDrawing.site_id == site_id, CadJob.status.in_(("queued", "running")))
        .limit(1)
    )
    return job is not None


def _checks(
    db: Session, order_id: int, kinds: list[InspectionType], gaps: set[str]
) -> list[CaseCheck]:
    latest = latest_inspections(db, order_id)
    out = []
    for kind in kinds:
        row = latest.get(kind.code)
        # 해당 없음으로 정한 검사는 보이지 않는다
        if row is None and kind.code not in gaps:
            continue
        result = None if row is None else row.result
        out.append(CaseCheck(code=kind.code, name=kind.name, result=result))
    return out


def _new_lots(db: Session, settings: Settings, orders: list[ProductionOrder]) -> list[CaseLot]:
    """작업지시를 만든 뒤 입고했고 아직 어느 작업에도 쓰지 않은 원자재(최근 것 먼저)."""
    since = min((o.created_at for o in orders), default=None)
    if since is None:
        return []
    lots = db.scalars(
        select(MaterialLot)
        .where(
            MaterialLot.created_at >= since,
            MaterialLot.data_source == settings.data_kind,
            ~exists().where(MaterialUsage.material_lot_id == MaterialLot.id),
        )
        .order_by(MaterialLot.id.desc())
        .limit(5)
    ).all()
    results: dict[int | None, Any] = {}
    for lot_id, result in db.execute(
        select(Inspection.material_lot_id, Inspection.result)
        .where(Inspection.material_lot_id.in_([lot.id for lot in lots]))
        .order_by(Inspection.inspected_at, Inspection.id)
    ):
        results[lot_id] = result
    return [
        CaseLot(
            lot_no=lot.lot_no,
            material_grade=lot.material_grade,
            spec=lot.spec,
            result=results.get(lot.id),
        )
        for lot in lots
    ]


def _production_next(
    db: Session,
    profile: CompanyProfile,
    order: ProductionOrder,
    can_act: bool,
) -> tuple[CaseLink, list[CaseLink]]:
    """이 작업지시에서 현장 화면으로 할 일. 처음 공정을 마감했으면 제품 LOT을 만드는 공정이다."""
    screens = profile.field_screens
    name = order.work_order_no or order.order_no
    if screens is None:
        link = CaseLink(
            label="공정 실적 넣기", link=f"/prc-01?q={_q(order.order_no)}", can_act=can_act
        )
        return link, []
    codes = {p.code: p.name for p in processes_for_order(db, profile, order)}
    wanted = [c for c in (screens.default_process, screens.lot_process) if c in codes]
    closed = set(
        db.scalars(
            select(FieldJob.process_code).where(
                FieldJob.production_order_id == order.id, FieldJob.closed_at.is_not(None)
            )
        )
    )
    left = [c for c in wanted if c not in closed] or wanted[-1:]
    links = [
        CaseLink(
            label=f"현장 화면 · {codes[c]} ({order.product_name})",
            link=f"/pop?process={_q(c)}&order={_q(name)}",
            can_act=can_act,
        )
        for c in left
    ]
    if not links:
        return CaseLink(label="현장 화면", link="/pop", can_act=can_act), []
    return links[0], links[1:]


@router.get("/case")
def get_case(
    current: User,
    db: Db,
    settings: AppSettings,
    site: Annotated[int | None, Query(ge=1)] = None,
    estimate: Annotated[int | None, Query(ge=1)] = None,
    order: Annotated[str | None, Query(max_length=50)] = None,
) -> CaseOut | None:
    """현장 번호·견적·수주번호(작업지시번호) 가운데 하나로 그 주문의 단계와 다음 할 일을 본다.

    order는 목록 화면의 찾는 말이기도 해서, 이어진 현장이 없으면 오류가 아니라 빈 값이다.
    """
    profile = profile_for(settings)
    if not profile.weight_quote_module:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_USED)
    found = _find_site(db, settings, site, estimate, order)
    if found is None:
        if order and site is None and estimate is None:
            return None
        raise HTTPException(status.HTTP_404_NOT_FOUND, NO_CASE)
    role = current.user.role
    customer = db.scalar(select(Customer.customer_name).where(Customer.id == found.customer_id))
    drawings = db.scalar(
        select(func.count()).select_from(SiteDrawing).where(SiteDrawing.site_id == found.id)
    )
    lists = list(
        db.scalars(
            select(MemberList).where(MemberList.site_id == found.id).order_by(MemberList.id.desc())
        )
    )
    row = _estimate_of(db, settings, lists)
    # 견적이 쓰는 부재 목록, 견적이 없으면 확정한 것(없으면 가장 최근 것)
    members = next((m for m in lists if row is not None and m.id == row.source_id), None) or next(
        (m for m in lists if m.status == "confirmed"), lists[0] if lists else None
    )
    old_quote = db.scalar(
        select(SiteQuote.id)
        .where(SiteQuote.site_id == found.id, SiteQuote.is_final.is_(True))
        .limit(1)
    )
    orders = list(
        db.scalars(
            select(ProductionOrder)
            .where(ProductionOrder.site_id == found.id)
            .order_by(ProductionOrder.order_no, ProductionOrder.work_order_seq)
        )
    )
    ids = [o.id for o in orders]
    shipments: dict[int, list[Shipment]] = {}
    for shipment in db.scalars(
        select(Shipment).where(Shipment.production_order_id.in_(ids)).order_by(Shipment.id)
    ):
        shipments.setdefault(shipment.production_order_id, []).append(shipment)
    finished = set(
        db.scalars(
            select(ProductionOrder.id).where(
                ProductionOrder.id.in_(ids), order_finished(final_process_code(profile))
            )
        )
    )
    kinds = shipment_checks(profile)
    gaps = {o.id: {t.code for t in inspection_gaps(db, o.id, kinds)} for o in orders}
    made = [o for o in orders if o.id in shipments or o.id in finished]
    passed = [o for o in orders if not gaps[o.id]]
    gone = [o for o in orders if o.id in shipments and all(s.shipped_at for s in shipments[o.id])]
    order_no = orders[0].order_no if orders else None
    free = open_sales_orders(db, settings, found) if not orders else []
    linked = [s for s in free if s.site_id == found.id]
    if order_no is not None:
        linked = list(db.scalars(select(SalesOrder).where(SalesOrder.order_no == order_no)))

    lines = (
        db.scalar(
            select(func.count())
            .select_from(MemberListLine)
            .where(MemberListLine.list_id == members.id)
        )
        if members is not None
        else 0
    )
    quoted = (row is not None and row.is_final) or old_quote is not None
    total = len(orders)
    # 단계마다 끝났는가와 화면에 보일 한마디. 앞 단계가 끝나지 않았으면 뒤 단계도 끝난 것이 아니다
    estimate_link = (
        f"/qte-03?estimate={row.id}"
        if row is not None
        else f"/qte-03?start=member_list:{members.id}"
        if members is not None and members.status == "confirmed"
        else "/qte-03"
    )
    tail = f"?q={_q(order_no)}" if order_no is not None else ""
    can_make = has_permission(role, "PRC", "write")
    target = next((o for o in orders if o not in made), None)
    facts: list[tuple[str, str, bool, str, str]] = [
        (
            "drawing",
            "도면",
            # 도면 없이 부재 목록을 손으로 넣어 확정했으면 도면을 다시 요구하지 않는다
            bool(drawings) or (members is not None and members.status == "confirmed"),
            f"{drawings}장" if drawings else "",
            "/qte-01",
        ),
        (
            "members",
            "부재 목록",
            members is not None and members.status == "confirmed",
            f"{lines}줄" if members is not None else "",
            "/qte-02",
        ),
        ("estimate", "견적", quoted, row.estimate_no if row is not None else "", estimate_link),
        (
            "sales",
            "수주",
            bool(linked),
            linked[0].order_no if linked else "",
            "/hub-02" if linked else "/hub-01",
        ),
        ("work", "작업지시", total > 0, f"{total}건" if total else "", f"/prc-01{tail}"),
        (
            "produce",
            "생산",
            total > 0 and len(made) == total,
            f"{len(made)}/{total}건" if total else "",
            # 이 주문에서 끝나지 않은 작업을 연다. 모두 끝났거나 없으면 공정 실적 화면
            _production_next(db, profile, target, can_make)[0].link
            if target is not None
            else f"/prc-01{tail}",
        ),
        (
            "inspect",
            "검사",
            total > 0 and len(passed) == total and len(made) == total,
            f"{len(passed)}/{total}건" if total else "",
            "/shp-03",
        ),
        (
            "ship",
            "출하",
            total > 0 and len(gone) == total,
            f"{len(gone)}/{total}건" if total else "",
            f"/shp-01{tail}",
        ),
    ]
    steps: list[CaseStep] = []
    now: str | None = None
    for key, label, done, detail, link in facts:
        state: StepState = "done" if done else "todo"
        if key == "sales" and not done and total > 0:
            # 수주를 잇지 않고 작업지시를 만든 건
            state, detail = "skipped", "잇지 않음"
        elif not done and now is None:
            now, state = key, "now"
        if key in ("drawing", "members"):
            link = f"{link}?site={found.id}"
        steps.append(CaseStep(key=key, label=label, state=state, detail=detail, link=link))

    can_quote = has_permission(role, "QTE", "write")
    next_link: CaseLink | None = None
    waiting: str | None = None
    also: list[CaseLink] = []
    lots: list[CaseLot] = []
    make = CaseLink(
        label="작업지시 만들기",
        link=f"/prc-01?todo={row.id}" if row is not None else "/prc-01",
        can_act=can_make,
    )
    if now == "drawing":
        next_link = CaseLink(
            label="도면 올리기", link=f"/qte-01?site={found.id}", can_act=can_quote
        )
    elif now == "members" and not lists and _reading(db, found.id):
        waiting = "도면을 읽는 중입니다. 끝나면 다음 단추가 나옵니다."
    elif now == "members":
        next_link = CaseLink(
            label="부재 목록 확인·확정", link=f"/qte-02?site={found.id}", can_act=can_quote
        )
    elif now == "estimate":
        next_link = CaseLink(
            label="견적 확정" if row is not None else "견적 만들기",
            link=estimate_link,
            can_act=can_quote,
        )
    elif now == "sales":
        next_link = CaseLink(
            label="수주 엑셀 올리기",
            link="/hub-01",
            can_act=has_action(role, "order_import.write"),
        )
        make.label = "수주 없이 작업지시 만들기"
        also = [make]
    elif now == "work":
        next_link = make
    elif now == "produce":
        assert target is not None  # 생산이 끝나지 않았으면 남은 작업지시가 있다
        field, more = _production_next(db, profile, target, can_make)
        used = db.scalar(
            select(MaterialUsage.id).where(MaterialUsage.production_order_id.in_(ids)).limit(1)
        )
        lots = [] if used else _new_lots(db, settings, orders)
        if used is not None or any(lot.result == "pass" for lot in lots):
            next_link, also = field, more
        elif lots:
            next_link = CaseLink(
                label="입고검사",
                link=f"/shp-03?lot={_q(lots[0].lot_no)}",
                can_act=has_action(role, "inspection.write"),
            )
            also = [field]
        else:
            next_link = CaseLink(
                label="원자재(코일) 입고",
                link="/inb-01",
                can_act=has_permission(role, "INB", "write"),
            )
            also = [field]
    elif now == "inspect":
        next_link = CaseLink(
            label="출하 전 검사", link="/shp-03", can_act=has_action(role, "inspection.write")
        )
    elif now == "ship":
        next_link = CaseLink(
            label="출하 완료", link=f"/shp-01{tail}", can_act=has_action(role, "shipment.write")
        )
    else:
        lot_no = shipments[orders[0].id][0].product_lot_no
        also = [
            CaseLink(label="LOT 추적 보기", link=f"/shp-02?q={_q(lot_no)}"),
            CaseLink(label="출하현황 그래프", link="/dsh-04"),
            CaseLink(
                label="AI에게 이 현장 출하 묻기",
                link=f"/agt-01?q={_q(f'{found.name} 현장의 출하 상태를 알려 주세요.')}",
            ),
        ]
    grouped: dict[str, list[SalesOrder]] = {}
    for sale in free:
        grouped.setdefault(sale.order_no, []).append(sale)
    return CaseOut(
        site_id=found.id,
        site_no=found.site_no,
        title=found.name,
        customer_name=customer or "",
        steps=steps,
        next=next_link,
        waiting=waiting,
        also=also,
        orders=[
            CaseOrder(
                id=o.id,
                order_no=o.order_no,
                work_order_no=o.work_order_no,
                product_name=o.product_name,
                planned_quantity=o.planned_quantity,
                due_date=o.due_date,
                product_lot_no=shipments[o.id][0].product_lot_no if o.id in shipments else None,
                shipped=o in gone,
                checks=_checks(db, o.id, kinds, gaps[o.id]),
            )
            for o in orders
        ],
        sales_orders=[
            CaseSales(
                order_no=number,
                due_date=min((r.due_date for r in rows if r.due_date), default=None),
                lines=len(rows),
                quantity=sum((r.quantity for r in rows), Decimal(0)),
                remarks=next((r.remarks for r in rows if r.remarks), None),
                linked=any(r.site_id == found.id for r in rows),
            )
            for number, rows in grouped.items()
        ],
        new_lots=lots,
    )
