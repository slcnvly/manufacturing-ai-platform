"""운영 설정 검사: 배포 환경(APP_ENV=production)에서 안전하지 않은 설정이면 기동하지 않는다.

  python -m app.production_check        문제를 출력하고, 있으면 종료 코드 1

배포용 이미지의 기동 명령이 migration보다 먼저 부른다. 개발 환경(APP_ENV=development)에서는
검사하지 않는다. 출력에는 설정 이름과 이유만 쓴다(값은 쓰지 않는다).
"""

import sys
from urllib.parse import urlsplit

from app.config import Settings, get_settings

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})  # noqa: S104


def problems(settings: Settings) -> list[str]:
    """운영 환경에서 고쳐야 하는 설정 목록(빈 목록이면 통과)."""
    found: list[str] = []
    if not settings.session_cookie_secure:
        found.append("SESSION_COOKIE_SECURE: 세션 쿠키는 HTTPS에서만 보내야 한다(true).")
    if settings.api_docs_enabled:
        found.append("API_DOCS_ENABLED: API 문서는 꺼야 한다(false).")
    origins = settings.allowed_origin_set
    if not origins:
        found.append("ALLOWED_ORIGINS: 허용 출처가 비어 있다.")
    for origin in sorted(origins):
        parts = urlsplit(origin)
        if parts.scheme != "https" or not parts.hostname or parts.hostname in LOCAL_HOSTS:
            found.append("ALLOWED_ORIGINS: 허용 출처는 https 주소(접속 도메인)만 둔다.")
            break
        if parts.path not in ("", "/") or parts.query or parts.fragment:
            found.append("ALLOWED_ORIGINS: 허용 출처에는 경로를 붙이지 않는다.")
            break
    if settings.trusted_proxy_hops < 1:
        found.append(
            "TRUSTED_PROXY_HOPS: 앞단 프록시 수를 1 이상으로 둔다"
            "(0이면 모든 접속이 프록시 주소로 기록되고 주소별 잠금이 한꺼번에 걸린다)."
        )
    return found


def main() -> int:
    settings = get_settings()
    if settings.app_env != "production":
        print("운영 설정 검사: 개발 환경이라 건너뜁니다(APP_ENV=development).")
        return 0
    found = problems(settings)
    for line in found:
        print(f"운영 설정 문제 - {line}", file=sys.stderr)
    if found:
        return 1
    print("운영 설정 검사 통과")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
