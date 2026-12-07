"""EST-1: 견적 작성 — 값의 상태(확실·추정·없음)와 고친 기록 (QTE-03)

estimates: 작성 중이거나 확정한 견적 한 판. 값이 없어도 합계를 낸다(없는 값은 0).
estimate_values: 견적에 들어가는 값 하나(줄 × 칸)와 상태·근거.
estimate_value_edits: 누가 언제 무엇을 얼마에서 얼마로 고쳤는지.
표 세 개를 새로 만든다. 있던 표와 행은 그대로다.

Revision ID: 0039
Revises: 0038
Create Date: 2026-12-08

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0039"
down_revision: str | None = "0038"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _user(name: str, *, nullable: bool) -> sa.Column[int]:
    return sa.Column(name, sa.BigInteger(), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "estimates",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("estimate_no", sa.String(40), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("source_type", sa.String(20), nullable=False),
        sa.Column("source_id", sa.BigInteger(), nullable=True),
        sa.Column("source_label", sa.String(300), nullable=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("customer_name", sa.String(200), nullable=True),
        sa.Column("quote_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(16), server_default="draft", nullable=False),
        sa.Column("is_final", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("total_amount", sa.Numeric(), server_default="0", nullable=False),
        sa.Column("estimated_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("missing_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "notes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("data_source", sa.String(16), nullable=False),
        _user("created_by", nullable=False),
        _user("updated_by", nullable=True),
        _user("confirmed_by", nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'real')", name=op.f("ck_estimates_data_source")
        ),
        sa.CheckConstraint("status IN ('draft', 'confirmed')", name=op.f("ck_estimates_status")),
        sa.CheckConstraint("revision > 0", name=op.f("ck_estimates_revision_positive")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_estimates_created_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_estimates_updated_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by"], ["users.id"], name=op.f("fk_estimates_confirmed_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_estimates")),
        sa.UniqueConstraint("estimate_no", "revision", name=op.f("uq_estimates_estimate_no")),
    )
    op.create_index("ix_estimates_source_type_source_id", "estimates", ["source_type", "source_id"])
    op.create_table(
        "estimate_values",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("estimate_id", sa.BigInteger(), nullable=False),
        sa.Column("section", sa.String(30), nullable=False),
        sa.Column("line_key", sa.String(80), nullable=False),
        sa.Column("line_sort", sa.Integer(), nullable=False),
        sa.Column("field", sa.String(40), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("value", sa.Numeric(), nullable=True),
        sa.Column("text_value", sa.String(300), nullable=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(300), nullable=True),
        sa.Column("basis", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("accepted", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("rec_key", sa.String(200), nullable=True),
        sa.Column("rec_feature", sa.Numeric(), nullable=True),
        _user("updated_by", nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "state IN ('sure', 'estimated', 'missing')", name=op.f("ck_estimate_values_state")
        ),
        sa.CheckConstraint(
            "origin IN ('read', 'weak_read', 'recommended', 'default', 'human', 'none')",
            name=op.f("ck_estimate_values_origin"),
        ),
        sa.CheckConstraint(
            "kind IN ('number', 'money', 'text', 'choice')", name=op.f("ck_estimate_values_kind")
        ),
        sa.ForeignKeyConstraint(
            ["estimate_id"], ["estimates.id"], name=op.f("fk_estimate_values_estimate_id_estimates")
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_estimate_values_updated_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_estimate_values")),
        sa.UniqueConstraint(
            "estimate_id", "line_key", "field", name=op.f("uq_estimate_values_estimate_id")
        ),
    )
    op.create_index("ix_estimate_values_rec_key", "estimate_values", ["rec_key"])
    op.create_table(
        "estimate_value_edits",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("estimate_id", sa.BigInteger(), nullable=False),
        sa.Column("line_key", sa.String(80), nullable=False),
        sa.Column("field", sa.String(40), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("old_value", sa.Numeric(), nullable=True),
        sa.Column("new_value", sa.Numeric(), nullable=True),
        sa.Column("old_text", sa.String(300), nullable=True),
        sa.Column("new_text", sa.String(300), nullable=True),
        sa.Column("old_state", sa.String(16), nullable=True),
        _user("user_id", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "action IN ('edit', 'zero_ok', 'accept', 'add_line', 'remove_line')",
            name=op.f("ck_estimate_value_edits_action"),
        ),
        sa.ForeignKeyConstraint(
            ["estimate_id"],
            ["estimates.id"],
            name=op.f("fk_estimate_value_edits_estimate_id_estimates"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_estimate_value_edits_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_estimate_value_edits")),
    )
    op.create_index("ix_estimate_value_edits_estimate_id", "estimate_value_edits", ["estimate_id"])


def downgrade() -> None:
    op.drop_index("ix_estimate_value_edits_estimate_id", table_name="estimate_value_edits")
    op.drop_table("estimate_value_edits")
    op.drop_index("ix_estimate_values_rec_key", table_name="estimate_values")
    op.drop_table("estimate_values")
    op.drop_index("ix_estimates_source_type_source_id", table_name="estimates")
    op.drop_table("estimates")
