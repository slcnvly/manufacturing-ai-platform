"""V0.5 수주 수직 흐름: 품목·거래처, 업로드 배치·원본·행, 확정 수주 (MST-03, HUB-01, HUB-02)

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-09

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "customers",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("customer_code", sa.String(length=50), nullable=False),
        sa.Column("customer_name", sa.String(length=200), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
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
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'reference', 'onetouch')",
            name=op.f("ck_customers_data_source"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_customers_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_customers_updated_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customers")),
        sa.UniqueConstraint("customer_code", name=op.f("uq_customers_customer_code")),
    )
    op.create_table(
        "items",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("item_code", sa.String(length=50), nullable=False),
        sa.Column("item_name", sa.String(length=200), nullable=False),
        sa.Column("default_unit", sa.String(length=20), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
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
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'reference', 'onetouch')",
            name=op.f("ck_items_data_source"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_items_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_items_updated_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_items")),
        sa.UniqueConstraint("item_code", name=op.f("uq_items_item_code")),
    )
    op.create_table(
        "order_import_batches",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("sheet_name", sa.String(length=100), nullable=False),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("total_rows", sa.Integer(), nullable=False),
        sa.Column("valid_rows", sa.Integer(), nullable=False),
        sa.Column("error_rows", sa.Integer(), nullable=False),
        sa.Column("uploaded_by", sa.BigInteger(), nullable=False),
        sa.Column(
            "uploaded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("confirmed_by", sa.BigInteger(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by", sa.BigInteger(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'reference', 'onetouch')",
            name=op.f("ck_order_import_batches_data_source"),
        ),
        sa.CheckConstraint(
            "status IN ('validating', 'preview', 'confirmed', 'cancelled')",
            name=op.f("ck_order_import_batches_status"),
        ),
        sa.ForeignKeyConstraint(
            ["cancelled_by"], ["users.id"], name=op.f("fk_order_import_batches_cancelled_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by"], ["users.id"], name=op.f("fk_order_import_batches_confirmed_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"], ["users.id"], name=op.f("fk_order_import_batches_uploaded_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_import_batches")),
    )
    op.create_index(
        "ix_order_import_batches_uploaded_at", "order_import_batches", ["uploaded_at"], unique=False
    )
    op.create_index(
        "uq_order_import_batches_active_sha256",
        "order_import_batches",
        ["file_sha256"],
        unique=True,
        postgresql_where=sa.text("status IN ('validating', 'preview', 'confirmed')"),
    )
    op.create_table(
        "order_import_files",
        sa.Column("batch_id", sa.BigInteger(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["order_import_batches.id"],
            name=op.f("fk_order_import_files_batch_id_order_import_batches"),
        ),
        sa.PrimaryKeyConstraint("batch_id", name=op.f("pk_order_import_files")),
    )
    op.create_table(
        "order_import_rows",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("batch_id", sa.BigInteger(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("raw_values", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("parsed", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("errors", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_valid", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["order_import_batches.id"],
            name=op.f("fk_order_import_rows_batch_id_order_import_batches"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_import_rows")),
        sa.UniqueConstraint("batch_id", "row_number", name=op.f("uq_order_import_rows_batch_id")),
    )
    op.create_table(
        "sales_orders",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("order_no", sa.String(length=50), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("order_date", sa.Date(), nullable=False),
        sa.Column("customer_id", sa.BigInteger(), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=False),
        sa.Column("quantity", sa.Numeric(), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("unit_price", sa.Numeric(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("drawing_no", sa.String(length=50), nullable=True),
        sa.Column("quote_no", sa.String(length=50), nullable=True),
        sa.Column("remarks", sa.String(length=500), nullable=True),
        sa.Column("batch_id", sa.BigInteger(), nullable=False),
        sa.Column("source_row_number", sa.Integer(), nullable=False),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'reference', 'onetouch')",
            name=op.f("ck_sales_orders_data_source"),
        ),
        sa.CheckConstraint("line_no >= 1", name=op.f("ck_sales_orders_line_no_positive")),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_sales_orders_quantity_positive")),
        sa.CheckConstraint(
            "unit_price IS NULL OR unit_price >= 0",
            name=op.f("ck_sales_orders_unit_price_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["order_import_batches.id"],
            name=op.f("fk_sales_orders_batch_id_order_import_batches"),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["customers.id"], name=op.f("fk_sales_orders_customer_id_customers")
        ),
        sa.ForeignKeyConstraint(
            ["item_id"], ["items.id"], name=op.f("fk_sales_orders_item_id_items")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sales_orders")),
        sa.UniqueConstraint("order_no", "line_no", name=op.f("uq_sales_orders_order_no")),
    )
    op.create_index("ix_sales_orders_batch_id", "sales_orders", ["batch_id"], unique=False)
    op.create_index("ix_sales_orders_customer_id", "sales_orders", ["customer_id"], unique=False)
    op.create_index("ix_sales_orders_item_id", "sales_orders", ["item_id"], unique=False)
    op.create_index("ix_sales_orders_order_date", "sales_orders", ["order_date"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_sales_orders_order_date", table_name="sales_orders")
    op.drop_index("ix_sales_orders_item_id", table_name="sales_orders")
    op.drop_index("ix_sales_orders_customer_id", table_name="sales_orders")
    op.drop_index("ix_sales_orders_batch_id", table_name="sales_orders")
    op.drop_table("sales_orders")
    op.drop_table("order_import_rows")
    op.drop_table("order_import_files")
    op.drop_index(
        "uq_order_import_batches_active_sha256",
        table_name="order_import_batches",
        postgresql_where=sa.text("status IN ('validating', 'preview', 'confirmed')"),
    )
    op.drop_index("ix_order_import_batches_uploaded_at", table_name="order_import_batches")
    op.drop_table("order_import_batches")
    op.drop_table("items")
    op.drop_table("customers")
