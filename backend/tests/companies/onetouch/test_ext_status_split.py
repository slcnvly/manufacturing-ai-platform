"""펀칭 라인 상태를 설비 상태 전용 DB에 받는 흐름 테스트 (REQ-IOT, DSH-03).

시연 서버처럼 생성기 자료 환경에 전용 DB를 둔 설정으로, 실제 서버용 원본 클래스
(LineStatusSource)를 프로세스 안의 흉내 서버에 붙여 수집해 본다. 바깥 접속은 없다.
전용 DB도 이름이 `_test`로 끝나는 테스트 전용 DB다(테스트 DB와 같은 서버에 만든다).
"""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, make_url, text

from app.companies.onetouch.ext_status import LineStatusSource
from app.config import Settings
from app.iot.ext_status import collector, store
from app.iot.ext_status.collector import CollectorState, run_once
from simulator.onetouch.status_server import InProcessTransport
from tests.companies.onetouch.ext_status_sim import (
    COMPANY,
    DEVICE_ID,
    LINE_1,
    LINE_EMPTY,
    LOGIN_ID,
    TIME_ZONE,
    Clock,
    new_server,
    new_source,
    profile,
    sim_settings,
)
from tests.ext_status_helpers import TEST_SECRET, count, rows
from tests.order_helpers import override_settings, role_client
from tests.safety import TEST_DATABASE_SUFFIX

MakeClient = Callable[[], TestClient]
LINES = "/dsh/ext-status/lines"
ALARMS = "/dsh/ext-status/alarms"
STATUS_TABLES = (
    "ext_status_alarm_events, ext_status_cursors, ext_status_snapshots, "
    "equipment_status_bits, equipment_telemetry, audit_logs"
)


def _name(test_database_url: str) -> str:
    base = str(make_url(test_database_url).database).removesuffix(TEST_DATABASE_SUFFIX)
    return f"{base}_linestatus{TEST_DATABASE_SUFFIX}"


def _split(test_database_url: str, **changes: Any) -> dict[str, Any]:
    return {"ext_status_db_name": _name(test_database_url), **changes}


@pytest.fixture(scope="module")
def prepared(test_engine: Engine, test_database_url: str) -> str:
    return store.prepare(sim_settings(**_split(test_database_url)), test_engine)


@pytest.fixture
def split(test_database_url: str, prepared: str) -> Settings:
    return sim_settings(**_split(test_database_url, ext_status_first_window_minutes=5))


@pytest.fixture
def status_db(test_engine: Engine, split: Settings) -> Iterator[Engine]:
    engine = store.status_engine(split, test_engine)
    assert engine is not test_engine
    assert str(engine.url.database).endswith(TEST_DATABASE_SUFFIX)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {STATUS_TABLES} RESTART IDENTITY CASCADE"))
    yield engine


def _real_source(clock: Clock) -> LineStatusSource:
    """실제 서버용 원본 클래스를 흉내 서버에 붙인다(실제 접속 때와 같은 코드가 돈다)."""
    return LineStatusSource(
        InProcessTransport(new_server(clock)),
        login_id=LOGIN_ID,
        password=TEST_SECRET,
        device_id=DEVICE_ID,
        time_zone=TIME_ZONE,
    )


def test_real_source_collects_into_status_database_only(
    make_client: MakeClient, test_engine: Engine, prepared: str, split: Settings, status_db: Engine
) -> None:
    """REQ-IOT, DSH-03: 실제 서버용 원본의 값은 전용 DB에만 real로 쌓이고 화면은 그 값을 본다."""
    assert f"{COMPANY} / real" in prepared
    clock = Clock()
    clock.at(35)
    source = _real_source(clock)
    assert collector.kind_refusal(split, source) is None
    result = run_once(status_db, source, split, profile(), clock.now, CollectorState())
    assert result.outcome == "ok" and result.snapshots > 0 and result.states > 0
    for table in ("ext_status_snapshots", "equipment_telemetry"):
        assert rows(status_db, f"SELECT DISTINCT data_source FROM {table}") == [  # noqa: S608
            {"data_source": "real"}
        ]
        assert count(test_engine, table) == 0
    assert count(test_engine, "ext_status_cursors") == 0
    assert rows(status_db, "SELECT company, data_kind FROM system_environment") == [
        {"company": COMPANY, "data_kind": "real"}
    ]

    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    wanted = {"company": COMPANY, "ext_status_db_name": split.ext_status_db_name}
    with override_settings(**{**wanted, "ext_status_enabled": True}):
        page = viewer.get(LINES).json()
        assert viewer.get(ALARMS).status_code == 200
    assert page["connected"] is True and len(page["lines"]) == 5
    # 값을 받은 적이 없는 라인(수집시각이 비어 있다)이 있어도 화면과 수집기가 그대로 돈다
    empty = next(line for line in page["lines"] if line["line_code"] == LINE_EMPTY)
    assert (empty["status"], empty["collected_at"]) == ("disconnected", None)
    first = next(line for line in page["lines"] if line["line_code"] == LINE_1)
    assert first["status"] == "running" and first["file_name"] is not None
    # 수집을 끄면 받아 둔 값이 있어도 "아직 연결되지 않음"이다(오류가 아니다)
    with override_settings(**{**wanted, "ext_status_enabled": False}):
        off = viewer.get(LINES)
        alarms = viewer.get(ALARMS)
    assert off.status_code == 200 and off.json()["connected"] is False
    assert all(line["status"] == "unknown" for line in off.json()["lines"])
    assert alarms.status_code == 200 and alarms.json() == {"alarms": []}


def test_empty_status_database_is_not_connected(
    make_client: MakeClient, test_engine: Engine, split: Settings, status_db: Engine
) -> None:
    """DSH-03: 전용 DB가 비어 있으면 라인 5개가 "아직 연결되지 않음"으로 나온다(오류 화면 없음)."""
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    with override_settings(
        company=COMPANY, ext_status_enabled=True, ext_status_db_name=split.ext_status_db_name
    ):
        page = viewer.get(LINES)
    assert page.status_code == 200 and page.json()["connected"] is False
    assert len(page.json()["lines"]) == 5


def test_simulated_source_is_refused_for_status_database(split: Settings) -> None:
    """REQ-IOT 실패 경로: 전용 DB를 쓰는 환경에서는 흉내 서버의 값을 받지 않는다(접속 전 거부)."""
    clock = Clock()
    simulated = new_source(new_server(clock), split)
    assert collector.kind_refusal(split, simulated) == collector.REFUSE_KIND
