"""UX-3: 입고 예정(발주한 자재가 들어오기로 한 날) 표 (INB-01)

inbound_plans: 입고 예정 한 줄. 입고를 등록하면 material_lot_id가 채워진다.
새 표라 있던 자료는 바뀌지 않는다.

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "inbound_plans",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("plan_no", sa.String(length=50), nullable=False),
        sa.Column("expected_on", sa.Date(), nullable=False),
        sa.Column("supplier_id", sa.BigInteger(), nullable=False),
        sa.Column("material_grade", sa.String(length=100), nullable=False),
        sa.Column("spec", sa.String(length=200), nullable=False),
        sa.Column("weight_kg", sa.Numeric(), nullable=False),
        sa.Column("remarks", sa.String(length=500), nullable=True),
        sa.Column("material_lot_id", sa.BigInteger(), nullable=True),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'real')", name=op.f("ck_inbound_plans_data_source")
        ),
        sa.CheckConstraint("weight_kg > 0", name=op.f("ck_inbound_plans_weight_positive")),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["customers.id"],
            name=op.f("fk_inbound_plans_supplier_id_customers"),
        ),
        sa.ForeignKeyConstraint(
            ["material_lot_id"],
            ["material_lots.id"],
            name=op.f("fk_inbound_plans_material_lot_id_material_lots"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inbound_plans")),
        sa.UniqueConstraint("plan_no", name=op.f("uq_inbound_plans_plan_no")),
        sa.UniqueConstraint("material_lot_id", name=op.f("uq_inbound_plans_material_lot_id")),
    )
    op.create_index("ix_inbound_plans_expected_on", "inbound_plans", ["expected_on"])


def downgrade() -> None:
    op.drop_index("ix_inbound_plans_expected_on", table_name="inbound_plans")
    op.drop_table("inbound_plans")
