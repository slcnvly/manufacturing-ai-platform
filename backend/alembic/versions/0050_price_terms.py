"""QTE-03: 등급 단가, 거래처의 단가 정하는 방식, 두께 바꾸기 규칙, 운반비 기준표

- 새 표 4개. 현장 단위 견적을 쓰지 않는 회사에서는 빈 표로 남는다. 있던 표는 바꾸지 않는다.
- 값(등급, 단가, 두께, 금액)은 넣지 않는다. 화면이나 API로 회사마다 넣는다.

Revision ID: 0050
Revises: 0049
Create Date: 2027-01-01

"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0050"
down_revision: str | None = "0049"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("grade_rates", "customer_price_terms", "thickness_rules", "transport_rates")


def _table(name: str, *items: Any) -> None:
    """공통 열(번호, 출처, 만든 사람·때, 고친 사람·때)을 붙여 표를 만든다."""
    now = sa.text("now()")
    op.create_table(
        name,
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        *items,
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'real')", name=op.f(f"ck_{name}_data_source")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f(f"fk_{name}_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f(f"fk_{name}_updated_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{name}")),
    )


def _customer(table: str, *, nullable: bool) -> tuple[Any, Any]:
    return (
        sa.Column("customer_id", sa.BigInteger(), nullable=nullable),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name=op.f(f"fk_{table}_customer_id_customers")
        ),
    )


def upgrade() -> None:
    _table(
        "grade_rates",
        sa.Column("grade", sa.String(length=20), nullable=True),
        *_customer("grade_rates", nullable=True),
        sa.Column("shape", sa.String(length=16), nullable=False),
        sa.Column("is_punched", sa.Boolean(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("price_per_kg", sa.Numeric(), nullable=False),
        sa.CheckConstraint(
            "(grade IS NULL) <> (customer_id IS NULL)", name=op.f("ck_grade_rates_one_owner")
        ),
        sa.CheckConstraint(
            "shape IN ('square_tube', 'c_channel')", name=op.f("ck_grade_rates_shape")
        ),
        sa.CheckConstraint("price_per_kg > 0", name=op.f("ck_grade_rates_price_positive")),
        sa.UniqueConstraint(
            "grade",
            "customer_id",
            "shape",
            "is_punched",
            "valid_from",
            name="uq_grade_rates_owner_kind_from",
            postgresql_nulls_not_distinct=True,
        ),
    )
    _table(
        "customer_price_terms",
        *_customer("customer_price_terms", nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("grade", sa.String(length=20), nullable=True),
        sa.CheckConstraint(
            "method IN ('grade', 'own', 'negotiate')", name=op.f("ck_customer_price_terms_method")
        ),
        sa.CheckConstraint(
            "(method = 'grade') = (grade IS NOT NULL)", name=op.f("ck_customer_price_terms_grade")
        ),
        sa.UniqueConstraint(
            "customer_id", "valid_from", name=op.f("uq_customer_price_terms_customer_id")
        ),
    )
    _table(
        "thickness_rules",
        *_customer("thickness_rules", nullable=True),
        sa.Column("drawing_thickness", sa.Numeric(), nullable=False),
        sa.Column("quote_thickness", sa.Numeric(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.CheckConstraint(
            "drawing_thickness > 0 AND quote_thickness > 0",
            name=op.f("ck_thickness_rules_positive"),
        ),
        sa.UniqueConstraint(
            "customer_id",
            "drawing_thickness",
            name=op.f("uq_thickness_rules_customer_id"),
            postgresql_nulls_not_distinct=True,
        ),
    )
    _table(
        "transport_rates",
        sa.Column("vehicle", sa.String(length=50), nullable=False),
        sa.Column("region", sa.String(length=50), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_transport_rates_amount_non_negative")),
        sa.UniqueConstraint(
            "vehicle",
            "region",
            "valid_from",
            name=op.f("uq_transport_rates_vehicle"),
        ),
    )


def downgrade() -> None:
    for name in reversed(TABLES):
        op.drop_table(name)
