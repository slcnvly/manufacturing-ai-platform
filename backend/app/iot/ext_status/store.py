"""설비 상태를 어느 DB에 두는가(REQ-IOT, DSH-03).

바깥 상태 서버의 값은 실제 자료다. 가상 데이터 환경의 DB에 섞지 않으려고, 가상 데이터 환경에서는
같은 DB 서버에 "설비 상태 전용 DB"를 하나 더 두고 수집기와 조회 API가 그 DB만 쓴다(2026-12-24).

- 전용 DB를 쓰는 조건: EXT_STATUS_DB_NAME이 있고, 데이터 종류가 가상이고, 회사 프로필에 상태
  원본 모듈이 있다. 하나라도 아니면 지금 DB를 그대로 쓴다(실제 데이터 환경은 나눌 이유가 없다).
- 전용 DB의 표식은 "이 회사 / real"이다. 구조는 같은 migration으로 만들고 설비 상태 표만 채운다.
- 전용 DB는 `python -m app.cli ext-status prepare-db`가 만든다(없으면 생성 → 사전 검사 →
  migration → 표식 확인). 주소·계정·비밀번호는 지금 DB의 것을 그대로 쓰고 DB 이름만 다르다.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

from fastapi import Depends
from sqlalchemy import URL, Engine, make_url, text
from sqlalchemy.orm import Session

from app.company import profile_for
from app.config import Settings, get_settings
from app.data_environment import check_or_claim, precheck
from app.db import create_db_engine, get_engine

STATUS_KIND = "real"
NOT_USED = "설비 상태 전용 DB를 쓰지 않는 환경입니다(할 일 없음)."
SAME_NAME = "EXT_STATUS_DB_NAME이 지금 DB의 이름과 같습니다. 다른 이름을 주세요."

_engines: dict[str, Engine] = {}


def split_name(settings: Settings) -> str | None:
    """설비 상태 전용 DB의 이름. 전용 DB를 쓰지 않는 환경이면 None."""
    if not settings.ext_status_db_name or settings.data_kind != "synthetic":
        return None
    if not profile_for(settings).ext_status_module:
        return None
    return settings.ext_status_db_name


def status_kind(settings: Settings) -> str:
    """설비 상태 행에 적는 데이터 종류: 전용 DB면 실제, 아니면 이 환경의 종류."""
    return STATUS_KIND if split_name(settings) is not None else settings.data_kind


def status_url(settings: Settings) -> URL | None:
    name = split_name(settings)
    if name is None:
        return None
    main_url = make_url(settings.database_url.get_secret_value())
    if main_url.database == name:
        raise ValueError(SAME_NAME)
    return main_url.set(database=name)


def status_engine(settings: Settings, main_engine: Engine) -> Engine:
    """설비 상태를 읽고 쓰는 엔진. 전용 DB를 쓰지 않으면 지금 DB의 엔진."""
    url = status_url(settings)
    if url is None:
        return main_engine
    key = url.render_as_string(hide_password=False)
    if key not in _engines:
        _engines[key] = create_db_engine(key)
    return _engines[key]


def get_status_db(
    engine: Annotated[Engine, Depends(get_engine)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Iterator[Session]:
    """요청마다 설비 상태 쪽 세션 하나(읽기에만 쓴다)."""
    with Session(status_engine(settings, engine)) as session:
        yield session


def prepare(settings: Settings, main_engine: Engine) -> str:
    """전용 DB를 쓸 수 있게 한다: 없으면 생성 → 사전 검사 → migration → 표식 확인.

    여러 번 돌려도 된다. 전용 DB를 쓰지 않는 환경이면 아무것도 하지 않는다.
    표식이 다른 DB(다른 회사 것, 가상 자료 DB)면 DataEnvironmentMismatch로 멈춘다.
    """
    url = status_url(settings)
    if url is None:
        return NOT_USED
    name = str(url.database)
    with main_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        exists = connection.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}
        )
        if not exists:
            # 이름은 설정에서 소문자·숫자·밑줄만 받는다(app/config.py)
            connection.execute(text(f'CREATE DATABASE "{name}"'))
    engine = status_engine(settings, main_engine)
    precheck(engine, settings.company, STATUS_KIND)

    from alembic import command
    from alembic.config import Config

    config = Config(str(Path(__file__).resolve().parents[3] / "alembic.ini"))
    config.attributes["database_url"] = url.render_as_string(hide_password=False)
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")
    marker = check_or_claim(engine, settings.company, STATUS_KIND)
    made = "있던 것" if exists else "새로 만듦"
    return f"설비 상태 전용 DB 준비: {name}({made}) — {marker}"
