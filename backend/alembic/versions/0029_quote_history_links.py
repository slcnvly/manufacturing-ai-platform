"""KD-22: 견적 이력에 도면 연결(여러 개), 최종 판 여부, 실제 원가 내역 (QTE-05, QTE-03)

Revision ID: 0029
Revises: 0028
Create Date: 2026-11-25

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HISTORY = "quote_history"
LINKS = "quote_history_drawings"
COST_PARTS = ("actual_material_cost", "actual_outsourcing_cost", "actual_labor_cost")


def upgrade() -> None:
    op.add_column(HISTORY, sa.Column("is_final", sa.Boolean(), nullable=True))
    for name in COST_PARTS:
        op.add_column(HISTORY, sa.Column(name, sa.Numeric(), nullable=True))
        op.create_check_constraint(
            op.f(f"ck_{HISTORY}_{name}_non_negative"),
            HISTORY,
            f"{name} IS NULL OR {name} >= 0",
        )
    op.create_table(
        LINKS,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("quote_history_id", sa.BigInteger(), nullable=False),
        sa.Column("file_name", sa.String(length=500), nullable=False),
        sa.Column("cad_file_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["quote_history_id"],
            [f"{HISTORY}.id"],
            name=op.f(f"fk_{LINKS}_quote_history_id_{HISTORY}"),
        ),
        sa.ForeignKeyConstraint(
            ["cad_file_id"], ["cad_files.id"], name=op.f(f"fk_{LINKS}_cad_file_id_cad_files")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{LINKS}")),
        sa.UniqueConstraint(
            "quote_history_id", "file_name", name=op.f(f"uq_{LINKS}_quote_history_id")
        ),
    )


def downgrade() -> None:
    op.drop_table(LINKS)
    for name in reversed(COST_PARTS):
        op.drop_constraint(op.f(f"ck_{HISTORY}_{name}_non_negative"), HISTORY, type_="check")
        op.drop_column(HISTORY, name)
    op.drop_column(HISTORY, "is_final")
