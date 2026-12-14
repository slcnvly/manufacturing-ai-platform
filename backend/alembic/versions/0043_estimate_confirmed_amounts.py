"""QTE-03: 확정한 견적의 금액을 확정할 때 값으로 고정한다

estimates.confirmed_amounts: 확정할 때의 계산 결과(줄 금액·계산 칸·합계 표·합계).
새 칸이고 비어 있어도 된다. 있던 자료는 바뀌지 않는다(이미 확정한 견적은 비어 있고,
그때는 전처럼 계산해서 보여 준다).

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-15

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0043"
down_revision: str | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "estimates",
        sa.Column("confirmed_amounts", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("estimates", "confirmed_amounts")
