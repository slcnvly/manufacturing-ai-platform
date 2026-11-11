"""AI Agent 질문 이력·모델 요청·도구 호출 (AGT-01, AGT-05)

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-10

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_questions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "asked_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("question", sa.String(length=1000), nullable=False),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("abort_reason", sa.String(length=32), nullable=True),
        sa.Column("needs_evidence_check", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "unverified_numbers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'reference', 'onetouch')",
            name=op.f("ck_agent_questions_data_source"),
        ),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'failed', 'aborted')",
            name=op.f("ck_agent_questions_status"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_agent_questions_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_questions")),
    )
    op.create_index("ix_agent_questions_asked_at", "agent_questions", ["asked_at"], unique=False)
    op.create_index(
        "ix_agent_questions_user_id_asked_at",
        "agent_questions",
        ["user_id", "asked_at"],
        unique=False,
    )
    op.create_index(
        "uq_agent_questions_running_user_id",
        "agent_questions",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_table(
        "agent_model_requests",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("question_id", sa.BigInteger(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("incomplete_reason", sa.String(length=32), nullable=True),
        sa.Column("error_kind", sa.String(length=64), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("cached_input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("reasoning_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["question_id"],
            ["agent_questions.id"],
            name=op.f("fk_agent_model_requests_question_id_agent_questions"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_model_requests")),
    )
    op.create_index(
        "ix_agent_model_requests_created_at", "agent_model_requests", ["created_at"], unique=False
    )
    op.create_index(
        "ix_agent_model_requests_question_id", "agent_model_requests", ["question_id"], unique=False
    )
    op.create_table(
        "agent_tool_calls",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("question_id", sa.BigInteger(), nullable=False),
        sa.Column("model_request_id", sa.BigInteger(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("tool_name", sa.String(length=64), nullable=False),
        sa.Column("arguments", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "error_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("result_count", sa.Integer(), nullable=True),
        sa.Column("total_count", sa.Integer(), nullable=True),
        sa.Column("truncated", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["model_request_id"],
            ["agent_model_requests.id"],
            name=op.f("fk_agent_tool_calls_model_request_id_agent_model_requests"),
        ),
        sa.ForeignKeyConstraint(
            ["question_id"],
            ["agent_questions.id"],
            name=op.f("fk_agent_tool_calls_question_id_agent_questions"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_tool_calls")),
    )
    op.create_index(
        "ix_agent_tool_calls_question_id", "agent_tool_calls", ["question_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_agent_tool_calls_question_id", table_name="agent_tool_calls")
    op.drop_table("agent_tool_calls")
    op.drop_index("ix_agent_model_requests_question_id", table_name="agent_model_requests")
    op.drop_index("ix_agent_model_requests_created_at", table_name="agent_model_requests")
    op.drop_table("agent_model_requests")
    op.drop_index(
        "uq_agent_questions_running_user_id",
        table_name="agent_questions",
        postgresql_where=sa.text("status = 'running'"),
    )
    op.drop_index("ix_agent_questions_user_id_asked_at", table_name="agent_questions")
    op.drop_index("ix_agent_questions_asked_at", table_name="agent_questions")
    op.drop_table("agent_questions")
