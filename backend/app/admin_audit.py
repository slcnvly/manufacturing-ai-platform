"""감사 로그 조회 API (ADM-02). admin 역할만 사용할 수 있다.

추가 전용(append-only): 조회 API만 있고 수정·삭제 API는 만들지 않는다.
"""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.db import get_db
from app.models import AuditLog, User
from app.permissions import require_admin

router = APIRouter(prefix="/admin", tags=["admin"])

MAX_PAGE_SIZE = 100


class AuditLogOut(BaseModel):
    id: int
    occurred_at: datetime
    actor_user_id: int | None
    actor_login_id: str | None
    action: str
    target_type: str
    target_id: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    client_ip: str | None
    request_id: str


class AuditLogPage(BaseModel):
    items: list[AuditLogOut]
    total: int
    page: int
    page_size: int


@router.get("/audit-logs")
def list_audit_logs(
    _: Annotated[CurrentUser, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
    occurred_from: Annotated[AwareDatetime | None, Query(alias="from")] = None,
    occurred_to: Annotated[AwareDatetime | None, Query(alias="to")] = None,
    actor_user_id: int | None = None,
    action: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> AuditLogPage:
    """기간(from 이상, to 미만)·사용자·action 필터, 최신순 페이지네이션."""
    conditions = []
    if occurred_from is not None:
        conditions.append(AuditLog.occurred_at >= occurred_from)
    if occurred_to is not None:
        conditions.append(AuditLog.occurred_at < occurred_to)
    if actor_user_id is not None:
        conditions.append(AuditLog.actor_user_id == actor_user_id)
    if action is not None:
        conditions.append(AuditLog.action == action)

    total = db.scalar(select(func.count()).select_from(AuditLog).where(*conditions)) or 0
    rows = db.execute(
        select(AuditLog, User.login_id)
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(*conditions)
        .order_by(AuditLog.occurred_at.desc(), AuditLog.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    items = [
        AuditLogOut(
            id=log.id,
            occurred_at=log.occurred_at,
            actor_user_id=log.actor_user_id,
            actor_login_id=login_id,
            action=log.action,
            target_type=log.target_type,
            target_id=log.target_id,
            before=log.before,
            after=log.after,
            client_ip=None if log.client_ip is None else str(log.client_ip),
            request_id=log.request_id,
        )
        for log, login_id in rows
    ]
    return AuditLogPage(items=items, total=total, page=page, page_size=page_size)
