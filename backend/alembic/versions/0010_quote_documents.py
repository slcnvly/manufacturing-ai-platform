"""QTE-3: 규칙 원가로 만든 견적서 (QTE-03)

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-13

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _fk(column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_quote_documents_{column}_{target}")
    )


def upgrade() -> None:
    op.create_table(
        "quote_documents",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("quote_no", sa.String(length=40), nullable=False),
        sa.Column("bom_id", sa.BigInteger(), nullable=False),
        sa.Column("rule_quote_id", sa.BigInteger(), nullable=False),
        sa.Column("file_id", sa.BigInteger(), nullable=False),
        sa.Column("customer_name", sa.String(length=200), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(), nullable=True),
        sa.Column("total_amount", sa.Numeric(), nullable=True),
        sa.Column("cost_status", sa.String(length=16), nullable=False),
        sa.Column("needs_review", sa.Boolean(), nullable=False),
        sa.Column("notes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=False),
        sa.Column("remarks", sa.String(length=500), nullable=True),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'reference', 'onetouch')",
            name=op.f("ck_quote_documents_data_source"),
        ),
        sa.CheckConstraint("quantity >= 1", name=op.f("ck_quote_documents_quantity_positive")),
        sa.CheckConstraint(
            "cost_status IN ('complete', 'incomplete')", name=op.f("ck_quote_documents_cost_status")
        ),
        _fk("bom_id", "generated_boms"),
        _fk("rule_quote_id", "rule_quotes"),
        _fk("file_id", "cad_files"),
        _fk("created_by", "users"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quote_documents")),
        sa.UniqueConstraint("quote_no", name=op.f("uq_quote_documents_quote_no")),
    )
    op.create_index("ix_quote_documents_bom_id", "quote_documents", ["bom_id"])


def downgrade() -> None:
    op.drop_index("ix_quote_documents_bom_id", table_name="quote_documents")
    op.drop_table("quote_documents")
