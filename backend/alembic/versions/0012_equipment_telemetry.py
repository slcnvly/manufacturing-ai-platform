"""KD-IOT-1: 설비 수집 메시지와 형식 오류 기록 (KD-IOT-01, DSH-03, PRC-02)

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-22

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "equipment_telemetry",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("message_id", sa.String(length=36), nullable=False),
        sa.Column("equipment_code", sa.String(length=64), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("equipment_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(length=8), nullable=False),
        sa.Column("job_no", sa.String(length=64), nullable=True),
        sa.Column("job_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("job_ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("produced_count", sa.Integer(), nullable=False),
        sa.Column("data_source", sa.String(length=16), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.CheckConstraint(
            "data_source IN ('synthetic', 'real')",
            name=op.f("ck_equipment_telemetry_data_source"),
        ),
        sa.CheckConstraint(
            "state IN ('RUN', 'IDLE', 'STOP', 'ALARM')", name=op.f("ck_equipment_telemetry_state")
        ),
        sa.CheckConstraint(
            "produced_count >= 0", name=op.f("ck_equipment_telemetry_produced_count_nonnegative")
        ),
        sa.CheckConstraint("seq >= 0", name=op.f("ck_equipment_telemetry_seq_nonnegative")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_equipment_telemetry")),
        sa.UniqueConstraint("message_id", name=op.f("uq_equipment_telemetry_message_id")),
    )
    op.create_index(
        "ix_equipment_telemetry_equipment_code_equipment_time",
        "equipment_telemetry",
        ["equipment_code", "equipment_time"],
    )
    op.create_table(
        "iot_rejected_messages",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("topic", sa.String(length=255), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.Column("payload_bytes", sa.Integer(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=NOW, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_iot_rejected_messages")),
    )
    op.create_index(
        "ix_iot_rejected_messages_received_at", "iot_rejected_messages", ["received_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_iot_rejected_messages_received_at", table_name="iot_rejected_messages")
    op.drop_table("iot_rejected_messages")
    op.drop_index(
        "ix_equipment_telemetry_equipment_code_equipment_time", table_name="equipment_telemetry"
    )
    op.drop_table("equipment_telemetry")
