"""PRC-01, SHP-03: 현장 화면(작업, 확인, 사람별 시간, 자재, 도면, 실측, 검사 적용 여부, 근거자료)

- 새 표 8개. 현장 화면을 쓰지 않는 회사에서는 빈 표로 남는다.
- 있던 표에 열 3개(모두 NULL 허용): material_lots.heat_no, inspections.instrument,
  shipments.location_id.
- 공정 시작·종료, 투입 자재, 검사 판정, 제품 LOT은 있던 표가 주인이다(두 번 두지 않는다).

Revision ID: 0047
Revises: 0046
Create Date: 2026-12-25

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0047"
down_revision: str | None = "0046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "order_drawings",
    "field_jobs",
    "field_job_checks",
    "field_work_segments",
    "field_job_materials",
    "measurements",
    "inspection_requirements",
    "inspection_files",
)


def _id() -> sa.Column[int]:
    return sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False)


def _ref(name: str, nullable: bool = False) -> sa.Column[int]:
    return sa.Column(name, sa.BigInteger(), nullable=nullable)


def _now(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def _fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=op.f(f"fk_{table}_{column}_{target}")
    )


def _pk(table: str) -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}"))


def _check(table: str, name: str, rule: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(rule, name=op.f(f"ck_{table}_{name}"))


def upgrade() -> None:
    op.add_column("material_lots", sa.Column("heat_no", sa.String(length=100), nullable=True))
    op.add_column("inspections", sa.Column("instrument", sa.String(length=100), nullable=True))
    op.add_column("shipments", _ref("location_id", nullable=True))
    op.create_foreign_key(
        op.f("fk_shipments_location_id_locations"),
        "shipments",
        "locations",
        ["location_id"],
        ["id"],
    )

    op.create_table(
        "order_drawings",
        _id(),
        _ref("production_order_id"),
        _ref("cad_file_id", nullable=True),
        sa.Column("drawing_no", sa.String(length=100), nullable=False),
        sa.Column("revision", sa.String(length=50), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        _ref("approved_by"),
        _now("approved_at"),
        _fk("order_drawings", "production_order_id", "production_orders"),
        _fk("order_drawings", "cad_file_id", "cad_files"),
        _fk("order_drawings", "approved_by", "users"),
        _pk("order_drawings"),
    )
    op.create_index(
        "ix_order_drawings_production_order_id", "order_drawings", ["production_order_id"]
    )

    op.create_table(
        "field_jobs",
        _id(),
        _ref("production_order_id"),
        sa.Column("process_code", sa.String(length=50), nullable=False),
        sa.Column("part", sa.String(length=50), server_default="", nullable=False),
        _ref("work_order_line_id", nullable=True),
        sa.Column("rework_seq", sa.Integer(), server_default="0", nullable=False),
        _ref("order_drawing_id", nullable=True),
        sa.Column("product_family", sa.String(length=100), nullable=True),
        sa.Column("size_value", sa.Numeric(), nullable=True),
        sa.Column("size_unit", sa.String(length=20), nullable=True),
        sa.Column("work_type", sa.String(length=50), nullable=True),
        sa.Column("completed_scope", sa.String(length=100), nullable=True),
        sa.Column("total_qty", sa.Numeric(), nullable=True),
        sa.Column("good_qty", sa.Numeric(), nullable=True),
        sa.Column("defect_qty", sa.Numeric(), nullable=True),
        sa.Column("pending_qty", sa.Numeric(), nullable=True),
        sa.Column("quantity_source", sa.String(length=20), nullable=True),
        sa.Column("equipment_code", sa.String(length=50), nullable=True),
        sa.Column("equipment_collected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("issue_note", sa.String(length=500), nullable=True),
        _ref("shipment_id", nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        _ref("closed_by", nullable=True),
        _now("created_at"),
        _ref("created_by"),
        _now("updated_at"),
        _check("field_jobs", "rework_seq_non_negative", "rework_seq >= 0"),
        _check(
            "field_jobs",
            "quantity_sum",
            "(total_qty IS NULL AND good_qty IS NULL AND defect_qty IS NULL"
            " AND pending_qty IS NULL) OR (good_qty >= 0 AND defect_qty >= 0"
            " AND pending_qty >= 0 AND total_qty = good_qty + defect_qty + pending_qty)",
        ),
        _check(
            "field_jobs",
            "quantity_source",
            "quantity_source IN ('manual', 'equipment_confirmed')",
        ),
        _fk("field_jobs", "production_order_id", "production_orders"),
        _fk("field_jobs", "work_order_line_id", "work_order_lines"),
        _fk("field_jobs", "order_drawing_id", "order_drawings"),
        _fk("field_jobs", "shipment_id", "shipments"),
        _fk("field_jobs", "closed_by", "users"),
        _fk("field_jobs", "created_by", "users"),
        _pk("field_jobs"),
        sa.UniqueConstraint(
            "production_order_id",
            "process_code",
            "part",
            "work_order_line_id",
            "rework_seq",
            name="uq_field_jobs_target",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_field_jobs_process_code_closed_at", "field_jobs", ["process_code", "closed_at"]
    )

    op.create_table(
        "field_job_checks",
        _id(),
        _ref("job_id"),
        sa.Column("item_code", sa.String(length=50), nullable=False),
        sa.Column("result", sa.String(length=16), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        _ref("checked_by"),
        _now("checked_at"),
        _check("field_job_checks", "result", "result IN ('ok', 'not_applicable')"),
        _check("field_job_checks", "reason_required", "result = 'ok' OR note IS NOT NULL"),
        _fk("field_job_checks", "job_id", "field_jobs"),
        _fk("field_job_checks", "checked_by", "users"),
        _pk("field_job_checks"),
        sa.UniqueConstraint("job_id", "item_code", name=op.f("uq_field_job_checks_job_id")),
    )

    op.create_table(
        "field_work_segments",
        _id(),
        _ref("job_id"),
        _ref("user_id"),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("reason_code", sa.String(length=50), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        _check("field_work_segments", "kind", "kind IN ('work', 'pause')"),
        _check("field_work_segments", "time_order", "ended_at IS NULL OR ended_at >= started_at"),
        _check("field_work_segments", "pause_reason", "kind = 'work' OR reason_code IS NOT NULL"),
        _fk("field_work_segments", "job_id", "field_jobs"),
        _fk("field_work_segments", "user_id", "users"),
        _pk("field_work_segments"),
    )
    op.create_index(
        "uq_field_work_segments_open_work",
        "field_work_segments",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL AND kind = 'work'"),
    )
    op.create_index(
        "uq_field_work_segments_open_job",
        "field_work_segments",
        ["job_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL"),
    )

    op.create_table(
        "field_job_materials",
        _id(),
        _ref("job_id"),
        _ref("material_usage_id"),
        sa.Column("created_usage", sa.Boolean(), nullable=False),
        _ref("created_by"),
        _now("created_at"),
        _fk("field_job_materials", "job_id", "field_jobs"),
        _fk("field_job_materials", "material_usage_id", "material_usages"),
        _fk("field_job_materials", "created_by", "users"),
        _pk("field_job_materials"),
        sa.UniqueConstraint(
            "job_id", "material_usage_id", name=op.f("uq_field_job_materials_job_id")
        ),
    )

    op.create_table(
        "measurements",
        _id(),
        _ref("inspection_id", nullable=True),
        _ref("field_job_id", nullable=True),
        sa.Column("item_name", sa.String(length=100), nullable=False),
        sa.Column("value", sa.Numeric(), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=True),
        sa.Column("criterion", sa.String(length=500), nullable=True),
        sa.Column("lower_limit", sa.Numeric(), nullable=True),
        sa.Column("upper_limit", sa.Numeric(), nullable=True),
        _ref("measured_by"),
        _now("measured_at"),
        _check("measurements", "one_target", "(inspection_id IS NULL) <> (field_job_id IS NULL)"),
        _fk("measurements", "inspection_id", "inspections"),
        _fk("measurements", "field_job_id", "field_jobs"),
        _fk("measurements", "measured_by", "users"),
        _pk("measurements"),
    )
    op.create_index("ix_measurements_inspection_id", "measurements", ["inspection_id"])
    op.create_index("ix_measurements_field_job_id", "measurements", ["field_job_id"])

    op.create_table(
        "inspection_requirements",
        _id(),
        _ref("production_order_id"),
        sa.Column("inspection_type", sa.String(length=32), nullable=False),
        sa.Column("is_applicable", sa.Boolean(), nullable=False),
        sa.Column("basis", sa.String(length=500), nullable=False),
        _ref("decided_by"),
        _now("decided_at"),
        _fk("inspection_requirements", "production_order_id", "production_orders"),
        _fk("inspection_requirements", "decided_by", "users"),
        _pk("inspection_requirements"),
        sa.UniqueConstraint(
            "production_order_id",
            "inspection_type",
            name=op.f("uq_inspection_requirements_production_order_id"),
        ),
    )

    op.create_table(
        "inspection_files",
        _id(),
        _ref("inspection_id"),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=50), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        _ref("uploaded_by"),
        _now("uploaded_at"),
        _fk("inspection_files", "inspection_id", "inspections"),
        _fk("inspection_files", "uploaded_by", "users"),
        _pk("inspection_files"),
    )
    op.create_index("ix_inspection_files_inspection_id", "inspection_files", ["inspection_id"])


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
    op.drop_constraint(op.f("fk_shipments_location_id_locations"), "shipments", type_="foreignkey")
    op.drop_column("shipments", "location_id")
    op.drop_column("inspections", "instrument")
    op.drop_column("material_lots", "heat_no")
