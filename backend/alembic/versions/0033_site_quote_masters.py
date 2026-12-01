"""OT-15: 현장 단위 견적(중량 단가)의 기준정보 표

현장 한 곳의 도면에서 부재를 세어 중량 × kg당 단가로 견적하는 구조의 기준정보다
(docs/onetouch/redesign.md 2·4절). 새 표만 만든다. 기존 표는 건드리지 않는다.

- sites: 현장(현장 번호는 우리가 만든다)
- site_drawings: 현장에 붙은 도면 파일(고객 원본 / 회사 작업본)
- member_specs: 부재 규격과 단중
- spec_mappings: 도면 규격 → 견적 규격 대응표(거래처별, 없으면 공통)
- weight_rates: kg당 단가(규격 × 거래처 × 적용 기간, 거래처가 없으면 일반 단가)
- unit_prices: 개수 단가(볼트 세트·부속)

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-01

"""

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DATA_SOURCE = "data_source IN ('synthetic', 'real')"


def _timestamp(name: str) -> sa.Column[datetime]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _id() -> sa.Column[int]:
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False)


def _user(table: str, column: str, *, nullable: bool) -> tuple[sa.Column[int], sa.Constraint]:
    return (
        sa.Column(column, sa.BigInteger(), nullable=nullable),
        sa.ForeignKeyConstraint([column], ["users.id"], name=op.f(f"fk_{table}_{column}_users")),
    )


def upgrade() -> None:
    table = "sites"
    created_by, created_by_fk = _user(table, "created_by", nullable=False)
    op.create_table(
        table,
        _id(),
        sa.Column("site_no", sa.String(length=50), nullable=False),
        sa.Column("customer_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("first_seen_on", sa.Date(), nullable=False),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        created_by,
        _timestamp("created_at"),
        sa.CheckConstraint(DATA_SOURCE, name=op.f(f"ck_{table}_data_source")),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name=op.f(f"fk_{table}_customer_id_customers")
        ),
        created_by_fk,
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint("site_no", name=op.f(f"uq_{table}_site_no")),
    )

    table = "site_drawings"
    created_by, created_by_fk = _user(table, "created_by", nullable=False)
    op.create_table(
        table,
        _id(),
        sa.Column("site_id", sa.BigInteger(), nullable=False),
        sa.Column("cad_file_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("file_date", sa.Date(), nullable=True),
        created_by,
        _timestamp("created_at"),
        sa.CheckConstraint("kind IN ('original', 'work_copy')", name=op.f(f"ck_{table}_kind")),
        sa.ForeignKeyConstraint(["site_id"], ["sites.id"], name=op.f(f"fk_{table}_site_id_sites")),
        sa.ForeignKeyConstraint(
            ["cad_file_id"], ["cad_files.id"], name=op.f(f"fk_{table}_cad_file_id_cad_files")
        ),
        created_by_fk,
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint("site_id", "cad_file_id", name=op.f(f"uq_{table}_site_id")),
    )

    table = "member_specs"
    created_by, created_by_fk = _user(table, "created_by", nullable=False)
    updated_by, updated_by_fk = _user(table, "updated_by", nullable=True)
    op.create_table(
        table,
        _id(),
        sa.Column("spec_code", sa.String(length=50), nullable=False),
        sa.Column("shape", sa.String(length=16), nullable=False),
        sa.Column("height", sa.Numeric(), nullable=False),
        sa.Column("width", sa.Numeric(), nullable=False),
        sa.Column("thickness", sa.Numeric(), nullable=False),
        sa.Column("unit_weight_kg_per_m", sa.Numeric(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        created_by,
        updated_by,
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint(DATA_SOURCE, name=op.f(f"ck_{table}_data_source")),
        sa.CheckConstraint("shape IN ('square_tube', 'c_channel')", name=op.f(f"ck_{table}_shape")),
        sa.CheckConstraint(
            "height > 0 AND width > 0 AND thickness > 0", name=op.f(f"ck_{table}_size_positive")
        ),
        sa.CheckConstraint(
            "unit_weight_kg_per_m IS NULL OR unit_weight_kg_per_m > 0",
            name=op.f(f"ck_{table}_unit_weight_positive"),
        ),
        created_by_fk,
        updated_by_fk,
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint("spec_code", name=op.f(f"uq_{table}_spec_code")),
    )

    table = "spec_mappings"
    created_by, created_by_fk = _user(table, "created_by", nullable=False)
    updated_by, updated_by_fk = _user(table, "updated_by", nullable=True)
    op.create_table(
        table,
        _id(),
        sa.Column("customer_id", sa.BigInteger(), nullable=True),
        sa.Column("drawing_spec_id", sa.BigInteger(), nullable=False),
        sa.Column("quote_spec_id", sa.BigInteger(), nullable=False),
        sa.Column("is_assumed", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("note", sa.String(length=200), nullable=True),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        created_by,
        updated_by,
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint(DATA_SOURCE, name=op.f(f"ck_{table}_data_source")),
        sa.CheckConstraint(
            "drawing_spec_id <> quote_spec_id", name=op.f(f"ck_{table}_different_specs")
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name=op.f(f"fk_{table}_customer_id_customers")
        ),
        sa.ForeignKeyConstraint(
            ["drawing_spec_id"],
            ["member_specs.id"],
            name=op.f(f"fk_{table}_drawing_spec_id_member_specs"),
        ),
        sa.ForeignKeyConstraint(
            ["quote_spec_id"],
            ["member_specs.id"],
            name=op.f(f"fk_{table}_quote_spec_id_member_specs"),
        ),
        created_by_fk,
        updated_by_fk,
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint(
            "customer_id",
            "drawing_spec_id",
            name=op.f(f"uq_{table}_customer_id"),
            postgresql_nulls_not_distinct=True,
        ),
    )

    table = "weight_rates"
    created_by, created_by_fk = _user(table, "created_by", nullable=False)
    updated_by, updated_by_fk = _user(table, "updated_by", nullable=True)
    op.create_table(
        table,
        _id(),
        sa.Column("spec_id", sa.BigInteger(), nullable=False),
        sa.Column("customer_id", sa.BigInteger(), nullable=True),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("material_cost_per_kg", sa.Numeric(), nullable=False),
        sa.Column("processing_cost_per_kg", sa.Numeric(), nullable=False),
        sa.Column("adjustment_per_kg", sa.Numeric(), server_default="0", nullable=False),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        created_by,
        updated_by,
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint(DATA_SOURCE, name=op.f(f"ck_{table}_data_source")),
        sa.CheckConstraint(
            "material_cost_per_kg >= 0 AND processing_cost_per_kg >= 0",
            name=op.f(f"ck_{table}_cost_non_negative"),
        ),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to >= valid_from", name=op.f(f"ck_{table}_valid_range")
        ),
        sa.ForeignKeyConstraint(
            ["spec_id"], ["member_specs.id"], name=op.f(f"fk_{table}_spec_id_member_specs")
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name=op.f(f"fk_{table}_customer_id_customers")
        ),
        created_by_fk,
        updated_by_fk,
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint(
            "spec_id",
            "customer_id",
            "valid_from",
            name=op.f(f"uq_{table}_spec_id"),
            postgresql_nulls_not_distinct=True,
        ),
    )

    table = "unit_prices"
    created_by, created_by_fk = _user(table, "created_by", nullable=False)
    updated_by, updated_by_fk = _user(table, "updated_by", nullable=True)
    op.create_table(
        table,
        _id(),
        sa.Column("item_code", sa.String(length=50), nullable=False),
        sa.Column("item_name", sa.String(length=100), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("material_cost_each", sa.Numeric(), nullable=False),
        sa.Column("processing_cost_each", sa.Numeric(), nullable=False),
        sa.Column("adjustment_each", sa.Numeric(), server_default="0", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        created_by,
        updated_by,
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint(DATA_SOURCE, name=op.f(f"ck_{table}_data_source")),
        sa.CheckConstraint(
            "material_cost_each >= 0 AND processing_cost_each >= 0",
            name=op.f(f"ck_{table}_cost_non_negative"),
        ),
        created_by_fk,
        updated_by_fk,
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        sa.UniqueConstraint("item_code", "valid_from", name=op.f(f"uq_{table}_item_code")),
    )


def downgrade() -> None:
    for table in (
        "unit_prices",
        "weight_rates",
        "spec_mappings",
        "member_specs",
        "site_drawings",
        "sites",
    ):
        op.drop_table(table)
