"""migration 테스트: upgrade head 후 public 스키마에는 alembic_version만 있어야 한다."""

from sqlalchemy import Engine, inspect


def test_only_alembic_version_table_exists(test_engine: Engine) -> None:
    table_names = inspect(test_engine).get_table_names(schema="public")

    assert table_names == ["alembic_version"]
