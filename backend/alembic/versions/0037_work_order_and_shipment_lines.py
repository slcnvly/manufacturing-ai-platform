"""OT-22: 작업지시 줄, 출하 줄, 수주·작업지시의 현장

docs/onetouch/redesign.md 4절의 마지막 조각. 새 표 둘과 비워 둘 수 있는 열만 더한다.
있던 행은 그대로다(새 열은 모두 NULL).
현장 단위 구조를 쓰지 않는 회사에는 빈 표와 빈 열만 생긴다.

- production_orders.site_id / zone / spec_id / planned_ship_date:
  작업지시 한 건 = 현장의 구역 × 규격
- work_order_lines: 작업지시의 부재 줄(이름·길이·수량·다발 번호·만들었는지)
- shipment_lines: 출하(송장)의 줄(이름·규격·길이·수량·다발 번호)
- sales_orders.site_id: 수주가 어느 현장의 것인지

Revision ID: 0037
Revises: 0036
Create Date: 2026-12-02

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0037"
down_revision: str | None = "0036"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sales_orders", sa.Column("site_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_sales_orders_site_id_sites"), "sales_orders", "sites", ["site_id"], ["id"]
    )
    op.add_column("production_orders", sa.Column("site_id", sa.BigInteger(), nullable=True))
    op.add_column("production_orders", sa.Column("zone", sa.String(length=50), nullable=True))
    op.add_column("production_orders", sa.Column("spec_id", sa.BigInteger(), nullable=True))
    op.add_column("production_orders", sa.Column("planned_ship_date", sa.Date(), nullable=True))
    op.create_foreign_key(
        op.f("fk_production_orders_site_id_sites"),
        "production_orders",
        "sites",
        ["site_id"],
        ["id"],
    )
    op.create_foreign_key(
        op.f("fk_production_orders_spec_id_member_specs"),
        "production_orders",
        "member_specs",
        ["spec_id"],
        ["id"],
    )
    op.create_index(
        op.f("ix_production_orders_site_id"), "production_orders", ["site_id"], unique=False
    )
    op.create_table(
        "work_order_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("production_order_id", sa.BigInteger(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("length_mm", sa.Numeric(), nullable=False),
        sa.Column("quantity", sa.Numeric(), nullable=False),
        sa.Column("bundle_no", sa.String(length=50), nullable=True),
        sa.Column("is_produced", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint(
            "length_mm > 0 AND quantity > 0", name=op.f("ck_work_order_lines_positive")
        ),
        sa.ForeignKeyConstraint(
            ["production_order_id"],
            ["production_orders.id"],
            name=op.f("fk_work_order_lines_production_order_id_production_orders"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_work_order_lines")),
        sa.UniqueConstraint(
            "production_order_id",
            "line_no",
            name=op.f("uq_work_order_lines_production_order_id"),
        ),
    )
    op.create_table(
        "shipment_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("shipment_id", sa.BigInteger(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("spec_id", sa.BigInteger(), nullable=True),
        sa.Column("length_mm", sa.Numeric(), nullable=False),
        sa.Column("quantity", sa.Numeric(), nullable=False),
        sa.Column("bundle_no", sa.String(length=50), nullable=True),
        sa.CheckConstraint(
            "length_mm > 0 AND quantity > 0", name=op.f("ck_shipment_lines_positive")
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["shipments.id"],
            name=op.f("fk_shipment_lines_shipment_id_shipments"),
        ),
        sa.ForeignKeyConstraint(
            ["spec_id"],
            ["member_specs.id"],
            name=op.f("fk_shipment_lines_spec_id_member_specs"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_lines")),
        sa.UniqueConstraint("shipment_id", "line_no", name=op.f("uq_shipment_lines_shipment_id")),
    )


def downgrade() -> None:
    op.drop_table("shipment_lines")
    op.drop_table("work_order_lines")
    op.drop_index(op.f("ix_production_orders_site_id"), table_name="production_orders")
    op.drop_constraint(
        op.f("fk_production_orders_spec_id_member_specs"), "production_orders", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("fk_production_orders_site_id_sites"), "production_orders", type_="foreignkey"
    )
    op.drop_column("production_orders", "planned_ship_date")
    op.drop_column("production_orders", "spec_id")
    op.drop_column("production_orders", "zone")
    op.drop_column("production_orders", "site_id")
    op.drop_constraint(op.f("fk_sales_orders_site_id_sites"), "sales_orders", type_="foreignkey")
    op.drop_column("sales_orders", "site_id")
