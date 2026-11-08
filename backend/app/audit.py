"""감사 로그 기록 공통 함수 (ADM-02).

사용법: 업무 변경과 같은 DB 세션(transaction)에서 record_audit()를 호출한 뒤 함께 commit한다.
변경이 rollback되면 감사 로그도 함께 rollback된다.

before/after에는 명시적 필드 목록으로 만든 스냅샷(user_snapshot 등)만 넣는다.
strip_sensitive()는 실수로 민감 키가 들어왔을 때를 대비한 보조 수단이다.
"""

import ipaddress
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from app.models import AuditLog, User

# 키 이름에 이 문자열이 들어 있으면 before/after에서 제거한다(대소문자 무시).
SENSITIVE_KEY_PARTS = ("password", "token", "secret", "hash")
# 위 문자열을 포함하지만 비밀값이 아닌 상태 필드(명시적 예외)
NON_SENSITIVE_KEYS = frozenset({"must_change_password", "password_changed_at"})

USER_SNAPSHOT_FIELDS = (
    "id",
    "login_id",
    "display_name",
    "role",
    "is_active",
    "must_change_password",
)


@dataclass(frozen=True)
class AuditContext:
    request_id: str
    client_ip: str | None

    @classmethod
    def from_request(cls, request: Request) -> "AuditContext":
        # request_id는 미들웨어(app/middleware.py)가 서버에서 생성한 값이다.
        request_id: str = request.state.request_id
        host = request.client.host if request.client else None
        return cls(request_id=request_id, client_ip=_valid_ip(host))

    @classmethod
    def for_cli(cls) -> "AuditContext":
        return cls(request_id=uuid.uuid4().hex, client_ip=None)


def _valid_ip(host: str | None) -> str | None:
    if host is None:
        return None
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return None


def _is_sensitive_key(key: object) -> bool:
    name = str(key).lower()
    if name in NON_SENSITIVE_KEYS:
        return False
    return any(part in name for part in SENSITIVE_KEY_PARTS)


def strip_sensitive(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: strip_sensitive(v) for k, v in value.items() if not _is_sensitive_key(k)}
    if isinstance(value, list):
        return [strip_sensitive(v) for v in value]
    return value


def user_snapshot(user: User) -> dict[str, Any]:
    return {field: getattr(user, field) for field in USER_SNAPSHOT_FIELDS}


def record_audit(
    db: Session,
    ctx: AuditContext,
    *,
    action: str,
    target_type: str,
    target_id: int | str | None = None,
    actor_user_id: int | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    """감사 로그 한 건을 현재 transaction에 추가한다. commit은 호출한 쪽이 한다."""
    db.add(
        AuditLog(
            actor_user_id=actor_user_id,
            action=action,
            target_type=target_type,
            target_id=None if target_id is None else str(target_id),
            before=None if before is None else strip_sensitive(before),
            after=None if after is None else strip_sensitive(after),
            client_ip=ctx.client_ip,
            request_id=ctx.request_id,
        )
    )
