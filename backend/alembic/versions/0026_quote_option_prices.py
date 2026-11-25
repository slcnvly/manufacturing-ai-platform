"""KD-21: 옵션·제어반 가격 기준 (QTE-03)

Revision ID: 0026
Revises: 0025
Create Date: 2026-11-24

"""

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "quote_option_prices"


def _timestamp(name: str) -> sa.Column[datetime]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=20), nullable=False),
        sa.Column("pricing", sa.String(length=20), nullable=False),
        sa.Column("amount", sa.Numeric(), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=True),
        sa.Column("condition", sa.String(length=500), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'real')", name=op.f(f"ck_{TABLE}_data_source")
        ),
        sa.CheckConstraint(
            "category IN ('control_panel', 'body_part', 'option')",
            name=op.f(f"ck_{TABLE}_category"),
        ),
        sa.CheckConstraint(
            "pricing IN ('fixed', 'per_unit', 'percent_of_body')",
            name=op.f(f"ck_{TABLE}_pricing"),
        ),
        sa.CheckConstraint("amount >= 0", name=op.f(f"ck_{TABLE}_amount_non_negative")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f(f"fk_{TABLE}_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f(f"fk_{TABLE}_updated_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
        sa.UniqueConstraint("code", name=op.f(f"uq_{TABLE}_code")),
    )


def downgrade() -> None:
    op.drop_table(TABLE)
