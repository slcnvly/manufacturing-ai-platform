"""REQ-IOT, DSH-03: 설비 상태의 분 단위 요약 표

ext_status_minutes: 보관 기간이 지난 원본을 지우기 전에 라인마다 1분을 한 행으로 줄여 남긴다.
있던 표와 자료는 바뀌지 않는다. 회사 구분 열은 없다(한 DB에 한 회사).

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-26

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ext_status_minutes",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("line_code", sa.String(length=64), nullable=False),
        sa.Column("minute_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_snapshot_id", sa.BigInteger(), nullable=False),
        sa.Column("last_snapshot_id", sa.BigInteger(), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("stale_count", sa.Integer(), nullable=False),
        sa.Column("state_counts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("produced_min", sa.Integer(), nullable=True),
        sa.Column("produced_max", sa.Integer(), nullable=True),
        sa.Column("signals", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("job_no", sa.String(length=64), nullable=True),
        sa.Column("coil_code", sa.String(length=64), nullable=True),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'real')",
            name=op.f("ck_ext_status_minutes_data_source"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ext_status_minutes")),
        sa.UniqueConstraint("line_code", "minute_at", name=op.f("uq_ext_status_minutes_line_code")),
    )


def downgrade() -> None:
    op.drop_table("ext_status_minutes")
