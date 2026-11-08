"""사용자 비밀번호 설정과 세션 무효화 공통 함수 (ADM-01).

API(관리자 재설정, 본인 변경)와 CLI가 함께 사용한다. commit은 호출한 쪽이 한다.
"""

from sqlalchemy import func, update
from sqlalchemy.orm import Session

from app.models import User, UserSession


def set_password(
    db: Session,
    *,
    user_id: int,
    password_hash: str,
    must_change_password: bool,
    updated_by: int | None,
) -> None:
    db.execute(
        update(User)
        .where(User.id == user_id)
        .values(
            password_hash=password_hash,
            must_change_password=must_change_password,
            password_changed_at=func.now(),
            updated_at=func.now(),
            updated_by=updated_by,
        )
        .execution_options(synchronize_session="fetch")
    )


def revoke_sessions(db: Session, *, user_id: int, except_session_id: int | None = None) -> None:
    """사용자의 유효한 세션을 모두 무효화한다. except_session_id는 남긴다."""
    stmt = update(UserSession).where(
        UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
    )
    if except_session_id is not None:
        stmt = stmt.where(UserSession.id != except_session_id)
    db.execute(stmt.values(revoked_at=func.now()))
