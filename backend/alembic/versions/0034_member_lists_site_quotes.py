"""OT-16: 부재 목록과 현장 견적

docs/onetouch/redesign.md 2·4절의 부재 목록(설계안 0034)과 견적 저장(설계안 0035)을 한 번에 넣는다.
새 표만 만든다. 기존 표는 건드리지 않는다.

- member_lists, member_list_lines: 현장의 부재 목록(고치는 중 → 확정)과 부재 줄
- site_quotes, site_quote_lines: 현장 견적의 한 판과 줄(중량·개수·운반비·차감).
  저장할 때의 계산 결과를 남긴다

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-01

"""

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0034"
down_revision: str | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DATA_SOURCE = "data_source IN ('synthetic', 'real')"


def _timestamp(name: str) -> sa.Column[datetime]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _id() -> sa.Column[int]:
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False)


def _fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}")
    )


def _json_list(name: str) -> sa.Column[list[str]]:
    return sa.Column(
        name, postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
    )


def upgrade() -> None:
    table = "member_lists"
    op.create_table(
        table,
        _id(),
        sa.Column("site_id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("rule_version", sa.String(length=20), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="draft", nullable=False),
        sa.Column("confirmed_by", sa.BigInteger(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        _timestamp("created_at"),
        sa.CheckConstraint(DATA_SOURCE, name=op.f(f"ck_{table}_data_source")),
        sa.CheckConstraint("status IN ('draft', 'confirmed')", name=op.f(f"ck_{table}_status")),
        sa.CheckConstraint("source IN ('manual', 'rule', 'ai')", name=op.f(f"ck_{table}_source")),
        _fk(table, "site_id", "sites"),
        _fk(table, "confirmed_by", "users"),
        _fk(table, "created_by", "users"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
    )
    op.create_index("ix_member_lists_site_id", table, ["site_id"])

    table = "member_list_lines"
    op.create_table(
        table,
        _id(),
        sa.Column("list_id", sa.BigInteger(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("zone", sa.String(length=50), nullable=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("spec_id", sa.BigInteger(), nullable=False),
        sa.Column("length_mm", sa.Numeric(), nullable=False),
        sa.Column("quantity", sa.Numeric(), nullable=False),
        sa.Column("is_punched", sa.Boolean(), nullable=True),
        sa.Column("basis", sa.String(length=200), nullable=True),
        sa.CheckConstraint("length_mm > 0 AND quantity > 0", name=op.f(f"ck_{table}_positive")),
        _fk(table, "list_id", "member_lists"),
        _fk(table, "spec_id", "member_specs"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint("list_id", "line_no", name=op.f(f"uq_{table}_list_id")),
    )

    table = "site_quotes"
    op.create_table(
        table,
        _id(),
        sa.Column("site_id", sa.BigInteger(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("quote_date", sa.Date(), nullable=False),
        sa.Column("member_list_id", sa.BigInteger(), nullable=False),
        sa.Column("total_weight_kg", sa.Numeric(), nullable=True),
        sa.Column("total", sa.Numeric(), nullable=True),
        sa.Column("is_complete", sa.Boolean(), nullable=False),
        sa.Column("is_final", sa.Boolean(), server_default="false", nullable=False),
        _json_list("missing_inputs"),
        _json_list("notes"),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        _timestamp("created_at"),
        sa.CheckConstraint(DATA_SOURCE, name=op.f(f"ck_{table}_data_source")),
        sa.CheckConstraint("revision > 0", name=op.f(f"ck_{table}_revision_positive")),
        _fk(table, "site_id", "sites"),
        _fk(table, "member_list_id", "member_lists"),
        _fk(table, "created_by", "users"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint("site_id", "revision", name=op.f(f"uq_{table}_site_id")),
    )

    table = "site_quote_lines"
    op.create_table(
        table,
        _id(),
        sa.Column("quote_id", sa.BigInteger(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("drawing_spec_code", sa.String(length=50), nullable=True),
        sa.Column("quote_spec_code", sa.String(length=50), nullable=True),
        sa.Column("rate_source", sa.String(length=16), nullable=True),
        sa.Column("length_mm", sa.Numeric(), nullable=True),
        sa.Column("quantity", sa.Numeric(), nullable=True),
        sa.Column("weight_kg", sa.Numeric(), nullable=True),
        sa.Column("unit_price", sa.Numeric(), nullable=True),
        sa.Column("amount", sa.Numeric(), nullable=True),
        sa.CheckConstraint(
            "kind IN ('member', 'unit', 'transport', 'deduction')", name=op.f(f"ck_{table}_kind")
        ),
        _fk(table, "quote_id", "site_quotes"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint("quote_id", "line_no", name=op.f(f"uq_{table}_quote_id")),
    )


def downgrade() -> None:
    for table in ("site_quote_lines", "site_quotes", "member_list_lines"):
        op.drop_table(table)
    op.drop_index("ix_member_lists_site_id", table_name="member_lists")
    op.drop_table("member_lists")
