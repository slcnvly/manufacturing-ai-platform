"""KD-16: 도면 Vision 값(규칙 값과 나란히), 도면 종류, Vision 호출 기록, PDF 도면 (QTE-01, QTE-02)

Revision ID: 0022
Revises: 0021
Create Date: 2026-11-23

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SOURCE = op.f("ck_cad_features_source")
STATUS = op.f("ck_cad_features_status")
FORMAT = op.f("ck_cad_files_file_format")
AGREEMENT = op.f("ck_cad_features_agreement")
METHOD_CHOICE = op.f("ck_cad_features_method_choice")
OLD_SOURCES = (
    "'dxf_attrib', 'table_cell', 'dimension', 'text_rule', 'filename', 'mapping', 'manual'"
)
OLD_STATUSES = "'suggested', 'missing', 'edited', 'confirmed'"


def upgrade() -> None:
    op.drop_constraint(FORMAT, "cad_files", type_="check")
    op.create_check_constraint(FORMAT, "cad_files", "file_format IN ('dwg', 'dxf', 'pdf')")
    op.add_column(
        "cad_jobs",
        sa.Column("vision_requested", sa.Boolean(), server_default="true", nullable=False),
    )
    # 이미 처리가 끝난 도면은 "다시 처리"를 누를 때만 Vision을 부른다
    op.execute(
        "UPDATE cad_jobs SET vision_requested = false WHERE status IN ('succeeded', 'failed')"
    )
    op.add_column("cad_extractions", sa.Column("preview_png", sa.LargeBinary(), nullable=True))
    op.add_column("cad_extractions", sa.Column("drawing_kind", sa.String(length=24), nullable=True))

    op.add_column(
        "cad_features", sa.Column("rule_value_text", sa.String(length=500), nullable=True)
    )
    op.add_column("cad_features", sa.Column("rule_value_number", sa.Numeric(), nullable=True))
    op.add_column("cad_features", sa.Column("rule_confidence", sa.String(length=10), nullable=True))
    op.add_column(
        "cad_features", sa.Column("vision_value_text", sa.String(length=500), nullable=True)
    )
    op.add_column("cad_features", sa.Column("vision_value_number", sa.Numeric(), nullable=True))
    op.add_column("cad_features", sa.Column("vision_where", sa.String(length=200), nullable=True))
    op.add_column("cad_features", sa.Column("agreement", sa.String(length=16), nullable=True))
    op.add_column("cad_features", sa.Column("method_choice", sa.String(length=8), nullable=True))
    # 지금까지의 제안값은 모두 규칙이 읽은 값이다(사람이 고친 칸의 처음 값은 수정 이력에 있다)
    op.execute(
        "UPDATE cad_features SET rule_value_text = value_text, rule_value_number = value_number, "
        "rule_confidence = confidence WHERE status IN ('suggested', 'missing') "
        "AND source NOT IN ('manual', 'mapping')"
    )
    op.drop_constraint(SOURCE, "cad_features", type_="check")
    op.create_check_constraint(SOURCE, "cad_features", f"source IN ({OLD_SOURCES}, 'vision')")
    op.drop_constraint(STATUS, "cad_features", type_="check")
    op.create_check_constraint(
        STATUS, "cad_features", f"status IN ({OLD_STATUSES}, 'not_applicable')"
    )
    op.create_check_constraint(
        AGREEMENT,
        "cad_features",
        "agreement IN ('agree', 'differ', 'rule_only', 'vision_only', 'none')",
    )
    op.create_check_constraint(
        METHOD_CHOICE,
        "cad_features",
        "method_choice IN ('rule', 'vision', 'both', 'neither')",
    )

    op.create_table(
        "cad_vision_runs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("file_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=True),
        sa.Column("model", sa.String(length=64), nullable=True),
        sa.Column("image_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("cached_input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('ok', 'error', 'skipped')", name=op.f("ck_cad_vision_runs_status")
        ),
        sa.ForeignKeyConstraint(
            ["file_id"], ["cad_files.id"], name=op.f("fk_cad_vision_runs_file_id_cad_files")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cad_vision_runs")),
    )
    op.create_index("ix_cad_vision_runs_file_id", "cad_vision_runs", ["file_id"])
    op.create_index("ix_cad_vision_runs_created_at", "cad_vision_runs", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_cad_vision_runs_created_at", table_name="cad_vision_runs")
    op.drop_index("ix_cad_vision_runs_file_id", table_name="cad_vision_runs")
    op.drop_table("cad_vision_runs")
    op.drop_constraint(METHOD_CHOICE, "cad_features", type_="check")
    op.drop_constraint(AGREEMENT, "cad_features", type_="check")
    # 되돌릴 때 새 상태·출처·형식의 행은 이전 값으로 옮긴다(행을 지우지 않는다)
    op.execute("UPDATE cad_features SET status = 'missing' WHERE status = 'not_applicable'")
    op.execute("UPDATE cad_features SET source = 'text_rule' WHERE source = 'vision'")
    op.drop_constraint(STATUS, "cad_features", type_="check")
    op.create_check_constraint(STATUS, "cad_features", f"status IN ({OLD_STATUSES})")
    op.drop_constraint(SOURCE, "cad_features", type_="check")
    op.create_check_constraint(SOURCE, "cad_features", f"source IN ({OLD_SOURCES})")
    for column in (
        "method_choice",
        "agreement",
        "vision_where",
        "vision_value_number",
        "vision_value_text",
        "rule_confidence",
        "rule_value_number",
        "rule_value_text",
    ):
        op.drop_column("cad_features", column)
    op.drop_column("cad_extractions", "drawing_kind")
    op.drop_column("cad_extractions", "preview_png")
    op.drop_column("cad_jobs", "vision_requested")
    op.execute("UPDATE cad_files SET file_format = 'dxf' WHERE file_format = 'pdf'")
    op.drop_constraint(FORMAT, "cad_files", type_="check")
    op.create_check_constraint(FORMAT, "cad_files", "file_format IN ('dwg', 'dxf')")
