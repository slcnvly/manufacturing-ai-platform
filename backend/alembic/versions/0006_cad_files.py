"""QTE-1: 도면 파일·원본·처리 작업·추출 결과·Feature·수정 이력 (QTE-01, QTE-02)

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-11

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _now(name: str) -> "sa.Column[object]":
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _jsonb(name: str, nullable: bool = False) -> "sa.Column[object]":
    return sa.Column(name, postgresql.JSONB(astext_type=sa.Text()), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "cad_files",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=False),
        sa.Column("file_format", sa.String(length=8), nullable=False),
        sa.Column("dwg_version", sa.String(length=16), nullable=True),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column("uploaded_by", sa.BigInteger(), nullable=False),
        _now("uploaded_at"),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'reference', 'onetouch')",
            name=op.f("ck_cad_files_data_source"),
        ),
        sa.CheckConstraint("file_format IN ('dwg', 'dxf')", name=op.f("ck_cad_files_file_format")),
        sa.ForeignKeyConstraint(
            ["uploaded_by"], ["users.id"], name=op.f("fk_cad_files_uploaded_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cad_files")),
        sa.UniqueConstraint("file_sha256", name=op.f("uq_cad_files_file_sha256")),
    )
    op.create_index("ix_cad_files_uploaded_at", "cad_files", ["uploaded_at"])
    op.create_table(
        "cad_file_contents",
        sa.Column("file_id", sa.BigInteger(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(
            ["file_id"], ["cad_files.id"], name=op.f("fk_cad_file_contents_file_id_cad_files")
        ),
        sa.PrimaryKeyConstraint("file_id", name=op.f("pk_cad_file_contents")),
    )
    op.create_table(
        "cad_jobs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("file_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_code", sa.String(length=32), nullable=True),
        sa.Column("error_message", sa.String(length=200), nullable=True),
        sa.Column("worker_id", sa.String(length=64), nullable=True),
        _now("created_at"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("convert_ms", sa.Integer(), nullable=True),
        sa.Column("convert_peak_rss_kb", sa.Integer(), nullable=True),
        sa.Column("extract_ms", sa.Integer(), nullable=True),
        sa.Column("extract_peak_rss_kb", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed')",
            name=op.f("ck_cad_jobs_status"),
        ),
        sa.ForeignKeyConstraint(
            ["file_id"], ["cad_files.id"], name=op.f("fk_cad_jobs_file_id_cad_files")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cad_jobs")),
        sa.UniqueConstraint("file_id", name=op.f("uq_cad_jobs_file_id")),
    )
    op.create_index("ix_cad_jobs_status", "cad_jobs", ["status"])
    op.create_table(
        "cad_extractions",
        sa.Column("file_id", sa.BigInteger(), nullable=False),
        sa.Column("dxf_version", sa.String(length=16), nullable=True),
        sa.Column("insunits", sa.Integer(), nullable=True),
        _jsonb("entity_counts"),
        sa.Column("text_count", sa.Integer(), nullable=False),
        sa.Column("dimension_count", sa.Integer(), nullable=False),
        sa.Column("layer_count", sa.Integer(), nullable=False),
        _jsonb("extents", nullable=True),
        _jsonb("warnings"),
        sa.Column("preview_svg", sa.Text(), nullable=True),
        sa.Column("preview_bytes", sa.Integer(), nullable=True),
        sa.Column("preview_note", sa.String(length=200), nullable=True),
        _now("created_at"),
        sa.ForeignKeyConstraint(
            ["file_id"], ["cad_files.id"], name=op.f("fk_cad_extractions_file_id_cad_files")
        ),
        sa.PrimaryKeyConstraint("file_id", name=op.f("pk_cad_extractions")),
    )
    op.create_table(
        "cad_features",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("file_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.Column("value_text", sa.String(length=500), nullable=True),
        sa.Column("value_number", sa.Numeric(), nullable=True),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("confidence", sa.String(length=10), nullable=False),
        _jsonb("evidence"),
        _jsonb("candidates"),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        _now("updated_at"),
        sa.CheckConstraint(
            "source IN ('dxf_attrib', 'dimension', 'text_rule', 'filename', 'mapping', 'manual')",
            name=op.f("ck_cad_features_source"),
        ),
        sa.CheckConstraint(
            "status IN ('suggested', 'missing', 'edited', 'confirmed')",
            name=op.f("ck_cad_features_status"),
        ),
        sa.CheckConstraint(
            "confidence IN ('high', 'medium', 'low', 'none')",
            name=op.f("ck_cad_features_confidence"),
        ),
        sa.ForeignKeyConstraint(
            ["file_id"], ["cad_files.id"], name=op.f("fk_cad_features_file_id_cad_files")
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_cad_features_updated_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cad_features")),
        sa.UniqueConstraint("file_id", "name", name=op.f("uq_cad_features_file_id")),
    )
    op.create_table(
        "cad_feature_edits",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("feature_id", sa.BigInteger(), nullable=False),
        sa.Column("edited_by", sa.BigInteger(), nullable=False),
        _now("edited_at"),
        _jsonb("before"),
        _jsonb("after"),
        sa.Column("comment", sa.String(length=500), nullable=True),
        sa.ForeignKeyConstraint(
            ["feature_id"],
            ["cad_features.id"],
            name=op.f("fk_cad_feature_edits_feature_id_cad_features"),
        ),
        sa.ForeignKeyConstraint(
            ["edited_by"], ["users.id"], name=op.f("fk_cad_feature_edits_edited_by_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cad_feature_edits")),
    )
    op.create_index("ix_cad_feature_edits_feature_id", "cad_feature_edits", ["feature_id"])


def downgrade() -> None:
    op.drop_index("ix_cad_feature_edits_feature_id", table_name="cad_feature_edits")
    op.drop_table("cad_feature_edits")
    op.drop_table("cad_features")
    op.drop_table("cad_extractions")
    op.drop_index("ix_cad_jobs_status", table_name="cad_jobs")
    op.drop_table("cad_jobs")
    op.drop_table("cad_file_contents")
    op.drop_index("ix_cad_files_uploaded_at", table_name="cad_files")
    op.drop_table("cad_files")
