"""OT-21: 부재 줄의 출처에 "붙여넣기"를 더한다

member_list_lines.origin 의 허용 값을 넓힌다(table, text, dimension, manual + paste).
값을 줄이지 않는다. 있던 행은 그대로다.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-02

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_member_list_lines_origin"


def upgrade() -> None:
    op.drop_constraint(op.f(NAME), "member_list_lines", type_="check")
    op.create_check_constraint(
        op.f(NAME),
        "member_list_lines",
        "origin IN ('table', 'text', 'dimension', 'manual', 'paste')",
    )


def downgrade() -> None:
    # 붙여넣은 줄은 사람이 넣은 줄로 되돌린다
    op.execute("UPDATE member_list_lines SET origin = 'manual' WHERE origin = 'paste'")
    op.drop_constraint(op.f(NAME), "member_list_lines", type_="check")
    op.create_check_constraint(
        op.f(NAME),
        "member_list_lines",
        "origin IN ('table', 'text', 'dimension', 'manual')",
    )
