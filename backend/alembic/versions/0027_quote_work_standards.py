"""KD-21: 제작 작업량 기준 (QTE-03)

Revision ID: 0027
Revises: 0026
Create Date: 2026-11-24

"""

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "quote_work_standards"


def _timestamp(name: str) -> sa.Column[datetime]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("work_type_code", sa.String(length=50), nullable=False),
        sa.Column("work_type_name", sa.String(length=100), nullable=False),
        sa.Column("product_family", sa.String(length=50), nullable=True),
        sa.Column("size_min", sa.Numeric(), nullable=True),
        sa.Column("size_max", sa.Numeric(), nullable=True),
        sa.Column("persons", sa.Numeric(), nullable=False),
        sa.Column("days", sa.Numeric(), nullable=False),
        sa.Column("rate_code", sa.String(length=100), nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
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
            "persons >= 0 AND days >= 0", name=op.f(f"ck_{TABLE}_quantity_non_negative")
        ),
        sa.CheckConstraint(
            "size_min IS NULL OR size_max IS NULL OR size_max > size_min",
            name=op.f(f"ck_{TABLE}_size_range"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f(f"fk_{TABLE}_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f(f"fk_{TABLE}_updated_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
    )
    op.create_index("ix_quote_work_standards_work_type_code", TABLE, ["work_type_code"])


def downgrade() -> None:
    op.drop_index("ix_quote_work_standards_work_type_code", table_name=TABLE)
    op.drop_table(TABLE)
