"""두 트랙 분리: DB 표식에 회사, 출처 등급을 synthetic / real로 (ADM-04)

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-21

- system_environment: data_environment → data_kind(synthetic / real), company 열 추가.
  이전 값 reference는 kyungdong 회사의 실제 데이터만을 뜻했고(CLAUDE.md),
  onetouch는 onetouch 회사의 실제 데이터였다.
  그래서 reference → (kyungdong, real), onetouch → (onetouch, real)로 옮긴다.
  synthetic은 어느 회사 것인지 이 값만으로 알 수 없으므로 company를 비워 두고,
  `python -m app.cli claim-company`로 한 번 명시하게 한다.
- data_source 열이 있는 20개 테이블: reference·onetouch → real.
  한 DB에는 한 회사 데이터만 있으므로 회사는 행에 적지 않는다.
- 실제 데이터 DB에는 적용 전에 pg_dump 백업을 만든다(README "데이터 환경 전환").
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DATA_SOURCE_TABLES = (
    "items",
    "customers",
    "order_import_batches",
    "sales_orders",
    "agent_questions",
    "baseline_import_batches",
    "code_values",
    "locations",
    "processes",
    "product_models",
    "bom_templates",
    "bom_template_lines",
    "quote_rates",
    "drawings",
    "drawing_revisions",
    "drawing_order_links",
    "quote_history",
    "cad_files",
    "generated_boms",
    "quote_documents",
)

OLD_SOURCES = "data_source IN ('synthetic', 'reference', 'onetouch')"
NEW_SOURCES = "data_source IN ('synthetic', 'real')"


def upgrade() -> None:
    # 1) 표식: 회사 열, 종류 값
    op.add_column("system_environment", sa.Column("company", sa.String(length=16), nullable=True))
    op.drop_constraint(
        op.f("ck_system_environment_data_environment"), "system_environment", type_="check"
    )
    op.execute(
        "UPDATE system_environment SET company = 'kyungdong' WHERE data_environment = 'reference'"
    )
    op.execute(
        "UPDATE system_environment SET company = 'onetouch' WHERE data_environment = 'onetouch'"
    )
    op.execute(
        "UPDATE system_environment SET data_environment = 'real' "
        "WHERE data_environment IN ('reference', 'onetouch')"
    )
    op.alter_column("system_environment", "data_environment", new_column_name="data_kind")
    op.create_check_constraint(
        op.f("ck_system_environment_data_kind"),
        "system_environment",
        "data_kind IN ('synthetic', 'real')",
    )

    # 2) 행의 출처 등급
    for table in DATA_SOURCE_TABLES:
        op.drop_constraint(op.f(f"ck_{table}_data_source"), table, type_="check")
        op.execute(
            f"UPDATE {table} SET data_source = 'real' "  # noqa: S608 (고정 테이블 목록)
            "WHERE data_source IN ('reference', 'onetouch')"
        )
        op.create_check_constraint(op.f(f"ck_{table}_data_source"), table, NEW_SOURCES)


def downgrade() -> None:
    # 실제 등급의 이전 이름은 회사 표식으로 정한다(kyungdong → reference, 그 밖 → onetouch).
    bind = op.get_bind()
    company = bind.execute(sa.text("SELECT company FROM system_environment")).scalar()
    old_real = "reference" if company == "kyungdong" else "onetouch"
    for table in DATA_SOURCE_TABLES:
        op.drop_constraint(op.f(f"ck_{table}_data_source"), table, type_="check")
        op.execute(
            f"UPDATE {table} SET data_source = '{old_real}' "  # noqa: S608
            "WHERE data_source = 'real'"
        )
        op.create_check_constraint(op.f(f"ck_{table}_data_source"), table, OLD_SOURCES)

    op.drop_constraint(op.f("ck_system_environment_data_kind"), "system_environment", type_="check")
    op.alter_column("system_environment", "data_kind", new_column_name="data_environment")
    op.execute(
        f"UPDATE system_environment SET data_environment = '{old_real}' "  # noqa: S608
        "WHERE data_environment = 'real'"
    )
    op.create_check_constraint(
        op.f("ck_system_environment_data_environment"),
        "system_environment",
        "data_environment IN ('synthetic', 'reference', 'onetouch')",
    )
    op.drop_column("system_environment", "company")
