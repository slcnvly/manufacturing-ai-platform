"""OT-18: 도면에서 뽑은 부재 줄과 부재 줄의 출처

열만 더한다(모두 비워 둘 수 있거나 기본값이 있다). 지우거나 줄이는 것은 없다.

- cad_extractions.member_lines / member_rule_version: 도면 하나에서 규칙이 뽑은 부재 줄(도면에 적힌
  규격 그대로)과 규칙 버전. 부재 줄 규칙이 없는 회사는 NULL
- member_lists.notes / edited_at: 초안을 만들 때의 알림(쓴 도면, 뺀 줄 수 등), 사람이 고친 때
- member_list_lines.origin / is_edited / cad_file_id: 줄의 출처(표·글자·치수·사람), 사람이 고쳤는지,
  어느 도면에서 나왔는지

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-02

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("cad_extractions", sa.Column("member_lines", postgresql.JSONB(), nullable=True))
    op.add_column(
        "cad_extractions", sa.Column("member_rule_version", sa.String(length=20), nullable=True)
    )
    op.add_column(
        "member_lists",
        sa.Column(
            "notes", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
    )
    op.add_column("member_lists", sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "member_list_lines",
        sa.Column("origin", sa.String(length=16), server_default="manual", nullable=False),
    )
    op.add_column(
        "member_list_lines",
        sa.Column("is_edited", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("member_list_lines", sa.Column("cad_file_id", sa.BigInteger(), nullable=True))
    op.create_check_constraint(
        op.f("ck_member_list_lines_origin"),
        "member_list_lines",
        "origin IN ('table', 'text', 'dimension', 'manual')",
    )
    op.create_foreign_key(
        op.f("fk_member_list_lines_cad_file_id_cad_files"),
        "member_list_lines",
        "cad_files",
        ["cad_file_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_member_list_lines_cad_file_id_cad_files"), "member_list_lines", type_="foreignkey"
    )
    op.drop_constraint(op.f("ck_member_list_lines_origin"), "member_list_lines", type_="check")
    op.drop_column("member_list_lines", "cad_file_id")
    op.drop_column("member_list_lines", "is_edited")
    op.drop_column("member_list_lines", "origin")
    op.drop_column("member_lists", "edited_at")
    op.drop_column("member_lists", "notes")
    op.drop_column("cad_extractions", "member_rule_version")
    op.drop_column("cad_extractions", "member_lines")
