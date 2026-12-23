"""설비 상태 전용 DB 테스트 (REQ-IOT, DSH-03).

가상 데이터 환경에서는 실제 설비 상태를 같은 DB 서버의 전용 DB에만 둔다
(app/iot/ext_status/store.py).
전용 DB도 이름이 `_test`로 끝나는 테스트 전용 DB다(테스트 DB와 같은 서버에 만든다).
"""

import io
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, make_url, text

from app.cli import main
from app.config import Settings
from app.data_environment import DataEnvironmentMismatch
from app.iot.ext_status import collector, store
from tests.company_fixtures.testplant.ext_status_source import FAKE
from tests.ext_status_helpers import COMPANY, count, cursor, ext_settings, put, rows, run, snap
from tests.order_helpers import override_settings, role_client
from tests.safety import TEST_DATABASE_SUFFIX
from tests.trace_helpers import make_order

MakeClient = Callable[[], TestClient]
LINES = "/dsh/ext-status/lines"
ALARMS = "/dsh/ext-status/alarms"
STATUS_TABLES = (
    "ext_status_alarm_events, ext_status_cursors, ext_status_snapshots, "
    "equipment_status_bits, equipment_telemetry, audit_logs"
)


def _status_name(test_database_url: str, tag: str = "extstatus") -> str:
    base = str(make_url(test_database_url).database).removesuffix(TEST_DATABASE_SUFFIX)
    name = f"{base}_{tag}{TEST_DATABASE_SUFFIX}"
    assert name.endswith(TEST_DATABASE_SUFFIX)
    return name


def _split(test_database_url: str, **changes: Any) -> dict[str, Any]:
    """전용 DB를 쓰는 환경의 설정값(테스트 전용 회사, 가상 데이터 환경)."""
    return {
        "company": COMPANY,
        "data_kind": "synthetic",
        "ext_status_enabled": True,
        "ext_status_db_name": _status_name(test_database_url),
        **changes,
    }


def _over(split: Settings, **changes: Any) -> dict[str, Any]:
    """요청 처리에 쓰는 설정을 전용 DB를 쓰는 환경으로 바꿀 값."""
    return {
        "company": COMPANY,
        "data_kind": "synthetic",
        "ext_status_enabled": True,
        "ext_status_db_name": split.ext_status_db_name,
        **changes,
    }


@pytest.fixture(scope="module")
def prepared(test_engine: Engine, test_database_url: str) -> str:
    """전용 DB를 만든다(있으면 그대로 쓴다). 돌려주는 값: 준비 결과 문구."""
    return store.prepare(ext_settings(**_split(test_database_url)), test_engine)


@pytest.fixture
def split(test_database_url: str, prepared: str) -> Settings:
    return ext_settings(**_split(test_database_url))


@pytest.fixture
def status_db(test_engine: Engine, split: Settings) -> Iterator[Engine]:
    engine = store.status_engine(split, test_engine)
    assert engine is not test_engine
    assert str(engine.url.database).endswith(TEST_DATABASE_SUFFIX)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {STATUS_TABLES} RESTART IDENTITY CASCADE"))
    FAKE.reset()
    # 전용 DB에는 실제 서버 원본만 쓴다
    FAKE.is_simulated = False
    yield engine
    FAKE.reset()


def test_split_applies_only_to_synthetic_environment_with_status_module(
    test_database_url: str,
) -> None:
    """REQ-IOT: 전용 DB는 이름이 있고, 가상 데이터 환경이고, 상태 원본 모듈이 있을 때만 쓴다."""
    values = _split(test_database_url)
    settings = ext_settings(**values)
    assert store.split_name(settings) == values["ext_status_db_name"]
    assert store.status_kind(settings) == "real"
    url = store.status_url(settings)
    assert url is not None and url.database == values["ext_status_db_name"]
    main_url = make_url(settings.database_url.get_secret_value())
    assert (url.host, url.port, url.username) == (main_url.host, main_url.port, main_url.username)
    for changes in (
        {"ext_status_db_name": ""},
        {"data_kind": "real"},
        # 기본 테스트 회사에는 상태 원본 모듈이 없다
        {"company": "testco"},
    ):
        other = ext_settings(**{**values, **changes})
        assert store.split_name(other) is None and store.status_url(other) is None
        assert store.status_kind(other) == other.data_kind


def test_split_refuses_the_main_database_name_and_bad_names(
    test_engine: Engine, test_database_url: str
) -> None:
    """REQ-IOT 실패 경로: 전용 DB 이름이 지금 DB와 같으면 쓰지 않는다. 이름은 소문자·숫자·밑줄만."""
    same = ext_settings(
        **_split(test_database_url, ext_status_db_name=make_url(test_database_url).database)
    )
    with pytest.raises(ValueError, match="EXT_STATUS_DB_NAME"):
        store.status_engine(same, test_engine)
    out, err = io.StringIO(), io.StringIO()
    assert main(["ext-status", "prepare-db"], engine=test_engine, settings=same, out=out, err=err)
    assert "EXT_STATUS_DB_NAME" in err.getvalue()
    for bad in ('x"; DROP DATABASE y; --', "Upper", "1abc", "a-b"):
        with pytest.raises(ValueError):
            Settings.model_validate({**same.model_dump(), "ext_status_db_name": bad})


def test_prepare_creates_database_once_and_marks_it_real(
    test_engine: Engine, prepared: str, split: Settings, status_db: Engine
) -> None:
    """REQ-IOT: 전용 DB 준비는 여러 번 돌려도 된다. 구조는 같은 migration, 표식은 이 회사 / real."""
    assert str(split.ext_status_db_name) in prepared
    out, err = io.StringIO(), io.StringIO()
    code = main(["ext-status", "prepare-db"], engine=test_engine, settings=split, out=out, err=err)
    assert code == 0 and "있던 것" in out.getvalue() and f"{COMPANY} / real" in out.getvalue()
    assert rows(status_db, "SELECT company, data_kind FROM system_environment") == [
        {"company": COMPANY, "data_kind": "real"}
    ]
    assert rows(status_db, "SELECT version_num FROM alembic_version") == rows(
        test_engine, "SELECT version_num FROM alembic_version"
    )
    # 전용 DB를 쓰지 않는 환경에서는 아무것도 하지 않는다
    assert store.prepare(ext_settings(), test_engine) == store.NOT_USED


def test_prepare_refuses_a_database_marked_for_something_else(
    test_engine: Engine, split: Settings, status_db: Engine
) -> None:
    """REQ-IOT 실패 경로: 표식이 가상 자료 DB이면 전용 DB로 쓰지 않는다(migration 전에 멈춘다)."""
    with status_db.begin() as connection:
        connection.execute(text("UPDATE system_environment SET data_kind = 'synthetic'"))
    try:
        with pytest.raises(DataEnvironmentMismatch):
            store.prepare(split, test_engine)
    finally:
        with status_db.begin() as connection:
            connection.execute(text("UPDATE system_environment SET data_kind = 'real'"))


def test_collector_writes_real_rows_only_to_status_database(
    test_engine: Engine, split: Settings, status_db: Engine
) -> None:
    """REQ-IOT: 전용 DB를 쓰는 환경의 수집기는 실제 서버 원본만 받고, 전용 DB에만 real로 쓴다."""
    assert collector.kind_refusal(split, FAKE) is None
    put(snap("L1", 1), snap("L1", 2), snap("L2", 1))
    result = run(status_db, split)
    assert (result.outcome, result.snapshots, result.states) == ("ok", 3, 3)
    for table in ("ext_status_snapshots", "equipment_telemetry"):
        assert rows(status_db, f"SELECT DISTINCT data_source FROM {table}") == [  # noqa: S608
            {"data_source": "real"}
        ]
        # 지금 DB(가상 자료)에는 한 줄도 쓰지 않는다
        assert count(test_engine, table) == 0
    assert count(test_engine, "ext_status_cursors") == 0
    assert cursor(status_db)["last_snapshot_id"] == 2


def test_simulated_source_is_refused_when_status_database_is_used(split: Settings) -> None:
    """REQ-IOT 실패 경로: 전용 DB에는 흉내 서버의 값을 쓰지 않는다."""
    FAKE.is_simulated = True
    assert collector.kind_refusal(split, FAKE) == collector.REFUSE_KIND


def test_lines_come_from_status_database_and_orders_from_main(
    make_client: MakeClient, test_engine: Engine, split: Settings, status_db: Engine
) -> None:
    """DSH-03: 라인 상태는 전용 DB에서, 작업지시는 지금 DB에서 읽는다."""
    make_order(test_engine, "VSO-T-0042", work_order_no="JOB-7")
    put(snap("L1", 1), snap("L2", 1, state="ALARM", job_no=None))
    run(status_db, split)
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    with override_settings(**_over(split)):
        body = viewer.get(LINES).json()
        alarms = viewer.get(ALARMS)
    assert body["connected"] is True
    first, second = body["lines"]
    assert (first["status"], first["file_name"], first["order_no"]) == (
        "running",
        "part-a.nc",
        "VSO-T-0042",
    )
    assert second["status"] == "alarm"
    assert alarms.status_code == 200 and alarms.json() == {"alarms": []}


def test_not_connected_when_collection_is_off_or_never_ran(
    make_client: MakeClient, test_engine: Engine, split: Settings, status_db: Engine
) -> None:
    """DSH-03: 전용 DB가 비어 있거나 수집이 꺼져 있으면 "아직 연결되지 않음"(오류가 아니다)."""
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    with override_settings(**_over(split)):
        empty = viewer.get(LINES)
    assert empty.status_code == 200 and empty.json()["connected"] is False
    assert [x["status"] for x in empty.json()["lines"]] == ["unknown", "unknown"]

    put(snap("L1", 1))
    run(status_db, split)
    with override_settings(**_over(split, ext_status_enabled=False)):
        off = viewer.get(LINES)
        alarms = viewer.get(ALARMS)
    assert off.status_code == 200 and off.json()["connected"] is False
    # 꺼져 있으면 있는 값도 보여 주지 않는다
    assert off.json()["lines"][0]["file_name"] is None
    assert alarms.status_code == 200 and alarms.json() == {"alarms": []}
    with override_settings(**_over(split)):
        assert viewer.get(LINES).json()["connected"] is True


def test_not_connected_when_status_database_is_missing(
    make_client: MakeClient, test_engine: Engine, test_database_url: str
) -> None:
    """DSH-03 실패 경로: 전용 DB가 아직 없어도 200으로 "아직 연결되지 않음"을 답한다."""
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    missing = _status_name(test_database_url, "nosuchstatus")
    with override_settings(**_split(test_database_url, ext_status_db_name=missing)):
        lines = viewer.get(LINES)
        alarms = viewer.get(ALARMS)
    assert lines.status_code == 200 and lines.json()["connected"] is False
    assert len(lines.json()["lines"]) == 2
    assert alarms.status_code == 200 and alarms.json() == {"alarms": []}


def test_connected_flag_without_status_database(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """DSH-03: 전용 DB를 쓰지 않는 환경에서도 수집기가 돈 적이 없으면 "아직 연결되지 않음"이다."""
    FAKE.reset()
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    with override_settings(company=COMPANY):
        assert viewer.get(LINES).json()["connected"] is False
        put(snap("L1", 1))
        run(test_engine)
        assert viewer.get(LINES).json()["connected"] is True
    FAKE.reset()


def test_resume_works_on_status_database(
    test_engine: Engine, split: Settings, status_db: Engine
) -> None:
    """REQ-IOT: 멈춘 수집기를 푸는 명령은 설비 상태 쪽 DB에서 한다(감사 로그도 그쪽)."""
    put(snap("L1", 1))
    run(status_db, split)
    with status_db.begin() as connection:
        connection.execute(text("UPDATE ext_status_cursors SET halted = true, halt_reason = 'x'"))
    out, err = io.StringIO(), io.StringIO()
    code = main(["ext-status", "resume"], engine=test_engine, settings=split, out=out, err=err)
    assert code == 0, err.getvalue()
    assert rows(status_db, "SELECT DISTINCT halted FROM ext_status_cursors") == [{"halted": False}]
    assert count(status_db, "audit_logs") == 1 and count(test_engine, "audit_logs") == 0
