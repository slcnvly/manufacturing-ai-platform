"""KPI-3: KPI 기준값·목표값 설정 이력 (KPI-03)

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-23

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "kpi_targets",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("kpi_code", sa.String(length=80), nullable=False),
        sa.Column("baseline_value", sa.Numeric(), nullable=True),
        sa.Column("target_value", sa.Numeric(), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "baseline_value IS NULL OR baseline_value >= 0",
            name=op.f("ck_kpi_targets_baseline_non_negative"),
        ),
        sa.CheckConstraint(
            "target_value IS NULL OR target_value >= 0",
            name=op.f("ck_kpi_targets_target_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_kpi_targets_created_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kpi_targets")),
    )
    op.create_index("ix_kpi_targets_kpi_code", "kpi_targets", ["kpi_code"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_kpi_targets_kpi_code", table_name="kpi_targets")
    op.drop_table("kpi_targets")
