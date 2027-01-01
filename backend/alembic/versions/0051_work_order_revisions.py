"""PRC-01, SHP-01: 작업지시서의 판과 바뀌기 전 내용, 출하할 때 다발 확인

- production_orders.revision: 작업지시서의 판(처음은 1).
- work_order_revisions: 바뀌기 전의 작업지시서. 새 판에서 없어진 작업지시도 여기에만 남는다.
- shipment_lines.checked_at / checked_by: 출하할 때 다발번호를 찍어 확인한 때와 사람.

Revision ID: 0051
Revises: 0050
Create Date: 2027-01-01

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0051"
down_revision: str | None = "0050"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "production_orders",
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_production_orders_revision_positive"), "production_orders", "revision >= 1"
    )
    op.add_column(
        "shipment_lines", sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("shipment_lines", sa.Column("checked_by", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_shipment_lines_checked_by_users"),
        "shipment_lines",
        "users",
        ["checked_by"],
        ["id"],
    )
    op.create_table(
        "work_order_revisions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("site_id", sa.BigInteger(), nullable=False),
        sa.Column("production_order_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("order_no", sa.String(length=50), nullable=False),
        sa.Column("work_order_seq", sa.Integer(), nullable=False),
        sa.Column("work_order_no", sa.String(length=50), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("quote_no", sa.String(length=50), nullable=True),
        sa.Column("product_name", sa.String(length=200), nullable=False),
        sa.Column("planned_quantity", sa.Numeric(), nullable=True),
        sa.Column("lines", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("replaced_by", sa.BigInteger(), nullable=False),
        sa.Column(
            "replaced_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('changed', 'dropped')", name=op.f("ck_work_order_revisions_status")
        ),
        sa.CheckConstraint(
            "(status = 'dropped') = (production_order_id IS NULL)",
            name=op.f("ck_work_order_revisions_dropped_has_no_order"),
        ),
        sa.ForeignKeyConstraint(
            ["site_id"], ["sites.id"], name=op.f("fk_work_order_revisions_site_id_sites")
        ),
        sa.ForeignKeyConstraint(
            ["production_order_id"],
            ["production_orders.id"],
            name=op.f("fk_work_order_revisions_production_order_id_production_orders"),
        ),
        sa.ForeignKeyConstraint(
            ["replaced_by"], ["users.id"], name=op.f("fk_work_order_revisions_replaced_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_work_order_revisions")),
    )
    op.create_index("ix_work_order_revisions_site_id", "work_order_revisions", ["site_id"])


def downgrade() -> None:
    op.drop_table("work_order_revisions")
    op.drop_constraint(op.f("fk_shipment_lines_checked_by_users"), "shipment_lines")
    op.drop_column("shipment_lines", "checked_by")
    op.drop_column("shipment_lines", "checked_at")
    op.drop_constraint(op.f("ck_production_orders_revision_positive"), "production_orders")
    op.drop_column("production_orders", "revision")
