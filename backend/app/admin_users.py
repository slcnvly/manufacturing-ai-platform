"""사용자 관리 API (ADM-01). admin 역할만 사용할 수 있다.

- 삭제 API는 없다. 비활성화(is_active=false)로 대신한다.
- 어떤 변경 후에도 활성 admin이 최소 1명 남아야 한다.
  자기 자신의 비활성화·admin 역할 제거는 항상 거부한다.
- 역할 변경·비활성화는 transaction 안에서 고정 번호의 advisory lock을 먼저 잡고
  활성 admin 수를 확인한다(두 관리자가 동시에 서로를 강등해도 하나만 성공).
- 남는 활성 admin 수 검사는 2차 방어선이다. 요청자 자신이 활성 admin이고 자기 자신은
  바꿀 수 없으므로 정상 순서에서는 0명이 되지 않으며, 경합 시에는 lock 뒤 요청자 재확인이 막는다.
"""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import login_guard
from app.audit import AuditContext, record_audit, user_snapshot
from app.auth_deps import CurrentUser
from app.company import profile_for
from app.config import Settings, get_settings
from app.db import get_db
from app.models import User
from app.permissions import ADMIN_ROLE, FORBIDDEN_DETAIL, ROLES, require_admin, role_names
from app.security import RAW_PASSWORD_INPUT_MAX, PasswordPolicyError, hash_password
from app.user_ops import revoke_sessions, set_password

router = APIRouter(prefix="/admin", tags=["admin"])

# 관리자 보호 규칙 검사를 직렬화하는 advisory lock 번호(이 용도 전용 고정값).
ADMIN_GUARD_LOCK_KEY = 7_310_001

# 아이디: 영문 소문자로 저장한다(로그인 시 입력값도 소문자로 바꿔 비교).
LOGIN_ID_PATTERN = r"^[a-z0-9][a-z0-9._-]{2,63}$"

DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]

UNKNOWN_ROLE_DETAIL = "알 수 없는 역할입니다."
DUPLICATE_LOGIN_ID_DETAIL = "이미 사용 중인 아이디입니다."
USER_NOT_FOUND_DETAIL = "사용자를 찾을 수 없습니다."
SELF_PROTECTION_DETAIL = "자기 자신을 비활성화하거나 관리자 권한을 제거할 수 없습니다."
LAST_ADMIN_DETAIL = "활성 관리자가 최소 1명 있어야 합니다."
NOT_LOCKED_DETAIL = "잠겨 있지 않은 계정입니다."
SELF_RESET_DETAIL = "본인 비밀번호는 비밀번호 변경 화면에서 바꿉니다."


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    login_id: str
    display_name: str
    role: str
    is_active: bool
    must_change_password: bool
    password_changed_at: datetime
    created_at: datetime
    updated_at: datetime
    # 로그인 실패가 쌓여 지금 잠겨 있는가(계정 기준. 접속 주소 잠금은 여기에 나오지 않는다)
    login_locked: bool = False


class RoleOut(BaseModel):
    code: str
    name: str


class UserCreate(BaseModel):
    login_id: str = Field(pattern=LOGIN_ID_PATTERN)
    display_name: DisplayName
    role: str
    password: SecretStr = Field(min_length=1, max_length=RAW_PASSWORD_INPUT_MAX)


class UserUpdate(BaseModel):
    display_name: DisplayName | None = None
    role: str | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _no_explicit_null(self) -> "UserUpdate":
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"{name}에 null을 보낼 수 없습니다.")
        return self


class PasswordReset(BaseModel):
    new_password: SecretStr = Field(min_length=1, max_length=RAW_PASSWORD_INPUT_MAX)


def _bad_request(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def _hash_or_400(password: SecretStr, settings: Settings) -> str:
    try:
        return hash_password(password.get_secret_value(), settings)
    except PasswordPolicyError as exc:
        raise _bad_request(str(exc)) from None


def _get_user_or_404(db: Session, user_id: int, *, for_update: bool = False) -> User:
    stmt = select(User).where(User.id == user_id).execution_options(populate_existing=True)
    if for_update:
        stmt = stmt.with_for_update()
    user = db.scalars(stmt).one_or_none()
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=USER_NOT_FOUND_DETAIL)
    return user


@router.get("/roles")
def list_roles(
    _: Annotated[CurrentUser, Depends(require_admin)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[RoleOut]:
    # 역할 코드·권한은 공통이고 표시 이름만 회사 프로필에서 바꿀 수 있다.
    names = role_names(profile_for(settings).role_labels)
    return [RoleOut(code=code, name=name) for code, name in names.items()]


@router.get("/users")
def list_users(
    _: Annotated[CurrentUser, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> list[UserOut]:
    users = db.scalars(select(User).order_by(User.id)).all()
    rows = [UserOut.model_validate(u) for u in users]
    for row in rows:
        row.login_locked = login_guard.account_locked(db, settings, row.id)
    return rows


@router.post("/users", status_code=status.HTTP_201_CREATED)
def create_user(
    body: UserCreate,
    request: Request,
    current: Annotated[CurrentUser, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> UserOut:
    if body.role not in ROLES:
        raise _bad_request(UNKNOWN_ROLE_DETAIL)
    if db.scalar(select(User.id).where(User.login_id == body.login_id)) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE_LOGIN_ID_DETAIL)
    user = User(
        login_id=body.login_id,
        display_name=body.display_name,
        password_hash=_hash_or_400(body.password, settings),
        role=body.role,
        # 관리자가 정한 초기 비밀번호는 임시 비밀번호로 본다. 첫 로그인 후 본인이 바꿔야 한다.
        must_change_password=True,
        created_by=current.user.id,
        updated_by=current.user.id,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE_LOGIN_ID_DETAIL
        ) from None
    db.refresh(user)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="user.created",
        target_type="user",
        target_id=user.id,
        actor_user_id=current.user.id,
        after=user_snapshot(user),
    )
    db.commit()
    return UserOut.model_validate(user)


@router.patch("/users/{user_id}")
def update_user(
    user_id: int,
    body: UserUpdate,
    request: Request,
    current: Annotated[CurrentUser, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> UserOut:
    changes: dict[str, Any] = body.model_dump(exclude_unset=True)
    if "role" in changes and changes["role"] not in ROLES:
        raise _bad_request(UNKNOWN_ROLE_DETAIL)
    actor_id = current.user.id

    # 1) 관리자 보호 규칙 검사를 직렬화한다. lock은 이 transaction이 끝날 때 풀린다.
    db.execute(select(func.pg_advisory_xact_lock(ADMIN_GUARD_LOCK_KEY)))
    # 2) lock을 잡은 뒤 요청한 관리자가 아직 활성 admin인지 다시 확인한다
    #    (기다리는 동안 다른 요청이 이 관리자를 강등했을 수 있음).
    actor = db.execute(select(User.role, User.is_active).where(User.id == actor_id)).one_or_none()
    if actor is None or not actor.is_active or actor.role != ADMIN_ROLE:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN_DETAIL)

    target = _get_user_or_404(db, user_id, for_update=True)
    new_role: str = changes.get("role", target.role)
    new_active: bool = changes.get("is_active", target.is_active)
    stays_admin = new_active and new_role == ADMIN_ROLE

    if target.id == actor_id and not stays_admin:
        raise _bad_request(SELF_PROTECTION_DETAIL)
    # 3) 활성 admin을 잃는 변경이면 남는 활성 admin 수를 확인한다.
    if target.is_active and target.role == ADMIN_ROLE and not stays_admin:
        remaining = db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.is_active.is_(True), User.role == ADMIN_ROLE, User.id != target.id)
        )
        if not remaining:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=LAST_ADMIN_DETAIL)

    before = user_snapshot(target)
    role_changed = new_role != target.role
    deactivated = target.is_active and not new_active
    other_changed = changes.get("display_name", target.display_name) != target.display_name or (
        not target.is_active and new_active
    )
    if not (role_changed or deactivated or other_changed):
        db.rollback()
        return UserOut.model_validate(target)

    db.execute(
        update(User)
        .where(User.id == target.id)
        .values(
            display_name=changes.get("display_name", target.display_name),
            role=new_role,
            is_active=new_active,
            updated_by=actor_id,
            updated_at=func.now(),
        )
        .execution_options(synchronize_session="fetch")
    )
    after = user_snapshot(target)

    ctx = AuditContext.from_request(request)
    actions = []
    if other_changed:
        actions.append("user.updated")
    if role_changed:
        actions.append("user.role_changed")
    if deactivated:
        actions.append("user.deactivated")
        revoke_sessions(db, user_id=target.id)
    for action in actions:
        record_audit(
            db,
            ctx,
            action=action,
            target_type="user",
            target_id=target.id,
            actor_user_id=actor_id,
            before=before,
            after=after,
        )
    db.commit()
    db.refresh(target)
    return UserOut.model_validate(target)


@router.post("/users/{user_id}/reset-password", status_code=status.HTTP_204_NO_CONTENT)
def reset_password(
    user_id: int,
    body: PasswordReset,
    request: Request,
    current: Annotated[CurrentUser, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    """관리자가 임시 비밀번호를 설정한다.

    대상 사용자의 모든 세션을 무효화하고, 다음 로그인 시 비밀번호를 바꾸게 한다.
    """
    if user_id == current.user.id:
        raise _bad_request(SELF_RESET_DETAIL)
    target = _get_user_or_404(db, user_id, for_update=True)
    new_hash = _hash_or_400(body.new_password, settings)
    before = user_snapshot(target)
    set_password(
        db,
        user_id=target.id,
        password_hash=new_hash,
        must_change_password=True,
        updated_by=current.user.id,
    )
    revoke_sessions(db, user_id=target.id)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="user.password_reset",
        target_type="user",
        target_id=target.id,
        actor_user_id=current.user.id,
        before=before,
        after=user_snapshot(target),
    )
    db.commit()


@router.post("/users/{user_id}/unlock-login", status_code=status.HTTP_204_NO_CONTENT)
def unlock_login(
    user_id: int,
    request: Request,
    current: Annotated[CurrentUser, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    """로그인 실패로 잠긴 계정을 바로 푼다. 비밀번호와 세션은 건드리지 않는다.

    접속 주소 잠금은 풀지 않는다(같은 주소에서 여러 계정을 두드린 경우는 기간이 지나야 풀린다).
    """
    target = _get_user_or_404(db, user_id, for_update=True)
    failures = login_guard.account_failures(db, settings, target.id)
    if failures < settings.login_max_failures_per_account:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_LOCKED_DETAIL)
    login_guard.unlock_account(db, target.id)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="user.login_unlocked",
        target_type="user",
        target_id=target.id,
        actor_user_id=current.user.id,
        after={"failures": failures},
    )
    db.commit()
