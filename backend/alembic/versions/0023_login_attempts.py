"""KD-17: 로그인 시도 기록(계정별·접속 주소별 잠금) (ADM-01)

Revision ID: 0023
Revises: 0022
Create Date: 2026-11-23

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "login_attempts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("client_ip", postgresql.INET(), nullable=True),
        sa.Column("succeeded", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_login_attempts_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_login_attempts")),
    )
    op.create_index(
        "ix_login_attempts_user_id_created_at", "login_attempts", ["user_id", "created_at"]
    )
    op.create_index(
        "ix_login_attempts_client_ip_created_at", "login_attempts", ["client_ip", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_login_attempts_client_ip_created_at", table_name="login_attempts")
    op.drop_index("ix_login_attempts_user_id_created_at", table_name="login_attempts")
    op.drop_table("login_attempts")
