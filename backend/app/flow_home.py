"""일하는 순서대로 보는 화면의 자료 (QTE-03, PRC-01, INB-01, SHP-01, HUB-02).

- 첫 화면(/flow/home): 역할마다 지금 할 일을 묶음으로 준다. 줄마다 바로 처리하러 가는 주소가 있다.
- 지금 처리할 것(/flow/board): 수주(현장 단위 회사는 현장)를 한 줄씩 준다. 줄마다 어느 단계인지와
  다음 할 일이 있다. 화면이 상태별·납기별·거래처별로 묶어 보여 준다.
금액은 현장을 열었을 때의 견적 합계 하나뿐이고, 금액을 볼 수 있는 역할에게만 준다.
이 파일에는 회사 이름·회사별 값이 없다(회사의 성질은 회사 프로필에서 읽는다).
"""

from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app import business_settings
from app.auth_deps import CurrentUser
from app.company import final_process_code, profile_for
from app.config import Settings, get_settings
from app.db import get_db
from app.estimate import kit_for, money_text, open_estimated_count, shown_missing
from app.flow_api import _made
from app.models import (
    Customer,
    Estimate,
    InboundPlan,
    Item,
    MaterialLot,
    MemberList,
    MemberListLine,
    ProcessResult,
    ProductionOrder,
    SalesOrder,
    Shipment,
    Site,
    SiteDrawing,
    SiteQuote,
)
from app.permissions import can_view_prices, has_action, has_permission, require_permission
from app.trace import local_date, order_finished

router = APIRouter(prefix="/flow", tags=["flow"])

User = Annotated[CurrentUser, Depends(require_permission("PRC", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

ROWS = 8
# 공정실적관리의 "납기 지남"은 작업지시마다 세고, 여기서는 수주번호(현장)마다 한 건으로 센다
OVERDUE_NOTE = "한 번호에 작업지시가 여럿이어도 한 건으로 셉니다. 작업지시가 없는 수주도 셉니다."
BOARD_LIMIT = 300
# 역할 → 첫 화면에 보이는 묶음(순서대로). 권한이 없는 묶음은 그래도 빠진다.
HOME: dict[str, tuple[str, ...]] = {
    "estimator": ("members_open", "estimate_open", "new_sources", "estimate_done"),
    "production": ("work_todo", "overdue", "due_soon", "in_progress"),
    "logistics": ("arriving_today", "received_today", "ship_today"),
    "viewer": ("overdue", "due_soon", "in_progress", "ship_today"),
    "admin": (
        "members_open",
        "estimate_open",
        "work_todo",
        "overdue",
        "due_soon",
        "in_progress",
        "arriving_today",
        "received_today",
        "ship_today",
    ),
}
# 역할 → 첫 화면의 "지금 처리할 것"에 보이는 단계(자기 일만).
# 여기에 없는 역할(관리자·조회)은 모든 단계를 본다.
# 단계 코드는 수주 단위(ORDER_STATES)와 현장 단위(SITE_STATES)가 따로다. [가정] 역할 체계 확인 전
HOME_BOARD_STATES: dict[str, dict[str, frozenset[str]]] = {
    "estimator": {"orders": frozenset(), "sites": frozenset({"drawing", "members", "estimate"})},
    "production": {
        "orders": frozenset({"register", "start", "produce"}),
        "sites": frozenset({"work", "produce"}),
    },
    "logistics": {"orders": frozenset({"ship"}), "sites": frozenset({"produce"})},
}


class HomeRow(BaseModel):
    key: str
    label: str
    detail: str = ""
    link: str
    action: str
    # 예정일이 지난 줄. 화면이 "지난 예정"으로 따로 묶어 맨 위에 빨간색으로 보여 준다
    late: bool = False


class HomeSection(BaseModel):
    key: str
    title: str
    empty: str
    total: int
    rows: list[HomeRow]
    # "danger" = 묶음 전체가 지난 것(납기 지남)
    tone: str = ""
    # 묶음 전체를 여는 단추(예: 입고 등록)
    button_label: str = ""
    button_link: str = ""
    # 무엇을 센 것인지(다른 화면의 숫자와 단위가 다를 때만)
    note: str = ""


class HomeOut(BaseModel):
    role_name: str
    today: date
    sections: list[HomeSection]


def _today(db: Session) -> date:
    day: date = db.scalar(select(local_date(func.now())))  # type: ignore[assignment]
    return day


def _before(day: date | None, today: date) -> bool:
    """예정일이 지났는가(예정일이 없으면 아니다)."""
    return day is not None and day < today


def _q(text: str) -> str:
    return quote(text, safe="")


def _open_orders(db: Session, settings: Settings) -> list[tuple[ProductionOrder, str, bool]]:
    """끝나지 않은 제작 건 → (건, 거래처 이름, 시작했는가).

    끝남의 뜻은 공정실적관리 목록과 같다(app.trace.order_finished).
    """
    final = final_process_code(profile_for(settings))
    started = or_(
        exists().where(ProcessResult.production_order_id == ProductionOrder.id),
        exists().where(Shipment.production_order_id == ProductionOrder.id),
    )
    rows = db.execute(
        select(ProductionOrder, Customer.customer_name, started)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .where(ProductionOrder.data_source == settings.data_kind, ~order_finished(final))
        .order_by(ProductionOrder.due_date.asc().nulls_last(), ProductionOrder.id.desc())
    ).all()
    return [(order, name, bool(begun)) for order, name, begun in rows]


class WaitingOrder(BaseModel):
    """작업지시를 아직 만들지 않은 수주 한 건(수주번호 단위)."""

    order_no: str
    customer_name: str
    due_date: date | None
    title: str
    link: str
    action: str


def _waiting_orders(db: Session, settings: Settings, role: str) -> list[WaitingOrder]:
    """작업지시를 아직 만들지 않은 수주(수주 단위 회사). 납기가 지났으면 가장 급한 일이다.

    처리할 것 표의 "작업지시 만들기 전" 단계와 같은 건이다. 현장 단위 회사는 현장으로 일하므로
    여기에 넣지 않는다.
    """
    if profile_for(settings).weight_quote_module:
        return []
    kind = settings.data_kind
    made = select(ProductionOrder.order_no).where(ProductionOrder.data_source == kind)
    rows = db.execute(
        select(
            SalesOrder.order_no,
            func.min(Customer.customer_name),
            func.min(SalesOrder.due_date),
            func.min(Item.item_name),
            func.count(),
        )
        .join(Customer, Customer.id == SalesOrder.customer_id)
        .join(Item, Item.id == SalesOrder.item_id)
        .where(SalesOrder.data_source == kind, SalesOrder.order_no.not_in(made))
        .group_by(SalesOrder.order_no)
    ).all()
    can_make = _can_act(role, "register")
    return [
        WaitingOrder(
            order_no=order_no,
            customer_name=customer,
            due_date=due,
            title=item if count == 1 else f"{item} 외 {count - 1}건",
            link="/prc-01" if can_make else f"/hub-02?q={_q(order_no)}",
            action=NEXT["register"] if can_make else "보기",
        )
        for order_no, customer, due, item, count in rows
    ]


def _order_groups(
    found: list[tuple[ProductionOrder, str, bool]],
    action: str,
    today: date,
    limit: date,
    waiting: list[WaitingOrder] | None = None,
    due_visible: bool = True,
) -> dict[str, list[HomeRow]]:
    """끝나지 않은 건을 수주번호(현장 번호)마다 한 줄로 모아 묶음 셋으로 가른다.

    한 건은 한 묶음에만 나온다: 납기가 지났으면 "납기 지남", 오늘부터 limit까지면 "납기 임박",
    그 밖에 시작한 건은 "진행 중". 납기가 먼(또는 없는) 시작 전 건은 어느 묶음에도 없다
    (그 건은 "지금 처리할 것"에 있다). waiting(작업지시를 만들기 전인 수주)도 납기가 지났거나
    가까우면 같은 묶음에 나온다: 납기 지남은 단계와 상관없이 모두 보여야 한다.
    """
    seen: dict[str, list[tuple[ProductionOrder, str, bool]]] = {}
    for order, name, started in found:
        seen.setdefault(order.order_no, []).append((order, name, started))
    groups: dict[str, list[tuple[date | None, HomeRow]]] = {
        "overdue": [],
        "due_soon": [],
        "in_progress": [],
    }
    for order_no, members in seen.items():
        first, name, _ = members[0]
        due = min((o.due_date for o, _, _ in members if o.due_date is not None), default=None)
        started = any(s for _, _, s in members)
        count = f" 외 {len(members) - 1}건" if len(members) > 1 else ""
        detail = f"{name} · 납기 {due.isoformat() if due else '없음'}" if due_visible else name
        if due is not None and due < today:
            key = "overdue"
            late_days = f" ({(today - due).days}일 지남)" if due_visible else ""
            detail += f"{late_days} · {'진행 중' if started else '시작 전'}"
        elif due is not None and due <= limit:
            key = "due_soon"
            detail += f" · {'진행 중' if started else '시작 전'}"
        elif started:
            key = "in_progress"
        else:
            continue
        row = HomeRow(
            key=order_no,
            label=f"{order_no} · {first.product_name}{count}",
            detail=detail,
            link=f"/prc-01?q={_q(order_no)}",
            action=action,
            late=key == "overdue",
        )
        groups[key].append((due, row))
    # 작업지시를 만들기 전인 수주도 납기가 지났거나 가까우면 같은 묶음에 나온다(단계와 상관없다)
    for wait in waiting or []:
        if wait.due_date is None or wait.due_date > limit or wait.order_no in seen:
            continue
        late = wait.due_date < today
        text = wait.customer_name
        if due_visible:
            text += f" · 납기 {wait.due_date.isoformat()}"
        if late and due_visible:
            text += f" ({(today - wait.due_date).days}일 지남)"
        groups["overdue" if late else "due_soon"].append(
            (
                wait.due_date,
                HomeRow(
                    key=wait.order_no,
                    label=f"{wait.order_no} · {wait.title}",
                    detail=f"{text} · 작업지시 없음",
                    link=wait.link,
                    action=wait.action,
                    late=late,
                ),
            )
        )
    # 납기가 이른 것부터(납기 없는 것은 맨 뒤)
    return {
        key: [row for _, row in sorted(rows, key=lambda pair: (pair[0] is None, pair[0] or today))]
        for key, rows in groups.items()
    }


ORDER_CARDS = ("overdue", "due_soon", "in_progress")


def _home_card_orders(db: Session, settings: Settings, role: str, today: date) -> set[str]:
    """이 역할의 첫 화면 묶음(납기 지남·납기 임박·진행 중)에 실제로 보이는 수주번호.

    묶음마다 앞의 ROWS줄만 보이므로("… 외 n건"으로 접힌 건은 뺀다) 접힌 건은 아래 표에 남는다.
    """
    wanted = [key for key in ORDER_CARDS if key in HOME.get(role, ())]
    if not wanted:
        return set()
    limit = today + timedelta(days=settings.home_due_soon_days)
    waiting = _waiting_orders(db, settings, role)
    groups = _order_groups(_open_orders(db, settings), "", today, limit, waiting)
    return {row.key for key in wanted for row in groups[key][:ROWS]}


def _section(key: str, title: str, empty: str, rows: list[HomeRow], **more: str) -> HomeSection:
    return HomeSection(key=key, title=title, empty=empty, total=len(rows), rows=rows[:ROWS], **more)


def _estimate_sections(
    db: Session, settings: Settings, current: CurrentUser, wanted: tuple[str, ...]
) -> dict[str, HomeSection]:
    kit = kit_for(settings)
    role = current.user.role
    if kit is None or not can_view_prices(role) or not has_permission(role, "QTE", "write"):
        return {}
    out: dict[str, HomeSection] = {}
    kind = settings.data_kind
    if "members_open" in wanted and kit.site_source:
        # 현장 단위 회사는 부재 목록 확정이 먼저다(처리할 것 표의 그 단계와 같은 건)
        rows = [
            HomeRow(
                key=item.key,
                label=f"{item.no} · {item.title}",
                detail=item.customer_name,
                link=item.link,
                action=NEXT["members"],
            )
            for item in _sites_board(db, settings).items
            if item.state == "members"
        ]
        out["members_open"] = _section(
            "members_open", "먼저 확정할 부재 목록", "확정할 부재 목록이 없습니다.", rows
        )
    if "estimate_open" in wanted:
        drafts = db.execute(
            select(Estimate, open_estimated_count())
            .where(Estimate.status == "draft", Estimate.data_source == kind)
            .order_by(Estimate.updated_at.desc(), Estimate.id.desc())
            .limit(100)
        )
        rows = [
            HomeRow(
                key=str(e.id),
                label=f"{e.estimate_no} (판 {e.revision}) · {e.title}",
                detail=f"없음 {shown_missing(kit.confirm_requires, e)} · 추정 {open_count}",
                link=f"/qte-03?estimate={e.id}",
                action="확인하기",
            )
            for e, open_count in drafts
        ]
        out["estimate_open"] = _section(
            "estimate_open", "확인 필요한 견적", "작성 중인 견적이 없습니다.", rows
        )
    if "new_sources" in wanted and kit.sources is not None:
        used = {
            (source_type, source_id)
            for source_type, source_id in db.execute(
                select(Estimate.source_type, Estimate.source_id).where(Estimate.data_source == kind)
            )
        }
        rows = [
            HomeRow(
                key=f"{source_type}:{option.source_id}",
                label=option.label,
                detail=option.detail or kit.source_types[source_type],
                link=f"/qte-03?start={_q(source_type)}:{option.source_id}",
                action="견적 시작",
            )
            for source_type in kit.source_types
            for option in kit.sources(db, settings, source_type)
            # 먼저 끝낼 일이 있는 자료(부재 목록 확정 전)는 그 할 일 묶음에 있다
            if (source_type, option.source_id) not in used and option.first_step is None
        ]
        out["new_sources"] = _section(
            "new_sources",
            "새로 올라온 도면",
            "견적을 시작하지 않은 자료가 없습니다.",
            rows,
        )
    if "estimate_done" in wanted:
        finals = db.scalars(
            select(Estimate)
            .where(Estimate.is_final.is_(True), Estimate.data_source == kind)
            .order_by(Estimate.confirmed_at.desc(), Estimate.id.desc())
            .limit(ROWS)
        )
        rows = [
            HomeRow(
                key=str(e.id),
                label=f"{e.estimate_no} (판 {e.revision}) · {e.title}",
                detail=e.customer_name or "",
                link=f"/qte-03?estimate={e.id}",
                action="보기",
            )
            for e in finals
        ]
        out["estimate_done"] = _section(
            "estimate_done", "최근 확정", "확정한 견적이 없습니다.", rows
        )
    return out


@router.get("/home")
def get_home(current: User, db: Db, settings: AppSettings) -> HomeOut:
    """내 역할의 첫 화면: 지금 할 일 묶음."""
    role = current.user.role
    wanted = HOME.get(role, ())
    today = _today(db)
    made = _estimate_sections(db, settings, current, wanted)
    kit = kit_for(settings)
    if "work_todo" in wanted and kit is not None and has_permission(role, "PRC", "write"):
        finals = db.scalars(
            select(Estimate)
            .where(Estimate.is_final.is_(True), Estimate.data_source == settings.data_kind)
            .order_by(Estimate.confirmed_at.desc(), Estimate.id.desc())
            .limit(100)
        )
        rows = []
        for e in finals:
            if _made(db, kit, e):
                continue
            # 먼저 끝낼 일이 있으면 막힐 단추 대신 그 화면으로 보낸다(그 일을 할 수 있는 역할만)
            before = kit.first_step(db, e) if kit.first_step else None
            go = before is not None and has_permission(role, "QTE", "write")
            names = [e.customer_name, before.message if before is not None else None]
            rows.append(
                HomeRow(
                    key=str(e.id),
                    label=f"{e.estimate_no} (판 {e.revision}) · {e.title}",
                    detail=" · ".join(name for name in names if name),
                    link=before.link if before and go else f"/prc-01?todo={e.id}",
                    action=before.action
                    if before and go
                    else "보기"
                    if before
                    else "작업지시 만들기",
                )
            )
        made["work_todo"] = _section(
            "work_todo", "만들 작업지시", "작업지시를 만들 견적이 없습니다.", rows
        )
    if {"in_progress", "due_soon", "overdue"} & set(wanted):
        action = "실적 넣기" if has_permission(role, "PRC", "write") else "보기"
        limit = today + timedelta(days=settings.home_due_soon_days)
        no_work = _waiting_orders(db, settings, role)
        groups = _order_groups(
            _open_orders(db, settings),
            action,
            today,
            limit,
            no_work,
            due_visible=business_settings.delivery_rate_visible(db, settings),
        )
        if "overdue" in wanted:
            made["overdue"] = _section(
                "overdue",
                "납기 지남",
                "납기가 지난 건이 없습니다.",
                groups["overdue"],
                tone="danger",
                note=OVERDUE_NOTE,
            )
        if "due_soon" in wanted:
            made["due_soon"] = _section(
                "due_soon",
                f"납기 임박({settings.home_due_soon_days}일 안)",
                "납기가 가까운 건이 없습니다.",
                groups["due_soon"],
            )
        if "in_progress" in wanted:
            made["in_progress"] = _section(
                "in_progress",
                "진행 중",
                "진행 중인 건이 없습니다(납기가 지났거나 가까운 건은 위 묶음에 있습니다).",
                groups["in_progress"],
            )
    if "arriving_today" in wanted and has_permission(role, "INB", "read"):
        # 오늘까지 들어오기로 했는데 아직 입고를 등록하지 않은 입고 예정(지난 것이 맨 위)
        plans = db.execute(
            select(InboundPlan, Customer.customer_name)
            .join(Customer, Customer.id == InboundPlan.supplier_id)
            .where(
                InboundPlan.material_lot_id.is_(None),
                InboundPlan.expected_on <= today,
                InboundPlan.data_source == settings.data_kind,
            )
            .order_by(InboundPlan.expected_on, InboundPlan.id)
        ).all()
        can_receive = has_permission(role, "INB", "write")
        made["arriving_today"] = _section(
            "arriving_today",
            "오늘 들어올 것",
            "오늘까지 들어올 입고 예정이 없습니다.",
            [
                HomeRow(
                    key=str(plan.id),
                    label=f"{name} · {plan.material_grade} {plan.spec}",
                    detail=f"{plan.weight_kg:,} kg · {plan.plan_no}"
                    + (f" · 예정 {plan.expected_on} (지남)" if plan.expected_on < today else ""),
                    link=f"/inb-01?plan={plan.id}",
                    action="입고 등록" if can_receive else "보기",
                    late=plan.expected_on < today,
                )
                for plan, name in plans
            ],
        )
    if "received_today" in wanted and has_permission(role, "INB", "read"):
        lots = db.execute(
            select(MaterialLot, Customer.customer_name)
            .join(Customer, Customer.id == MaterialLot.supplier_id)
            .where(MaterialLot.received_on == today, MaterialLot.data_source == settings.data_kind)
            .order_by(MaterialLot.id.desc())
        ).all()
        rows = [
            HomeRow(
                key=str(lot.id),
                label=f"{lot.lot_no} · {lot.material_grade} {lot.spec}",
                detail=f"{name} · {lot.weight_kg:,} kg",
                link=f"/inb-01?q={_q(lot.lot_no)}",
                action="보기",
            )
            for lot, name in lots
        ]
        can_receive = has_permission(role, "INB", "write")
        made["received_today"] = _section(
            "received_today",
            "오늘 입고",
            "오늘 등록한 입고가 없습니다. 들어온 자재는 입고 등록으로 넣습니다.",
            rows,
            button_label="입고 등록" if can_receive else "",
            button_link="/inb-01?new=1" if can_receive else "",
        )
    if "ship_today" in wanted and has_permission(role, "SHP", "read"):
        waiting = db.execute(
            select(Shipment, ProductionOrder, Customer.customer_name)
            .join(ProductionOrder, ProductionOrder.id == Shipment.production_order_id)
            .join(Customer, Customer.id == ProductionOrder.customer_id)
            .where(
                Shipment.shipped_at.is_(None),
                Shipment.planned_ship_date <= today,
                ProductionOrder.data_source == settings.data_kind,
            )
            .order_by(Shipment.planned_ship_date, Shipment.id)
        ).all()
        can_ship = has_action(role, "shipment.write")
        rows = [
            HomeRow(
                key=str(shipment.id),
                label=f"{shipment.shipment_no} · {order.product_name}",
                detail=f"{name} · 예정 {shipment.planned_ship_date}"
                + (" (지남)" if _before(shipment.planned_ship_date, today) else ""),
                link=f"/shp-01?q={_q(shipment.shipment_no)}",
                action="출하 처리" if can_ship else "보기",
                late=_before(shipment.planned_ship_date, today),
            )
            for shipment, order, name in waiting
        ]
        made["ship_today"] = _section(
            "ship_today", "오늘 나갈 것", "오늘까지 나갈 출하 예정이 없습니다.", rows
        )
    return HomeOut(
        role_name=current.user.role,
        today=today,
        sections=[made[key] for key in wanted if key in made],
    )


# ---------------------------------------------------------------- 지금 처리할 것


class BoardState(BaseModel):
    code: str
    label: str
    done: bool = False


class BoardDoc(BaseModel):
    label: str
    link: str


class BoardFact(BaseModel):
    """건을 열었을 때 창에 보이는 사실 한 줄(이름: 값)."""

    label: str
    value: str
    # 금액이다(금액을 볼 수 없는 역할에게는 주지 않는다)
    price: bool = False


class BoardItem(BaseModel):
    facts: list[BoardFact] = []
    key: str
    no: str
    title: str
    customer_name: str
    due_date: date | None
    state: str
    next_step: str
    link: str
    estimate_id: int | None = None
    docs: list[BoardDoc]
    # 이 역할이 "다음 할 일"을 할 수 있는가. 아니면 화면이 단추 대신 글로만 보여 준다
    # (서버 권한 검사는 따로 한다)
    can_act: bool = True
    # 납기가 지났다(끝나지 않은 건만)
    overdue: bool = False


class BoardOut(BaseModel):
    kind: str
    states: list[BoardState]
    items: list[BoardItem]
    # 첫 화면: 위 묶음(납기 지남·납기 임박·진행 중)에 이미 보여서 이 표에서 뺀 건수
    shown_above: int = 0


ORDER_STATES = (
    BoardState(code="register", label="작업지시 만들기 전"),
    BoardState(code="start", label="생산 시작 전"),
    BoardState(code="produce", label="생산 중"),
    BoardState(code="ship", label="출하 대기"),
    BoardState(code="done", label="끝남", done=True),
)
SITE_STATES = (
    BoardState(code="drawing", label="도면 올리기"),
    BoardState(code="members", label="부재 목록 확인"),
    BoardState(code="estimate", label="견적 작성"),
    BoardState(code="work", label="작업지시 만들기"),
    BoardState(code="produce", label="생산·출하 중"),
    BoardState(code="done", label="끝남", done=True),
)
SHIP_DOC = "출하"
NEXT = {
    "register": "작업지시 만들기",
    "start": "공정 실적 넣기",
    "produce": "공정 실적 넣기",
    "ship": "출하 등록·완료",
    "done": "끝남",
    "drawing": "도면 올리기",
    "members": "부재 목록 확인·확정",
    "estimate": "견적 작성·확정",
    "work": "작업지시 만들기",
}


def _order_state(
    orders: list[ProductionOrder],
    started: set[int],
    finished: set[int],
    shipped: dict[int, list[bool]],
) -> str:
    if not orders:
        return "register"
    ids = [o.id for o in orders]
    if all(i in shipped and all(shipped[i]) for i in ids):
        return "done"
    if any(i in shipped for i in ids) or all(i in finished for i in ids):
        return "ship"
    if any(i in started for i in ids):
        return "produce"
    return "start"


def _facts(db: Session, settings: Settings, ids: list[int]) -> tuple[Any, Any, Any]:
    started: set[int] = set()
    finished: set[int] = set()
    shipped: dict[int, list[bool]] = {}
    if ids:
        final = final_process_code(profile_for(settings))
        for order_id, code, ended in db.execute(
            select(
                ProcessResult.production_order_id,
                ProcessResult.process_code,
                ProcessResult.ended_at,
            ).where(ProcessResult.production_order_id.in_(ids))
        ):
            started.add(order_id)
            if code == final and ended is not None:
                finished.add(order_id)
        for order_id, at in db.execute(
            select(Shipment.production_order_id, Shipment.shipped_at).where(
                Shipment.production_order_id.in_(ids)
            )
        ):
            shipped.setdefault(order_id, []).append(at is not None)
    return started, finished, shipped


def _order_docs(order_no: str, orders: list[ProductionOrder], estimate_id: int | None) -> Any:
    docs = [BoardDoc(label="수주", link=f"/hub-02?q={_q(order_no)}")]
    if estimate_id is not None:
        docs.append(BoardDoc(label="견적서", link=f"/qte-03?estimate={estimate_id}"))
    if orders:
        docs.append(BoardDoc(label="작업지시·공정 실적", link=f"/prc-01?q={_q(order_no)}"))
        docs.append(BoardDoc(label="출하", link=f"/shp-01?q={_q(order_no)}"))
        docs.append(BoardDoc(label="공정 이력", link=f"/prc-04?q={_q(order_no)}"))
    return docs


def _orders_board(db: Session, settings: Settings) -> BoardOut:
    """수주번호마다 한 줄(수주 엑셀의 수주 + 견적에서 바로 만든 건)."""
    kind = settings.data_kind
    sales = db.execute(
        select(
            SalesOrder.order_no,
            func.min(Customer.customer_name),
            func.min(SalesOrder.due_date),
            func.min(Item.item_name),
            func.count(),
        )
        .join(Customer, Customer.id == SalesOrder.customer_id)
        .join(Item, Item.id == SalesOrder.item_id)
        .where(SalesOrder.data_source == kind)
        .group_by(SalesOrder.order_no)
        .order_by(func.min(SalesOrder.order_date).desc(), SalesOrder.order_no)
        .limit(BOARD_LIMIT)
    ).all()
    heads: dict[str, tuple[str, date | None, str]] = {}
    for order_no, customer, due, item, count in sales:
        title = item if count == 1 else f"{item} 외 {count - 1}건"
        heads[order_no] = (customer, due, title)
    by_no: dict[str, list[ProductionOrder]] = {}
    for order, customer in db.execute(
        select(ProductionOrder, Customer.customer_name)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .where(ProductionOrder.data_source == kind)
        .order_by(ProductionOrder.id.desc())
        .limit(BOARD_LIMIT * 4)
    ):
        by_no.setdefault(order.order_no, []).append(order)
        heads.setdefault(order.order_no, (customer, order.due_date, order.product_name))
    started, finished, shipped = _facts(
        db, settings, [o.id for orders in by_no.values() for o in orders]
    )
    items = []
    for order_no, (customer, due, title) in heads.items():
        orders = by_no.get(order_no, [])
        state = _order_state(orders, started, finished, shipped)
        estimate_id = next((o.estimate_id for o in orders if o.estimate_id is not None), None)
        dues = [o.due_date for o in orders if o.due_date is not None]
        target = "/prc-01" if state == "register" else f"/prc-01?q={_q(order_no)}"
        if state == "ship":
            target = f"/shp-01?q={_q(order_no)}"
        items.append(
            BoardItem(
                key=order_no,
                no=order_no,
                title=title,
                customer_name=customer,
                due_date=min(dues) if dues else due,
                state=state,
                next_step=NEXT[state],
                link=target,
                estimate_id=estimate_id,
                docs=_order_docs(order_no, orders, estimate_id),
            )
        )
    return BoardOut(kind="orders", states=list(ORDER_STATES), items=items)


def _sites_board(db: Session, settings: Settings) -> BoardOut:
    """현장마다 한 줄: 도면 → 부재 목록 → 견적 → 작업지시 → 생산·출하."""
    kind = settings.data_kind
    kit = kit_for(settings)
    sites = db.execute(
        select(Site, Customer.customer_name)
        .join(Customer, Customer.id == Site.customer_id)
        .where(Site.data_source == kind)
        .order_by(Site.id.desc())
        .limit(BOARD_LIMIT)
    ).all()
    ids = [site.id for site, _ in sites]
    drawings = set(db.scalars(select(SiteDrawing.site_id).where(SiteDrawing.site_id.in_(ids))))
    lists: dict[int, list[MemberList]] = {}
    for row in db.scalars(select(MemberList).where(MemberList.site_id.in_(ids))):
        lists.setdefault(row.site_id, []).append(row)
    quoted = set(
        db.scalars(
            select(SiteQuote.site_id).where(
                SiteQuote.site_id.in_(ids), SiteQuote.is_final.is_(True)
            )
        )
    )
    # 견적 작성 화면에서 확정한 최종 견적: 부재 목록 id → 견적 id (와 합계·확정일)
    estimates: dict[int, int] = {}
    finals: dict[int, tuple[Decimal, date | None]] = {}
    if kit is not None and kit.site_source:
        for final_id, source_id, total, confirmed_on in db.execute(
            select(
                Estimate.id,
                Estimate.source_id,
                Estimate.total_amount,
                local_date(Estimate.confirmed_at),
            ).where(
                Estimate.source_type == kit.site_source,
                Estimate.is_final.is_(True),
                Estimate.data_source == kind,
            )
        ):
            if source_id is not None:
                estimates[source_id] = final_id
                finals[final_id] = (total, confirmed_on)
    # 부재 목록의 줄 수: 부재 목록 id → 줄 수
    line_counts: dict[int, int] = {
        list_id: count
        for list_id, count in db.execute(
            select(MemberListLine.list_id, func.count())
            .where(MemberListLine.list_id.in_([m.id for own in lists.values() for m in own]))
            .group_by(MemberListLine.list_id)
        )
    }
    by_site: dict[int, list[ProductionOrder]] = {}
    for order in db.scalars(select(ProductionOrder).where(ProductionOrder.site_id.in_(ids))):
        if order.site_id is not None:
            by_site.setdefault(order.site_id, []).append(order)
    _, _, shipped = _facts(db, settings, [o.id for orders in by_site.values() for o in orders])
    items = []
    for site, customer in sites:
        own = lists.get(site.id, [])
        orders = by_site.get(site.id, [])
        estimate_id = next((estimates[m.id] for m in own if m.id in estimates), None)
        if orders:
            done = all(o.id in shipped and all(shipped[o.id]) for o in orders)
            state = "done" if done else "produce"
            # 수주를 골라 만든 작업지시는 수주번호가 현장 번호와 다르다
            order_no = orders[0].order_no
            target = f"/prc-01?q={_q(order_no)}"
        elif estimate_id is not None and any(
            m.id in estimates and m.status != "confirmed" for m in own
        ):
            # 견적을 먼저 확정했어도 그 부재 목록을 확정하기 전에는 작업지시를 만들 수 없다
            state, target = "members", f"/qte-02?site={site.id}"
        elif estimate_id is not None or site.id in quoted:
            state, target = "work", "/prc-01"
        elif any(m.status == "confirmed" for m in own):
            state, target = "estimate", "/qte-03"
        elif own or site.id in drawings:
            state, target = "members", f"/qte-02?site={site.id}"
        else:
            state, target = "drawing", f"/qte-01?site={site.id}"
        docs = [
            BoardDoc(label="도면", link=f"/qte-01?site={site.id}"),
            BoardDoc(label="부재 목록", link=f"/qte-02?site={site.id}"),
        ]
        if estimate_id is not None:
            docs.append(BoardDoc(label="견적서", link=f"/qte-03?estimate={estimate_id}"))
        if orders:
            docs.append(BoardDoc(label="작업지시·공정 실적", link=f"/prc-01?q={_q(order_no)}"))
            docs.append(BoardDoc(label=SHIP_DOC, link=f"/shp-01?q={_q(order_no)}"))
        dues = [o.due_date for o in orders if o.due_date is not None]
        # 창에 보여 줄 사실: 견적 합계·확정일(확정한 견적이 있을 때), 부재 줄 수(쓰는 부재 목록)
        facts: list[BoardFact] = []
        if estimate_id is not None:
            total, confirmed_on = finals[estimate_id]
            facts.append(BoardFact(label="견적 합계", value=f"{money_text(total)}원", price=True))
            if confirmed_on is not None:
                facts.append(BoardFact(label="견적 확정일", value=confirmed_on.isoformat()))
        used = next(
            (m for m in own if m.id in estimates),
            max(own, key=lambda m: (m.status == "confirmed", m.id), default=None),
        )
        if used is not None:
            facts.append(BoardFact(label="부재 줄 수", value=f"{line_counts.get(used.id, 0):,}줄"))
        items.append(
            BoardItem(
                facts=facts,
                key=str(site.id),
                no=site.site_no,
                title=site.name,
                customer_name=customer,
                due_date=min(dues) if dues else None,
                state=state,
                next_step=NEXT[state],
                link=target,
                estimate_id=estimate_id,
                docs=docs,
            )
        )
    return BoardOut(kind="sites", states=list(SITE_STATES), items=items)


def _can_act(role: str, state: str) -> bool:
    """이 역할이 그 단계의 다음 할 일을 할 수 있는가(메뉴 권한·동작 권한 그대로)."""
    if state == "ship":
        return has_action(role, "shipment.write")
    if state in ("drawing", "members", "estimate"):
        return has_permission(role, "QTE", "write")
    if state == "done":
        return False
    return has_permission(role, "PRC", "write")


def _for_role(board: BoardOut, role: str, today: date, *, home: bool) -> BoardOut:
    """역할에 맞춘다: 할 수 없는 일에는 단추를 주지 않고, 첫 화면에서는 자기 단계만 남긴다.

    줄은 납기가 이른 것부터다(납기가 지난 건이 맨 위, 납기 없는 건이 맨 아래).
    """
    done = {s.code for s in board.states if s.done}
    items = []
    for item in board.items:
        can_act = _can_act(role, item.state)
        update: dict[str, Any] = {
            "facts": [f for f in item.facts if not f.price or can_view_prices(role)],
            "can_act": can_act,
            "overdue": item.state not in done
            and item.due_date is not None
            and item.due_date < today,
        }
        # 현장 단위의 "생산·출하 중"은 생산 담당과 출하 담당이 함께 본다.
        # 출하만 할 수 있는 역할에게는 출하 화면으로 가는 단추를 준다
        if (
            board.kind == "sites"
            and item.state == "produce"
            and not can_act
            and has_action(role, "shipment.write")
        ):
            update |= {
                "can_act": True,
                "next_step": NEXT["ship"],
                "link": next(
                    (d.link for d in item.docs if d.label == SHIP_DOC),
                    f"/shp-01?q={_q(item.no)}",
                ),
            }
        items.append(item.model_copy(update=update))
    states = board.states
    wanted = HOME_BOARD_STATES.get(role, {}).get(board.kind) if home else None
    if wanted is not None:
        states = [s for s in states if s.code in wanted]
        items = [i for i in items if i.state in wanted]
    items.sort(key=lambda i: (i.due_date is None, i.due_date or today))
    return BoardOut(kind=board.kind, states=states, items=items)


@router.get("/board")
def get_board(
    current: User, db: Db, settings: AppSettings, scope: Literal["all", "home"] = "all"
) -> BoardOut:
    """지금 처리할 것: 수주(현장 단위 회사는 현장)마다 한 줄, 어느 단계인지와 다음 할 일.

    scope=home이면 첫 화면용이다: 내 역할의 단계만 준다(관리자·조회는 모두). 단계가 하나도 없으면
    states가 비고 화면은 이 표를 그리지 않는다.
    """
    if profile_for(settings).weight_quote_module:
        board = _sites_board(db, settings)
    else:
        board = _orders_board(db, settings)
    role, today = current.user.role, _today(db)
    out = _for_role(board, role, today, home=scope == "home")
    if scope == "home" and out.kind == "orders":
        # 한 건은 첫 화면에 한 번만: 위 묶음에 보인 수주는 이 표에서 뺀다
        above = _home_card_orders(db, settings, role, today)
        items = [i for i in out.items if i.no not in above]
        out = out.model_copy(update={"items": items, "shown_above": len(out.items) - len(items)})
    return out
