"""로그인 시도 제한과 접속 주소 판단 (ADM-01).

- 잠금 기준(설정값, [가정]): 최근 login_lock_minutes분 안의 실패가 계정별
  login_max_failures_per_account회, 접속 주소별 login_max_failures_per_address회에 이르면 잠근다.
  마지막 성공 뒤의 실패만 센다(성공하면 다시 0부터).
- 잠긴 동안의 시도는 실패로 더 세지 않는다(계속 두드려도 잠금이 끝없이 늘어나지 않는다).
  가장 오래된 실패가 기간 밖으로 나가면 풀린다.
- 관리자가 계정 잠금을 바로 풀 수 있다(사용자 관리 화면, CLI unlock-user). 시도 기록은 지우지 않고
  계정에 "푼 시각"(users.login_unlocked_at)을 적어 그 뒤의 실패만 센다.
  접속 주소 잠금은 풀지 않는다.
- 잠겼는지는 응답으로 알려 주지 않는다(틀렸을 때와 같은 응답). 감사 로그에만 남긴다.
- 접속 주소: 앞단 프록시가 붙인 값만 믿는다. X-Forwarded-For의 뒤에서 trusted_proxy_hops번째 값을
  쓴다. hops가 0이면 헤더를 보지 않고 직접 붙은 주소를 쓴다. 헤더가 짧거나 값이 주소 형식이
  아니면 직접 붙은 주소로 돌아간다(클라이언트가 지어낸 값을 쓰지 않는다).
- 입력한 아이디·비밀번호는 저장하지 않는다. 없는 아이디에 대한 시도는 접속 주소로만 센다.
"""

import ipaddress
from datetime import datetime, timedelta

from fastapi import Request
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import LoginAttempt, User

FORWARDED_HEADER = "x-forwarded-for"


def _valid_ip(host: str | None) -> str | None:
    if host is None:
        return None
    try:
        return str(ipaddress.ip_address(host.strip()))
    except ValueError:
        return None


def client_address(request: Request, trusted_proxy_hops: int) -> str | None:
    """요청을 보낸 쪽의 주소. 믿을 수 있는 값이 없으면 None."""
    peer = _valid_ip(request.client.host if request.client else None)
    if trusted_proxy_hops <= 0:
        return peer
    # 같은 이름의 헤더가 여러 번 오면 순서대로 이어 붙인 것과 같다
    values = [
        part.strip()
        for header in request.headers.getlist(FORWARDED_HEADER)
        for part in header.split(",")
        if part.strip()
    ]
    if len(values) < trusted_proxy_hops:
        return peer
    return _valid_ip(values[-trusted_proxy_hops]) or peer


def _failures(
    db: Session,
    settings: Settings,
    column: object,
    value: object,
    *,
    unlocked_at: datetime | None = None,
) -> int:
    """마지막 성공 뒤(관리자가 푼 적이 있으면 그 뒤), 잠금 기간 안의 실패 수."""
    since = func.now() - timedelta(minutes=settings.login_lock_minutes)
    last_success = (
        select(func.max(LoginAttempt.created_at))
        .where(column == value, LoginAttempt.succeeded.is_(True))  # type: ignore[arg-type]
        .scalar_subquery()
    )
    stmt = (
        select(func.count())
        .select_from(LoginAttempt)
        .where(
            column == value,  # type: ignore[arg-type]
            LoginAttempt.succeeded.is_(False),
            LoginAttempt.created_at >= since,
            LoginAttempt.created_at > func.coalesce(last_success, func.to_timestamp(0)),
        )
    )
    if unlocked_at is not None:
        stmt = stmt.where(LoginAttempt.created_at > unlocked_at)
    return int(db.scalar(stmt) or 0)


def account_failures(db: Session, settings: Settings, user_id: int) -> int:
    """이 계정의 잠금 판단에 세는 실패 수(마지막 성공·잠금 해제 뒤, 잠금 기간 안)."""
    unlocked_at = db.scalar(select(User.login_unlocked_at).where(User.id == user_id))
    return _failures(db, settings, LoginAttempt.user_id, user_id, unlocked_at=unlocked_at)


def account_locked(db: Session, settings: Settings, user_id: int) -> bool:
    return account_failures(db, settings, user_id) >= settings.login_max_failures_per_account


def unlock_account(db: Session, user_id: int) -> None:
    """계정 잠금을 푼다: 지금까지의 실패를 세지 않게 한다. 시도 기록은 남는다.

    commit은 호출한 쪽이 한다.
    """
    db.execute(update(User).where(User.id == user_id).values(login_unlocked_at=func.now()))


def locked_by(
    db: Session, settings: Settings, user_id: int | None, address: str | None
) -> str | None:
    """잠겨 있으면 사유("account" 또는 "address"), 아니면 None."""
    if user_id is not None:
        if account_locked(db, settings, user_id):
            return "account"
    if address is not None:
        failures = _failures(db, settings, LoginAttempt.client_ip, address)
        if failures >= settings.login_max_failures_per_address:
            return "address"
    return None


def record(db: Session, user_id: int | None, address: str | None, *, succeeded: bool) -> None:
    """시도 한 건을 현재 transaction에 추가한다(commit은 호출한 쪽)."""
    db.add(LoginAttempt(user_id=user_id, client_ip=address, succeeded=succeeded))
