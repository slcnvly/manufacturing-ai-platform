"""EST-4: 견적서 머리 칸과 "해당 없음(확인함)" 표시 (QTE-03)

estimates: 유효기간·납기·인도 장소(글자) 칸을 더한다. 있던 행은 빈 값이다.
estimate_values.origin: "0이 맞음"으로 확인한 값을 사람이 넣은 값과 구분하려고 zero_ok를 더한다.
있던 행의 값은 바꾸지 않는다.

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-08

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "origin IN ('read', 'weak_read', 'recommended', 'default', 'human', 'none')"
NEW = "origin IN ('read', 'weak_read', 'recommended', 'default', 'human', 'zero_ok', 'none')"
CHECK = "ck_estimate_values_origin"


def upgrade() -> None:
    for name in ("validity", "delivery", "delivery_place"):
        op.add_column("estimates", sa.Column(name, sa.String(100), nullable=True))
    op.drop_constraint(op.f(CHECK), "estimate_values", type_="check")
    op.create_check_constraint(op.f(CHECK), "estimate_values", NEW)


def downgrade() -> None:
    # 되돌리면 "해당 없음(확인함)"은 사람이 넣은 0으로 남는다
    op.execute("UPDATE estimate_values SET origin = 'human' WHERE origin = 'zero_ok'")
    op.drop_constraint(op.f(CHECK), "estimate_values", type_="check")
    op.create_check_constraint(op.f(CHECK), "estimate_values", OLD)
    for name in ("delivery_place", "delivery", "validity"):
        op.drop_column("estimates", name)
