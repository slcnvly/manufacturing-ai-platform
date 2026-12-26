"""목록 화면 위의 요약 (PRC-01, SHP-01, SHP-02, SHP-03, SHP-04, INB-01, INB-02, HUB-02, QTE-03).

표가 긴 화면 맨 위에 "오늘·이번 주 몇 건, 납기 지남·임박 몇 건, 단계별 몇 건"과 급한 순서 몇 줄을
보여 주기 위한 자료다. 요약의 숫자를 누르면 아래 표가 그 조건(focus)으로 걸러진다.

- 조건은 이 파일 한 곳에만 있다. 목록 API는 `focus_conditions`로 거르고 요약도 그 조건으로 센다.
  그래서 요약의 숫자와 그 숫자를 눌렀을 때 표의 건수가 같다.
- 요약을 쓰는 화면은 회사 프로필의 `list_summaries`에 적는다. 적지 않은 화면의 요약 주소는 404이고
  화면에도 나오지 않는다. 목록 API의 focus는 어느 회사에서나 받는다(화면이 보내지 않을 뿐이다).
- "임박"의 일수는 설정(`home_due_soon_days`, 첫 화면과 같은 값)이다. 한 주는 월요일~일요일이다.
이 파일에는 회사 이름·회사별 값이 없다.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app import business_settings
from app.auth_deps import CurrentUser
from app.company import final_process_code, profile_for
from app.config import Settings, get_settings
from app.db import get_db
from app.estimate import kit_for, open_estimated_count, shown_missing
from app.models import (
    Claim,
    Customer,
    Estimate,
    Inspection,
    MaterialLot,
    ProcessResult,
    ProductionOrder,
    SalesOrder,
    Shipment,
)
from app.permissions import require_permission
from app.trace import local_date, order_finished

router = APIRouter(prefix="/flow", tags=["flow"])

Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

Tone = Literal["plain", "warn", "danger"]
URGENT_ROWS = 5
UNKNOWN_FOCUS = "알 수 없는 조건입니다."
SUMMARY_NOT_FOUND = "이 화면에는 요약이 없습니다."


@dataclass(frozen=True)
class Days:
    """조건이 쓰는 날짜와 환경 값."""

    today: date
    week_start: date
    week_end: date
    month_start: date
    soon_until: date
    soon_days: int
    final_process: str
    data_kind: str
    # 견적을 확정하려면 비어 있으면 안 되는 머리 칸(회사 견적 도구). 견적 도구가 없으면 비어 있다
    head_required: tuple[str, ...] = ()
    # 납기 비율을 숨긴 환경이면 False: 급한 순서에도 건마다의 납기와 늦은 날수를 적지 않는다
    due_visible: bool = True


def days_for(db: Session, settings: Settings) -> Days:
    today: date = db.scalar(select(local_date(func.now())))  # type: ignore[assignment]
    week_start = today - timedelta(days=today.weekday())
    kit = kit_for(settings)
    return Days(
        head_required=kit.confirm_requires if kit is not None else (),
        today=today,
        week_start=week_start,
        week_end=week_start + timedelta(days=6),
        month_start=today.replace(day=1),
        soon_until=today + timedelta(days=settings.home_due_soon_days),
        soon_days=settings.home_due_soon_days,
        # 공정이 없는 회사는 끝난 건이 없다(어떤 실적과도 맞지 않는 빈 코드)
        final_process=final_process_code(profile_for(settings)) or "",
        data_kind=settings.data_kind,
        due_visible=business_settings.delivery_rate_visible(db, settings),
    )


@dataclass(frozen=True)
class Focus:
    """요약의 한 칸 = 목록의 한 조건."""

    label: str
    conditions: Callable[[Days], list[Any]]
    tone: Tone = "plain"


def _has_result() -> Any:
    return exists().where(ProcessResult.production_order_id == ProductionOrder.id)


def _finished(days: Days) -> Any:
    return order_finished(days.final_process)


def _has_empty(days: Days) -> Any:
    """ "없음"이 하나라도 있는 견적: 값의 없음, 또는 비어 있는 확정 필수 머리 칸.

    화면의 "없음 n"(app.estimate.shown_missing)이 1 이상인 견적과 같다.
    """
    heads = [
        func.coalesce(func.trim(getattr(Estimate, name)), "") == "" for name in days.head_required
    ]
    return or_(Estimate.missing_count > 0, *heads)


def _latest_lot_inspection() -> Any:
    return (
        select(Inspection.result)
        .where(Inspection.material_lot_id == MaterialLot.id)
        .order_by(Inspection.inspected_at.desc(), Inspection.id.desc())
        .limit(1)
        .correlate(MaterialLot)
        .scalar_subquery()
    )


def _in_week(column: Any, days: Days) -> list[Any]:
    return [column >= days.week_start, column <= days.week_end]


_NOT_SHIPPED = Shipment.shipped_at.is_(None)
_SHIPPED_ON = local_date(Shipment.shipped_at)
_INSPECTED_ON = local_date(Inspection.inspected_at)
_DRAFT = Estimate.status == "draft"

# 목록(base) → 조건 이름 → 조건. 라벨의 {n}은 임박 일수로 바뀐다.
FOCUSES: dict[str, dict[str, Focus]] = {
    "orders": {
        "overdue": Focus(
            "납기 지남(작업지시 수)",
            lambda d: [~_finished(d), ProductionOrder.due_date < d.today],
            "danger",
        ),
        "due_soon": Focus(
            "납기 {n}일 이내",
            lambda d: [
                ~_finished(d),
                ProductionOrder.due_date >= d.today,
                ProductionOrder.due_date <= d.soon_until,
            ],
            "warn",
        ),
        "not_started": Focus("시작 전", lambda d: [~_has_result(), ~_finished(d)]),
        "in_progress": Focus("진행 중", lambda d: [_has_result(), ~_finished(d)]),
        "completed": Focus("완료", lambda d: [_finished(d)]),
    },
    "shipments": {
        "ship_today": Focus(
            "오늘 나갈 것",
            lambda d: [_NOT_SHIPPED, Shipment.planned_ship_date <= d.today],
            "warn",
        ),
        "ship_week": Focus(
            "이번 주 나갈 것",
            lambda d: [_NOT_SHIPPED, *_in_week(Shipment.planned_ship_date, d)],
        ),
        "overdue": Focus(
            "납기 지남(출하 전)",
            lambda d: [_NOT_SHIPPED, ProductionOrder.due_date < d.today],
            "danger",
        ),
        "due_soon": Focus(
            "납기 {n}일 이내(출하 전)",
            lambda d: [
                _NOT_SHIPPED,
                ProductionOrder.due_date >= d.today,
                ProductionOrder.due_date <= d.soon_until,
            ],
            "warn",
        ),
        "planned": Focus("출하 전 전체", lambda d: [_NOT_SHIPPED]),
        "shipped_today": Focus("오늘 출하 완료", lambda d: [_SHIPPED_ON == d.today]),
        "shipped_week": Focus("이번 주 출하 완료", lambda d: _in_week(_SHIPPED_ON, d)),
        "with_claim": Focus(
            "클레임이 있는 출하",
            lambda d: [exists().where(Claim.shipment_id == Shipment.id)],
            "warn",
        ),
    },
    "lots": {
        "received_today": Focus("오늘 입고", lambda d: [MaterialLot.received_on == d.today]),
        "received_week": Focus("이번 주 입고", lambda d: _in_week(MaterialLot.received_on, d)),
        "no_inspection": Focus(
            "입고검사 전",
            lambda d: [~exists().where(Inspection.material_lot_id == MaterialLot.id)],
            "warn",
        ),
        "inspection_fail": Focus(
            "입고검사 불합격",
            lambda d: [_latest_lot_inspection() == "fail"],
            "danger",
        ),
    },
    "inspections": {
        "today": Focus("오늘 검사", lambda d: [_INSPECTED_ON == d.today]),
        "week": Focus("이번 주 검사", lambda d: _in_week(_INSPECTED_ON, d)),
        "fail_week": Focus(
            "이번 주 불합격",
            lambda d: [Inspection.result == "fail", *_in_week(_INSPECTED_ON, d)],
            "danger",
        ),
        "fail": Focus("불합격 전체", lambda d: [Inspection.result == "fail"], "warn"),
    },
    "claims": {
        "open": Focus("처리 중", lambda d: [Claim.status == "open"], "warn"),
        "no_cause": Focus(
            "원인 공정 미정",
            lambda d: [Claim.status == "open", Claim.cause_process_code.is_(None)],
            "warn",
        ),
        "week": Focus("이번 주 접수", lambda d: _in_week(Claim.received_on, d)),
        "month": Focus(
            "이번 달 접수",
            lambda d: [Claim.received_on >= d.month_start, Claim.received_on <= d.today],
        ),
    },
    "sales_orders": {
        "today": Focus("오늘 수주", lambda d: [SalesOrder.order_date == d.today]),
        "week": Focus("이번 주 수주", lambda d: _in_week(SalesOrder.order_date, d)),
        "due_week": Focus("이번 주 납기", lambda d: _in_week(SalesOrder.due_date, d), "warn"),
        "due_soon": Focus(
            "납기 {n}일 이내",
            lambda d: [SalesOrder.due_date >= d.today, SalesOrder.due_date <= d.soon_until],
            "warn",
        ),
        "no_due": Focus("납기 없음", lambda d: [SalesOrder.due_date.is_(None)]),
    },
    "estimates": {
        "draft": Focus("작성 중", lambda d: [_DRAFT]),
        "missing": Focus(
            "없음이 있는 견적",
            lambda d: [_DRAFT, _has_empty(d)],
            "warn",
        ),
        "estimated": Focus(
            "추정값을 확인할 견적",
            lambda d: [_DRAFT, open_estimated_count() > 0],
            "warn",
        ),
        "confirmed_week": Focus(
            "이번 주 확정",
            lambda d: [
                Estimate.status == "confirmed",
                *_in_week(local_date(Estimate.confirmed_at), d),
            ],
        ),
        "confirmed": Focus("확정 전체", lambda d: [Estimate.status == "confirmed"]),
    },
}


def focus_conditions(base: str, focus: str | None, db: Session, settings: Settings) -> list[Any]:
    """목록 API가 쓰는 조건. focus가 없으면 빈 목록, 모르는 이름이면 422."""
    if focus is None or focus == "":
        return []
    found = FOCUSES[base].get(focus)
    if found is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, UNKNOWN_FOCUS)
    return found.conditions(days_for(db, settings))


def _count_base(base: str, days: Days) -> Any:
    """건수를 세는 틀. 목록 API와 같은 표·같은 범위여야 한다."""
    if base == "orders":
        return select(func.count()).select_from(ProductionOrder)
    if base == "shipments":
        return (
            select(func.count())
            .select_from(Shipment)
            .join(ProductionOrder, ProductionOrder.id == Shipment.production_order_id)
        )
    if base == "lots":
        return select(func.count()).select_from(MaterialLot)
    if base == "inspections":
        return select(func.count()).select_from(Inspection)
    if base == "claims":
        return select(func.count()).select_from(Claim)
    if base == "sales_orders":
        return select(func.count()).select_from(SalesOrder)
    return select(func.count()).select_from(Estimate).where(Estimate.data_source == days.data_kind)


class Tile(BaseModel):
    key: str
    label: str
    count: int
    tone: Tone


class UrgentRow(BaseModel):
    id: int
    title: str
    detail: str
    late: bool
    # 표를 이 줄로 좁힐 때 쓰는 찾는 말(번호)
    q: str


class ListSummaryOut(BaseModel):
    screen: str
    today: date
    soon_days: int
    tiles: list[Tile]
    urgent_title: str
    urgent_action: str
    urgent: list[UrgentRow]


def _gap(day: date | None, today: date, word: str) -> str:
    if day is None:
        return f"{word} 없음"
    if day < today:
        return f"{word} {day} ({(today - day).days}일 지남)"
    if day == today:
        return f"{word} {day} (오늘)"
    return f"{word} {day} ({(day - today).days}일 남음)"


def _due(order: ProductionOrder, days: Days) -> str:
    return f" · {_gap(order.due_date, days.today, '납기')}" if days.due_visible else ""


def _urgent_orders(db: Session, days: Days) -> list[UrgentRow]:
    rows = db.execute(
        select(ProductionOrder, Customer.customer_name)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .where(~_finished(days), ProductionOrder.due_date.is_not(None))
        .order_by(ProductionOrder.due_date, ProductionOrder.id)
        .limit(URGENT_ROWS)
    ).all()
    return [
        UrgentRow(
            id=order.id,
            title=f"{order.order_no} {order.product_name}",
            detail=f"{name}{_due(order, days)}",
            late=order.due_date is not None and order.due_date < days.today,
            q=order.order_no,
        )
        for order, name in rows
    ]


def _urgent_shipments(db: Session, days: Days) -> list[UrgentRow]:
    first = func.coalesce(Shipment.planned_ship_date, ProductionOrder.due_date)
    rows = db.execute(
        select(Shipment, ProductionOrder, Customer.customer_name)
        .join(ProductionOrder, ProductionOrder.id == Shipment.production_order_id)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .where(_NOT_SHIPPED, first.is_not(None))
        .order_by(first, Shipment.id)
        .limit(URGENT_ROWS)
    ).all()
    out = []
    for shipment, order, name in rows:
        dates = (shipment.planned_ship_date, order.due_date)
        late = any(day is not None and day < days.today for day in dates)
        out.append(
            UrgentRow(
                id=shipment.id,
                title=f"{shipment.shipment_no} {order.product_name}",
                detail=(
                    f"{name} · {_gap(shipment.planned_ship_date, days.today, '출하 예정')}"
                    f"{_due(order, days)}"
                ),
                late=late,
                q=shipment.shipment_no,
            )
        )
    return out


def _days_open(claim: Claim, days: Days) -> int:
    return (days.today - claim.received_on).days


def _urgent_claims(db: Session, days: Days) -> list[UrgentRow]:
    rows = db.execute(
        select(Claim, ProductionOrder.product_name, Customer.customer_name)
        .join(Shipment, Shipment.id == Claim.shipment_id)
        .join(ProductionOrder, ProductionOrder.id == Shipment.production_order_id)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .where(Claim.status == "open")
        .order_by(Claim.received_on, Claim.id)
        .limit(URGENT_ROWS)
    ).all()
    return [
        UrgentRow(
            id=claim.id,
            title=f"{claim.claim_no} {product}",
            detail=f"{name} · 접수 {claim.received_on} ({_days_open(claim, days)}일째)",
            late=False,
            q=claim.claim_no,
        )
        for claim, product, name in rows
    ]


def _urgent_estimates(db: Session, days: Days) -> list[UrgentRow]:
    rows = db.execute(
        select(Estimate, open_estimated_count())
        .where(_DRAFT, Estimate.data_source == days.data_kind)
        .order_by(Estimate.updated_at, Estimate.id)
        .limit(URGENT_ROWS)
    ).all()
    return [
        UrgentRow(
            id=row.id,
            title=f"{row.estimate_no} {row.title}",
            detail=(
                f"{row.customer_name or '거래처 없음'}"
                f" · 없음 {shown_missing(days.head_required, row)} · 추정 {open_count}"
            ),
            late=False,
            q=row.estimate_no,
        )
        for row, open_count in rows
    ]


@dataclass(frozen=True)
class Screen:
    """요약 한 개: 어느 메뉴 권한으로, 어느 목록의 어떤 칸을, 급한 순서는 무엇으로."""

    menu: str
    base: str
    tiles: tuple[str, ...]
    urgent_title: str = ""
    urgent_action: str = ""
    urgent: Callable[[Session, Days], list[UrgentRow]] | None = None


SCREENS: dict[str, Screen] = {
    "orders": Screen(
        "PRC",
        "orders",
        ("overdue", "due_soon", "not_started", "in_progress", "completed"),
        "납기가 가까운 순서(끝나지 않은 건)",
        "공정 보기",
        _urgent_orders,
    ),
    "shipments": Screen(
        "SHP",
        "shipments",
        ("ship_today", "ship_week", "overdue", "due_soon", "planned", "shipped_today"),
        "먼저 나가야 하는 순서(출하 전)",
        "이 출하 보기",
        _urgent_shipments,
    ),
    "lot_trace": Screen("SHP", "shipments", ("shipped_week", "with_claim", "overdue")),
    "lots": Screen(
        "INB",
        "lots",
        ("received_today", "received_week", "no_inspection", "inspection_fail"),
    ),
    "lot_history": Screen("INB", "lots", ("received_week", "no_inspection", "inspection_fail")),
    "inspections": Screen("SHP", "inspections", ("today", "week", "fail_week", "fail")),
    "claims": Screen(
        "SHP",
        "claims",
        ("open", "no_cause", "week", "month"),
        "오래된 순서(처리 중)",
        "이 클레임 보기",
        _urgent_claims,
    ),
    "sales_orders": Screen(
        "HUB", "sales_orders", ("today", "week", "due_week", "due_soon", "no_due")
    ),
    "estimates": Screen(
        "QTE",
        "estimates",
        ("draft", "missing", "estimated", "confirmed_week", "confirmed"),
        "오래 손대지 않은 순서(작성 중)",
        "이 견적 열기",
        _urgent_estimates,
    ),
}


def list_summary(screen: str, db: Session, settings: Settings) -> ListSummaryOut:
    """목록 화면 위의 요약. 회사 프로필에 적힌 화면만 있다(없으면 404)."""
    found = SCREENS.get(screen)
    if found is None or screen not in profile_for(settings).list_summaries:
        raise HTTPException(status.HTTP_404_NOT_FOUND, SUMMARY_NOT_FOUND)
    days = days_for(db, settings)
    tiles = []
    for key in found.tiles:
        focus = FOCUSES[found.base][key]
        count = db.scalar(_count_base(found.base, days).where(*focus.conditions(days))) or 0
        tiles.append(
            Tile(
                key=key,
                label=focus.label.replace("{n}", str(days.soon_days)),
                count=count,
                tone=focus.tone,
            )
        )
    return ListSummaryOut(
        screen=screen,
        today=days.today,
        soon_days=days.soon_days,
        tiles=tiles,
        urgent_title=found.urgent_title,
        urgent_action=found.urgent_action,
        urgent=found.urgent(db, days) if found.urgent else [],
    )


def _add_route(name: str, menu: str) -> None:
    """화면마다 주소를 하나씩 만든다(그 화면의 메뉴 읽기 권한으로 막는다)."""
    reader = Annotated[CurrentUser, Depends(require_permission(menu, "read"))]

    def endpoint(_: reader, db: Db, settings: AppSettings) -> ListSummaryOut:
        return list_summary(name, db, settings)

    router.add_api_route(
        f"/list-summary/{name}", endpoint, methods=["GET"], name=f"list_summary_{name}"
    )


for _name, _screen in SCREENS.items():
    _add_route(_name, _screen.menu)
