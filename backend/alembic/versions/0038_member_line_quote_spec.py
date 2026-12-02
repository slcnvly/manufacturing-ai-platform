"""OT-24: 부재 줄마다 견적 규격을 저장한다

member_list_lines.quote_spec_id: 사람이 고른 견적 규격
(비면 거래처 대응표의 값, 대응표에도 없으면 도면 규격).
목록을 확정할 때 빈 줄은 그때의 기본값으로 채운다(확정 뒤에는 대응표가 바뀌어도 그대로다).
열만 더한다(비워 둘 수 있다). 있던 행은 그대로다.

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-03

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0038"
down_revision: str | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("member_list_lines", sa.Column("quote_spec_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_member_list_lines_quote_spec_id_member_specs"),
        "member_list_lines",
        "member_specs",
        ["quote_spec_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_member_list_lines_quote_spec_id_member_specs"),
        "member_list_lines",
        type_="foreignkey",
    )
    op.drop_column("member_list_lines", "quote_spec_id")
