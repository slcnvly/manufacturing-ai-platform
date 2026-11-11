"""DB 환경 표식(KD-1). DB 하나에는 한 데이터 환경(synthetic / reference / onetouch)의 데이터만 둔다.

- 기동 시(`python -m app.cli check-data-environment`) 표식을 확인한다.
  - 표식이 없으면: 업무 테이블에 다른 출처 등급 행이 없을 때만
    현재 DATA_ENVIRONMENT로 표식을 만든다.
  - 표식이 있고 DATA_ENVIRONMENT와 다르면: 기동을 거부한다(볼륨 전환을 잊은 경우).
- 표식은 system_environment 테이블의 1행(id=1)이다. 앱은 이 행을 바꾸지 않는다.
"""

from sqlalchemy import Engine, func, select, text
from sqlalchemy.orm import Session

from app.models import SystemEnvironment

# data_source 열이 있는 업무 테이블(표식을 처음 만들 때 다른 등급 데이터가 섞여 있는지 검사한다)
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
)

# 표식 생성을 직렬화하는 advisory lock 번호(이 용도 전용 고정값)
ENVIRONMENT_LOCK_KEY = 7_310_004


class DataEnvironmentMismatch(Exception):
    """사용자에게 보여줄 고정 문구. 접속 정보를 넣지 않는다."""


def check_or_claim(engine: Engine, data_environment: str) -> str:
    """표식을 확인하고, 없으면 만든다. 결과 문구를 돌려준다. 불일치면 DataEnvironmentMismatch."""
    with Session(engine) as db:
        db.execute(select(func.pg_advisory_xact_lock(ENVIRONMENT_LOCK_KEY)))
        marker = db.get(SystemEnvironment, 1)
        if marker is not None:
            if marker.data_environment != data_environment:
                raise DataEnvironmentMismatch(
                    f"이 DB는 {marker.data_environment} 환경 DB입니다. "
                    f"DATA_ENVIRONMENT({data_environment})와 DB 볼륨(DB_VOLUME)을 확인해 주세요."
                )
            return f"DB 환경 표식 확인: {data_environment}"
        for table in DATA_SOURCE_TABLES:
            other = db.execute(
                text(f"SELECT 1 FROM {table} WHERE data_source <> :env LIMIT 1"),
                {"env": data_environment},
            ).first()
            if other is not None:
                raise DataEnvironmentMismatch(
                    f"DB에 {data_environment}가 아닌 출처 등급의 데이터가 있어 "
                    "DB 환경 표식을 만들지 않았습니다. DB 볼륨(DB_VOLUME)을 확인해 주세요."
                )
        db.add(SystemEnvironment(id=1, data_environment=data_environment))
        db.commit()
        return f"DB 환경 표식 생성: {data_environment}"
