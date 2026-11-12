"""QTE-2: 규칙 원가에 외주 가공 줄 종류와 확인 메모 (QTE-03)

- rule_quote_lines.kind에 'outsource' 추가
- rule_quote_lines.notes(JSONB, 기존 행은 빈 목록)

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-13

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KIND = "ck_rule_quote_lines_kind"


def upgrade() -> None:
    op.drop_constraint(op.f(KIND), "rule_quote_lines", type_="check")
    op.create_check_constraint(
        op.f(KIND), "rule_quote_lines", "kind IN ('material', 'labor', 'outsource', 'indirect')"
    )
    op.add_column(
        "rule_quote_lines",
        sa.Column(
            "notes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    # 기존 행을 채운 뒤 기본값은 지운다(앱이 항상 값을 넣는다. 모델과 같게)
    op.alter_column("rule_quote_lines", "notes", server_default=None)


def downgrade() -> None:
    # 외주 줄이 있으면 제약 재생성이 실패한다(데이터를 지우지 않는다)
    op.drop_column("rule_quote_lines", "notes")
    op.drop_constraint(op.f(KIND), "rule_quote_lines", type_="check")
    op.create_check_constraint(
        op.f(KIND), "rule_quote_lines", "kind IN ('material', 'labor', 'indirect')"
    )
