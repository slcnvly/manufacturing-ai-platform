"""KD-21: 규칙 원가를 견적서 구조로 — 계산 이력, 견적 입력, 줄 종류 (QTE-03)

- rule_quotes: BOM 하나에 계산을 여러 번 쌓는다(유일 제약 → index). structure, inputs 추가
- rule_quote_lines: kind에 구매품·제작·제어반·운반설치·관리비·이윤·옵션 추가,
  in_total(옵션은 합계 밖)

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-24

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KIND = "ck_rule_quote_lines_kind"
OLD_KINDS = "kind IN ('material', 'labor', 'outsource', 'indirect')"
NEW_KINDS = (
    "kind IN ('material', 'labor', 'outsource', 'indirect', 'purchase', 'fabrication', "
    "'control_panel', 'transport', 'admin', 'profit', 'option')"
)


def upgrade() -> None:
    op.drop_constraint(op.f("uq_rule_quotes_bom_id"), "rule_quotes", type_="unique")
    op.create_index("ix_rule_quotes_bom_id", "rule_quotes", ["bom_id"])
    op.add_column(
        "rule_quotes",
        sa.Column("structure", sa.String(20), server_default="process_hours", nullable=False),
    )
    op.add_column(
        "rule_quotes",
        sa.Column("inputs", postgresql.JSONB(), server_default="{}", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_rule_quotes_structure"),
        "rule_quotes",
        "structure IN ('process_hours', 'quote_structure')",
    )
    op.drop_constraint(op.f(KIND), "rule_quote_lines", type_="check")
    op.create_check_constraint(op.f(KIND), "rule_quote_lines", NEW_KINDS)
    op.add_column(
        "rule_quote_lines",
        sa.Column("in_total", sa.Boolean(), server_default="true", nullable=False),
    )


def downgrade() -> None:
    """되돌리기 전에 새 구조로 계산한 행과 다시 계산한 이력이 없어야 한다(있으면 제약이 막는다)."""
    op.drop_column("rule_quote_lines", "in_total")
    op.drop_constraint(op.f(KIND), "rule_quote_lines", type_="check")
    op.create_check_constraint(op.f(KIND), "rule_quote_lines", OLD_KINDS)
    op.drop_constraint(op.f("ck_rule_quotes_structure"), "rule_quotes", type_="check")
    op.drop_column("rule_quotes", "inputs")
    op.drop_column("rule_quotes", "structure")
    op.drop_index("ix_rule_quotes_bom_id", table_name="rule_quotes")
    op.create_unique_constraint(op.f("uq_rule_quotes_bom_id"), "rule_quotes", ["bom_id"])
