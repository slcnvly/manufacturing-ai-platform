"""바깥 상태 서버 수집 테스트 도우미(REQ-IOT). 테스트 전용 회사의 가짜 원본을 쓴다."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, text

from app.company import CompanyProfile, load_profile
from app.config import Settings, get_settings
from app.iot.ext_status.collector import CollectorState, RoundResult, run_once
from app.iot.ext_status.source import Snapshot
from tests.company_fixtures.testplant.ext_status_source import FAKE

COMPANY = "testplant"
BASE_TIME = datetime(2026, 12, 20, 0, 0, 0, tzinfo=UTC)
NOW = BASE_TIME + timedelta(hours=1)
# 테스트 전용 고정값(비밀값이 아니다). 로그·응답·repr에 나오지 않는지 볼 때 쓴다.
TEST_SECRET = "Ext-Status-Test-Only-Secret-91"


def ext_settings(**changes: Any) -> Settings:
    """수집기가 뜰 수 있는 설정(테스트 전용 회사, 맡은 곳의 이름이 맞음)."""
    base: dict[str, Any] = {
        "company": COMPANY,
        "ext_status_enabled": True,
        "ext_status_place": "test-place",
    }
    return get_settings().model_copy(update={**base, **changes})


def profile() -> CompanyProfile:
    return load_profile(COMPANY)


def snap(
    line_code: str = "L1",
    snapshot_id: int = 1,
    *,
    state: str = "RUN",
    stale: bool = False,
    at: datetime | None = None,
    words: dict[str, str] | None = None,
    **override: Any,
) -> Snapshot:
    values: dict[str, Any] = {
        "line_code": line_code,
        "snapshot_id": snapshot_id,
        "collected_at": at or BASE_TIME + timedelta(seconds=5 * snapshot_id),
        "elapsed_seconds": 1,
        "stale": stale,
        "line_state": state,
        "last_alarm_code": None,
        "status_word": 2**63 + snapshot_id,
        "words": {"W1": "0000"} if words is None else words,
        "job_no": "JOB-7",
        "coil_code": "COIL-9",
        "job_started_at": BASE_TIME,
        "job_ended_at": None,
        "produced_count": snapshot_id,
        "signals": {"speed": Decimal("12.5")},
        "items": [{"prog": "part-a.nc", "len": 1200, "qty": 30, "spd": "12.5"}],
        "line_name": "시험 라인",
    }
    values.update(override)
    return Snapshot(**values)


def put(*snapshots: Snapshot) -> None:
    for snapshot in snapshots:
        FAKE.snapshots.setdefault(snapshot.line_code, []).append(snapshot)


def run(
    engine: Engine,
    settings: Settings | None = None,
    state: CollectorState | None = None,
    now: datetime = NOW,
) -> RoundResult:
    return run_once(
        engine, FAKE, settings or ext_settings(), profile(), now, state or CollectorState()
    )


def rows(engine: Engine, sql: str, **params: Any) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        return [dict(r) for r in connection.execute(text(sql), params).mappings().all()]


def count(engine: Engine, table: str) -> int:
    return int(rows(engine, f"SELECT count(*) AS n FROM {table}")[0]["n"])  # noqa: S608


def cursor(engine: Engine, line_code: str = "L1") -> dict[str, Any]:
    [row] = rows(engine, "SELECT * FROM ext_status_cursors WHERE line_code = :c", c=line_code)
    return row
