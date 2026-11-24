"""KD-21: 견적서에 금액 구성(본체·운반·설치·관리비·이윤, 옵션)을 남긴다 (QTE-03)

Revision ID: 0028
Revises: 0027
Create Date: 2026-11-24

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "quote_documents",
        sa.Column("breakdown", postgresql.JSONB(), server_default="{}", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("quote_documents", "breakdown")
