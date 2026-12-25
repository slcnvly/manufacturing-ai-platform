"""QTE-01, QTE-02: Autodesk로 읽은 도면 값과 실행 기록

cad_autodesk_runs: 도면 하나를 Autodesk로 한 번 읽은 기록과 그 값.
지금 방식이 읽은 값(cad_features)은 바뀌지 않는다. 있던 표와 자료는 그대로다.

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-25

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cad_autodesk_runs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("file_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=True),
        sa.Column("features", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("processing_seconds", sa.Numeric(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("uploads_deleted", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("requested_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'ok', 'error', 'skipped')",
            name=op.f("ck_cad_autodesk_runs_status"),
        ),
        sa.ForeignKeyConstraint(
            ["file_id"], ["cad_files.id"], name=op.f("fk_cad_autodesk_runs_file_id_cad_files")
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"], ["users.id"], name=op.f("fk_cad_autodesk_runs_requested_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cad_autodesk_runs")),
    )
    op.create_index("ix_cad_autodesk_runs_file_id", "cad_autodesk_runs", ["file_id"])
    op.create_index("ix_cad_autodesk_runs_started_at", "cad_autodesk_runs", ["started_at"])


def downgrade() -> None:
    op.drop_index("ix_cad_autodesk_runs_started_at", table_name="cad_autodesk_runs")
    op.drop_index("ix_cad_autodesk_runs_file_id", table_name="cad_autodesk_runs")
    op.drop_table("cad_autodesk_runs")
