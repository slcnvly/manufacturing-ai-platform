"""설비 상태 원본의 보관 기간 정리 테스트 (REQ-IOT): 요약한 뒤에만, 전용 DB에서만 지운다."""

import io
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app import scheduler
from app.cli import main
from app.config import Settings
from app.iot.ext_status import retention
from app.iot.ext_status.collector import RoundResult, store_batch
from app.iot.ext_status.source import Snapshot
from tests.company_fixtures.testplant.ext_status_source import FAKE
from tests.ext_status_helpers import COMPANY, count, profile, put, rows, run, snap
from tests.test_ext_status_split import prepared, split, status_db

__all__ = ["prepared", "split", "status_db"]  # 전용 DB fixture를 같이 쓴다

TABLES = ("ext_status_snapshots", "equipment_telemetry", "ext_status_minutes")


@pytest.fixture(autouse=True)
def empty_minutes(status_db: Engine) -> None:
    with status_db.begin() as connection:
        connection.execute(text("TRUNCATE ext_status_minutes RESTART IDENTITY"))


def _minute(days_ago: int) -> datetime:
    return (datetime.now(UTC) - timedelta(days=days_ago)).replace(second=0, microsecond=0)


def _store(engine: Engine, settings: Settings, *snapshots: Snapshot, line: int = 0) -> None:
    """수집기가 쓰는 길 그대로 원본과 측정값을 함께 넣는다."""
    store_batch(engine, settings, profile().ext_status_lines[line], snapshots, RoundResult())


def _run_of(states: str, start: datetime, first_id: int = 1, **values: Any) -> list[Snapshot]:
    """1초에 하나씩. R = RUN, I = IDLE, H = HOLD."""
    names = {"R": "RUN", "I": "IDLE", "H": "HOLD"}
    return [
        snap(
            "L1",
            first_id + i,
            state=names[letter],
            at=start + timedelta(seconds=i),
            signals={"speed": Decimal(first_id + i)},
            **values,
        )
        for i, letter in enumerate(states)
    ]


def _prune(engine: Engine, settings: Settings) -> retention.PruneResult:
    with Session(engine) as db:
        result = retention.prune(db, settings)
        db.commit()
    return result


def _ids(engine: Engine, table: str, column: str) -> list[int]:
    found = rows(engine, f"SELECT {column} AS n FROM {table} ORDER BY 1")  # noqa: S608
    return [r["n"] for r in found]


def test_prune_summarizes_then_deletes_both_tables(split: Settings, status_db: Engine) -> None:
    """REQ-IOT: 14일이 지난 원본과 측정값을 분 단위로 요약한 뒤 지운다. 상태가 바뀐 줄은 남긴다."""
    assert split.ext_status_retention_days == 14
    old, recent = _minute(20), _minute(13)
    _store(status_db, split, *_run_of("RRIIIR", old))
    _store(status_db, split, *_run_of("RR", old + timedelta(minutes=1), first_id=7))
    _store(status_db, split, *_run_of("RRR", recent, first_id=9))

    result = _prune(status_db, split)
    assert (result.minutes, result.snapshots, result.telemetry) == (2, 5, 5)
    # 상태가 바뀐 줄 1·3·6과 기간 안의 9~11은 두 표 모두에 남는다
    assert _ids(status_db, "ext_status_snapshots", "snapshot_id") == [1, 3, 6, 9, 10, 11]
    assert _ids(status_db, "equipment_telemetry", "seq") == [1, 3, 6, 9, 10, 11]

    first, second = rows(status_db, "SELECT * FROM ext_status_minutes ORDER BY minute_at")
    assert (first["line_code"], first["minute_at"]) == ("L1", old)
    assert (first["first_snapshot_id"], first["last_snapshot_id"]) == (1, 6)
    assert (first["sample_count"], first["stale_count"]) == (6, 0)
    assert first["state_counts"] == {"RUN": 3, "IDLE": 3}
    assert (first["produced_min"], first["produced_max"]) == (1, 6)
    assert first["signals"] == {"speed": {"min": 1, "max": 6, "sum": 21, "count": 6}}
    assert (first["job_no"], first["coil_code"]) == ("JOB-7", "COIL-9")
    assert first["data_source"] == "real"
    assert second["state_counts"] == {"RUN": 2}

    [audit] = rows(status_db, "SELECT * FROM audit_logs")
    assert audit["action"] == retention.AUDIT_ACTION
    assert audit["after"] == {
        "minutes": 2,
        "snapshots": 5,
        "telemetry": 5,
        "retention_days": 14,
    }
    # 다시 돌려도 남긴 줄로 요약을 덮어쓰지 않고, 더 지우지 않는다
    before = rows(status_db, "SELECT * FROM ext_status_minutes ORDER BY id")
    assert _prune(status_db, split) == retention.PruneResult(0, 0, 0)
    assert rows(status_db, "SELECT * FROM ext_status_minutes ORDER BY id") == before


def test_prune_counts_stale_and_unknown_values(split: Settings, status_db: Engine) -> None:
    """REQ-IOT: 측정값이 없는 원본(수집지연, 모르는 상태)도 요약에 세고, 받은 글자를 그대로 쓴다."""
    at = _minute(20)
    _store(
        status_db,
        split,
        snap("L1", 1, state="HOLD", at=at, signals={}),
        snap("L1", 2, state="HOLD", stale=True, at=at + timedelta(seconds=1)),
        snap("L1", 3, state="NEW", at=at + timedelta(seconds=2)),
    )
    assert count(status_db, "equipment_telemetry") == 1
    assert _prune(status_db, split).minutes == 1
    [minute] = rows(status_db, "SELECT * FROM ext_status_minutes")
    assert (minute["sample_count"], minute["stale_count"]) == (3, 1)
    assert minute["state_counts"] == {"HOLD": 1, "NEW": 1} and minute["signals"] is None


def test_summary_uses_state_kept_from_current_reply(split: Settings, status_db: Engine) -> None:
    """REQ-IOT: 이력에 상태가 비어 온 분은 지금 상태로 남긴 상태를 센다. 수량은 쓰지 않는다."""
    at = _minute(20)
    FAKE.current_snapshots = [snap("L1", 2, state="IDLE", at=at + timedelta(seconds=1))]
    put(*(snap("L1", i, state="", at=at + timedelta(seconds=i - 1)) for i in (1, 2, 3)))
    assert run(status_db, split, now=at + timedelta(minutes=1)).states == 1
    assert _prune(status_db, split).minutes == 1
    [minute] = rows(status_db, "SELECT * FROM ext_status_minutes")
    assert minute["state_counts"] == {"": 2, "IDLE": 1}
    assert (minute["produced_min"], minute["produced_max"], minute["signals"]) == (None, None, None)


def test_rows_outside_the_summary_are_never_deleted(split: Settings, status_db: Engine) -> None:
    """REQ-IOT 실패 경로: 이미 요약한 분에 늦게 들어온 원본은 요약에 없으므로 지우지 않는다."""
    at = _minute(20)
    _store(status_db, split, *_run_of("RRR", at))
    _prune(status_db, split)
    _store(status_db, split, *_run_of("RRR", at + timedelta(seconds=30), first_id=4))
    assert _prune(status_db, split) == retention.PruneResult(0, 0, 0)
    assert _ids(status_db, "ext_status_snapshots", "snapshot_id") == [1, 4, 5, 6]
    assert _ids(status_db, "equipment_telemetry", "seq") == [1, 4, 5, 6]


@pytest.mark.parametrize("broken", ["SUMMARIZE", "DELETE_TELEMETRY"])
def test_nothing_is_deleted_when_a_step_fails(
    split: Settings, status_db: Engine, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    """REQ-IOT 실패 경로: 요약이나 지우기가 실패하면 한 줄도 지워지지 않는다(한 트랜잭션)."""
    _store(status_db, split, *_run_of("RRRR", _minute(20)))
    monkeypatch.setattr(retention, broken, "SELECT 1 / 0")
    with pytest.raises(DBAPIError):
        _prune(status_db, split)
    assert [count(status_db, table) for table in TABLES] == [4, 4, 0]


def test_no_deletion_without_a_summary(
    split: Settings, status_db: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """REQ-IOT 실패 경로: 요약이 만들어지지 않았으면(오류 없이 0행) 지우기도 0건이다."""
    _store(status_db, split, *_run_of("RRRR", _minute(20)))
    monkeypatch.setattr(retention, "SUMMARIZE", "DELETE FROM ext_status_minutes WHERE false")
    assert _prune(status_db, split) == retention.PruneResult(0, 0, 0)
    assert [count(status_db, table) for table in TABLES] == [4, 4, 0]


def test_daily_prune_touches_only_the_status_database(
    test_engine: Engine, split: Settings, status_db: Engine
) -> None:
    """REQ-IOT: 주기 실행은 하루에 한 번, 전용 DB에서만 지운다. 지금 DB의 같은 표는 그대로다."""
    batch = _run_of("RRRR", _minute(20))
    _store(status_db, split, *batch)
    _store(test_engine, split, *batch)
    before = {table: rows(test_engine, f"SELECT * FROM {table}") for table in TABLES}  # noqa: S608

    first = scheduler.run_once(test_engine, split, None)
    assert (first["ext_status_deleted"], first["errors"]) == (6, 0)
    assert [count(status_db, table) for table in TABLES] == [1, 1, 1]
    after = {table: rows(test_engine, f"SELECT * FROM {table}") for table in TABLES}  # noqa: S608
    assert after == before and len(before["equipment_telemetry"]) == 4
    assert count(test_engine, "audit_logs") == 0

    # 같은 날에는 또 돌지 않고, 날이 바뀌면 다시 돈다
    _store(status_db, split, *_run_of("RRR", _minute(19), first_id=5))
    assert scheduler.run_once(test_engine, split, None)["ext_status_deleted"] == 0
    assert count(status_db, "ext_status_snapshots") == 4
    with status_db.begin() as connection:
        connection.execute(text("UPDATE audit_logs SET occurred_at = now() - interval '1 day'"))
    assert scheduler.run_once(test_engine, split, None)["ext_status_deleted"] == 6
    assert count(status_db, "ext_status_minutes") == 2


def test_daily_prune_is_skipped_without_status_database(
    test_engine: Engine, split: Settings
) -> None:
    """REQ-IOT: 전용 DB를 쓰지 않는 환경(이름 없음, 실제 데이터, 기능이 없는 회사)은 건너뛴다."""
    _store(test_engine, split, *_run_of("RRRR", _minute(20)))
    for changes in ({"ext_status_db_name": ""}, {"data_kind": "real"}, {"company": "testco"}):
        assert retention.prune_daily(test_engine, split.model_copy(update=changes)) is None
    assert count(test_engine, "ext_status_snapshots") == 4


def test_prune_refuses_any_other_database(
    test_engine: Engine, split: Settings, status_db: Engine
) -> None:
    """REQ-IOT 실패 경로: 접속한 DB의 이름이나 표식이 전용 DB의 것이 아니면 지우지 않는다."""
    batch = _run_of("RRRR", _minute(20))
    _store(test_engine, split, *batch)
    _store(status_db, split, *batch)
    with pytest.raises(retention.NotStatusDatabase):
        _prune(test_engine, split)
    assert count(test_engine, "ext_status_snapshots") == 4
    with status_db.begin() as connection:
        connection.execute(text("UPDATE system_environment SET data_kind = 'synthetic'"))
    try:
        with pytest.raises(retention.NotStatusDatabase):
            _prune(status_db, split)
        # 주기 실행도 멈추지 않고 실패로만 센다
        assert scheduler.run_once(test_engine, split, None)["errors"] == 1
    finally:
        with status_db.begin() as connection:
            connection.execute(text("UPDATE system_environment SET data_kind = 'real'"))
    assert count(status_db, "ext_status_snapshots") == 4
    assert count(status_db, "equipment_telemetry") == 4


def test_cli_prune_runs_on_status_database(
    test_engine: Engine, split: Settings, status_db: Engine
) -> None:
    """REQ-IOT: 손으로 돌리는 명령도 같은 정리를 전용 DB에서 한다. 보관 일수는 설정값이다."""
    assert split.company == COMPANY
    _store(status_db, split, *_run_of("RRRR", _minute(20)))
    longer = split.model_copy(update={"ext_status_retention_days": 30})
    for settings, expected in ((longer, "원본 0건과 측정값 0건"), (split, "원본 3건과 측정값 3건")):
        out, err = io.StringIO(), io.StringIO()
        code = main(
            ["ext-status", "prune"], engine=test_engine, settings=settings, out=out, err=err
        )
        assert code == 0 and expected in out.getvalue(), err.getvalue()
