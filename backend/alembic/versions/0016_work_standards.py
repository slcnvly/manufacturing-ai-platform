"""MST-2: 작업 표준(공정별 작업 절차) (MST-02)

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-23

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "work_standards",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("process_code", sa.String(length=32), nullable=False),
        sa.Column("model_code", sa.String(length=50), server_default="", nullable=False),
        sa.Column("step_no", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=100), nullable=False),
        sa.Column("procedure", sa.String(length=1000), nullable=False),
        sa.Column("caution", sa.String(length=500), nullable=True),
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
            name=op.f("ck_work_standards_data_source"),
        ),
        sa.CheckConstraint("step_no > 0", name=op.f("ck_work_standards_step_positive")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_work_standards_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_work_standards_updated_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_work_standards")),
        sa.UniqueConstraint(
            "process_code",
            "model_code",
            "step_no",
            name=op.f("uq_work_standards_process_code"),
        ),
    )


def downgrade() -> None:
    op.drop_table("work_standards")
