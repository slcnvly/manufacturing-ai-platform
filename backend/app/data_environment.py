"""DB 표식: 회사와 데이터 종류(KD-1, 두 트랙 분리 2026-11-21).

DB 하나에는 한 회사의 한 종류(가상 / 실제) 데이터만 둔다. 표식은 system_environment의 1행이다.

기동 순서(docker-compose.yml):
  1) `check-data-environment --before-migration` — precheck(): **migration보다 먼저**.
     설정(COMPANY, DATA_KIND)과 DB가 맞지 않으면 migration도 하지 않고 기동을 거부한다.
     이전 스키마의 DB에서도 돌아야 하므로 ORM을 쓰지 않고 SQL로만 본다.
  2) `alembic upgrade head`
  3) `check-data-environment` — check_or_claim(): 표식이 없으면 만들고, 다르면 거부한다.

회사 표식이 비어 있는 DB(이전의 가상 DB)는 자동으로 채우지 않는다.
`python -m app.cli claim-company`로 한 번 명시한다(감사 로그 기록).
"""

from sqlalchemy import Connection, Engine, func, select, text
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.company import load_profile
from app.models import SystemEnvironment

# data_source 열이 있는 업무 테이블(표식을 처음 만들 때 다른 종류의 데이터가 섞여 있는지 검사한다)
DATA_SOURCE_TABLES = (
    "items",
    "customers",
    "order_import_batches",
    "sales_orders",
    "agent_questions",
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
    "baseline_import_batches",
    "cad_files",
    "cad_drawing_answers",
    "generated_boms",
    "quote_documents",
    "equipment_telemetry",
    "ext_status_snapshots",
    "ext_status_minutes",
    "production_orders",
    "material_lots",
)

# 표식 생성을 직렬화하는 advisory lock 번호(이 용도 전용 고정값)
ENVIRONMENT_LOCK_KEY = 7_310_004

WRONG_KIND = (
    "이 DB는 {found} 데이터 DB입니다. DATA_KIND({wanted})와 DB 볼륨(DB_VOLUME)을 확인해 주세요."
)
WRONG_COMPANY = (
    "이 DB는 설정된 회사(COMPANY)의 DB가 아닙니다. COMPANY와 DB 볼륨(DB_VOLUME)을 확인해 주세요."
)
NO_COMPANY = (
    "이 DB에는 회사 표식이 없습니다. 이 DB가 설정된 회사(COMPANY)의 것이 맞으면 "
    "`python -m app.cli claim-company`를 한 번 실행해 주세요."
)
OTHER_ROWS = (
    "DB에 {wanted}가 아닌 종류의 데이터가 있어 DB 표식을 만들지 않았습니다. "
    "DB 볼륨(DB_VOLUME)을 확인해 주세요."
)


class DataEnvironmentMismatch(Exception):
    """사용자에게 보여줄 고정 문구. 접속 정보와 다른 회사 이름을 넣지 않는다."""


def _kind_of(value: str) -> str:
    """행의 출처 등급·이전 표식 값을 데이터 종류로 바꾼다(synthetic이 아니면 실제)."""
    return "synthetic" if value == "synthetic" else "real"


def _table_exists(connection: Connection, table: str) -> bool:
    return bool(
        connection.execute(
            text("SELECT to_regclass(:name) IS NOT NULL"), {"name": f"public.{table}"}
        ).scalar()
    )


def _columns(connection: Connection, table: str) -> set[str]:
    rows = connection.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = :name"
        ),
        {"name": table},
    )
    return {str(r[0]) for r in rows}


def _has_rows_of_other_kind(connection: Connection, data_kind: str) -> bool:
    for table in DATA_SOURCE_TABLES:
        if not _table_exists(connection, table):
            continue
        sources = connection.execute(
            text(f"SELECT DISTINCT data_source FROM {table}")  # noqa: S608 (고정 테이블 목록)
        ).scalars()
        if any(_kind_of(str(s)) != data_kind for s in sources):
            return True
    return False


def precheck(engine: Engine, company: str, data_kind: str) -> str:
    """migration 전에 하는 검사. 스키마 버전과 관계없이 동작한다. 불일치면 예외."""
    with engine.connect() as connection:
        if not _table_exists(connection, "system_environment"):
            # 빈 DB이거나 표식이 생기기 전(0005 이전) 스키마
            if _has_rows_of_other_kind(connection, data_kind):
                raise DataEnvironmentMismatch(OTHER_ROWS.format(wanted=data_kind))
            return "DB 표식 사전 검사: 표식 테이블 없음(새 DB) — migration 진행"
        columns = _columns(connection, "system_environment")
        kind_column = "data_kind" if "data_kind" in columns else "data_environment"
        company_column = "company" if "company" in columns else "NULL"
        row = connection.execute(
            text(f"SELECT {kind_column}, {company_column} FROM system_environment WHERE id = 1")  # noqa: S608
        ).first()
        if row is None:
            if _has_rows_of_other_kind(connection, data_kind):
                raise DataEnvironmentMismatch(OTHER_ROWS.format(wanted=data_kind))
            return "DB 표식 사전 검사: 표식 없음 — migration 진행"
        found_value, found_company = str(row[0]), row[1]
        found_kind = _kind_of(found_value)
        if found_kind != data_kind:
            raise DataEnvironmentMismatch(WRONG_KIND.format(found=found_kind, wanted=data_kind))
        if "company" in columns:
            if found_company is not None and found_company != company:
                raise DataEnvironmentMismatch(WRONG_COMPANY)
        elif found_kind == "real":
            # 회사 열이 생기기 전의 실제 데이터 DB: 이전 표식 값이 어느 회사 것인지는
            # 설정된 회사의 프로필이 안다(다른 회사 프로필은 읽지 않는다).
            if found_value != load_profile(company).legacy_real_environment:
                raise DataEnvironmentMismatch(WRONG_COMPANY)
        return f"DB 표식 사전 검사 통과: {data_kind}"


def check_or_claim(engine: Engine, company: str, data_kind: str) -> str:
    """표식을 확인하고, 없으면 만든다. 결과 문구를 돌려준다. 불일치면 DataEnvironmentMismatch."""
    with Session(engine) as db:
        db.execute(select(func.pg_advisory_xact_lock(ENVIRONMENT_LOCK_KEY)))
        marker = db.get(SystemEnvironment, 1)
        if marker is not None:
            if marker.data_kind != data_kind:
                raise DataEnvironmentMismatch(
                    WRONG_KIND.format(found=marker.data_kind, wanted=data_kind)
                )
            if marker.company is None:
                raise DataEnvironmentMismatch(NO_COMPANY)
            if marker.company != company:
                raise DataEnvironmentMismatch(WRONG_COMPANY)
            return f"DB 표식 확인: {company} / {data_kind}"
        if _has_rows_of_other_kind(db.connection(), data_kind):
            raise DataEnvironmentMismatch(OTHER_ROWS.format(wanted=data_kind))
        db.add(SystemEnvironment(id=1, data_kind=data_kind, company=company))
        db.commit()
        return f"DB 표식 생성: {company} / {data_kind}"


def claim_company(engine: Engine, company: str, data_kind: str) -> str:
    """회사 표식이 비어 있는 DB에 회사를 한 번 적는다(명시적 실행, 감사 로그)."""
    with Session(engine) as db:
        db.execute(select(func.pg_advisory_xact_lock(ENVIRONMENT_LOCK_KEY)))
        marker = db.get(SystemEnvironment, 1)
        if marker is None:
            raise DataEnvironmentMismatch(
                "DB 표식이 없습니다. 새 DB는 기동할 때 표식이 자동으로 만들어집니다."
            )
        if marker.data_kind != data_kind:
            raise DataEnvironmentMismatch(
                WRONG_KIND.format(found=marker.data_kind, wanted=data_kind)
            )
        if marker.company is not None:
            if marker.company == company:
                return f"이미 회사 표식이 있습니다: {company} / {data_kind}"
            raise DataEnvironmentMismatch(WRONG_COMPANY)
        marker.company = company
        record_audit(
            db,
            AuditContext.for_cli(),
            action="cli.claim_company",
            target_type="system_environment",
            target_id=1,
            before={"company": None, "data_kind": data_kind},
            after={"company": company, "data_kind": data_kind},
        )
        db.commit()
        return f"회사 표식을 적었습니다: {company} / {data_kind}"
