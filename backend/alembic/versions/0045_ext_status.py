"""REQ-IOT, DSH-03, PRC-02: 바깥 상태 서버에서 당겨 읽은 설비 상태를 쌓는 표

ext_status_snapshots: 받은 스냅샷 원본(라인 코드 + 스냅샷 번호가 고유).
ext_status_cursors: 라인마다 어디까지 받았는가, 수집기가 멈췄는가, 가장 최근 "지금 상태".
equipment_status_bits: 상태 워드의 비트 뜻(기준정보, 적용 시작일별).
ext_status_alarm_events: 알람 비트가 켜져 있던 구간(끝나지 않은 구간은 비트마다 하나).
있던 표와 자료는 바뀌지 않는다. 회사 구분 열은 없다(한 DB에 한 회사).

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-23

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "ext_status_snapshots",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("line_code", sa.String(length=64), nullable=False),
        sa.Column("snapshot_id", sa.BigInteger(), nullable=False),
        sa.Column("collected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("elapsed_seconds", sa.Integer(), nullable=True),
        sa.Column("stale", sa.Boolean(), nullable=False),
        sa.Column("line_state", sa.String(length=16), nullable=False),
        sa.Column("last_alarm_code", sa.String(length=64), nullable=True),
        sa.Column("status_word", sa.Numeric(precision=20, scale=0), nullable=True),
        sa.Column("words", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("job_no", sa.String(length=64), nullable=True),
        sa.Column("coil_code", sa.String(length=64), nullable=True),
        sa.Column("items", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'real')",
            name=op.f("ck_ext_status_snapshots_data_source"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ext_status_snapshots")),
        sa.UniqueConstraint(
            "line_code", "snapshot_id", name=op.f("uq_ext_status_snapshots_line_code")
        ),
    )
    op.create_index(
        "ix_ext_status_snapshots_line_code_collected_at",
        "ext_status_snapshots",
        ["line_code", "collected_at"],
    )
    op.create_table(
        "ext_status_cursors",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("line_code", sa.String(length=64), nullable=False),
        sa.Column("last_snapshot_id", sa.BigInteger(), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=32), nullable=True),
        sa.Column("last_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("halted", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("halt_reason", sa.String(length=200), nullable=True),
        sa.Column("current_state", sa.String(length=16), nullable=True),
        sa.Column("current_stale", sa.Boolean(), nullable=True),
        sa.Column("current_collected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("line_name", sa.String(length=100), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ext_status_cursors")),
        sa.UniqueConstraint("line_code", name=op.f("uq_ext_status_cursors_line_code")),
    )
    op.create_table(
        "equipment_status_bits",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("line_code", sa.String(length=64), nullable=False),
        sa.Column("word", sa.String(length=8), nullable=False),
        sa.Column("bit", sa.SmallInteger(), nullable=False),
        sa.Column("mask", sa.Integer(), nullable=False),
        sa.Column("code_name", sa.String(length=64), nullable=False),
        sa.Column("description", sa.String(length=200), nullable=False),
        sa.Column("is_alarm", sa.Boolean(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.CheckConstraint(
            "bit >= 0 AND bit <= 15", name=op.f("ck_equipment_status_bits_bit_range")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_equipment_status_bits")),
        sa.UniqueConstraint(
            "line_code",
            "word",
            "bit",
            "effective_from",
            name=op.f("uq_equipment_status_bits_line_code"),
        ),
    )
    op.create_table(
        "ext_status_alarm_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("line_code", sa.String(length=64), nullable=False),
        sa.Column("word", sa.String(length=8), nullable=False),
        sa.Column("bit", sa.SmallInteger(), nullable=False),
        sa.Column("started_snapshot_id", sa.BigInteger(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_snapshot_id", sa.BigInteger(), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ext_status_alarm_events")),
    )
    op.create_index(
        "uq_ext_status_alarm_events_open",
        "ext_status_alarm_events",
        ["line_code", "word", "bit"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL"),
    )
    op.create_index(
        "ix_ext_status_alarm_events_line_code_started_at",
        "ext_status_alarm_events",
        ["line_code", "started_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ext_status_alarm_events_line_code_started_at", table_name="ext_status_alarm_events"
    )
    op.drop_index("uq_ext_status_alarm_events_open", table_name="ext_status_alarm_events")
    op.drop_table("ext_status_alarm_events")
    op.drop_table("equipment_status_bits")
    op.drop_table("ext_status_cursors")
    op.drop_index(
        "ix_ext_status_snapshots_line_code_collected_at", table_name="ext_status_snapshots"
    )
    op.drop_table("ext_status_snapshots")
