"""FLOW-1: 작업지시가 어느 확정 견적에서 만들어졌는지 잇는다 (QTE-03, PRC-01)

production_orders.estimate_id: 견적 작성 화면에서 확정한 견적(estimates)의 id. 있던 행은 빈 값이다
(수주 엑셀이나 판별 견적에서 만든 건은 계속 빈 값이다).

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-08

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FK = "fk_production_orders_estimate_id_estimates"
INDEX = "ix_production_orders_estimate_id"


def upgrade() -> None:
    op.add_column("production_orders", sa.Column("estimate_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(op.f(FK), "production_orders", "estimates", ["estimate_id"], ["id"])
    op.create_index(INDEX, "production_orders", ["estimate_id"])


def downgrade() -> None:
    op.drop_index(INDEX, table_name="production_orders")
    op.drop_constraint(op.f(FK), "production_orders", type_="foreignkey")
    op.drop_column("production_orders", "estimate_id")
