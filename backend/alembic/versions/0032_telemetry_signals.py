"""OT-7: 설비 메시지의 측정값 묶음(signals)

- equipment_telemetry.signals: {신호 이름: 숫자} (JSONB, 없으면 NULL).
  어떤 신호를 읽는지는 회사의 설비 구성(회사 프로필)이 정한다. 기존 행은 NULL이다.

Revision ID: 0032
Revises: 0031
Create Date: 2026-11-29

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TELEMETRY = "equipment_telemetry"


def upgrade() -> None:
    op.add_column(
        TELEMETRY,
        sa.Column("signals", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column(TELEMETRY, "signals")
