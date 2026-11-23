"""PRC-3: 공정별 표준 작업 조건 (PRC-03)

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-23

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "work_conditions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("process_code", sa.String(length=32), nullable=False),
        sa.Column("model_code", sa.String(length=50), server_default="", nullable=False),
        sa.Column("item_name", sa.String(length=100), nullable=False),
        sa.Column("basis", sa.String(length=20), nullable=False),
        sa.Column("equipment_code", sa.String(length=64), nullable=True),
        sa.Column("standard_value", sa.Numeric(), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=True),
        sa.Column("note", sa.String(length=200), nullable=True),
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
            "basis IN ('process_hours', 'job_seconds', 'job_count', 'none')",
            name=op.f("ck_work_conditions_basis"),
        ),
        sa.CheckConstraint(
            "basis NOT IN ('job_seconds', 'job_count') OR equipment_code IS NOT NULL",
            name=op.f("ck_work_conditions_equipment_required"),
        ),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'real')", name=op.f("ck_work_conditions_data_source")
        ),
        sa.CheckConstraint("standard_value > 0", name=op.f("ck_work_conditions_standard_positive")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_work_conditions_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_work_conditions_updated_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_work_conditions")),
        sa.UniqueConstraint(
            "process_code", "model_code", "item_name", name=op.f("uq_work_conditions_process_code")
        ),
    )


def downgrade() -> None:
    op.drop_table("work_conditions")
