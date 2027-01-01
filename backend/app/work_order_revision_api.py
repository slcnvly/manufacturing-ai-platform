"""작업지시서 새 판 (PRC-01, QTE-03): 견적이 바뀐 현장의 작업지시를 마지막 견적에 맞춘다.

현장 단위 견적 구조를 쓰는 회사에서만 열린다(없으면 404). 먼저 미리 보고(GET) 바꾼다(POST).

- 아직 만들지 않은 작업지시: 줄을 새 견적의 것으로 바꾸고 판을 올린다. 앞 판은 "바뀜"으로 남는다.
  새 견적에 없으면 작업지시에서 빠지고 번호와 내용만 남는다.
- 이미 만들기 시작한 작업지시(현장 작업, 실적, 투입, 검사, 출하, 다발번호, "만들었음"이 하나라도
  있는 것): 손대지 않는다. 늘어난 물량만 새 작업지시로 만들고, 줄어든 물량은 알리기만 한다.
- 줄은 이름 × 길이로 견준다.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.config import Settings
from app.estimate import WorkError, kit_for
from app.models import (
    Base,
    MemberList,
    MemberSpec,
    ProductionOrder,
    Site,
    WorkOrderLine,
    WorkOrderRevision,
)
from app.site_order_api import (
    AppSettings,
    Db,
    FinalQuote,
    Need,
    PrcRead,
    PrcWrite,
    SiteWorkOrdersOut,
    _site,
    _site_work_orders,
    add_site_order,
    add_work_order_lines,
    final_quote,
    member_needs,
)

router = APIRouter(tags=["site-orders"])

NO_ORDERS = "이 현장에는 바꿀 작업지시가 없습니다."
NO_QUOTE = "이 현장의 최종 견적이 없습니다."
LIST_NOT_CONFIRMED = "새 견적의 부재 목록을 먼저 확정해 주세요."
ALREADY_LATEST = "작업지시가 이미 마지막 견적과 같습니다."
OTHER_QUOTE = (
    "견적번호가 지금 작업지시의 것과 다릅니다. 앞 견적의 개정이 아니라 추가 물량의 견적이면 "
    "바꾸지 마세요. 앞 견적의 물량이 빠집니다."
)
CHANGED_MEANWHILE = "그 사이에 견적이나 작업지시가 바뀌었습니다. 다시 확인해 주세요."

Kind = Literal["changed", "new", "extra", "dropped", "same", "started", "short"]
Key = tuple[str | None, int | None]


def _started(db: Session, order: ProductionOrder, lines: list[WorkOrderLine]) -> bool:
    """만들기 시작했는가: 이 작업지시를 가리키는 자료가 하나라도 있거나 줄에 표시가 있다."""
    if any(line.is_produced or line.bundle_no for line in lines):
        return True
    own = {WorkOrderLine.__tablename__, WorkOrderRevision.__tablename__}
    for table in Base.metadata.tables.values():
        if table.name in own:
            continue
        for column in table.columns:
            if any(key.target_fullname == "production_orders.id" for key in column.foreign_keys):
                if db.scalar(select(column).where(column == order.id).limit(1)) is not None:
                    return True
    return False


@dataclass
class Step:
    """작업지시 하나에 할 일. order가 없으면 새로 만든다."""

    kind: Kind
    key: Key
    order: ProductionOrder | None = None
    lines: list[Need] = field(default_factory=list)
    before: Decimal | None = None
    after: Decimal | None = None


def _total(lines: list[Need]) -> Decimal:
    return sum((line.quantity for line in lines), Decimal(0))


def _needs_of(lines: list[WorkOrderLine]) -> list[Need]:
    return [Need(line.name, line.length_mm, line.quantity) for line in lines]


def _steps(
    db: Session, orders: list[ProductionOrder], wanted: dict[tuple[str | None, int], list[Need]]
) -> list[Step]:
    lines_of: dict[int, list[WorkOrderLine]] = defaultdict(list)
    for line in db.scalars(
        select(WorkOrderLine)
        .where(WorkOrderLine.production_order_id.in_([o.id for o in orders]))
        .order_by(WorkOrderLine.production_order_id, WorkOrderLine.line_no)
    ):
        lines_of[line.production_order_id].append(line)
    groups: dict[Key, list[ProductionOrder]] = defaultdict(list)
    for order in orders:
        groups[(order.zone, order.spec_id)].append(order)

    steps: list[Step] = []
    keys: list[Key] = list(groups) + [key for key in wanted if key not in groups]
    for key in keys:
        started = [o for o in groups.get(key, []) if _started(db, o, lines_of[o.id])]
        waiting = [o for o in groups.get(key, []) if o not in started]
        # 이미 만들기 시작한 수량을 새 견적의 수량에서 뺀다
        made: dict[tuple[str, Decimal], Decimal] = defaultdict(Decimal)
        for order in started:
            for line in lines_of[order.id]:
                made[(line.name, line.length_mm)] += line.quantity
        left: list[Need] = []
        for need in wanted.get((key[0], key[1]), []) if key[1] is not None else []:
            used = min(made[(need.name, need.length_mm)], need.quantity)
            made[(need.name, need.length_mm)] -= used
            if need.quantity > used:
                left.append(Need(need.name, need.length_mm, need.quantity - used))
        over = sum(made.values(), Decimal(0))
        for index, order in enumerate(started):
            total = _total(_needs_of(lines_of[order.id]))
            # 줄어든 물량은 마지막 작업지시에 한 번만 알린다
            short = over > 0 and index == len(started) - 1
            steps.append(
                Step(
                    "short" if short else "started",
                    key,
                    order,
                    before=total,
                    after=total - over if short else total,
                )
            )
        for index, order in enumerate(waiting):
            now = _needs_of(lines_of[order.id])
            if index == 0 and left:
                kind: Kind = "same" if now == left else "changed"
                steps.append(Step(kind, key, order, left, _total(now), _total(left)))
            else:
                steps.append(Step("dropped", key, order, before=_total(now)))
        if left and not waiting:
            kind = "extra" if started else "new"
            steps.append(Step(kind, key, lines=left, after=_total(left)))
    return steps


@dataclass
class Plan:
    site: Site
    source: FinalQuote
    orders: list[ProductionOrder]
    steps: list[Step]
    warnings: list[str]

    @property
    def needed(self) -> bool:
        return any(order.quote_no != self.source.label for order in self.orders)


def make_plan(db: Session, settings: Settings, site: Site) -> Plan:
    """바꿀 것을 셈만 한다. 바꿀 수 없으면 WorkError."""
    orders = list(
        db.scalars(
            select(ProductionOrder)
            .where(ProductionOrder.site_id == site.id)
            .order_by(ProductionOrder.work_order_seq)
        )
    )
    if not orders:
        raise WorkError(NO_ORDERS)
    source = final_quote(db, settings, site)
    if source is None:
        raise WorkError(NO_QUOTE)
    member_list = db.get(MemberList, source.member_list_id)
    if member_list is None or member_list.status != "confirmed":
        raise WorkError(LIST_NOT_CONFIRMED)
    kit = kit_for(settings)
    warnings = (
        kit.work_warnings(db, source.estimate)
        if source.estimate is not None and kit is not None and kit.work_warnings is not None
        else []
    )
    # 개정이 아니라 따로 낸 견적이면 앞 견적의 물량이 빠질 수 있다
    number = source.label.rpartition("-")[0]
    others = {o.quote_no.rpartition("-")[0] for o in orders if o.quote_no} - {number}
    if others:
        warnings = [OTHER_QUOTE, *warnings]
    steps = _steps(db, orders, member_needs(db, settings, site, member_list.id))
    return Plan(site, source, orders, steps, warnings)


class StepOut(BaseModel):
    kind: Kind
    zone: str | None
    spec_code: str | None
    work_order_no: str | None
    revision: int | None
    before_quantity: Decimal | None
    after_quantity: Decimal | None


class PlanOut(BaseModel):
    # 바꿀 것이 있는가(작업지시의 견적과 마지막 견적이 다른가)
    needed: bool
    # 지금 작업지시의 견적과 마지막 견적("번호-n판")
    made_from: str | None = None
    final: str | None = None
    steps: list[StepOut] = []
    warnings: list[str] = []
    # 지금 바꿀 수 없으면 그 까닭
    blocked: str | None = None


class HistoryOut(BaseModel):
    work_order_no: str | None
    revision: int
    status: str
    quote_no: str | None
    product_name: str
    planned_quantity: Decimal | None
    line_count: int
    replaced_at: datetime


@router.get("/prc/sites/{site_id}/work-orders/revision")
def preview_revision(site_id: int, current: PrcRead, db: Db, settings: AppSettings) -> PlanOut:
    """견적이 바뀌었는지와, 새 판으로 바꾸면 작업지시마다 어떻게 되는지 미리 본다."""
    site = _site(db, settings, site_id)
    try:
        plan = make_plan(db, settings, site)
    except WorkError as exc:
        # 작업지시나 최종 견적이 없으면 바꿀 일 자체가 없다
        waiting = str(exc) == LIST_NOT_CONFIRMED
        return PlanOut(needed=waiting, blocked=str(exc))
    return PlanOut(
        needed=plan.needed,
        made_from=next(
            (o.quote_no for o in plan.orders if o.quote_no != plan.source.label),
            plan.source.label,
        ),
        final=plan.source.label,
        steps=[_step_out(db, step) for step in plan.steps] if plan.needed else [],
        warnings=plan.warnings if plan.needed else [],
    )


def _step_out(db: Session, step: Step) -> StepOut:
    spec = db.get(MemberSpec, step.key[1]) if step.key[1] is not None else None
    return StepOut(
        kind=step.kind,
        zone=step.key[0],
        spec_code=None if spec is None else spec.spec_code,
        work_order_no=None if step.order is None else step.order.work_order_no,
        revision=None if step.order is None else step.order.revision,
        before_quantity=step.before,
        after_quantity=step.after,
    )


@router.get("/prc/sites/{site_id}/work-orders/history")
def list_history(
    site_id: int, current: PrcRead, db: Db, settings: AppSettings
) -> dict[str, list[HistoryOut]]:
    """바뀌기 전의 작업지시서(최근 것부터)."""
    site = _site(db, settings, site_id)
    rows = db.scalars(
        select(WorkOrderRevision)
        .where(WorkOrderRevision.site_id == site.id)
        .order_by(WorkOrderRevision.id.desc())
    )
    return {
        "items": [
            HistoryOut(
                work_order_no=row.work_order_no,
                revision=row.revision,
                status=row.status,
                quote_no=row.quote_no,
                product_name=row.product_name,
                planned_quantity=row.planned_quantity,
                line_count=len(row.lines),
                replaced_at=row.replaced_at,
            )
            for row in rows
        ]
    }


class RevisionIn(BaseModel):
    # 미리 본 마지막 견적. 그 사이에 바뀌었으면 409
    final: str


def _keep(db: Session, site: Site, order: ProductionOrder, state: str, user_id: int) -> None:
    """바꾸기 전의 작업지시서를 남긴다."""
    lines = db.scalars(
        select(WorkOrderLine)
        .where(WorkOrderLine.production_order_id == order.id)
        .order_by(WorkOrderLine.line_no)
    )
    db.add(
        WorkOrderRevision(
            site_id=site.id,
            production_order_id=None if state == "dropped" else order.id,
            status=state,
            order_no=order.order_no,
            work_order_seq=order.work_order_seq,
            work_order_no=order.work_order_no,
            revision=order.revision,
            quote_no=order.quote_no,
            product_name=order.product_name,
            planned_quantity=order.planned_quantity,
            lines=[
                {
                    "name": line.name,
                    "length_mm": str(line.length_mm),
                    "quantity": str(line.quantity),
                }
                for line in lines
            ],
            replaced_by=user_id,
        )
    )
    db.flush()


def _next_seq(db: Session, order_no: str) -> int:
    """그 수주 안의 다음 순번. 새 판에서 빠진 작업지시의 순번도 다시 쓰지 않는다."""
    used = [
        db.scalar(select(func.max(model.work_order_seq)).where(model.order_no == order_no)) or 0
        for model in (ProductionOrder, WorkOrderRevision)
    ]
    return max(used) + 1


@router.post("/prc/sites/{site_id}/work-orders/revision")
def apply_revision(
    site_id: int,
    body: RevisionIn,
    request: Request,
    current: PrcWrite,
    db: Db,
    settings: AppSettings,
) -> SiteWorkOrdersOut:
    """미리 본 대로 바꾼다. 하나라도 안 되면 모두 그대로다."""
    _site(db, settings, site_id)
    site = db.get(Site, site_id, with_for_update=True)
    assert site is not None
    # 바꾸는 동안 현장에서 그 작업을 시작하지 못하게 작업지시를 잠근다
    db.scalars(
        select(ProductionOrder)
        .where(ProductionOrder.site_id == site.id)
        .order_by(ProductionOrder.id)
        .with_for_update()
    ).all()
    try:
        plan = make_plan(db, settings, site)
        if plan.source.label != body.final:
            raise WorkError(CHANGED_MEANWHILE)
        if not plan.needed:
            raise WorkError(ALREADY_LATEST)
        counts = _apply(db, settings, plan, current.user.id)
    except WorkError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    record_audit(
        db,
        AuditContext.from_request(request),
        action="site_work_orders.revised",
        target_type="site",
        target_id=site.id,
        actor_user_id=current.user.id,
        after={"site_no": site.site_no, "quote_no": plan.source.label, **counts},
    )
    db.commit()
    return _site_work_orders(db, settings, site)


def _apply(db: Session, settings: Settings, plan: Plan, user_id: int) -> dict[str, Any]:
    # 새 작업지시는 이 현장의 작업지시가 쓰던 수주번호·납기를 그대로 쓴다.
    # 첫 작업지시가 빠질 수도 있어 값을 먼저 읽어 둔다
    model = plan.orders[0]
    order_no, drawing_no = model.order_no, model.drawing_no
    order_confirmed_at = model.order_confirmed_at
    due_date, planned_ship_date = model.due_date, model.planned_ship_date
    estimate_id = None if plan.source.estimate is None else plan.source.estimate.id
    counts: dict[str, int] = defaultdict(int)
    for step in plan.steps:
        counts[step.kind] += 1
        order = step.order
        if step.kind in ("changed", "dropped"):
            assert order is not None
            _keep(db, plan.site, order, step.kind, user_id)
            db.execute(delete(WorkOrderLine).where(WorkOrderLine.production_order_id == order.id))
        if step.kind == "dropped":
            assert order is not None
            # 앞 판의 기록은 남기고 연결만 끊는다
            for old in db.scalars(
                select(WorkOrderRevision).where(WorkOrderRevision.production_order_id == order.id)
            ):
                old.production_order_id, old.status = None, "dropped"
            db.flush()
            db.delete(order)
            db.flush()
            continue
        if step.kind in ("new", "extra"):
            zone, spec_id = step.key
            assert spec_id is not None
            add_site_order(
                db,
                settings,
                plan.site,
                seq=_next_seq(db, order_no),
                zone=zone,
                spec_id=spec_id,
                lines=step.lines,
                order_no=order_no,
                quote_no=plan.source.label,
                drawing_no=drawing_no,
                order_confirmed_at=order_confirmed_at,
                due_date=due_date,
                planned_ship_date=planned_ship_date,
                estimate_id=estimate_id,
            )
            continue
        assert order is not None
        if step.kind == "changed":
            order.revision += 1
            order.planned_quantity = _total(step.lines)
            add_work_order_lines(db, order, step.lines)
        order.quote_no = plan.source.label
        order.estimate_id = estimate_id
        order.updated_at = datetime.now(UTC)
    db.flush()
    return dict(counts)
