"""MST-1: 품질·검사 기준 (MST-01)

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-23

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "quality_standards",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("inspection_type", sa.String(length=32), nullable=False),
        sa.Column("model_code", sa.String(length=50), server_default="", nullable=False),
        sa.Column("item_name", sa.String(length=100), nullable=False),
        sa.Column("criterion", sa.String(length=500), nullable=False),
        sa.Column("method", sa.String(length=200), nullable=True),
        sa.Column("lower_limit", sa.Numeric(), nullable=True),
        sa.Column("upper_limit", sa.Numeric(), nullable=True),
        sa.Column("unit", sa.String(length=20), nullable=True),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'real')",
            name=op.f("ck_quality_standards_data_source"),
        ),
        sa.CheckConstraint(
            "lower_limit IS NULL OR upper_limit IS NULL OR lower_limit <= upper_limit",
            name=op.f("ck_quality_standards_limit_order"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_quality_standards_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_quality_standards_updated_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quality_standards")),
        sa.UniqueConstraint(
            "inspection_type",
            "model_code",
            "item_name",
            name=op.f("uq_quality_standards_inspection_type"),
        ),
    )


def downgrade() -> None:
    op.drop_table("quality_standards")
