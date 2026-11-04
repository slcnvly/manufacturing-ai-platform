"""initial (empty)

업무 테이블은 만들지 않는다. 이 migration이 적용되면 alembic_version 테이블만 생긴다.

Revision ID: 0001
Revises:
Create Date: 2026-11-05

"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
