"""비밀번호 해싱·정책과 세션 토큰 (ADM-01).

- 비밀번호는 설정(생성·재설정·본인 변경·CLI)과 검증(로그인·현재 비밀번호 확인) 모두에서
  NFKC 정규화 후 길이 검사와 해싱을 한다. (완성형/조합형 한글을 같은 비밀번호로 취급)
- 비밀번호, 토큰, 해시는 로그에 남기지 않는다. 이 모듈은 아무것도 로그로 출력하지 않는다.
"""

import hashlib
import secrets
import unicodedata
from functools import lru_cache

from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from app.config import Settings

# 요청 본문에서 받는 비밀번호 원문 길이 상한(정규화 전). 해싱 비용 공격을 막기 위한 입력 상한이며,
# 실제 정책 길이(password_max_length)는 정규화 후에 따로 검사한다.
RAW_PASSWORD_INPUT_MAX = 1024


class PasswordPolicyError(ValueError):
    """비밀번호가 길이 정책을 만족하지 않는다. 메시지에 비밀번호를 넣지 않는다."""


@lru_cache
def _hasher() -> PasswordHash:
    return PasswordHash((Argon2Hasher(),))


def normalize_password(password: str) -> str:
    return unicodedata.normalize("NFKC", password)


def check_password_policy(password: str, settings: Settings) -> str:
    """정규화한 비밀번호를 돌려준다. 정책 위반이면 PasswordPolicyError."""
    normalized = normalize_password(password)
    if not settings.password_min_length <= len(normalized) <= settings.password_max_length:
        raise PasswordPolicyError(
            f"비밀번호는 {settings.password_min_length}자 이상 "
            f"{settings.password_max_length}자 이하여야 합니다."
        )
    return normalized


def hash_password(password: str, settings: Settings) -> str:
    """정책 검사 후 해시를 만든다."""
    return _hasher().hash(check_password_policy(password, settings))


def verify_password(password: str, password_hash: str, settings: Settings) -> bool:
    normalized = normalize_password(password)
    if len(normalized) > settings.password_max_length:
        # 정책보다 긴 입력은 해싱하지 않는다. 시간 차이를 줄이려고 더미 검증은 수행한다.
        verify_dummy_password()
        return False
    return _hasher().verify(normalized, password_hash)


@lru_cache
def _dummy_hash() -> str:
    # 실행할 때마다 새로 만드는 임의 값의 해시. 어떤 입력과도 일치하지 않는다.
    return _hasher().hash(secrets.token_urlsafe(32))


def verify_dummy_password() -> None:
    """존재하지 않는 아이디로 로그인할 때도 해시 검증 시간을 소비해 응답 시간 차이를 줄인다."""
    _hasher().verify(secrets.token_urlsafe(16), _dummy_hash())


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
