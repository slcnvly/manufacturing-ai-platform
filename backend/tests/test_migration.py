"""migration 테스트 (ADM-01·ADM-02, MST-03·HUB-01·HUB-02, AGT-01·AGT-05, KD-1, QTE-01·02)."""

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.models import Base

# T2 기반 + V0.5 수주 흐름(MST-03, HUB-01, HUB-02) + Agent 이력(AGT-01, AGT-05)
# + KD-1 DB 환경 표식·양식 업로드·견적 경로 기준정보. LOT·재고 없음.
EXPECTED_TABLES = [
    "agent_model_requests",
    "agent_questions",
    "agent_tool_calls",
    "alembic_version",
    "audit_logs",
    "baseline_import_batches",
    "baseline_import_rows",
    "baseline_import_sheets",
    "bom_template_lines",
    "bom_templates",
    "cad_autodesk_runs",
    "cad_drawing_answers",
    "cad_extractions",
    "cad_feature_edits",
    "cad_features",
    "cad_file_contents",
    "cad_files",
    "cad_jobs",
    "cad_vision_runs",
    "claims",
    "code_values",
    "customer_price_terms",
    "customers",
    "drawing_order_links",
    "drawing_revisions",
    "drawings",
    "equipment_status_bits",
    "equipment_telemetry",
    "estimate_value_edits",
    "estimate_values",
    "estimates",
    "ext_status_alarm_events",
    "ext_status_cursors",
    "ext_status_minutes",
    "ext_status_snapshots",
    "field_job_checks",
    "field_job_materials",
    "field_jobs",
    "field_work_segments",
    "generated_bom_lines",
    "generated_boms",
    "grade_rates",
    "inbound_plans",
    "inspection_files",
    "inspection_requirements",
    "inspections",
    "iot_rejected_messages",
    "items",
    "kpi_targets",
    "locations",
    "login_attempts",
    "material_lots",
    "material_usages",
    "measurements",
    "member_list_lines",
    "member_lists",
    "member_specs",
    "notification_reads",
    "notification_rules",
    "notifications",
    "order_drawings",
    "order_import_batches",
    "order_import_files",
    "order_import_rows",
    "process_results",
    "processes",
    "product_models",
    "production_orders",
    "quality_standards",
    "quote_documents",
    "quote_history",
    "quote_history_drawings",
    "quote_option_prices",
    "quote_part_prices",
    "quote_rates",
    "quote_work_standards",
    "rag_chunks",
    "rag_documents",
    "rag_embedding_requests",
    "rule_quote_lines",
    "rule_quotes",
    "sales_orders",
    "sessions",
    "shipment_lines",
    "shipments",
    "site_drawings",
    "site_quote_lines",
    "site_quotes",
    "sites",
    "spec_mappings",
    "system_environment",
    "system_settings",
    "thickness_rules",
    "training_exports",
    "transport_rates",
    "unit_prices",
    "users",
    "weight_rates",
    "work_conditions",
    "work_order_lines",
    "work_order_revisions",
    "work_standards",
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


@pytest.mark.parametrize(
    ("old_marker", "company", "old_real"),
    [
        ("reference", "kyungdong", "reference"),  # branch-scope: 옛 값
        ("onetouch", "onetouch", "onetouch"),  # branch-scope: 옛 값
    ],
)
def test_0011_converts_marker_and_data_source(
    test_engine: Engine, alembic_config: Config, old_marker: str, company: str, old_real: str
) -> None:
    """ADM-04: migration 0011은 이전 표식을 (회사, real)로, 행의 출처 등급을 real로 옮긴다."""
    command.downgrade(alembic_config, "0010")
    try:
        with test_engine.begin() as connection:
            connection.execute(
                text("INSERT INTO system_environment (id, data_environment) VALUES (1, :v)"),
                {"v": old_marker},
            )
            connection.execute(
                text(
                    "INSERT INTO items (item_code, item_name, default_unit, data_source) "
                    "VALUES ('MIG-1', '이전 행', 'EA', :v)"
                ),
                {"v": old_marker},
            )
        command.upgrade(alembic_config, "0011")
        with test_engine.connect() as connection:
            marker = connection.execute(
                text("SELECT company, data_kind FROM system_environment")
            ).one()
            source = connection.execute(text("SELECT data_source FROM items")).scalar_one()
        assert tuple(marker) == (company, "real")
        assert source == "real"
        # 옛 값은 더 넣을 수 없다
        with pytest.raises(IntegrityError), test_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO items (item_code, item_name, default_unit, data_source) "
                    "VALUES ('MIG-2', '옛 값', 'EA', :v)"
                ),
                {"v": old_marker},
            )
        command.downgrade(alembic_config, "0010")
        with test_engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT data_environment FROM system_environment")
                ).scalar_one()
                == old_real
            )
            assert (
                connection.execute(text("SELECT data_source FROM items")).scalar_one() == old_real
            )
    finally:
        with test_engine.begin() as connection:
            connection.execute(text("TRUNCATE items, system_environment CASCADE"))
        command.upgrade(alembic_config, "head")


def test_0011_leaves_company_empty_for_synthetic_marker(
    test_engine: Engine, alembic_config: Config
) -> None:
    """ADM-04: 가상 DB의 회사는 migration이 추측하지 않는다(비워 두고 claim-company로 명시)."""
    command.downgrade(alembic_config, "0010")
    try:
        with test_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO system_environment (id, data_environment) VALUES (1, 'synthetic')"
                )
            )
        command.upgrade(alembic_config, "head")
        with test_engine.connect() as connection:
            marker = connection.execute(
                text("SELECT company, data_kind FROM system_environment")
            ).one()
        assert tuple(marker) == (None, "synthetic")
    finally:
        with test_engine.begin() as connection:
            connection.execute(text("TRUNCATE system_environment"))
        command.upgrade(alembic_config, "head")
