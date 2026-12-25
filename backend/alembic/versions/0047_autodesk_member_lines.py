"""QTE-01, QTE-02: Autodesk로 읽은 도면의 부재 줄과 현장의 비교 묶음 표시

- cad_autodesk_runs.member_lines / member_rule_version: Autodesk가 바꾼 DXF의 부재 줄과 규칙 버전.
- sites.drawing_lacks_values: 도면에 길이나 수량이 적혀 있지 않은 현장(비교에서 따로 묶는다).
있던 줄은 NULL / false가 된다.

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-25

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
    op.add_column(
        "cad_autodesk_runs",
        sa.Column("member_lines", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "cad_autodesk_runs", sa.Column("member_rule_version", sa.String(length=20), nullable=True)
    )
    op.add_column(
        "sites",
        sa.Column("drawing_lacks_values", sa.Boolean(), server_default="false", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("sites", "drawing_lacks_values")
    op.drop_column("cad_autodesk_runs", "member_rule_version")
    op.drop_column("cad_autodesk_runs", "member_lines")
