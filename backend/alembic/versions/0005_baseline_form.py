"""KD-1: DB 환경 표식, 기초데이터 양식 업로드, 견적 경로 기준정보 (HUB-01, MST-03, QTE)

- system_environment: DB 환경 표식(1행)
- baseline_import_batches/sheets/rows: 여러 시트 양식 업로드(원본 파일은 저장하지 않음)
- code_values, locations, processes, product_models, bom_templates, bom_template_lines,
  quote_rates, drawings, drawing_revisions, drawing_order_links, quote_history
- customers: 거래처 구분·유형 열, items: 자재 속성 열(모두 NULL 허용, HUB-01 동작 영향 없음)

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-11

"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DATA_SOURCE = "data_source IN ('synthetic', 'reference', 'onetouch')"


def _now(name: str) -> "sa.Column[Any]":
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _id() -> "sa.Column[Any]":
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False)


def _source(table: str, *, updated: bool = True) -> list[Any]:
    """data_source, source_batch_id, created_at(, updated_at)와 공통 제약."""
    items: list[Any] = [
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column("source_batch_id", sa.BigInteger(), nullable=True),
        _now("created_at"),
    ]
    if updated:
        items.append(_now("updated_at"))
    items += [
        sa.CheckConstraint(DATA_SOURCE, name=op.f(f"ck_{table}_data_source")),
        sa.ForeignKeyConstraint(
            ["source_batch_id"],
            ["baseline_import_batches.id"],
            name=op.f(f"fk_{table}_source_batch_id_baseline_import_batches"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
    ]
    return items


def upgrade() -> None:
    op.create_table(
        "system_environment",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("data_environment", sa.String(length=16), nullable=False),
        _now("created_at"),
        sa.CheckConstraint("id = 1", name=op.f("ck_system_environment_single_row")),
        sa.CheckConstraint(
            "data_environment IN ('synthetic', 'reference', 'onetouch')",
            name=op.f("ck_system_environment_data_environment"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_system_environment")),
    )

    # ---- 양식 업로드
    op.create_table(
        "baseline_import_batches",
        _id(),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("skipped_sheets", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("uploaded_by", sa.BigInteger(), nullable=False),
        _now("uploaded_at"),
        sa.Column("cancelled_by", sa.BigInteger(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(DATA_SOURCE, name=op.f("ck_baseline_import_batches_data_source")),
        sa.CheckConstraint(
            "status IN ('preview', 'completed', 'cancelled')",
            name=op.f("ck_baseline_import_batches_status"),
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"],
            ["users.id"],
            name=op.f("fk_baseline_import_batches_uploaded_by_users"),
        ),
        sa.ForeignKeyConstraint(
            ["cancelled_by"],
            ["users.id"],
            name=op.f("fk_baseline_import_batches_cancelled_by_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_baseline_import_batches")),
    )
    op.create_index(
        "uq_baseline_import_batches_active_sha256",
        "baseline_import_batches",
        ["file_sha256"],
        unique=True,
        postgresql_where=sa.text("status IN ('preview', 'completed')"),
    )
    op.create_index(
        "ix_baseline_import_batches_uploaded_at", "baseline_import_batches", ["uploaded_at"]
    )
    op.create_table(
        "baseline_import_sheets",
        _id(),
        sa.Column("batch_id", sa.BigInteger(), nullable=False),
        sa.Column("sheet_name", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("total_rows", sa.Integer(), nullable=False),
        sa.Column("error_rows", sa.Integer(), nullable=False),
        sa.Column("warning_rows", sa.Integer(), nullable=False),
        sa.Column("insert_rows", sa.Integer(), nullable=False),
        sa.Column("update_rows", sa.Integer(), nullable=False),
        sa.Column("unchanged_rows", sa.Integer(), nullable=False),
        sa.Column("excluded_rows", sa.Integer(), server_default="0", nullable=False),
        sa.Column("confirmed_by", sa.BigInteger(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('preview', 'confirmed', 'cancelled')",
            name=op.f("ck_baseline_import_sheets_status"),
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["baseline_import_batches.id"],
            name=op.f("fk_baseline_import_sheets_batch_id_baseline_import_batches"),
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by"],
            ["users.id"],
            name=op.f("fk_baseline_import_sheets_confirmed_by_users"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_baseline_import_sheets")),
        sa.UniqueConstraint(
            "batch_id", "sheet_name", name=op.f("uq_baseline_import_sheets_batch_id")
        ),
    )
    op.create_table(
        "baseline_import_rows",
        _id(),
        sa.Column("batch_id", sa.BigInteger(), nullable=False),
        sa.Column("sheet_name", sa.String(length=50), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("raw_values", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("parsed", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("errors", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("warnings", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_valid", sa.Boolean(), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=True),
        sa.Column("changes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("excluded", sa.Boolean(), server_default="false", nullable=False),
        sa.CheckConstraint(
            "action IS NULL OR action IN ('insert', 'update', 'unchanged')",
            name=op.f("ck_baseline_import_rows_action"),
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["baseline_import_batches.id"],
            name=op.f("fk_baseline_import_rows_batch_id_baseline_import_batches"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_baseline_import_rows")),
        sa.UniqueConstraint(
            "batch_id", "sheet_name", "row_number", name=op.f("uq_baseline_import_rows_batch_id")
        ),
    )

    # ---- 기준정보
    op.create_table(
        "code_values",
        _id(),
        sa.Column("group_name", sa.String(length=50), nullable=False),
        sa.Column("value", sa.String(length=100), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        *_source("code_values"),
        sa.UniqueConstraint("group_name", "value", name=op.f("uq_code_values_group_name")),
    )
    op.create_table(
        "locations",
        _id(),
        sa.Column("location_code", sa.String(length=50), nullable=False),
        sa.Column("location_name", sa.String(length=200), nullable=False),
        sa.Column("location_type", sa.String(length=50), nullable=True),
        sa.Column("related_process_code", sa.String(length=50), nullable=True),
        sa.Column("related_process_id", sa.BigInteger(), nullable=True),
        sa.Column("building_area", sa.String(length=200), nullable=True),
        sa.Column("remarks", sa.String(length=1000), nullable=True),
        *_source("locations"),
        sa.UniqueConstraint("location_code", name=op.f("uq_locations_location_code")),
    )
    op.create_table(
        "processes",
        _id(),
        sa.Column("process_code", sa.String(length=50), nullable=False),
        sa.Column("process_name", sa.String(length=100), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("standard_hours", sa.Numeric(), nullable=True),
        sa.Column("work_center_id", sa.BigInteger(), nullable=True),
        sa.Column("collection_method", sa.String(length=50), nullable=True),
        sa.Column("collected_items", sa.String(length=500), nullable=True),
        sa.Column("work_standard_no", sa.String(length=100), nullable=True),
        sa.Column("smartpad_order", sa.Boolean(), nullable=True),
        sa.Column("remarks", sa.String(length=1000), nullable=True),
        *_source("processes"),
        sa.CheckConstraint("sequence >= 1", name=op.f("ck_processes_sequence_positive")),
        sa.ForeignKeyConstraint(
            ["work_center_id"],
            ["locations.id"],
            name=op.f("fk_processes_work_center_id_locations"),
        ),
        sa.UniqueConstraint("process_code", name=op.f("uq_processes_process_code")),
    )
    # 위치 ↔ 공정 상호 참조: 공정 테이블을 만든 뒤 위치 쪽 FK를 단다.
    op.create_foreign_key(
        op.f("fk_locations_related_process_id_processes"),
        "locations",
        "processes",
        ["related_process_id"],
        ["id"],
    )

    op.add_column("customers", sa.Column("partner_type", sa.String(length=50), nullable=True))
    op.add_column("customers", sa.Column("partner_kind", sa.String(length=50), nullable=True))

    op.add_column("items", sa.Column("material_grade", sa.String(length=100), nullable=True))
    op.add_column("items", sa.Column("material_form", sa.String(length=50), nullable=True))
    op.add_column("items", sa.Column("thickness_mm", sa.Numeric(), nullable=True))
    op.add_column("items", sa.Column("spec", sa.String(length=200), nullable=True))
    op.add_column("items", sa.Column("primary_supplier_id", sa.BigInteger(), nullable=True))
    op.add_column("items", sa.Column("heat_no_managed", sa.Boolean(), nullable=True))
    op.add_column("items", sa.Column("safety_stock", sa.Numeric(), nullable=True))
    op.add_column("items", sa.Column("default_location_id", sa.BigInteger(), nullable=True))
    op.add_column("items", sa.Column("remarks", sa.String(length=1000), nullable=True))
    op.create_foreign_key(
        op.f("fk_items_primary_supplier_id_customers"),
        "items",
        "customers",
        ["primary_supplier_id"],
        ["id"],
    )
    op.create_foreign_key(
        op.f("fk_items_default_location_id_locations"),
        "items",
        "locations",
        ["default_location_id"],
        ["id"],
    )

    op.create_table(
        "product_models",
        _id(),
        sa.Column("model_code", sa.String(length=50), nullable=False),
        sa.Column("model_name", sa.String(length=200), nullable=False),
        sa.Column("product_family", sa.String(length=50), nullable=True),
        sa.Column("capacity_range", sa.String(length=100), nullable=True),
        sa.Column("design_pressure", sa.String(length=100), nullable=True),
        sa.Column("design_temperature", sa.String(length=100), nullable=True),
        sa.Column("main_material", sa.String(length=100), nullable=True),
        sa.Column("cad_category", sa.String(length=200), nullable=True),
        sa.Column("operating_status", sa.String(length=20), nullable=True),
        sa.Column("remarks", sa.String(length=1000), nullable=True),
        *_source("product_models"),
        sa.UniqueConstraint("model_code", name=op.f("uq_product_models_model_code")),
    )
    op.create_table(
        "bom_templates",
        _id(),
        sa.Column("template_code", sa.String(length=50), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("model_id", sa.BigInteger(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("base_capacity", sa.String(length=100), nullable=True),
        sa.Column("source_order_nos", sa.String(length=500), nullable=True),
        sa.Column("remarks", sa.String(length=1000), nullable=True),
        *_source("bom_templates"),
        sa.CheckConstraint("version >= 1", name=op.f("ck_bom_templates_version_positive")),
        sa.ForeignKeyConstraint(
            ["model_id"],
            ["product_models.id"],
            name=op.f("fk_bom_templates_model_id_product_models"),
        ),
        sa.UniqueConstraint(
            "template_code", "version", name=op.f("uq_bom_templates_template_code")
        ),
    )
    op.create_table(
        "bom_template_lines",
        _id(),
        sa.Column("template_id", sa.BigInteger(), nullable=False),
        sa.Column("part", sa.String(length=50), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("base_quantity", sa.Numeric(), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("quantity_formula", sa.String(length=500), nullable=True),
        sa.Column("main_process_id", sa.BigInteger(), nullable=False),
        sa.Column("detection_class", sa.String(length=100), nullable=True),
        sa.Column("remarks", sa.String(length=1000), nullable=True),
        *_source("bom_template_lines"),
        sa.CheckConstraint(
            "base_quantity >= 0", name=op.f("ck_bom_template_lines_base_quantity_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["bom_templates.id"],
            name=op.f("fk_bom_template_lines_template_id_bom_templates"),
        ),
        sa.ForeignKeyConstraint(
            ["item_id"], ["items.id"], name=op.f("fk_bom_template_lines_item_id_items")
        ),
        sa.ForeignKeyConstraint(
            ["main_process_id"],
            ["processes.id"],
            name=op.f("fk_bom_template_lines_main_process_id_processes"),
        ),
        sa.UniqueConstraint(
            "template_id", "part", "item_id", name=op.f("uq_bom_template_lines_template_id")
        ),
    )
    op.create_table(
        "quote_rates",
        _id(),
        sa.Column("rate_type", sa.String(length=50), nullable=False),
        sa.Column("target_code", sa.String(length=100), nullable=False),
        sa.Column("target_name", sa.String(length=200), nullable=True),
        sa.Column("unit_price", sa.Numeric(), nullable=False),
        sa.Column("price_unit", sa.String(length=50), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("basis", sa.String(length=500), nullable=True),
        sa.Column("remarks", sa.String(length=1000), nullable=True),
        *_source("quote_rates"),
        sa.CheckConstraint("unit_price >= 0", name=op.f("ck_quote_rates_unit_price_non_negative")),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to >= valid_from", name=op.f("ck_quote_rates_valid_range")
        ),
        sa.UniqueConstraint(
            "rate_type", "target_code", "valid_from", name=op.f("uq_quote_rates_rate_type")
        ),
    )
    op.create_table(
        "drawings",
        _id(),
        sa.Column("drawing_no", sa.String(length=100), nullable=False),
        *_source("drawings", updated=False),
        sa.UniqueConstraint("drawing_no", name=op.f("uq_drawings_drawing_no")),
    )
    op.create_table(
        "drawing_revisions",
        _id(),
        sa.Column("drawing_id", sa.BigInteger(), nullable=False),
        sa.Column("revision", sa.String(length=50), nullable=False),
        sa.Column("manufacturing_no", sa.String(length=100), nullable=True),
        sa.Column("model_id", sa.BigInteger(), nullable=True),
        sa.Column("drawing_type", sa.String(length=50), nullable=False),
        sa.Column("is_latest", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("file_format", sa.String(length=20), nullable=False),
        sa.Column("has_dwg_original", sa.Boolean(), nullable=True),
        sa.Column("file_name", sa.String(length=500), nullable=True),
        sa.Column("remarks", sa.String(length=1000), nullable=True),
        *_source("drawing_revisions"),
        sa.ForeignKeyConstraint(
            ["drawing_id"], ["drawings.id"], name=op.f("fk_drawing_revisions_drawing_id_drawings")
        ),
        sa.ForeignKeyConstraint(
            ["model_id"],
            ["product_models.id"],
            name=op.f("fk_drawing_revisions_model_id_product_models"),
        ),
        sa.UniqueConstraint("drawing_id", "revision", name=op.f("uq_drawing_revisions_drawing_id")),
    )
    op.create_index(
        "uq_drawing_revisions_latest",
        "drawing_revisions",
        ["drawing_id"],
        unique=True,
        postgresql_where=sa.text("is_latest"),
    )
    op.create_table(
        "drawing_order_links",
        _id(),
        sa.Column("revision_id", sa.BigInteger(), nullable=False),
        sa.Column("order_no", sa.String(length=100), nullable=False),
        *_source("drawing_order_links", updated=False),
        sa.ForeignKeyConstraint(
            ["revision_id"],
            ["drawing_revisions.id"],
            name=op.f("fk_drawing_order_links_revision_id_drawing_revisions"),
        ),
        sa.UniqueConstraint(
            "revision_id", "order_no", name=op.f("uq_drawing_order_links_revision_id")
        ),
    )
    op.create_table(
        "quote_history",
        _id(),
        sa.Column("quote_no", sa.String(length=100), nullable=False),
        sa.Column("quote_date", sa.Date(), nullable=False),
        sa.Column("order_no", sa.String(length=100), nullable=True),
        sa.Column("is_ordered", sa.Boolean(), nullable=True),
        sa.Column("customer_id", sa.BigInteger(), nullable=True),
        sa.Column("model_id", sa.BigInteger(), nullable=True),
        sa.Column("drawing_no", sa.String(length=100), nullable=True),
        sa.Column("main_material", sa.String(length=100), nullable=True),
        sa.Column("total_weight_kg", sa.Numeric(), nullable=True),
        sa.Column("main_dimensions", sa.String(length=200), nullable=True),
        sa.Column("quote_amount", sa.Numeric(), nullable=False),
        sa.Column("actual_cost", sa.Numeric(), nullable=True),
        sa.Column("source_file_name", sa.String(length=500), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        *_source("quote_history"),
        sa.CheckConstraint(
            "quote_amount >= 0", name=op.f("ck_quote_history_quote_amount_non_negative")
        ),
        sa.CheckConstraint(
            "actual_cost IS NULL OR actual_cost >= 0",
            name=op.f("ck_quote_history_actual_cost_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name=op.f("fk_quote_history_customer_id_customers")
        ),
        sa.ForeignKeyConstraint(
            ["model_id"],
            ["product_models.id"],
            name=op.f("fk_quote_history_model_id_product_models"),
        ),
        sa.UniqueConstraint("quote_no", name=op.f("uq_quote_history_quote_no")),
    )
    op.create_index("ix_quote_history_quote_date", "quote_history", ["quote_date"])


def downgrade() -> None:
    op.drop_index("ix_quote_history_quote_date", table_name="quote_history")
    op.drop_table("quote_history")
    op.drop_table("drawing_order_links")
    op.drop_index("uq_drawing_revisions_latest", table_name="drawing_revisions")
    op.drop_table("drawing_revisions")
    op.drop_table("drawings")
    op.drop_table("quote_rates")
    op.drop_table("bom_template_lines")
    op.drop_table("bom_templates")
    op.drop_table("product_models")
    op.drop_constraint(op.f("fk_items_default_location_id_locations"), "items", type_="foreignkey")
    op.drop_constraint(op.f("fk_items_primary_supplier_id_customers"), "items", type_="foreignkey")
    for column in (
        "remarks",
        "default_location_id",
        "safety_stock",
        "heat_no_managed",
        "primary_supplier_id",
        "spec",
        "thickness_mm",
        "material_form",
        "material_grade",
    ):
        op.drop_column("items", column)
    op.drop_column("customers", "partner_kind")
    op.drop_column("customers", "partner_type")
    op.drop_constraint(
        op.f("fk_locations_related_process_id_processes"), "locations", type_="foreignkey"
    )
    op.drop_table("processes")
    op.drop_table("locations")
    op.drop_table("code_values")
    op.drop_table("baseline_import_rows")
    op.drop_table("baseline_import_sheets")
    op.drop_index("ix_baseline_import_batches_uploaded_at", table_name="baseline_import_batches")
    op.drop_index("uq_baseline_import_batches_active_sha256", table_name="baseline_import_batches")
    op.drop_table("baseline_import_batches")
    op.drop_table("system_environment")
