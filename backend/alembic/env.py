"""Alembic 실행 환경.

대상 DB 결정 규칙:
  1) 호출하는 쪽이 config.attributes["database_url"]로 URL을 넘기면 그것을 사용한다(테스트).
  2) 없으면 애플리케이션 설정의 DATABASE_URL을 사용한다(개발 환경 기동).

URL은 config.set_main_option으로 넣지 않는다.
(ConfigParser가 '%'를 특수문자로 해석해 비밀번호에 따라 오류가 나기 때문)
"""

import logging
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, make_url, pool

from app.db import CONNECT_TIMEOUT_SECONDS
from app.models import Base

config = context.config

# 테스트에서는 pytest의 로그 수집(caplog)을 건드리지 않도록 로그 설정을 생략할 수 있다.
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

logger = logging.getLogger("alembic.env")

# 모델 정의(app/models.py). migration은 직접 작성하고, 모델과 일치하는지는 테스트가 검사한다.
target_metadata = Base.metadata


def get_database_url() -> str:
    url = config.attributes.get("database_url")
    if url:
        return str(url)
    from app.config import get_settings

    return get_settings().database_url.get_secret_value()


def run_migrations_offline() -> None:
    url = get_database_url()
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = get_database_url()
    # DB 이름만 출력한다. 호스트, 사용자명, 비밀번호, URL은 출력하지 않는다.
    logger.info("alembic target database: %s", make_url(url).database)
    connectable = create_engine(
        url,
        poolclass=pool.NullPool,
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
