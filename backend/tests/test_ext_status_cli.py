"""바깥 상태 서버 수집의 CLI 테스트 (REQ-IOT): 비트표 넣기, 한 번 확인(probe), 보관 기간 정리."""

import io
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from app.cli import main
from app.config import Settings
from app.iot.ext_status.source import AuthRejected, CurrentLine, SourceUnavailable
from tests.company_fixtures.testplant.ext_status_source import FAKE
from tests.ext_status_helpers import TEST_SECRET, count, ext_settings, put, rows, snap

HEADER = "line_code,word,bit,code_name,description,is_alarm,effective_from\n"
TABLES = (
    "ext_status_snapshots",
    "ext_status_cursors",
    "ext_status_alarm_events",
    "equipment_status_bits",
    "equipment_telemetry",
    "audit_logs",
    "system_environment",
)


@pytest.fixture(autouse=True)
def fresh_fake() -> Iterator[None]:
    FAKE.reset()
    yield
    FAKE.reset()


def _cli(engine: Engine, argv: list[str], settings: Settings | None = None) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(
        argv,
        getpass_fn=lambda _prompt: "",
        engine=engine,
        settings=settings or ext_settings(),
        out=out,
        err=err,
    )
    return code, out.getvalue() + err.getvalue()


def _csv(tmp_path: Path, body: str, header: str = HEADER) -> str:
    path = tmp_path / "bits.csv"
    path.write_text(header + body, encoding="utf-8")
    return str(path)


def test_import_status_bits_inserts_and_updates(test_engine: Engine, tmp_path: Path) -> None:
    """REQ-IOT: 비트표 CSV를 넣는다. mask는 1 << bit, 같은 비트·적용 시작일은 갱신한다."""
    path = _csv(
        tmp_path,
        "L1,W1,3,E_STOP,비상 정지,true,2026-01-01\n"
        "L1,W1,0,READY,준비,false,2026-01-01\n"
        "L1,W2,15,DOOR,문 열림,Y,2026-06-01\n",
    )
    code, output = _cli(test_engine, ["import-status-bits", "--file", path])
    assert code == 0 and "3줄" in output
    got = rows(test_engine, "SELECT * FROM equipment_status_bits ORDER BY word, bit")
    assert [(r["word"], r["bit"], r["mask"], r["is_alarm"]) for r in got] == [
        ("W1", 0, 1, False),
        ("W1", 3, 8, True),
        ("W2", 15, 32768, True),
    ]
    assert str(got[2]["effective_from"]) == "2026-06-01" and got[1]["code_name"] == "E_STOP"
    [audit] = rows(test_engine, "SELECT * FROM audit_logs")
    assert audit["action"] == "cli.status_bits_imported" and audit["after"] == {"rows": 3}
    assert "E_STOP" not in str(audit)

    # 같은 (라인, 워드, 비트, 적용 시작일)은 갱신, 적용 시작일이 다르면 새 줄
    path = _csv(
        tmp_path,
        "L1,W1,3,E_STOP2,비상 정지(바뀜),false,2026-01-01\nL1,W1,3,E_STOP3,새 뜻,true,2027-01-01\n",
    )
    assert _cli(test_engine, ["import-status-bits", "--file", path])[0] == 0
    got = rows(
        test_engine,
        "SELECT code_name, is_alarm FROM equipment_status_bits"
        " WHERE word = 'W1' AND bit = 3 ORDER BY effective_from",
    )
    assert got == [
        {"code_name": "E_STOP2", "is_alarm": False},
        {"code_name": "E_STOP3", "is_alarm": True},
    ]
    assert count(test_engine, "equipment_status_bits") == 4


def test_import_status_bits_format_errors_insert_nothing(
    test_engine: Engine, tmp_path: Path
) -> None:
    """REQ-IOT 실패 경로: 형식 오류는 줄 번호와 함께 모아서 알리고 아무것도 넣지 않는다."""
    path = _csv(
        tmp_path,
        "L1,W1,3,E_STOP,비상 정지,true,2026-01-01\n"
        "L1,W1,16,BAD_BIT,범위 밖,true,2026-01-01\n"
        "L1,W1,x,BAD_BIT2,숫자 아님,maybe,01/02/2026\n"
        ",W1,1,,빈 값,true,2026-01-01\n"
        "L1,W1,3,DUP,같은 비트,true,2026-01-01\n",
    )
    code, output = _cli(test_engine, ["import-status-bits", "--file", path])
    assert code == 1 and "아무것도 넣지 않았습니다" in output
    assert "3번째 줄: bit는 0~15" in output
    assert "4번째 줄: bit는 0~15" in output and "4번째 줄: is_alarm" in output
    assert "4번째 줄: effective_from" in output
    assert "5번째 줄: line_code" in output and "5번째 줄: code_name" in output
    assert "6번째 줄: 2번째 줄과 같은" in output
    assert count(test_engine, "equipment_status_bits") == 0
    assert count(test_engine, "audit_logs") == 0

    missing = _csv(tmp_path, "L1,W1,3\n", header="line_code,word,bit\n")
    code, output = _cli(test_engine, ["import-status-bits", "--file", missing])
    assert code == 1 and "머리글에 없는 열" in output and "effective_from" in output
    code, output = _cli(test_engine, ["import-status-bits", "--file", str(tmp_path / "none.csv")])
    assert code == 1 and "파일을 읽지 못했습니다" in output
    code, output = _cli(test_engine, ["import-status-bits", "--file", _csv(tmp_path, "")])
    assert code == 1 and "넣을 줄이 없습니다" in output
    assert count(test_engine, "equipment_status_bits") == 0


def _snapshot_of_tables(engine: Engine) -> dict[str, int]:
    return {table: count(engine, table) for table in TABLES}


def test_probe_does_not_connect_without_yes_connect(test_engine: Engine) -> None:
    """REQ-IOT: --yes-connect가 없으면 무엇을 할지만 알리고 접속하지 않는다."""
    for target in ("health", "status"):
        code, output = _cli(test_engine, ["ext-status", "probe", target])
        assert code == 0 and "접속하지 않았습니다" in output and "--yes-connect" in output
    assert FAKE.calls == []


def test_probe_health_and_status_write_nothing(test_engine: Engine) -> None:
    """REQ-IOT: probe는 DB에 쓰지 않는다. health는 로그인 없이, status는 로그인·조회·로그아웃 1번씩.

    수집기의 "한 곳에서만"·종류 검사를 하지 않는다(맡은 곳이 아니어도, 꺼져 있어도 된다).
    """
    put(snap("L1", 4, state="HOLD", stale=True), snap("L2", 9))
    before = _snapshot_of_tables(test_engine)
    settings = ext_settings(
        ext_status_enabled=False,
        ext_status_place="",
        ext_status_base_url="http://probe-host.invalid",
        ext_status_login_id="probe-account",
    )
    code, output = _cli(test_engine, ["ext-status", "probe", "health", "--yes-connect"], settings)
    assert code == 0 and "정상" in output and FAKE.calls == ["health"]

    FAKE.calls.clear()
    code, output = _cli(test_engine, ["ext-status", "probe", "status", "--yes-connect"], settings)
    assert code == 0 and FAKE.calls == ["login", "current", "logout"]
    assert "L1\tHOLD\t수집지연" in output and "L2\tRUN\t정상" in output and "줄 1개" in output
    assert "라인 2개" in output
    # 주소·계정·원본 줄의 값은 찍지 않는다
    assert "probe-host" not in output and "probe-account" not in output
    assert "part-a.nc" not in output
    assert _snapshot_of_tables(test_engine) == before


def test_probe_status_shows_line_without_collected_time(test_engine: Engine) -> None:
    """REQ-IOT: 수집 시각이 빈 라인도 빼지 않고 "수집 시각 없음"으로 찍는다(오류가 아니다)."""
    FAKE.current_snapshots = [CurrentLine("L2", "IDLE", stale=True, collected_at=None)]
    code, output = _cli(test_engine, ["ext-status", "probe", "status", "--yes-connect"])
    assert code == 0 and "L2\tIDLE\t수집지연\t수집 시각 없음\t줄 0개" in output


def test_probe_failures_use_fixed_messages(test_engine: Engine) -> None:
    """REQ-IOT 실패 경로: 오류는 고정 문구로만 알린다. 모듈이 없는 회사에서는 할 수 없다."""
    FAKE.fail("login", AuthRejected(TEST_SECRET))
    code, output = _cli(test_engine, ["ext-status", "probe", "status", "--yes-connect"])
    assert code == 1 and "로그인을 받지 않았습니다" in output and TEST_SECRET not in output
    assert FAKE.calls == ["login"]

    FAKE.reset()
    FAKE.fail("current", SourceUnavailable(TEST_SECRET))
    code, output = _cli(test_engine, ["ext-status", "probe", "status", "--yes-connect"])
    assert code == 1 and "연결하지 못했습니다" in output and TEST_SECRET not in output
    # 조회가 실패해도 로그아웃은 한다
    assert FAKE.calls == ["login", "current", "logout"]

    FAKE.reset()
    code, output = _cli(
        test_engine,
        ["ext-status", "probe", "health", "--yes-connect"],
        ext_settings(company="testco"),
    )
    assert code == 1 and "상태 원본 모듈이 없습니다" in output and FAKE.calls == []
    assert count(test_engine, "audit_logs") == 0


def _old_snapshot(engine: Engine, snapshot_id: int, state: str, days_ago: int) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO ext_status_snapshots (line_code, snapshot_id, collected_at, stale,"
                " line_state, words, items, data_source) VALUES ('L1', :id,"
                " now() - make_interval(days => :days) + make_interval(secs => :id), false,"
                " :state, '{}', '[]', 'synthetic')"
            ),
            {"id": snapshot_id, "state": state, "days": days_ago},
        )


def test_prune_keeps_state_changes_and_recent(test_engine: Engine) -> None:
    """REQ-IOT: 보관 기간이 지난 원본을 지운다. 상태가 바뀐 스냅샷과 기간 안의 것은 남긴다."""
    for snapshot_id, state in enumerate(["RUN", "RUN", "IDLE", "IDLE", "IDLE", "RUN"], start=1):
        _old_snapshot(test_engine, snapshot_id, state, days_ago=40)
    _old_snapshot(test_engine, 7, "RUN", days_ago=1)
    _old_snapshot(test_engine, 8, "RUN", days_ago=1)
    code, output = _cli(test_engine, ["ext-status", "prune"])
    assert code == 0 and "3건" in output
    kept = rows(test_engine, "SELECT snapshot_id FROM ext_status_snapshots ORDER BY 1")
    assert [r["snapshot_id"] for r in kept] == [1, 3, 6, 7, 8]
    [audit] = rows(test_engine, "SELECT * FROM audit_logs")
    assert audit["action"] == "cli.ext_status_pruned"
    assert audit["after"] == {"rows": 3, "retention_days": 30}

    # 다시 돌려도 더 지우지 않는다. 보관 기간을 늘리면 지우지 않는다.
    assert "0건" in _cli(test_engine, ["ext-status", "prune"])[1]
    _old_snapshot(test_engine, 9, "RUN", days_ago=40)
    longer = ext_settings(ext_status_retention_days=60)
    assert "0건" in _cli(test_engine, ["ext-status", "prune"], longer)[1]
    assert count(test_engine, "ext_status_snapshots") == 6
