"""migration 테스트 (ADM-01, ADM-02 기반 테이블, MST-03·HUB-01·HUB-02 테이블, pgvector 확장)."""

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect, text

from app.models import Base

# T2 기반 테이블 + V0.5 수주 흐름 테이블(MST-03, HUB-01, HUB-02). LOT·재고 테이블은 아직 없다.
EXPECTED_TABLES = [
    "alembic_version",
    "audit_logs",
    "customers",
    "items",
    "order_import_batches",
    "order_import_files",
    "order_import_rows",
    "sales_orders",
    "sessions",
    "users",
]


def _tables(engine: Engine) -> list[str]:
    return sorted(inspect(engine).get_table_names(schema="public"))


def _has_vector(engine: Engine) -> bool:
    with engine.connect() as connection:
        found = connection.execute(
            text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")
        ).scalar_one_or_none()
    return found is not None


def test_tables_match_definition(test_engine: Engine) -> None:
    assert _tables(test_engine) == EXPECTED_TABLES


def test_vector_extension_exists(test_engine: Engine) -> None:
    assert _has_vector(test_engine)


def test_models_match_migration(test_engine: Engine) -> None:
    """ORM 모델(app/models.py)과 migration 결과 스키마가 다르지 않아야 한다."""
    with test_engine.connect() as connection:
        diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    assert diff == []


def test_upgrade_downgrade_roundtrip(test_engine: Engine, alembic_config: Config) -> None:
    command.downgrade(alembic_config, "base")
    assert _tables(test_engine) == ["alembic_version"]
    assert not _has_vector(test_engine)

    command.upgrade(alembic_config, "head")
    assert _tables(test_engine) == EXPECTED_TABLES
    assert _has_vector(test_engine)
