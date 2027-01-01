"""펀칭 라인 상태의 조회 API·확인 명령·흉내 자료 넣기·비트표 바꾸기 테스트 (DSH-03, REQ-IOT).

서버는 프로세스 안의 흉내 서버다(바깥 접속 없음). 계정·비밀번호는 지어낸 값이다.
"""

import io
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.cli import main as cli_main
from app.companies.onetouch import status_bits
from app.companies.onetouch.ext_status import BAD_BASE_URL, NO_BASE_URL
from app.config import Settings
from app.iot.ext_status.collector import COLLECTOR_LOCK_KEY, HALT_REASONS
from simulator.onetouch.status_server import BITS_FILE, bits_csv, seed
from tests.companies.onetouch.ext_status_sim import (
    COMPANY,
    DEVICE_ID,
    FAKE_PORT,
    LINE_1,
    LINE_2,
    LINE_3,
    LINE_4,
    LINE_EMPTY,
    LOGIN_ID,
    Clock,
    FakeNet,
    load_bits,
    new_server,
    new_source,
    profile,
    run,
    sim_settings,
)
from tests.ext_status_helpers import TEST_SECRET, count, rows
from tests.helpers import CSRF
from tests.order_helpers import override_settings, role_client
from tests.trace_helpers import make_order

MakeClient = Callable[[], TestClient]
LINES = "/dsh/ext-status/lines"
ALARMS = "/dsh/ext-status/alarms"
TABLES = (
    "ext_status_snapshots",
    "ext_status_cursors",
    "ext_status_alarm_events",
    "equipment_status_bits",
    "equipment_telemetry",
    "audit_logs",
    "system_environment",
)


def _by_line(client: TestClient) -> dict[str, dict[str, object]]:
    body = client.get(LINES).json()
    return {line["line_code"]: line for line in body["lines"]}


def _cli(engine: Engine, argv: list[str], settings: Settings) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    code = cli_main(
        argv, getpass_fn=lambda _prompt: "", engine=engine, settings=settings, out=out, err=err
    )
    return code, out.getvalue() + err.getvalue()


def _table_counts(engine: Engine) -> dict[str, int]:
    return {table: count(engine, table) for table in TABLES}


# ---------------------------------------------------------------- 조회 API


def test_lines_and_alarms_api_show_what_the_lines_are_doing(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """DSH-03, REQ-IOT: 라인별 상태·파일·길이·수량·속도·작업지시 번호·코일 코드와 알람 이력.

    권한: 로그인한 사람은 읽기만 한다(로그인이 없으면 401, 쓰는 요청은 없다).
    """
    assert load_bits(test_engine) == 24
    make_order(test_engine, "VSO-T-0042", work_order_no="  vwo-1025443 ")
    clock = Clock()
    clock.at(35)  # 첫 라인 운전 중, 넷째 라인은 수집이 끊긴 지 80초
    server = new_server(clock)
    source = new_source(server)
    settings = sim_settings(ext_status_first_window_minutes=5)
    assert run(test_engine, source, clock, settings).outcome == "ok"
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    with override_settings(company=COMPANY):
        anonymous = make_client()
        for path in (LINES, ALARMS):
            assert anonymous.get(path).status_code == 401
            assert viewer.get(path).status_code == 200
            assert viewer.post(path, headers=CSRF).status_code == 405
        assert viewer.get("/auth/me").json()["ext_status"] is True
        page = viewer.get(LINES).json()
        assert [(x["line_code"], x["equipment_code"]) for x in page["lines"]] == [
            (line.line_code, line.equipment_code) for line in profile().ext_status_lines
        ]
        assert page["halted"] is False and page["halt_reason"] is None
        lines = _by_line(viewer)
        first = lines[LINE_1]
        assert (first["status"], first["raw_state"], first["line_name"]) == (
            "running",
            "RUN",
            "조관 1호기",
        )
        # 파일 이름은 응답에 없다. 가동 중이면 "가공 중"만 알 수 있다
        assert ".csv" not in str(page) and "file_name" not in first
        assert (first["processing"], first["length_mm"], first["quantity"]) == (
            True,
            "2400.0",
            "2",
        )
        assert 38.5 <= float(str(first["speed"])) <= 42.4
        # 작업지시 번호는 우리 작업지시와 글자로 이어 본다(앞뒤 빈칸·대소문자 무시)
        assert (first["job_no"], first["order_no"], first["product_name"]) == (
            "VWO-1025443",
            "VSO-T-0042",
            "가상 탱크",
        )
        assert (first["coil_code"], first["material_lot_no"]) == ("VCOIL-108481", None)
        assert str(first["collected_at"]).startswith("2026-12-20T00:02:55")
        # 수집이 끊긴 라인: 통신 끊김. 값은 마지막으로 받은(수집지연 아닌) 스냅샷의 것
        gap = lines[LINE_4]
        assert (gap["status"], gap["raw_state"]) == ("disconnected", "RUN")
        assert gap["processing"] is False and gap["length_mm"] == "2400.0"
        assert str(gap["collected_at"]).startswith("2026-12-20T00:01:35")
        assert lines[LINE_2]["order_no"] is None and lines[LINE_2]["job_no"] == "VWO-2025443"

        # 알람 이력: 넷째 라인의 지난 알람 2건(비트의 이름은 라인의 비트표에서 온다)
        alarms = viewer.get(ALARMS).json()["alarms"]
        assert [(a["line_code"], a["word"], a["bit"], a["code_name"]) for a in alarms] == [
            (LINE_4, "M002", 5, "소재걸림"),
            (LINE_4, "M001", 2, "안전커버열림"),
        ]
        assert [(a["active"], a["duration_seconds"]) for a in alarms] == [(False, 30), (False, 60)]
        assert alarms[1]["description"] == "안전 커버 열림"
        assert viewer.get(ALARMS, params={"line_code": LINE_1}).json()["alarms"] == []

        # 조금 뒤: 첫 라인 알람(켜져 있음), 둘째 대기, 셋째 가동, 넷째 일시정지(대기로 본다)
        clock.at(190)
        assert run(test_engine, source, clock, settings).outcome == "ok"
        lines = _by_line(viewer)
        assert [lines[code]["status"] for code in (LINE_1, LINE_2, LINE_3, LINE_4)] == [
            "alarm",
            "idle",
            "running",
            "idle",
        ]
        assert lines[LINE_4]["raw_state"] == "HOLD"
        assert (lines[LINE_1]["quantity"], lines[LINE_1]["speed"]) == ("24", "0.0")
        mine = viewer.get(ALARMS, params={"line_code": LINE_1}).json()["alarms"]
        assert [(a["word"], a["code_name"], a["active"]) for a in mine] == [
            ("M002", "소재걸림", False),
            # 같은 M001 비트 2라도 라인마다 뜻이 다르다
            ("M001", "윤활유압력낮음", True),
        ]
        assert mine[1]["ended_at"] is None
        # 화면에 나가는 값에 "가상"·"synthetic"이 없다(작업지시 화면의 제품 이름은 이 검사 밖이다)
        shown = str([{**line, "product_name": None} for line in lines.values()]) + str(mine)
        assert "가상" not in shown and "synthetic" not in shown.lower()

        # 수집기가 멈추면 화면에 멈춘 이유가 보이고 모든 라인이 통신 끊김이다
        wrong = new_source(server, sim_settings(ext_status_password="Wrong-Password-5512"))
        assert run(test_engine, wrong, clock, settings).outcome == "halted"
        page = viewer.get(LINES).json()
        assert page["halted"] is True and page["halt_reason"] == HALT_REASONS["auth_rejected"]
        assert {x["status"] for x in page["lines"]} == {"disconnected"}
        assert TEST_SECRET not in str(page) and LOGIN_ID not in str(page)
    # 이 기능이 없는 회사에서는 주소가 없다
    assert viewer.get(LINES).status_code == 404


# ---------------------------------------------------------------- 확인 명령(probe)


def test_probe_health_and_status_work_on_the_sim_and_write_nothing(test_engine: Engine) -> None:
    """REQ-IOT: `ext-status probe health`·`probe status`가 흉내 주소에서 되고 DB에 쓰지 않는다."""
    # 수집기가 꺼져 있고 맡은 곳이 아니어도 확인은 할 수 있다
    settings = sim_settings(ext_status_enabled=False, ext_status_place="")
    before = _table_counts(test_engine)
    for target in ("health", "status"):
        code, output = _cli(test_engine, ["ext-status", "probe", target], settings)
        assert code == 0 and "접속하지 않았습니다" in output and "--yes-connect" in output
    code, output = _cli(test_engine, ["ext-status", "probe", "health", "--yes-connect"], settings)
    assert code == 0 and "정상" in output
    code, output = _cli(test_engine, ["ext-status", "probe", "status", "--yes-connect"], settings)
    assert code == 0 and "라인 6개" in output
    for line_code in (LINE_1, LINE_2, LINE_3, LINE_4):
        assert f"{line_code}\t" in output
    assert f"{LINE_EMPTY}\t\t수집지연\t수집 시각 없음\t줄 0개" in output
    # 수집을 멈춘 라인은 수집지연으로 보인다
    assert "LN-STOP\tRUN\t수집지연" in output or "LN-STOP\tIDLE\t수집지연" in output
    # 계정·비밀번호·원본 줄의 값은 찍지 않는다
    for hidden in (TEST_SECRET, LOGIN_ID, DEVICE_ID, ".csv", "VWO-", "sim://"):
        assert hidden not in output
    assert _table_counts(test_engine) == before


def test_probe_failures_are_fixed_messages_and_never_reach_outside(test_engine: Engine) -> None:
    """REQ-IOT 실패 경로: 틀린 비밀번호·닿지 않는 주소·빈 주소·틀린 주소는 고정 문구로만 알린다."""
    before = _table_counts(test_engine)
    argv = ["ext-status", "probe", "status", "--yes-connect"]
    # HTTP 전송 너머의 흉내 서버는 맞는 비밀번호만 받는다(연결은 소켓 없는 가짜다)
    server = new_server(Clock())
    with pytest.MonkeyPatch.context() as patch:
        FakeNet(server).install(patch)
        address = f"sim+http://127.0.0.1:{FAKE_PORT}"
        wrong = sim_settings(ext_status_base_url=address, ext_status_password="Wrong-Password-5512")
        code, output = _cli(test_engine, argv, wrong)
        assert code == 1 and "로그인을 받지 않았습니다" in output
        assert "Wrong-Password-5512" not in output and LOGIN_ID not in output
        assert str(FAKE_PORT) not in output
        # 로그인은 한 번만 했다
        assert server.requests == ["POST /api/v1/auth/login"]
        code, output = _cli(test_engine, argv, sim_settings(ext_status_base_url=address))
        assert code == 0 and "라인 6개" in output
        assert server.requests[-1] == "POST /api/v1/auth/logout"
    # 실제 주소 모양(테스트의 네트워크 차단이 막는다): 연결하지 못했다는 문구만 나온다
    unreachable = sim_settings(ext_status_base_url="http://testserver:8080")
    for target in ("health", "status"):
        code, output = _cli(
            test_engine, ["ext-status", "probe", target, "--yes-connect"], unreachable
        )
        assert code == 1 and "연결하지 못했습니다" in output
        assert "testserver" not in output and TEST_SECRET not in output
    code, output = _cli(test_engine, argv, sim_settings(ext_status_base_url=""))
    assert code == 1 and NO_BASE_URL in output
    code, output = _cli(test_engine, argv, sim_settings(ext_status_base_url="ftp://testserver"))
    assert code == 1 and BAD_BASE_URL in output and "testserver" not in output
    assert _table_counts(test_engine) == before


# ---------------------------------------------------------------- 흉내 자료 넣기(seed)


def test_seed_fills_line_status_for_the_screen(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """DSH-03, REQ-IOT: seed가 가상 환경에 비트표와 최근 자료를 넣어 "라인 상태"가 채워진다."""
    out = io.StringIO()
    assert seed(test_engine, sim_settings(), 30, out) == 0
    assert "비트표 24줄" in out.getvalue() and "결과 ok" in out.getvalue()
    assert count(test_engine, "equipment_status_bits") == 24
    stored = count(test_engine, "ext_status_snapshots")
    # 30분(5초 간격 360개 안팎) × 값이 오는 라인 4개. 넷째 라인은 끊긴 구간만큼 적다
    assert 1300 <= stored <= 1450 and count(test_engine, "equipment_telemetry") == stored
    assert count(test_engine, "ext_status_alarm_events") >= 4
    kinds = rows(test_engine, "SELECT DISTINCT data_source FROM ext_status_snapshots")
    assert kinds == [{"data_source": "synthetic"}]
    [audit] = rows(
        test_engine,
        "SELECT after FROM audit_logs WHERE action = 'cli.status_bits_imported'",
    )
    assert audit == {"after": {"rows": 24}}
    # 생성기 자료의 번호는 V로 시작한다(내부 표식)
    numbers = rows(test_engine, "SELECT DISTINCT job_no, coil_code FROM ext_status_snapshots")
    assert all(
        n["job_no"].startswith("VWO-") and n["coil_code"].startswith("VCOIL-") for n in numbers
    )

    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    with override_settings(company=COMPANY):
        page = viewer.get(LINES).json()
        alarms = viewer.get(ALARMS).json()["alarms"]
    assert len(page["lines"]) == 5 and page["halted"] is False
    # 값을 받은 적이 없는 라인: 통신 끊김, 값 칸은 비어 있다
    empty = next(line for line in page["lines"] if line["line_code"] == LINE_EMPTY)
    assert empty["status"] == "disconnected" and empty["line_name"] == "조관 2호기"
    assert empty["collected_at"] is None and empty["processing"] is False
    for line in (line for line in page["lines"] if line is not empty):
        assert line["status"] in ("running", "idle", "alarm", "disconnected")
        for key in ("length_mm", "quantity", "speed", "job_no", "coil_code"):
            assert line[key], key
        assert line["line_name"] and line["collected_at"]
    assert alarms and all(a["code_name"] and a["description"] for a in alarms)
    # 자료 이름에 "가상"·"synthetic"을 쓰지 않는다
    shown = str(page["lines"]) + str(alarms) + out.getvalue()
    assert "가상" not in shown and "synthetic" not in shown.lower()

    # 다시 돌려도 같은 스냅샷이 두 번 들어가지 않는다
    assert seed(test_engine, sim_settings(), 30, io.StringIO()) == 0
    [dup] = rows(
        test_engine,
        "SELECT count(*) AS n, count(DISTINCT (line_code, snapshot_id)) AS d"
        " FROM ext_status_snapshots",
    )
    assert dup["n"] == dup["d"] and stored <= dup["n"] <= stored + 40
    assert count(test_engine, "equipment_status_bits") == 24


def test_seed_refuses_real_environment_other_company_and_running_collector(
    test_engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-IOT 실패 경로: 실제 데이터 환경·다른 회사·수집기가 도는 DB에는 넣지 않는다."""
    assert seed(test_engine, sim_settings(data_kind="real"), 30) == 2
    assert seed(test_engine, sim_settings(company="testco"), 30) == 2
    with test_engine.connect() as holder:
        assert holder.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": COLLECTOR_LOCK_KEY}
        ).scalar()
        try:
            assert seed(test_engine, sim_settings(), 30) == 2
        finally:
            holder.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": COLLECTOR_LOCK_KEY})
    assert "넣지 않았습니다" in capsys.readouterr().err
    for table in TABLES[:-1]:
        assert count(test_engine, table) == 0


# ---------------------------------------------------------------- 비트표 바꾸기


def test_bit_table_converts_to_the_import_format_and_imports(
    test_engine: Engine, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-IOT: 받은 열 형식의 비트표를 공통 명령의 열 형식으로 바꿔 넣는다(지어낸 비트표)."""
    received = BITS_FILE.read_text(encoding="utf-8")
    assert received.splitlines()[0] == "라인코드,워드,비트,마스크_HEX,코드명,설명문,알람"
    assert "가상" not in received
    converted, converted_rows = status_bits.convert(received, date(2026, 9, 12))
    lines = converted.splitlines()
    assert lines[0] == "line_code,word,bit,code_name,description,is_alarm,effective_from"
    assert converted_rows == 24 and len(lines) == 25
    assert lines[1] == f"{LINE_1},M000,3,운전중,운전 중,false,2026-09-12"
    assert f"{LINE_1},M001,2,윤활유압력낮음,윤활유 압력 낮음,true,2026-09-12" in lines
    assert f"{LINE_3},M001,2,안전커버열림,안전 커버 열림,true,2026-09-12" in lines
    assert bits_csv().splitlines()[1].endswith(",false,2026-01-01")

    # 명령: 받은 파일(BOM이 있어도 된다) → 바꾼 파일 → import-status-bits
    source = tmp_path / "received.csv"
    source.write_text(received, encoding="utf-8-sig")
    target = tmp_path / "converted.csv"
    argv = ["--in", str(source), "--out", str(target), "--effective-from", "2026-09-12"]
    assert status_bits.main(argv) == 0 and "24줄" in capsys.readouterr().out
    code, output = _cli(test_engine, ["import-status-bits", "--file", str(target)], sim_settings())
    assert code == 0 and "24줄" in output
    got = rows(
        test_engine,
        "SELECT line_code, word, bit, mask, code_name, is_alarm, effective_from"
        " FROM equipment_status_bits WHERE line_code = :c AND word = 'M001' ORDER BY bit",
        c=LINE_3,
    )
    assert [(r["bit"], r["mask"], r["code_name"], r["is_alarm"]) for r in got] == [
        (2, 4, "안전커버열림", True),
        (4, 16, "윤활유압력낮음", True),
    ]
    assert str(got[0]["effective_from"]) == "2026-09-12"
    [alarm_rows] = rows(
        test_engine, "SELECT count(*) AS n FROM equipment_status_bits WHERE is_alarm"
    )
    assert alarm_rows["n"] == 12


def test_bit_table_accepts_both_alarm_marks() -> None:
    """REQ-IOT: 받은 표는 알람을 "Y"로 적는다. "알람"도 그대로 받는다."""
    text = (
        "라인코드,워드,비트,마스크_HEX,코드명,설명문,알람\n"
        "L,M000,1,0002,가,나,Y\nL,M000,2,0004,다,라,알람\nL,M000,3,0008,마,바,\n"
    )
    converted, count = status_bits.convert(text, date(2026, 9, 12))
    assert count == 3
    assert [row.split(",")[5] for row in converted.splitlines()[1:]] == ["true", "true", "false"]


def test_bit_table_format_errors_write_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """REQ-IOT 실패 경로: 열이 없거나 알람 열이 틀리면 줄 번호를 알리고 아무것도 쓰지 않는다."""
    header = "라인코드,워드,비트,마스크_HEX,코드명,설명문,알람\n"
    target = tmp_path / "out.csv"

    def convert(body: str, head: str = header) -> tuple[int, str]:
        source = tmp_path / "in.csv"
        source.write_text(head + body, encoding="utf-8")
        argv = ["--in", str(source), "--out", str(target), "--effective-from", "2026-09-12"]
        code = status_bits.main(argv)
        return code, capsys.readouterr().err

    code, error = convert("L,M000,1,0002,이름,설명,\nL,M000,2,0004,이름2,설명2,경고\n")
    assert code == 1 and "3번째 줄" in error and "아무것도 쓰지 않았습니다" in error
    # 표의 내용은 오류 문구에 옮기지 않는다
    assert "이름2" not in error and "경고" not in error
    code, error = convert("L,M000,1\n", head="라인코드,워드,비트\n")
    assert code == 1 and "머리글에 없는 열" in error and "코드명" in error
    code, error = convert("")
    assert code == 1 and "바꿀 줄이 없습니다" in error
    missing = str(tmp_path / "none.csv")
    argv = ["--in", missing, "--out", str(target), "--effective-from", "2026-09-12"]
    assert status_bits.main(argv) == 1
    assert "파일을 읽지 못했습니다" in capsys.readouterr().err
    assert not target.exists()
    with pytest.raises(status_bits.BitTableError):
        status_bits.convert(header, date(2026, 9, 12))
