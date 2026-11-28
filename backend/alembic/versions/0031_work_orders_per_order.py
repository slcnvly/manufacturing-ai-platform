"""OT-6: 수주 1건 → 작업지시 여러 건(순번), 작업지시·출하(제품 LOT)의 수량

- production_orders: 수주번호 하나에 줄이 여러 개일 수 있다(줄 하나 = 작업지시 하나).
  고유 조건을 (order_no) → (order_no, work_order_seq)로 바꾼다. 기존 줄은 순번 1이다.
  수주 1건 = 1건인 회사는 늘 순번 1만 쓰므로 고유 조건이 그대로 지켜진다.
- 계획 수량(production_orders.planned_quantity)과 출하 수량(shipments.quantity). 없으면 NULL.
  자릿수·단위·반올림은 업무 요구사항이 정해진 뒤 정한다(자릿수 제한 없는 NUMERIC).

Revision ID: 0031
Revises: 0030
Create Date: 2026-11-29

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORDERS = "production_orders"
SHIPMENTS = "shipments"


def upgrade() -> None:
    op.add_column(
        ORDERS, sa.Column("work_order_seq", sa.Integer(), server_default="1", nullable=False)
    )
    op.add_column(ORDERS, sa.Column("planned_quantity", sa.Numeric(), nullable=True))
    op.create_check_constraint(
        op.f(f"ck_{ORDERS}_work_order_seq_positive"), ORDERS, "work_order_seq >= 1"
    )
    op.create_check_constraint(
        op.f(f"ck_{ORDERS}_planned_quantity_positive"),
        ORDERS,
        "planned_quantity IS NULL OR planned_quantity > 0",
    )
    op.drop_constraint(op.f(f"uq_{ORDERS}_order_no"), ORDERS, type_="unique")
    op.create_unique_constraint(
        op.f(f"uq_{ORDERS}_order_no"), ORDERS, ["order_no", "work_order_seq"]
    )
    op.add_column(SHIPMENTS, sa.Column("quantity", sa.Numeric(), nullable=True))
    op.create_check_constraint(
        op.f(f"ck_{SHIPMENTS}_quantity_positive"), SHIPMENTS, "quantity IS NULL OR quantity > 0"
    )


def downgrade() -> None:
    # 수주번호 하나에 작업지시가 여럿이면 옛 고유 조건으로 되돌릴 수 없다(자료를 지우지 않는다).
    connection = op.get_bind()
    many = connection.execute(
        sa.text(f"SELECT count(*) FROM {ORDERS} WHERE work_order_seq > 1")  # noqa: S608
    ).scalar_one()
    if many:
        raise RuntimeError("수주번호 하나에 작업지시가 여러 건인 자료가 있어 되돌릴 수 없습니다.")
    op.drop_constraint(op.f(f"ck_{SHIPMENTS}_quantity_positive"), SHIPMENTS, type_="check")
    op.drop_column(SHIPMENTS, "quantity")
    op.drop_constraint(op.f(f"uq_{ORDERS}_order_no"), ORDERS, type_="unique")
    op.create_unique_constraint(op.f(f"uq_{ORDERS}_order_no"), ORDERS, ["order_no"])
    op.drop_constraint(op.f(f"ck_{ORDERS}_planned_quantity_positive"), ORDERS, type_="check")
    op.drop_constraint(op.f(f"ck_{ORDERS}_work_order_seq_positive"), ORDERS, type_="check")
    op.drop_column(ORDERS, "planned_quantity")
    op.drop_column(ORDERS, "work_order_seq")
