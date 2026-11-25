"""KD-22: 자료 요청 표 가져오기 — 배치의 양식 종류, 작업량 기준의 출처 견적, 도면 확인표 정답

Revision ID: 0030
Revises: 0029
Create Date: 2026-11-25

"""

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BATCHES = "baseline_import_batches"
STANDARDS = "quote_work_standards"
ANSWERS = "cad_drawing_answers"


def _timestamp(name: str) -> sa.Column[datetime]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.add_column(
        BATCHES,
        sa.Column("form_kind", sa.String(length=16), server_default="baseline", nullable=False),
    )
    op.create_check_constraint(
        op.f(f"ck_{BATCHES}_form_kind"), BATCHES, "form_kind IN ('baseline', 'request')"
    )
    op.add_column(BATCHES, sa.Column("sent_file_sha256", sa.String(length=64), nullable=True))
    op.add_column(STANDARDS, sa.Column("source_quote_history_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f(f"fk_{STANDARDS}_source_quote_history_id_quote_history"),
        STANDARDS,
        "quote_history",
        ["source_quote_history_id"],
        ["id"],
    )
    op.create_table(
        ANSWERS,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("drawing_file", sa.String(length=500), nullable=False),
        sa.Column("cad_file_id", sa.BigInteger(), nullable=True),
        sa.Column("feature_label", sa.String(length=100), nullable=False),
        sa.Column("rule_value", sa.String(length=500), nullable=True),
        sa.Column("vision_value", sa.String(length=500), nullable=True),
        sa.Column("correct_side", sa.String(length=16), nullable=False),
        sa.Column("correct_value", sa.String(length=500), nullable=True),
        sa.Column("memo", sa.String(length=1000), nullable=True),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column("source_batch_id", sa.BigInteger(), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'real')", name=op.f(f"ck_{ANSWERS}_data_source")
        ),
        sa.CheckConstraint(
            "correct_side IN ('rule', 'vision', 'both', 'neither', 'unknown')",
            name=op.f(f"ck_{ANSWERS}_correct_side"),
        ),
        sa.ForeignKeyConstraint(
            ["cad_file_id"], ["cad_files.id"], name=op.f(f"fk_{ANSWERS}_cad_file_id_cad_files")
        ),
        sa.ForeignKeyConstraint(
            ["source_batch_id"],
            [f"{BATCHES}.id"],
            name=op.f(f"fk_{ANSWERS}_source_batch_id_{BATCHES}"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{ANSWERS}")),
        sa.UniqueConstraint(
            "drawing_file", "feature_label", name=op.f(f"uq_{ANSWERS}_drawing_file")
        ),
    )


def downgrade() -> None:
    op.drop_table(ANSWERS)
    op.drop_constraint(
        op.f(f"fk_{STANDARDS}_source_quote_history_id_quote_history"), STANDARDS, type_="foreignkey"
    )
    op.drop_column(STANDARDS, "source_quote_history_id")
    op.drop_column(BATCHES, "sent_file_sha256")
    op.drop_constraint(op.f(f"ck_{BATCHES}_form_kind"), BATCHES, type_="check")
    op.drop_column(BATCHES, "form_kind")
