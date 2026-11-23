"""HUB-5: 학습 데이터 내보내기 기록 (HUB-05)

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-23

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "training_exports",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("dataset", sa.String(length=32), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column(
            "exported_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("exported_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'real')", name=op.f("ck_training_exports_data_source")
        ),
        sa.ForeignKeyConstraint(
            ["exported_by"], ["users.id"], name=op.f("fk_training_exports_exported_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_training_exports")),
        sa.UniqueConstraint("dataset", "version_no", name=op.f("uq_training_exports_dataset")),
    )


def downgrade() -> None:
    op.drop_table("training_exports")
