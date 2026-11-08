"""세션 검증과 현재 사용자 dependency (ADM-01).

만료 판단의 기준 시각은 DB의 now() 하나로 통일한다(앱 시계를 쓰지 않는다. docs/decisions.md).
역할은 세션에 저장하지 않고 매 요청 users 테이블에서 읽는다.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.models import User, UserSession
from app.security import hash_session_token

SESSION_COOKIE_NAME = "session"
# last_seen_at은 마지막 갱신 후 이 시간 이상 지났을 때만 갱신한다(매 요청 UPDATE 방지).
LAST_SEEN_UPDATE_INTERVAL = timedelta(minutes=1)

UNAUTHENTICATED_DETAIL = "로그인이 필요합니다."
PASSWORD_CHANGE_REQUIRED_CODE = "password_change_required"
PASSWORD_CHANGE_REQUIRED_DETAIL = "비밀번호를 변경해야 합니다."


class PasswordChangeRequiredError(Exception):
    """must_change_password 상태의 사용자가 허용되지 않은 API를 호출했다(403)."""


@dataclass(frozen=True)
class CurrentUser:
    user: User
    session_id: int


def find_valid_session(
    db: Session, token: str, settings: Settings
) -> tuple[UserSession, User] | None:
    """유효한 세션과 사용자를 찾는다. 모든 시각 비교는 DB now() 기준."""
    now = func.now()
    idle = timedelta(minutes=settings.session_idle_timeout_minutes)
    row = db.execute(
        select(UserSession, User)
        .join(User, User.id == UserSession.user_id)
        .where(
            UserSession.token_hash == hash_session_token(token),
            UserSession.revoked_at.is_(None),
            now < UserSession.absolute_expires_at,
            UserSession.last_seen_at >= now - idle,
            User.is_active.is_(True),
        )
    ).one_or_none()
    if row is None:
        return None
    return row[0], row[1]


def require_authenticated_allow_password_change(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CurrentUser:
    """로그인만 확인한다. must_change_password 상태도 통과시킨다.

    /auth/me, /auth/password, /auth/logout 세 경로에서만 사용한다
    (tests/test_route_guards.py가 검사).
    """
    token = request.cookies.get(SESSION_COOKIE_NAME)
    found = find_valid_session(db, token, settings) if token else None
    if found is None:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=UNAUTHENTICATED_DETAIL)
    user_session, user = found
    db.execute(
        update(UserSession)
        .where(
            UserSession.id == user_session.id,
            UserSession.last_seen_at < func.now() - LAST_SEEN_UPDATE_INTERVAL,
        )
        .values(last_seen_at=func.now())
    )
    db.commit()
    return CurrentUser(user=user, session_id=user_session.id)


setattr(require_authenticated_allow_password_change, "__password_change_allowed__", True)  # noqa: B010


def require_authenticated(
    current: Annotated[CurrentUser, Depends(require_authenticated_allow_password_change)],
) -> CurrentUser:
    """로그인 + 비밀번호 변경 필요 상태가 아님. 권한 dependency(app/permissions.py)가 사용한다."""
    if current.user.must_change_password:
        raise PasswordChangeRequiredError
    return current
