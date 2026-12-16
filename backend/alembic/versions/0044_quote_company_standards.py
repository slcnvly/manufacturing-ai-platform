"""QTE-03: 회사가 채워 준 작업량 기준·구매품 단가를 견적에 쓰기 위한 칸과 표

estimate_values.origin: 회사 기준표에서 온 값을 "회사 기준"(standard)으로 구분한다.
quote_work_standards: pricing(md = 인원 × 일수 × 하루 단가, lot = 금액만 정해진 작업)과
  memo(회사가 적은 비고: 값의 범위·출처). 있던 줄은 md, 비고 없음.
quote_part_prices(새 표): 구매품·부속의 회사 단가표. 품목 이름, 도면에 적힌 규격 글자들,
  대표 단가(비어 있을 수 있다), 구매처, 비고.
있던 자료는 바뀌지 않는다.

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-17

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "origin IN ('read', 'weak_read', 'recommended', 'default', 'human', 'zero_ok', 'none')"
NEW = (
    "origin IN ('read', 'weak_read', 'recommended', 'default', 'human', 'zero_ok', "
    "'standard', 'none')"
)
CHECK = "ck_estimate_values_origin"


def upgrade() -> None:
    op.drop_constraint(op.f(CHECK), "estimate_values", type_="check")
    op.create_check_constraint(op.f(CHECK), "estimate_values", NEW)

    op.add_column(
        "quote_work_standards",
        sa.Column("pricing", sa.String(length=8), server_default="md", nullable=False),
    )
    op.add_column(
        "quote_work_standards", sa.Column("memo", sa.String(length=1000), nullable=True)
    )
    op.create_check_constraint(
        op.f("ck_quote_work_standards_pricing"), "quote_work_standards", "pricing IN ('md', 'lot')"
    )

    op.create_table(
        "quote_part_prices",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column(
            "match_texts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("unit_price", sa.Numeric(), nullable=True),
        sa.Column("price_unit", sa.String(length=50), server_default="원/개", nullable=False),
        sa.Column("vendor", sa.String(length=200), nullable=True),
        sa.Column("memo", sa.String(length=1000), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column("source_batch_id", sa.BigInteger(), nullable=True),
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
            "data_source IN ('synthetic', 'real')", name=op.f("ck_quote_part_prices_data_source")
        ),
        sa.CheckConstraint(
            "unit_price IS NULL OR unit_price >= 0",
            name=op.f("ck_quote_part_prices_unit_price_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["source_batch_id"],
            ["baseline_import_batches.id"],
            name=op.f("fk_quote_part_prices_source_batch_id_baseline_import_batches"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quote_part_prices")),
        sa.UniqueConstraint("name", "data_source", name=op.f("uq_quote_part_prices_name")),
    )


def downgrade() -> None:
    op.drop_table("quote_part_prices")
    op.drop_constraint(
        op.f("ck_quote_work_standards_pricing"), "quote_work_standards", type_="check"
    )
    op.drop_column("quote_work_standards", "memo")
    op.drop_column("quote_work_standards", "pricing")
    # 되돌리면 "회사 기준" 값은 자료에서 읽은 값으로 남는다
    op.execute("UPDATE estimate_values SET origin = 'read' WHERE origin = 'standard'")
    op.drop_constraint(op.f(CHECK), "estimate_values", type_="check")
    op.create_check_constraint(op.f(CHECK), "estimate_values", OLD)
