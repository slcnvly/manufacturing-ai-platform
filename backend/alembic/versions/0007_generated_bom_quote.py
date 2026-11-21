"""QTE-2: 템플릿 상세 시스템용 산식, 생성 BOM·규칙 원가 (QTE-04, QTE-03)

- bom_template_lines: system_quantity_formula, system_volume_formula(NULL 허용, 기존 행 영향 없음)
- generated_boms, generated_bom_lines, rule_quotes, rule_quote_lines

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-13

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _id() -> "sa.Column[object]":
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False)


def _jsonb(name: str) -> "sa.Column[object]":
    return sa.Column(name, postgresql.JSONB(astext_type=sa.Text()), nullable=False)


def _now(name: str) -> "sa.Column[object]":
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _fk(column: str, table: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}")
    )


def upgrade() -> None:
    op.add_column(
        "bom_template_lines",
        sa.Column("system_quantity_formula", sa.String(length=500), nullable=True),
    )
    op.add_column(
        "bom_template_lines",
        sa.Column("system_volume_formula", sa.String(length=500), nullable=True),
    )
    op.create_table(
        "generated_boms",
        _id(),
        sa.Column("file_id", sa.BigInteger(), nullable=False),
        sa.Column("template_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        _jsonb("variables"),
        _jsonb("notes"),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        _now("created_at"),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'reference', 'onetouch')",
            name=op.f("ck_generated_boms_data_source"),
        ),
        sa.CheckConstraint(
            "status IN ('complete', 'incomplete', 'no_template')",
            name=op.f("ck_generated_boms_status"),
        ),
        _fk("file_id", "generated_boms", "cad_files"),
        _fk("template_id", "generated_boms", "bom_templates"),
        _fk("created_by", "generated_boms", "users"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_generated_boms")),
    )
    op.create_index("ix_generated_boms_file_id", "generated_boms", ["file_id"])
    op.create_table(
        "generated_bom_lines",
        _id(),
        sa.Column("bom_id", sa.BigInteger(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("template_line_id", sa.BigInteger(), nullable=False),
        sa.Column("part", sa.String(length=50), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("quantity", sa.Numeric(), nullable=True),
        sa.Column("quantity_source", sa.String(length=16), nullable=False),
        sa.Column("quantity_formula", sa.String(length=500), nullable=True),
        sa.Column("volume_mm3", sa.Numeric(), nullable=True),
        sa.Column("density_g_cm3", sa.Numeric(), nullable=True),
        sa.Column("weight_kg", sa.Numeric(), nullable=True),
        sa.Column("main_process_id", sa.BigInteger(), nullable=False),
        _jsonb("missing"),
        sa.Column("note", sa.String(length=200), nullable=True),
        sa.CheckConstraint(
            "quantity_source IN ('formula', 'base', 'missing')",
            name=op.f("ck_generated_bom_lines_quantity_source"),
        ),
        _fk("bom_id", "generated_bom_lines", "generated_boms"),
        _fk("template_line_id", "generated_bom_lines", "bom_template_lines"),
        _fk("item_id", "generated_bom_lines", "items"),
        _fk("main_process_id", "generated_bom_lines", "processes"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_generated_bom_lines")),
        sa.UniqueConstraint("bom_id", "line_no", name=op.f("uq_generated_bom_lines_bom_id")),
    )
    op.create_table(
        "rule_quotes",
        _id(),
        sa.Column("bom_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("price_date", sa.Date(), nullable=False),
        sa.Column("subtotal_amount", sa.Numeric(), nullable=True),
        sa.Column("total_amount", sa.Numeric(), nullable=True),
        _jsonb("settings_snapshot"),
        _now("created_at"),
        sa.CheckConstraint(
            "status IN ('complete', 'incomplete')", name=op.f("ck_rule_quotes_status")
        ),
        _fk("bom_id", "rule_quotes", "generated_boms"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rule_quotes")),
        sa.UniqueConstraint("bom_id", name=op.f("uq_rule_quotes_bom_id")),
    )
    op.create_table(
        "rule_quote_lines",
        _id(),
        sa.Column("quote_id", sa.BigInteger(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("target_code", sa.String(length=100), nullable=False),
        sa.Column("description", sa.String(length=200), nullable=False),
        sa.Column("basis_quantity", sa.Numeric(), nullable=True),
        sa.Column("basis_unit", sa.String(length=50), nullable=True),
        sa.Column("rate_id", sa.BigInteger(), nullable=True),
        sa.Column("unit_price", sa.Numeric(), nullable=True),
        sa.Column("price_unit", sa.String(length=50), nullable=True),
        sa.Column("amount", sa.Numeric(), nullable=True),
        _jsonb("missing"),
        sa.CheckConstraint(
            "kind IN ('material', 'labor', 'indirect')", name=op.f("ck_rule_quote_lines_kind")
        ),
        _fk("quote_id", "rule_quote_lines", "rule_quotes"),
        _fk("rate_id", "rule_quote_lines", "quote_rates"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rule_quote_lines")),
        sa.UniqueConstraint("quote_id", "line_no", name=op.f("uq_rule_quote_lines_quote_id")),
    )


def downgrade() -> None:
    op.drop_table("rule_quote_lines")
    op.drop_table("rule_quotes")
    op.drop_table("generated_bom_lines")
    op.drop_index("ix_generated_boms_file_id", table_name="generated_boms")
    op.drop_table("generated_boms")
    op.drop_column("bom_template_lines", "system_volume_formula")
    op.drop_column("bom_template_lines", "system_quantity_formula")
