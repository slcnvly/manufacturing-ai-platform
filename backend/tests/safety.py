"""테스트 DB 안전장치.

테스트와 테스트용 migration은 DB에 접속하기 전에 반드시 이 함수를 먼저 통과해야 한다.
오류 메시지에는 URL 전체나 비밀번호를 넣지 않는다.
"""

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

TEST_DATABASE_SUFFIX = "_test"
DEFAULT_POSTGRES_PORT = 5432


class UnsafeTestDatabaseError(RuntimeError):
    """테스트를 실행하면 안 되는 DB 설정일 때 발생한다."""


def _parse(url: str, variable_name: str) -> URL:
    try:
        return make_url(url)
    except ArgumentError:
        raise UnsafeTestDatabaseError(f"{variable_name} 값을 URL로 해석할 수 없습니다.") from None


def _database_identity(url: URL) -> tuple[str, int, str]:
    """같은 DB인지 비교하기 위한 (호스트, 포트, DB 이름). 사용자명과 비밀번호는 비교하지 않는다."""
    host = (url.host or "").lower()
    port = url.port or DEFAULT_POSTGRES_PORT
    return (host, port, url.database or "")


def validate_test_database_url(test_database_url: str | None, database_url: str | None) -> str:
    """검사를 통과한 TEST_DATABASE_URL을 돌려준다. 통과하지 못하면 예외를 던진다."""
    if not test_database_url:
        raise UnsafeTestDatabaseError(
            "TEST_DATABASE_URL이 설정되지 않았습니다. "
            "테스트는 DATABASE_URL로 대체하지 않으며 TEST_DATABASE_URL만 사용합니다."
        )

    test_url = _parse(test_database_url, "TEST_DATABASE_URL")
    database_name = test_url.database or ""
    if not database_name.endswith(TEST_DATABASE_SUFFIX):
        raise UnsafeTestDatabaseError(
            f"TEST_DATABASE_URL의 DB 이름은 '{TEST_DATABASE_SUFFIX}'로 끝나야 합니다 "
            f"(현재: '{database_name}')."
        )

    if database_url:
        app_url = _parse(database_url, "DATABASE_URL")
        if _database_identity(test_url) == _database_identity(app_url):
            raise UnsafeTestDatabaseError(
                "TEST_DATABASE_URL과 DATABASE_URL이 같은 DB(호스트, 포트, DB 이름)를 가리킵니다."
            )

    return test_database_url
