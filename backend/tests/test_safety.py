"""테스트 DB 안전장치(validate_test_database_url) 테스트. DB에 접속하지 않는다."""

import pytest

from tests.safety import UnsafeTestDatabaseError, validate_test_database_url

APP_URL = "postgresql+psycopg://app:apppw1@db:5432/app"
TEST_URL = "postgresql+psycopg://app:apppw1@db-test:5432/app_test"


def test_accepts_valid_test_database_url() -> None:
    assert validate_test_database_url(TEST_URL, APP_URL) == TEST_URL


@pytest.mark.parametrize("value", [None, ""])
def test_rejects_empty_url(value: str | None) -> None:
    with pytest.raises(UnsafeTestDatabaseError, match="TEST_DATABASE_URL"):
        validate_test_database_url(value, APP_URL)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://app:apppw1@db-test:5432/app",
        "postgresql+psycopg://app:apppw1@db-test:5432/app_test_backup",
        "postgresql+psycopg://app:apppw1@db-test:5432/",
    ],
)
def test_rejects_name_without_test_suffix(url: str) -> None:
    with pytest.raises(UnsafeTestDatabaseError, match="_test"):
        validate_test_database_url(url, APP_URL)


def test_rejects_same_url_as_database_url() -> None:
    same = "postgresql+psycopg://app:apppw1@db:5432/app_test"
    with pytest.raises(UnsafeTestDatabaseError, match="같은 DB"):
        validate_test_database_url(same, same)


def test_rejects_same_database_with_different_user() -> None:
    app_url = "postgresql+psycopg://app:apppw1@db:5432/app_test"
    test_url = "postgresql+psycopg://other:otherpw2@db:5432/app_test"
    with pytest.raises(UnsafeTestDatabaseError, match="같은 DB"):
        validate_test_database_url(test_url, app_url)


def test_rejects_same_database_with_implicit_default_port() -> None:
    app_url = "postgresql+psycopg://app:apppw1@DB:5432/app_test"
    test_url = "postgresql+psycopg://app:apppw1@db/app_test"
    with pytest.raises(UnsafeTestDatabaseError, match="같은 DB"):
        validate_test_database_url(test_url, app_url)


def test_error_message_does_not_contain_password() -> None:
    url = "postgresql+psycopg://app:Secret9Value@db-test:5432/app"
    with pytest.raises(UnsafeTestDatabaseError) as exc_info:
        validate_test_database_url(url, APP_URL)
    assert "Secret9Value" not in str(exc_info.value)
