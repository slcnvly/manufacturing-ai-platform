"""화면 안 알림 (ADM-03 알림 설정, AGT-04 알림 및 추천).

알림 규칙 5개(고정 목록): 납기 위험, 검사 불합격, 설비 수신 끊김, 클레임 등록, 출하가 막힌 건.
- 규칙마다 켜기·끄기와 받는 역할을 정한다(관리자). 설정이 없으면 기본값(켜짐, 기본 역할) [가정].
- **알림은 누군가 알림 목록을 열 때 만든다**(scan). 따로 도는 일꾼이 없다 [가정]. 같은 일은
  한 번만 알린다(dedupe_key). 검사 불합격·클레임은 최근 LOOKBACK_DAYS일 것만 본다.
- 판정은 화면과 같은 함수를 쓴다: 납기 위험 = 출하현황(dsh_shipping),
  설비 = 설비상태(iot.monitoring), 출하 차단 = 필수 검사 미합격(trace.inspection_gaps).
- 알림 글에는 금액을 넣지 않는다.
- 보내는 곳: 지금은 화면 안 알림뿐이다. 메일·메신저는 deliver()의 한 지점에서 갈라지도록 해 두고
  구현하지 않았다(EXTERNAL_CHANNELS가 비어 있다).
권한: 알림 목록·읽음 = AGT 읽기(모든 역할, 자기 역할이 받는 알림만), 규칙 설정 = ADM.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import profile_for, term, terms
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.dsh_shipping import shipping_status
from app.iot.monitoring import equipment_statuses
from app.models import (
    Claim,
    Customer,
    Inspection,
    MaterialLot,
    Notification,
    NotificationRead,
    NotificationRule,
    ProductionOrder,
    Shipment,
)
from app.permissions import ROLES, require_permission, role_names
from app.trace import inspection_gaps, local_date

router = APIRouter(tags=["notifications"])

Reader = Annotated[CurrentUser, Depends(require_permission("AGT", "read"))]
RuleReader = Annotated[CurrentUser, Depends(require_permission("ADM", "read"))]
RuleWriter = Annotated[CurrentUser, Depends(require_permission("ADM", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

LOOKBACK_DAYS = 30
LIST_LIMIT = 100
EQUIPMENT_WINDOW_MINUTES = 60
NOT_FOUND_DETAIL = "알림을 찾을 수 없습니다."
UNKNOWN_RULE_DETAIL = "없는 알림 규칙입니다."
UNKNOWN_ROLE_DETAIL = "없는 역할입니다."
# 화면 밖으로 보내는 통로(메일·메신저). 구현하지 않았다. 더할 때는 여기에 보내는 함수를 넣는다.
EXTERNAL_CHANNELS: tuple[Callable[["Draft", list[str]], None], ...] = ()


@dataclass(frozen=True)
class RuleSpec:
    code: str
    name: str
    description: str
    default_roles: tuple[str, ...]


RULES: tuple[RuleSpec, ...] = (
    RuleSpec(
        "delivery_risk",
        "납기 위험",
        "납기가 지났는데 출하하지 않았거나, 납기가 가까운데 마지막 공정이 끝나지 않은 "
        "{production_order}",
        ("admin", "production", "logistics"),
    ),
    RuleSpec(
        "inspection_fail", "검사 불합격", "불합격으로 등록된 검사 결과", ("admin", "production")
    ),
    RuleSpec(
        "equipment_stale",
        "설비 수신 끊김",
        "설비에서 오던 수집 값이 정해진 시간 넘게 오지 않음",
        ("admin", "production"),
    ),
    RuleSpec(
        "claim_created",
        "클레임 등록",
        "새로 접수된 클레임",
        ("admin", "production", "logistics"),
    ),
    RuleSpec(
        "shipment_blocked",
        "출하가 막힌 건",
        "출하 예정이 가까운데 출하에 필요한 검사에 합격하지 않은 건",
        ("admin", "production", "logistics"),
    ),
)
RULE_BY_CODE = {rule.code: rule for rule in RULES}


def company_rules(settings: Settings) -> list[RuleSpec]:
    """이 회사가 쓰는 알림 규칙(회사 프로필). 설명의 말은 회사 프로필 값으로 채운다."""
    profile = profile_for(settings)
    words = terms(profile)
    return [
        RuleSpec(rule.code, rule.name, rule.description.format(**words), rule.default_roles)
        for rule in RULES
        if rule.code in profile.notification_rules
    ]


@dataclass(frozen=True)
class Draft:
    rule_code: str
    dedupe_key: str
    title: str
    body: str
    link_path: str | None
    target_ref: str | None


# ---------------------------------------------------------------- 규칙 설정


def rule_state(db: Session, spec: RuleSpec) -> tuple[bool, list[str]]:
    row = db.get(NotificationRule, spec.code)
    if row is None:
        return True, list(spec.default_roles)
    return row.enabled, [r for r in row.roles if r in ROLES]


# ---------------------------------------------------------------- 알림 만들기


def _delivery_risk(db: Session, settings: Settings) -> list[Draft]:
    status_ = shipping_status(db, settings, limit=10_000)
    drafts = []
    for item in status_.pending:
        overdue = item.days_to_due < 0
        if not overdue and item.packed:
            continue
        reason = "overdue" if overdue else "due_soon_unfinished"
        text = (
            f"납기 {item.due_date.isoformat()}가 지났는데 출하하지 않았습니다."
            if overdue
            else f"납기 {item.due_date.isoformat()}까지 {item.days_to_due}일 남았는데 "
            "마지막 공정이 끝나지 않았습니다."
        )
        drafts.append(
            Draft(
                "delivery_risk",
                f"delivery_risk:{item.order_no}:{reason}",
                f"납기 위험: {item.order_no}",
                f"{item.customer_name} · {item.product_name}. {text}",
                "/agt-03",
                item.order_no,
            )
        )
    return drafts


def _inspection_fail(db: Session, settings: Settings) -> list[Draft]:
    profile = profile_for(settings)
    names = {t.code: t.name for t in profile.inspection_types}
    order_word = term(profile, "production_order")
    since = func.now() - timedelta(days=LOOKBACK_DAYS)
    rows = db.execute(
        select(Inspection, ProductionOrder.order_no, MaterialLot.lot_no)
        .outerjoin(ProductionOrder, ProductionOrder.id == Inspection.production_order_id)
        .outerjoin(MaterialLot, MaterialLot.id == Inspection.material_lot_id)
        .where(Inspection.result == "fail", Inspection.inspected_at >= since)
    ).all()
    drafts = []
    for inspection, order_no, lot_no in rows:
        target = order_no or lot_no or ""
        name = names.get(inspection.inspection_type, inspection.inspection_type)
        drafts.append(
            Draft(
                "inspection_fail",
                f"inspection_fail:{inspection.id}",
                f"검사 불합격: {name} {target}",
                f"{name}에서 불합격이 등록됐습니다({order_word if order_no else '원자재 LOT'} "
                f"{target}).",
                "/shp-03",
                target,
            )
        )
    return drafts


def _equipment_stale(db: Session, settings: Settings) -> list[Draft]:
    drafts = []
    for status_ in equipment_statuses(db, settings, EQUIPMENT_WINDOW_MINUTES):
        if not status_.stale:
            continue
        last = status_.last_received_at
        drafts.append(
            Draft(
                "equipment_stale",
                f"equipment_stale:{status_.equipment_code}:{last.isoformat()}",
                f"설비 수신 끊김: {status_.equipment_code}",
                f"설비 {status_.equipment_code}의 수집 값이 "
                f"{settings.iot_stale_after_seconds}초 넘게 오지 않았습니다.",
                "/dsh-03",
                status_.equipment_code,
            )
        )
    return drafts


def _claim_created(db: Session, settings: Settings) -> list[Draft]:
    profile = profile_for(settings)
    since = local_date(func.now()) - LOOKBACK_DAYS
    rows = db.execute(
        select(Claim, Shipment.product_lot_no, Customer.customer_name)
        .join(Shipment, Shipment.id == Claim.shipment_id)
        .join(ProductionOrder, ProductionOrder.id == Shipment.production_order_id)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
        .where(Claim.received_on >= since)
    ).all()
    return [
        Draft(
            "claim_created",
            f"claim_created:{claim.claim_no}",
            f"클레임 접수: {claim.claim_no}",
            f"{customer_name} · 제품 LOT {lot_no} · "
            f"{profile.claim_types.get(claim.claim_type, claim.claim_type)}",
            "/shp-04",
            claim.claim_no,
        )
        for claim, lot_no, customer_name in rows
    ]


def _shipment_blocked(db: Session, settings: Settings) -> list[Draft]:
    from app import business_settings

    required = [t for t in profile_for(settings).inspection_types if t.required_for_shipment]
    if not required:
        return []
    soon = business_settings.int_value(db, settings, "delivery_soon_days")
    today: date = db.scalar(select(local_date(func.now())))  # type: ignore[assignment]
    rows = db.execute(
        select(Shipment, ProductionOrder.order_no)
        .join(ProductionOrder, ProductionOrder.id == Shipment.production_order_id)
        .where(Shipment.shipped_at.is_(None), Shipment.planned_ship_date.is_not(None))
    ).all()
    drafts = []
    for shipment, order_no in rows:
        planned: date | None = shipment.planned_ship_date
        if planned is None or (planned - today).days > soon:
            continue
        gaps = inspection_gaps(db, shipment.production_order_id, required)
        if not gaps:
            continue
        drafts.append(
            Draft(
                "shipment_blocked",
                f"shipment_blocked:{shipment.shipment_no}",
                f"출하가 막힌 건: {order_no}",
                f"출하 예정일 {planned.isoformat()}. 합격하지 않은 검사: "
                f"{', '.join(t.name for t in gaps)}",
                "/shp-01",
                order_no,
            )
        )
    return drafts


SCANNERS: dict[str, Callable[[Session, Settings], list[Draft]]] = {
    "delivery_risk": _delivery_risk,
    "inspection_fail": _inspection_fail,
    "equipment_stale": _equipment_stale,
    "claim_created": _claim_created,
    "shipment_blocked": _shipment_blocked,
}


def deliver(db: Session, draft: Draft, roles: list[str]) -> bool:
    """알림 1건을 보낸다. 화면 안 알림으로 저장하고(이미 있으면 건너뜀) 화면 밖 통로에 넘긴다.

    돌려주는 값: 새로 만들었으면 True.
    """
    created = db.execute(
        insert(Notification)
        .values(
            rule_code=draft.rule_code,
            dedupe_key=draft.dedupe_key,
            title=draft.title[:200],
            body=draft.body[:500],
            link_path=draft.link_path,
            target_ref=draft.target_ref,
            roles=roles,
        )
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
        .returning(Notification.id)
    ).scalar_one_or_none()
    if created is None:
        return False
    for send in EXTERNAL_CHANNELS:  # 메일·메신저(구현하지 않음)
        send(draft, roles)
    return True


def scan(db: Session, settings: Settings) -> int:
    """켜진 규칙을 점검해 새 알림을 만든다. 새로 만든 건수를 돌려준다."""
    created = 0
    for spec in company_rules(settings):
        enabled, roles = rule_state(db, spec)
        if not enabled or not roles:
            continue
        for draft in SCANNERS[spec.code](db, settings):
            created += deliver(db, draft, roles)
    return created


# ---------------------------------------------------------------- API


class NotificationOut(BaseModel):
    id: int
    rule_code: str
    rule_name: str
    title: str
    body: str
    link_path: str | None
    target_ref: str | None
    created_at: datetime
    read: bool


class NotificationList(BaseModel):
    data_kind: DataKind
    unread_count: int
    total: int
    items: list[NotificationOut]


class RuleOut(BaseModel):
    code: str
    name: str
    description: str
    enabled: bool
    roles: list[str]
    default_roles: list[str]
    customized: bool


class RuleList(BaseModel):
    rules: list[RuleOut]
    role_options: list[dict[str, str]]
    # 화면 밖(메일·메신저)으로 보내는 통로 수. 지금 0이다
    external_channel_count: int


class RuleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    roles: list[str] | None = None


def _visible(role: str) -> Any:
    return Notification.roles.contains([role])


def _rule_out(db: Session, spec: RuleSpec) -> RuleOut:
    enabled, roles = rule_state(db, spec)
    return RuleOut(
        code=spec.code,
        name=spec.name,
        description=spec.description,
        enabled=enabled,
        roles=roles,
        default_roles=list(spec.default_roles),
        customized=db.get(NotificationRule, spec.code) is not None,
    )


@router.get("/notifications")
def list_notifications(current: Reader, db: Db, settings: AppSettings) -> NotificationList:
    """내 역할이 받는 알림(최근 먼저). 열 때마다 규칙을 점검해 새 알림을 만든다."""
    scan(db, settings)
    db.commit()
    role = current.user.role
    read_ids = select(NotificationRead.notification_id).where(
        NotificationRead.user_id == current.user.id
    )
    total = db.scalar(select(func.count()).select_from(Notification).where(_visible(role))) or 0
    unread = (
        db.scalar(
            select(func.count())
            .select_from(Notification)
            .where(_visible(role), Notification.id.not_in(read_ids))
        )
        or 0
    )
    rows = db.scalars(
        select(Notification)
        .where(_visible(role))
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(LIST_LIMIT)
    ).all()
    mine = set(db.scalars(read_ids).all())
    return NotificationList(
        data_kind=settings.data_kind,
        unread_count=unread,
        total=total,
        items=[
            NotificationOut(
                id=n.id,
                rule_code=n.rule_code,
                rule_name=RULE_BY_CODE[n.rule_code].name
                if n.rule_code in RULE_BY_CODE
                else n.rule_code,
                title=n.title,
                body=n.body,
                link_path=n.link_path,
                target_ref=n.target_ref,
                created_at=n.created_at,
                read=n.id in mine,
            )
            for n in rows
        ],
    )


def _mark(db: Session, user_id: int, ids: list[int]) -> None:
    if ids:
        db.execute(
            insert(NotificationRead)
            .values([{"notification_id": i, "user_id": user_id} for i in ids])
            .on_conflict_do_nothing()
        )


@router.post("/notifications/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
def mark_read(notification_id: int, current: Reader, db: Db) -> None:
    found = db.scalar(
        select(Notification.id).where(
            Notification.id == notification_id, _visible(current.user.role)
        )
    )
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND_DETAIL)
    _mark(db, current.user.id, [notification_id])
    db.commit()


@router.post("/notifications/read-all", status_code=status.HTTP_204_NO_CONTENT)
def mark_all_read(current: Reader, db: Db) -> None:
    ids = list(db.scalars(select(Notification.id).where(_visible(current.user.role))).all())
    _mark(db, current.user.id, ids)
    db.commit()


@router.get("/adm/notification-rules")
def list_rules(_: RuleReader, db: Db, settings: AppSettings) -> RuleList:
    names = role_names(profile_for(settings).role_labels)
    return RuleList(
        rules=[_rule_out(db, spec) for spec in company_rules(settings)],
        role_options=[{"value": code, "label": name} for code, name in names.items()],
        external_channel_count=len(EXTERNAL_CHANNELS),
    )


@router.patch("/adm/notification-rules/{code}")
def update_rule(
    code: str,
    body: RuleUpdate,
    request: Request,
    current: RuleWriter,
    db: Db,
    settings: AppSettings,
) -> RuleOut:
    spec = {rule.code: rule for rule in company_rules(settings)}.get(code)
    if spec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, UNKNOWN_RULE_DETAIL)
    if body.roles is not None and any(role not in ROLES for role in body.roles):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, UNKNOWN_ROLE_DETAIL)
    enabled, roles = rule_state(db, spec)
    before = {"enabled": enabled, "roles": roles}
    new_enabled = enabled if body.enabled is None else body.enabled
    new_roles = roles if body.roles is None else [r for r in ROLES if r in set(body.roles)]
    after = {"enabled": new_enabled, "roles": new_roles}
    if after == before:
        return _rule_out(db, spec)
    row = db.get(NotificationRule, code)
    if row is None:
        db.add(
            NotificationRule(
                code=code, enabled=new_enabled, roles=new_roles, updated_by=current.user.id
            )
        )
    else:
        row.enabled = new_enabled
        row.roles = new_roles
        row.updated_by = current.user.id
        row.updated_at = func.now()
    db.flush()
    record_audit(
        db,
        AuditContext.from_request(request),
        action="notification_rule.updated",
        target_type="notification_rule",
        target_id=code,
        actor_user_id=current.user.id,
        before=before,
        after=after,
    )
    db.commit()
    return _rule_out(db, spec)
