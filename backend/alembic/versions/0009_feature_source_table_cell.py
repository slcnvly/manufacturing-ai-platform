"""QTE-1: Feature 출처에 표 칸 짝짓기(table_cell) 추가 (QTE-01)

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-13

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_cad_features_source"
BEFORE = "source IN ('dxf_attrib', 'dimension', 'text_rule', 'filename', 'mapping', 'manual')"
AFTER = (
    "source IN ('dxf_attrib', 'table_cell', 'dimension', 'text_rule', 'filename', "
    "'mapping', 'manual')"
)


def upgrade() -> None:
    op.drop_constraint(op.f(NAME), "cad_features", type_="check")
    op.create_check_constraint(op.f(NAME), "cad_features", AFTER)


def downgrade() -> None:
    # table_cell 행이 있으면 실패한다(데이터를 지우지 않는다)
    op.drop_constraint(op.f(NAME), "cad_features", type_="check")
    op.create_check_constraint(op.f(NAME), "cad_features", BEFORE)
