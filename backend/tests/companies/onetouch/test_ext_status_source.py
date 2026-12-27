"""펀칭 라인 상태 원본과 흉내 서버 테스트 (REQ-IOT, DSH-03): 응답 → Snapshot 변환, 오류 코드, 전송.

DB를 쓰지 않는다. 서버는 프로세스 안의 흉내 서버이고, HTTP 전송은 소켓 없는 가짜 연결로 확인한다
(소켓을 열지 않는다. 바깥 주소는 테스트의 네트워크 차단이 막는다). 계정·비밀번호는 지어낸 값이다.
"""

import json
import ssl
import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest

from app.companies.onetouch import ext_status
from app.companies.onetouch.ext_status import (
    DISPLAY_FIELDS,
    ITEM_KEYS,
    PATH_HISTORY,
    PATH_LOGIN,
    PATH_STATUS,
    SIGNAL_FIELDS,
    SNAPSHOT_KEYS,
    HttpTransport,
    LineStatusSource,
    parse_base_url,
    parse_json,
    to_current,
    to_snapshot,
)
from app.config import Settings
from app.iot.contract import SIGNAL_KEY
from app.iot.ext_status.collector import (
    EXIT_REFUSED,
    REFUSE_PLACE,
    kind_refusal,
    serve,
    startup_refusal,
)
from app.iot.ext_status.source import (
    AuthExpired,
    AuthRejected,
    LineRejected,
    SourceConfigError,
    SourceUnavailable,
    StatusSource,
    build_source,
    display_fields,
)
from simulator.onetouch.status_server import (
    LINES,
    MAX_BODY_BYTES,
    MISSING,
    SIM_LOGIN_ID,
    SIM_PASSWORD,
    Account,
    SimulatedLineStatusSource,
    StatusServer,
    answer,
    body_length,
)
from tests import network_guard
from tests.companies.onetouch.ext_status_sim import (
    DEVICE_ID,
    FAKE_PORT,
    LINE_1,
    LINE_2,
    LINE_EMPTY,
    LOGIN_ID,
    T0,
    TIME_ZONE,
    Clock,
    FakeNet,
    new_server,
    new_source,
    profile,
    sid,
    sim_settings,
)
from tests.ext_status_helpers import TEST_SECRET

# 안내서의 필드 이름(코드가 그대로 써야 하는 약속). 흉내 서버의 응답이 이 이름들과 같아야 한다.
GUIDE_SNAPSHOT_KEYS = {
    "생산라인ID",
    "라인코드",
    "라인명",
    "스냅샷ID",
    "수집시각",
    "경과_초",
    "수집지연",
    "라인상태코드",
    "마지막알람코드",
    "항목",
}
GUIDE_ITEM_KEYS = {
    "행번호",
    "File_No",
    "파일명",
    "제품길이_mm",
    "제품수량",
    "전송상태",
    "생산속도_mpm",
    "생산속도_원문",
    "컷팅추가_포인트",
    "라인엔코더_스케일",
    "카운터번호",
    "작업지시서번호",
    "생산시작시간",
    "생산종료시간",
    "코일코드",
    "상태워드",
    "상태워드_HEX",
    "M000_HEX",
    "M001_HEX",
    "M002_HEX",
    "M003_HEX",
    "IsChecked",
    "FullPath",
    "StartPiont",
    "P1펀치수량",
    "P2펀치수량",
    "P3펀치수량",
    "총_홀_수량",
    "마스타_엔코더_HEX",
    "마스타_엔코더",
}
SECRETS = (TEST_SECRET, LOGIN_ID, DEVICE_ID)


def assert_clean(text: str, *more: str) -> None:
    for secret in (*SECRETS, *more):
        assert secret not in text


def _build(settings: Settings) -> StatusSource:
    """회사 프로필의 원본 모듈로 원본을 만든다(공통 틀이 부르는 길 그대로)."""
    source = build_source(settings)
    assert source is not None
    return source


def _login(server: StatusServer, login_id: str = LOGIN_ID, password: str = TEST_SECRET) -> str:
    """흉내 서버에 직접 로그인해 토큰을 받는다."""
    body = json.dumps({"사번": login_id, "비밀번호": password, "디바이스ID": DEVICE_ID})
    reply = server.handle("POST", PATH_LOGIN, body=body.encode("utf-8"))
    assert reply.status == 200
    token: str = parse_json(reply.body)["데이터"]["AccessToken"]
    return token


def _get(server: StatusServer, token: str, path: str, **query: str) -> tuple[int, Any]:
    reply = server.handle("GET", path, query, {"authorization": f"Bearer {token}"})
    return reply.status, parse_json(reply.body)


def _raw(server: StatusServer, line_code: str = LINE_1) -> dict[str, Any]:
    """지금 상태 응답에서 그 라인의 스냅샷(사전)."""
    _, envelope = _get(server, _login(server), PATH_STATUS)
    found: dict[str, Any] = next(s for s in envelope["데이터"] if s["라인코드"] == line_code)
    return found


def _has_float(value: Any) -> bool:
    if isinstance(value, float):
        return True
    if isinstance(value, dict):
        return any(_has_float(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_float(v) for v in value)
    return False


# ---------------------------------------------------------------- 필드 이름과 변환


def test_sim_response_uses_guide_field_names_and_source_reads_them() -> None:
    """REQ-IOT: 흉내 서버의 응답 키가 안내서와 같고, 원본 변환이 읽는 키가 모두 그 안에 있다."""
    server = new_server(Clock())
    token = _login(server)
    status, envelope = _get(server, token, PATH_STATUS)
    assert status == 200 and set(envelope) == {"성공", "데이터", "오류", "응답시각"}
    assert envelope["성공"] is True and envelope["오류"] is None
    snapshot = envelope["데이터"][0]
    assert set(snapshot) == GUIDE_SNAPSHOT_KEYS
    assert set(snapshot["항목"][0]) == GUIDE_ITEM_KEYS
    # 변환이 읽지 않는 스냅샷 키는 서버 안의 번호 하나뿐이다
    assert GUIDE_SNAPSHOT_KEYS - SNAPSHOT_KEYS == {"생산라인ID"}
    assert SNAPSHOT_KEYS <= GUIDE_SNAPSHOT_KEYS and ITEM_KEYS <= GUIDE_ITEM_KEYS
    assert set(DISPLAY_FIELDS.values()) <= GUIDE_ITEM_KEYS
    assert {field for _, field in SIGNAL_FIELDS} <= GUIDE_ITEM_KEYS
    assert all(SIGNAL_KEY.fullmatch(key) for key, _ in SIGNAL_FIELDS)
    # 이력의 원소도 같은 모양이다
    _, history = _get(server, token, PATH_HISTORY, 라인=LINE_1, 최대="3")
    assert len(history["데이터"]) == 3
    assert all(set(s) == GUIDE_SNAPSHOT_KEYS for s in history["데이터"])
    # 원본 줄은 키를 하나도 버리지 않고 남긴다
    converted = to_snapshot(snapshot, TIME_ZONE)
    assert converted is not None and set(converted.items[0]) == GUIDE_ITEM_KEYS
    # 회사 프로필의 라인이 흉내 서버에 모두 있고, 화면에 쓰는 키는 이 모듈의 것이다
    assert {line.line_code for line in profile().ext_status_lines} <= {line.code for line in LINES}
    assert display_fields(sim_settings()) == DISPLAY_FIELDS
    assert set(DISPLAY_FIELDS) == {"file_name", "length_mm", "quantity", "speed"}


def test_current_keeps_lines_without_collected_time() -> None:
    """REQ-IOT 실패 경로: 수집시각이 null인 라인도 라인코드만 있으면 빠지지 않는다."""
    server = new_server(Clock())
    raw = _raw(server)
    fresh = to_current(raw, TIME_ZONE)
    assert fresh is not None and fresh.stale is False and fresh.collected_at == T0
    # 이력과 같은 번호다(지금 상태로 상태 이력을 남길 때 쓴다). 형식이 틀리면 비운다
    assert fresh.snapshot_id == raw["스냅샷ID"]
    odd = to_current({**raw, "스냅샷ID": "abc"}, TIME_ZONE)
    assert odd is not None and odd.snapshot_id is None
    # 수집지연이 거짓이라고 와도 시각이 없으면 지금 값으로 보지 않는다. 받은 상태 글자는 남긴다
    for blank in (None, "", "모름"):
        line = to_current({**raw, "수집시각": blank, "스냅샷ID": None}, TIME_ZONE)
        assert line is not None and (line.collected_at, line.stale) == (None, True)
        assert line.line_state == raw["라인상태코드"]
    empty = to_current({"라인코드": LINE_EMPTY, "수집시각": None, "항목": None}, TIME_ZONE)
    assert empty is not None and (empty.line_state, empty.item_count) == ("", 0)
    assert to_current({**raw, "라인코드": None}, TIME_ZONE) is None
    assert to_current("줄이 아님", TIME_ZONE) is None
    # 이력에는 시각·번호가 없는 스냅샷을 넣지 않는다
    assert to_snapshot({**raw, "수집시각": None}, TIME_ZONE) is None
    source = new_source(server)
    source.login()
    found = {line.line_code: line for line in source.current()}
    assert found[LINE_EMPTY].collected_at is None and found[LINE_EMPTY].stale is True
    assert source.history(LINE_EMPTY, after=None, start=T0, limit=10) == []


def test_snapshot_conversion_values_and_kst_to_utc() -> None:
    """REQ-IOT, PRC-02: 스냅샷 → Snapshot. 시각은 현지 시각 → UTC, 숫자는 Decimal(float 없음)."""
    clock = Clock()
    clock.at(70)  # 첫 라인: 운전 중(위치 70)
    server = new_server(clock)
    source = new_source(server)
    source.login()
    now = next(s for s in source.current() if s.line_code == LINE_1)
    assert (now.line_state, now.stale, now.line_name) == ("RUN", False, "조관 1호기")
    assert now.collected_at == clock.now and now.item_count == 1
    [snap] = source.history(LINE_1, after=sid(server, LINE_1, 69), start=None, limit=10)
    assert snap.snapshot_id == sid(server, LINE_1, 70)
    assert snap.collected_at == clock.now and snap.collected_at.tzinfo is UTC
    assert (snap.line_state, snap.stale, snap.elapsed_seconds) == ("RUN", False, 0)
    assert (snap.line_name, snap.last_alarm_code) == ("조관 1호기", None)
    assert (snap.job_no, snap.coil_code) == ("VWO-1025443", "VCOIL-108481")
    assert snap.job_started_at == T0 + timedelta(seconds=24 * 5) and snap.job_ended_at is None
    assert snap.produced_count == 7
    assert snap.words == {"M000": "0008", "M001": "0000", "M002": "0000", "M003": "0002"}
    assert snap.status_word == 0x0002_0000_0000_0008
    assert set(snap.signals) == {key for key, _ in SIGNAL_FIELDS}
    assert all(type(value) is Decimal for value in snap.signals.values())
    assert snap.signals["length_mm"] == Decimal("2400") and snap.signals["punch1_count"] == 28
    assert Decimal("38.5") <= snap.signals["speed_mpm"] <= Decimal("42.4")
    # 원본 줄: 소수는 받은 글자 그대로, 정수는 정수. float가 없다
    first = snap.items[0]
    assert first["파일명"] == "SQ-80x80x3.0_2400.csv" and first["제품수량"] == 7
    assert first["제품길이_mm"] == "2400.0" and not _has_float(list(snap.items))

    # 시간대 없는 시각은 서버의 시간대(한국 시간)로 본다. 시간대가 있으면 그대로 따른다
    raw = _raw(server)
    raw["수집시각"] = "2026-12-20T09:00:00.5"
    converted = to_snapshot(raw, TIME_ZONE)
    assert converted is not None
    assert converted.collected_at == T0 + timedelta(milliseconds=500)
    raw["수집시각"] = "2026-12-20T09:00:00+00:00"
    converted = to_snapshot(raw, TIME_ZONE)
    assert converted is not None and converted.collected_at == T0 + timedelta(hours=9)
    # 이력의 시작 시각은 서버 현지 시각(시간대 표시 없이)으로 보낸다
    source.login()  # 위의 직접 로그인이 이쪽 토큰을 끊었다(한 계정 한 접속)
    source.history(LINE_1, after=None, start=T0 - timedelta(minutes=1), limit=5)
    assert server.history_queries[-1] == {
        "라인": LINE_1,
        "최대": "5",
        "시작": "2026-12-20T08:59:00",
    }
    source.history(LINE_1, after=41, start=T0, limit=5)
    assert server.history_queries[-1] == {"라인": LINE_1, "최대": "5", "이후": "41"}


@pytest.mark.parametrize(
    ("item", "check"),
    [
        ({"제품수량": "많음"}, lambda s: s.produced_count is None),
        ({"제품수량": Decimal("12.5")}, lambda s: s.produced_count is None),
        ({"제품수량": -1}, lambda s: s.produced_count is None),
        ({"제품수량": True}, lambda s: s.produced_count is None),
        ({"제품수량": "31"}, lambda s: s.produced_count == 31),
        ({"생산속도_mpm": "빠름"}, lambda s: "speed_mpm" not in s.signals and len(s.signals) == 6),
        ({"생산속도_mpm": None}, lambda s: "speed_mpm" not in s.signals),
        ({"제품길이_mm": Decimal("1e40")}, lambda s: "length_mm" not in s.signals),
        ({"생산시작시간": "어제 아침"}, lambda s: s.job_started_at is None),
        ({"생산시작시간": 20261220}, lambda s: s.job_started_at is None),
        (
            {"생산종료시간": "2026-12-20 08:59:00"},
            lambda s: s.job_ended_at == T0 - timedelta(minutes=1),
        ),
        ({"M001_HEX": "ZZZZ"}, lambda s: set(s.words) == {"M000", "M002", "M003"}),
        ({"M001_HEX": "1f"}, lambda s: s.words["M001"] == "001F"),
        ({"M001_HEX": MISSING}, lambda s: "M001" not in s.words),
        ({"상태워드": -5}, lambda s: s.status_word is None),
        ({"상태워드": 2**64}, lambda s: s.status_word is None),
        ({"상태워드": 2**64 - 1}, lambda s: s.status_word == 2**64 - 1),
        ({"작업지시서번호": "  "}, lambda s: s.job_no is None),
        ({"작업지시서번호": 7731}, lambda s: s.job_no == "7731"),
        ({"코일코드": None}, lambda s: s.coil_code is None),
    ],
)
def test_bad_item_cell_blanks_only_that_cell(item: dict[str, Any], check: Any) -> None:
    """REQ-IOT 실패 경로: 항목의 숫자·시각·HEX 칸이 틀리면 그 칸만 비운다(스냅샷은 남긴다)."""
    clock = Clock()
    clock.at(70)
    server = new_server(clock)
    server.mark(LINE_1, [server.tick_at(server.now())], item=item)
    snap = to_snapshot(_raw(server), TIME_ZONE)
    assert snap is not None and check(snap)
    assert snap.line_state == "RUN" and snap.coil_code != "" and not _has_float(list(snap.items))


def test_bad_snapshot_cells_and_required_cells() -> None:
    """REQ-IOT 실패 경로: 스냅샷ID·라인코드·수집시각이 없으면 건너뛴다. 다른 칸은 그 칸만 비운다."""
    clock = Clock()
    clock.at(70)
    raw = _raw(new_server(clock))

    def convert(**changes: Any) -> Any:
        changed = {k: v for k, v in {**raw, **changes}.items() if v is not MISSING}
        return to_snapshot(changed, TIME_ZONE)

    assert convert() is not None
    for broken in (
        {"스냅샷ID": MISSING},
        {"스냅샷ID": "abc"},
        {"스냅샷ID": True},
        {"스냅샷ID": -1},
        {"스냅샷ID": Decimal("1.5")},
        {"라인코드": ""},
        {"라인코드": None},
        {"수집시각": MISSING},
        {"수집시각": "2026/12/20 09:00"},
        {"수집시각": 1766188800},
    ):
        assert convert(**broken) is None
    assert to_snapshot(["스냅샷이 아님"], TIME_ZONE) is None
    # 수집지연은 거짓이라고 분명히 온 것만 거짓이다(없거나 다른 값이면 수집지연으로 본다)
    assert convert(수집지연=False).stale is False
    for value in (MISSING, None, "false", 0, True):
        assert convert(수집지연=value).stale is True
    assert convert(경과_초="x").elapsed_seconds is None
    assert convert(경과_초=Decimal("-1")).elapsed_seconds is None
    assert convert(경과_초=Decimal("45.9")).elapsed_seconds == 45
    assert convert(라인상태코드=None).line_state == ""
    assert convert(마지막알람코드=17).last_alarm_code == "17"
    # 항목이 없거나 배열이 아니면 줄에서 읽는 값이 모두 비고, 스냅샷은 남는다
    for value in (MISSING, None, "없음", []):
        empty = convert(항목=value)
        assert empty.items == [] and empty.signals == {} and empty.words == {}
        assert (empty.job_no, empty.produced_count, empty.status_word) == (None, None, None)
    # 줄이 여러 개면 행번호 0이 첫 줄이다(행번호가 없는 줄은 뒤로). 줄이 아닌 원소는 버린다
    many = convert(
        항목=[{"파일명": "c"}, {"행번호": 1, "파일명": "b"}, 7, {"행번호": 0, "파일명": "a"}]
    )
    assert [row["파일명"] for row in many.items] == ["a", "b", "c"]


# ---------------------------------------------------------------- 인증과 오류 코드


def test_login_token_one_session_expiry_and_logout() -> None:
    """REQ-IOT: 로그인 뒤에만 조회된다. 다른 곳 로그인·만료는 AuthExpired, 로그아웃은 토큰 반납."""
    clock = Clock()
    server = new_server(clock)
    source = new_source(server)
    assert source.is_simulated is True
    # 로그인 없이: 상태 확인은 되고, 조회는 서버에 묻지 않고 만료로 본다
    assert source.health() is True
    with pytest.raises(AuthExpired):
        source.current()
    assert server.requests == ["GET /health"]
    source.login()
    assert len(source.current()) == len(LINES)
    # 다른 곳에서 같은 계정으로 로그인하면 이쪽 토큰이 끊긴다(한 계정 한 접속)
    server.login_elsewhere(LOGIN_ID)
    with pytest.raises(AuthExpired) as expired:
        source.history(LINE_1, after=None, start=T0, limit=10)
    assert_clean(str(expired.value) + repr(expired.value) + repr(source))
    source.login()
    assert source.current()
    # 토큰 유효시간(8시간)이 지나면 만료
    clock.now += timedelta(hours=8, seconds=1)
    with pytest.raises(AuthExpired):
        source.current()
    source.login()
    before = len(server.requests)
    source.logout()
    assert server.requests[before:] == ["POST /api/v1/auth/logout"] and server._tokens == {}
    # 로그아웃한 뒤에는 서버에 묻지 않는다. 두 번 로그아웃해도 된다
    source.logout()
    with pytest.raises(AuthExpired):
        source.current()
    assert len(server.requests) == before + 1


def test_login_rejections_do_not_leak_and_do_not_repeat() -> None:
    """REQ-IOT 실패 경로: 틀린 비밀번호·바깥에서 못 쓰는 계정·권한 없음은 AuthRejected다."""
    server = new_server(Clock())
    wrong = new_source(server, sim_settings(ext_status_password="Wrong-Password-5512"))
    with pytest.raises(AuthRejected) as rejected:
        wrong.login()
    assert server.requests == ["POST /api/v1/auth/login"]
    assert_clean(str(rejected.value) + repr(rejected.value), "Wrong-Password-5512", "AUTH-002")
    assert rejected.value.__cause__ is None and rejected.value.__context__ is None

    server.accounts["inside-only"] = Account("pw-inside", external=False)
    inside = new_source(
        server, sim_settings(ext_status_login_id="inside-only", ext_status_password="pw-inside")
    )
    with pytest.raises(AuthRejected):
        inside.login()

    server.accounts[LOGIN_ID].permitted = False
    source = new_source(server)
    source.login()
    with pytest.raises(AuthRejected):
        source.current()
    with pytest.raises(AuthRejected):
        source.history(LINE_1, after=None, start=T0, limit=10)

    # 계정 설정이 비어 있으면 접속하지 않고 거절로 본다
    quiet = new_server(Clock())
    for blank in ("ext_status_login_id", "ext_status_device_id"):
        empty = LineStatusSource(
            new_source(quiet)._transport,
            login_id="" if blank == "ext_status_login_id" else LOGIN_ID,
            password=TEST_SECRET,
            device_id="" if blank == "ext_status_device_id" else DEVICE_ID,
            time_zone=TIME_ZONE,
        )
        with pytest.raises(AuthRejected):
            empty.login()
    assert quiet.requests == []


def test_line_errors_and_server_errors_map_to_fixed_exceptions() -> None:
    """REQ-IOT 실패 경로: 라인 관련 400·404는 LineRejected, 5xx·깨진 봉투는 SourceUnavailable."""
    server = new_server(Clock())
    source = new_source(server)
    source.login()
    with pytest.raises(LineRejected) as missing:
        source.history("없는라인", after=None, start=T0, limit=10)
    assert_clean(str(missing.value), "없는라인", "NF-PL-001")
    with pytest.raises(LineRejected):
        source.history("", after=None, start=T0, limit=10)
    with pytest.raises(LineRejected):
        # 최대가 0이면 서버가 400으로 거절한다(잘못된 인자)
        source.history(LINE_1, after=None, start=T0, limit=0)

    secret_body = f'{{"성공": false, "오류": null, "메모": "{TEST_SECRET}"}}'.encode()
    blocked = '{"성공": false, "메시지": "허용되지 않은 경로"}'.encode()
    broken: list[tuple[int, bytes]] = [
        (500, secret_body),
        (503, b""),
        (302, b""),
        (204, b""),
        # 허용되지 않은 경로의 404·오류 코드 없는 400은 라인 문제가 아니다
        (404, blocked),
        (400, b"bad request"),
        (200, b"<html>maintenance</html>"),
        (200, b"\xff\xfe\x00"),
        (200, b'{"\xec\x84\xb1\xea\xb3\xb5": true}'),
        (200, '{"성공": false, "데이터": [], "오류": {"코드": "X", "메시지": "y"}}'.encode()),
        (200, '{"성공": true, "데이터": {"라인": 1}}'.encode()),
        (200, '{"성공": true, "데이터": [{"경과_초": NaN}]}'.encode()),
        (200, '["성공"]'.encode()),
    ]
    for status, body in broken:
        for call in (
            source.current,
            lambda: source.history(LINE_1, after=None, start=T0, limit=10),
        ):
            server.inject(status, body)
            with pytest.raises(SourceUnavailable) as unavailable:
                call()
            assert_clean(str(unavailable.value) + repr(unavailable.value))
            assert unavailable.value.__cause__ is None
    # 지금 상태 조회는 라인 오류를 올리지 않는다(수집기가 라인 밖에서 부른다)
    server.inject(404, '{"성공": false, "오류": {"코드": "NF-PL-001", "메시지": "m"}}'.encode())
    with pytest.raises(SourceUnavailable):
        source.current()
    # 로그인 응답이 깨졌거나 토큰이 없으면 연결 문제로 본다(멈추지 않고 다시 시도한다)
    for status, body in ((500, b""), (200, b"{}"), (200, '{"성공": true, "데이터": {}}'.encode())):
        server.inject(status, body)
        with pytest.raises(SourceUnavailable):
            source.login()
    server.inject(503)
    assert source.health() is False
    # 형식이 틀린 스냅샷은 건너뛰고 나머지를 준다. 다른 라인의 스냅샷도 쓰지 않는다
    source.login()
    tick = server.tick_at(server.now())
    server.mark(LINE_1, [tick - 1], top={"수집시각": "모름"})
    server.mark(LINE_1, [tick - 2], top={"라인코드": LINE_2})
    got = source.history(LINE_1, after=sid(server, LINE_1, -4), start=None, limit=10)
    assert [s.snapshot_id for s in got] == [sid(server, LINE_1, -3), sid(server, LINE_1, 0)]


# ---------------------------------------------------------------- 흉내 서버의 규칙


def test_sim_server_history_rules() -> None:
    """REQ-IOT: 흉내 서버의 이력 규칙 — 이후(증분), 최대(기본 500·상한 5000), 기간, 10일 보관."""
    clock = Clock()
    server = new_server(clock, tick_seconds=60)
    token = _login(server)
    # 기본: 최근 1시간(1분 간격이면 61개)
    status, body = _get(server, token, PATH_HISTORY, 라인=LINE_1)
    assert status == 200 and len(body["데이터"]) == 61
    ids = [s["스냅샷ID"] for s in body["데이터"]]
    assert ids == list(range(ids[0], ids[0] + 61)) and ids[-1] == sid(server, LINE_1, 0)
    # 이후: 그 뒤 것만. 새 틱이 생기면 하나씩 는다
    assert _get(server, token, PATH_HISTORY, 라인=LINE_1, 이후=str(ids[-1]))[1]["데이터"] == []
    clock.at(2, tick_seconds=60)
    _, body = _get(server, token, PATH_HISTORY, 라인=LINE_1, 이후=str(ids[-1]))
    assert [s["스냅샷ID"] for s in body["데이터"]] == [ids[-1] + 1, ids[-1] + 2]
    # 라인은 생산라인ID로도 고를 수 있다
    _, by_id = _get(server, token, PATH_HISTORY, 라인="1", 이후=str(ids[-1]))
    assert by_id["데이터"] == body["데이터"]
    # 10일보다 오래된 것은 없고, 한 번에 5000개를 넘지 않는다
    old = "2026-11-01T00:00:00"
    _, body = _get(server, token, PATH_HISTORY, 라인=LINE_1, 시작=old, 최대="6000")
    assert len(body["데이터"]) == 5000
    first_time = datetime.fromisoformat(body["데이터"][0]["수집시각"])
    assert first_time == server.now() - timedelta(days=10)
    # 기본 최대는 500
    _, body = _get(server, token, PATH_HISTORY, 라인=LINE_1, 시작=old)
    assert len(body["데이터"]) == 500
    # 종료까지만
    end = (server.now() - timedelta(days=10) + timedelta(minutes=2)).isoformat()
    _, body = _get(server, token, PATH_HISTORY, 라인=LINE_1, 시작=old, 종료=end)
    assert len(body["데이터"]) == 3
    # 잘못된 인자
    for query, code, http in (
        ({}, "VAL-PL-001", 400),
        ({"라인": LINE_1, "시작": "2026-12-20T09:00:00", "종료": old}, "VAL-PL-002", 400),
        ({"라인": "없는라인"}, "NF-PL-001", 404),
        ({"라인": LINE_1, "이후": "abc"}, "VAL-000", 400),
        ({"라인": LINE_1, "시작": "어제"}, "VAL-000", 400),
    ):
        status, body = _get(server, token, PATH_HISTORY, **query)
        assert (status, body["성공"], body["오류"]["코드"]) == (http, False, code)
    status, body = _get(server, token, PATH_STATUS, 라인="없는라인")
    assert (status, body["오류"]["코드"]) == (404, "NF-PL-001")
    # 허용되지 않은 경로: 봉투가 아니다(오류 코드가 없다)
    status, body = _get(server, token, "/api/v1/users")
    assert status == 404 and set(body) == {"성공", "메시지"}
    # 한 계정 한 접속: 새로 로그인하면 앞의 토큰은 401
    _login(server)
    status, body = _get(server, token, PATH_STATUS)
    assert (status, body["오류"]["코드"]) == (401, "AUTH-005")
    # 수집을 멈춘 라인은 지금 상태에 수집지연으로 나오고 이력이 없다
    token = _login(server)
    stopped = next(line for line in LINES if not line.collecting)
    _, body = _get(server, token, PATH_STATUS, 라인=stopped.code)
    assert body["데이터"][0]["수집지연"] is True
    assert _get(server, token, PATH_HISTORY, 라인=stopped.code)[1]["데이터"] == []


# ---------------------------------------------------------------- 주소와 전송


def test_base_url_decides_source_kind_and_bad_urls_are_config_errors() -> None:
    """REQ-IOT: 주소가 sim일 때만 흉내 원본이다. 비었거나 틀린 주소는 고정 문구로 거절한다."""
    simulated = _build(sim_settings())
    assert isinstance(simulated, SimulatedLineStatusSource) and simulated.is_simulated is True
    real = _build(sim_settings(ext_status_base_url="http://testserver:8080/base/"))
    assert type(real) is LineStatusSource and real.is_simulated is False
    assert_clean(repr(real) + repr(simulated), "testserver")
    address = parse_base_url("https://testserver/base/")
    assert (address.scheme, address.host, address.port, address.prefix) == (
        "https",
        "testserver",
        None,
        "/base",
    )
    assert "testserver" not in repr(address)
    for bad in (
        "",
        "   ",
        "testserver:8080",
        "ftp://testserver",
        "http://",
        "http://testserver:port",
        "http://someone:pw-in-url@testserver",
        "http://testserver/?token=in-url",
        "sim+http://testserver:8080",
    ):
        with pytest.raises(SourceConfigError) as error:
            build_source(sim_settings(ext_status_base_url=bad))
        assert_clean(str(error.value), "testserver", "pw-in-url", "in-url")
    # 설정에 계정이 없으면 흉내 원본은 지어낸 계정으로 붙는다
    blank = _build(
        sim_settings(ext_status_login_id="", ext_status_password="", ext_status_device_id="")
    )
    blank.login()
    assert blank.current()
    assert SIM_LOGIN_ID and SIM_PASSWORD


def test_collector_refuses_wrong_kind_and_wrong_place_without_connecting() -> None:
    """REQ-IOT 실패 경로: 실제 서버 원본은 가상 환경에서, 흉내 원본은 실제 환경에서 수집하지 않는다.

    맡은 곳(시연 서버)이 아닌 실행 환경에서도 뜨지 않는다. 어느 경우에도 접속하지 않는다.
    """
    real_address = sim_settings(ext_status_base_url="http://testserver:8080")
    assert kind_refusal(real_address, _build(real_address)) is not None
    assert kind_refusal(sim_settings(), _build(sim_settings())) is None
    real_kind = sim_settings(data_kind="real")
    assert kind_refusal(real_kind, _build(real_kind)) is not None
    real_both = sim_settings(data_kind="real", ext_status_base_url="http://testserver:8080")
    assert kind_refusal(real_both, _build(real_both)) is None
    company_profile = profile()
    assert company_profile.ext_status_collector_place == "demo-server"
    assert startup_refusal(sim_settings(), company_profile) is None
    for place in ("", "dev-pc"):
        wrong_place = sim_settings(ext_status_place=place)
        assert startup_refusal(wrong_place, company_profile) == REFUSE_PLACE
    assert startup_refusal(sim_settings(ext_status_enabled=False), company_profile) is not None
    before = len(network_guard.blocked_attempts)
    # 종류가 맞지 않으면 DB도 서버도 건드리지 않고 끝난다(엔진을 쓰지 않는다)
    assert serve(None, real_address, threading.Event()) == EXIT_REFUSED  # type: ignore[arg-type]
    assert len(network_guard.blocked_attempts) == before


def test_real_transport_connection_failure_is_fixed_text() -> None:
    """REQ-IOT 실패 경로: 연결하지 못하면 SourceUnavailable. 문구에 주소·계정이 없다.

    바깥 접속은 테스트의 네트워크 차단이 막는다.
    """
    source = _build(sim_settings(ext_status_base_url="http://testserver:8080"))
    before = len(network_guard.blocked_attempts)
    for call in (source.health, source.login):
        with pytest.raises(SourceUnavailable) as error:
            call()
        assert_clean(str(error.value) + repr(error.value), "testserver", "8080")
        assert error.value.__cause__ is None and error.value.__suppress_context__ is True
    # 테스트의 네트워크 차단이 실제로 막았다(바깥으로 나간 것이 없다)
    assert len(network_guard.blocked_attempts) >= before + 2


def test_http_shell_round_trip_uses_the_real_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    """REQ-IOT: 표준 HTTP 전송의 실제 코드로 로그인·조회·이력·로그아웃을 한다(소켓 없는 가짜 연결).

    요청은 흉내 서버의 HTTP 껍데기가 쓰는 함수(answer)가 받는다.
    """
    clock = Clock()
    clock.at(70)
    server = new_server(clock)
    net = FakeNet(server).install(monkeypatch)
    port = FAKE_PORT
    settings = sim_settings(ext_status_base_url=f"sim+http://127.0.0.1:{port}")
    source = _build(settings)
    assert isinstance(source, SimulatedLineStatusSource)
    assert isinstance(source._transport, HttpTransport)
    assert source.health() is True
    source.login()
    current = source.current()
    assert {s.line_code for s in current} == {line.code for line in LINES}
    # 한글 쿼리(라인·이후·최대)가 그대로 간다
    got = source.history(LINE_2, after=sid(server, LINE_2, 67), start=None, limit=2)
    assert [s.snapshot_id for s in got] == [sid(server, LINE_2, 68), sid(server, LINE_2, 69)]
    assert server.history_queries[-1]["라인"] == LINE_2
    with pytest.raises(LineRejected):
        source.history("없는라인", after=None, start=T0, limit=1)
    # 한글 사번·비밀번호가 깨지지 않는다(UTF-8 본문)
    server.accounts["연동-사번"] = Account("비밀-값-71")
    korean = _build(
        sim_settings(
            ext_status_base_url=f"sim+http://127.0.0.1:{port}",
            ext_status_login_id="연동-사번",
            ext_status_password="비밀-값-71",
        )
    )
    korean.login()
    assert korean.current()
    # 다른 계정의 로그인은 이쪽 접속을 끊지 않는다
    assert source.current()
    source.logout()
    with pytest.raises(AuthExpired):
        source.current()
    korean.logout()
    assert server.requests[0] == "GET /health" and server.requests[-1].endswith("/logout")
    # 전송이 연결에 넘긴 것: 주소, 연결·읽기 시간 제한, 머리글, 응답 크기 상한, 닫기
    assert all(
        (call["scheme"], call["host"], call["port"]) == ("http", "127.0.0.1", port)
        and call["timeout"] == ext_status.CONNECT_TIMEOUT_SECONDS
        and call["read_timeout"] == ext_status.READ_TIMEOUT_SECONDS
        and call["read_amount"] == ext_status.MAX_RESPONSE_BYTES + 1
        and call["closed"] is True
        for call in net.calls
    )
    health, login, status = net.calls[0], net.calls[1], net.calls[2]
    assert (health["method"], health["target"], health["body"]) == ("GET", "/health", None)
    assert health["headers"] == {"Accept": "application/json", "Connection": "close"}
    assert (login["method"], login["target"]) == ("POST", PATH_LOGIN)
    assert login["headers"]["Content-Type"] == "application/json; charset=utf-8"
    assert "Authorization" not in login["headers"]
    assert status["headers"]["Authorization"].startswith("Bearer ") and status["body"] is None


def test_http_shell_request_parsing_without_a_socket() -> None:
    """REQ-IOT: HTTP 껍데기의 요청 해석(대상·머리글·본문 길이)과 응답 머리글을 소켓 없이 본다."""
    server = new_server(Clock())
    body = json.dumps({"사번": LOGIN_ID, "비밀번호": TEST_SECRET, "디바이스ID": DEVICE_ID}).encode()
    reply, headers = answer(server, "POST", PATH_LOGIN, [("Content-Type", "x")], body)
    assert reply.status == 200
    assert dict(headers) == {
        "Content-Type": "application/json; charset=utf-8",
        "Content-Length": str(len(reply.body)),
        "Connection": "close",
    }
    token = parse_json(reply.body)["데이터"]["AccessToken"]
    # 머리글 이름의 대소문자를 가리지 않고, 쿼리의 한글(퍼센트 인코딩)을 푼다
    target = PATH_HISTORY + "?%EB%9D%BC%EC%9D%B8=" + "%EC%A1%B0%EA%B4%801%ED%98%B8" + "&최대=2"
    reply, _ = answer(server, "GET", target, [("AUTHORIZATION", f"Bearer {token}")], None)
    assert reply.status == 200
    assert server.history_queries[-1] == {"라인": LINE_1, "최대": "2"}
    # 실패 경로: 토큰이 없으면 401, 없는 경로는 404
    assert answer(server, "GET", PATH_STATUS, [], None)[0].status == 401
    assert answer(server, "GET", "/nowhere?x=1", [], None)[0].status == 404
    # 본문 길이: 없거나 틀리거나 음수면 0, 상한을 넘지 않는다
    assert [body_length(v) for v in (None, "", "abc", "-5", "12")] == [0, 0, 0, 0, 12]
    assert body_length(str(MAX_BODY_BYTES * 3)) == MAX_BODY_BYTES


def test_transport_does_not_follow_redirects_and_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """REQ-IOT 실패 경로: 리다이렉트를 따라가지 않고, 연결 실패·시간 초과·깨진 응답·너무 큰 응답은
    SourceUnavailable(고정 문구)이다. 연결은 소켓 없는 가짜다."""
    net = FakeNet().install(monkeypatch)
    port = FAKE_PORT
    transport = HttpTransport(parse_base_url(f"https://testserver:{port}/base/"))
    source = LineStatusSource(
        transport,
        login_id=LOGIN_ID,
        password=TEST_SECRET,
        device_id=DEVICE_ID,
        time_zone=TIME_ZONE,
    )
    # 3xx는 그대로 돌려주고(다시 요청하지 않는다) 원본은 정상이 아니라고 본다
    net.canned = (302, b"")
    assert transport.send("GET", "/health").status == 302
    assert source.health() is False
    assert [call["target"] for call in net.calls] == ["/base/health", "/base/health"]
    # https 주소는 인증서를 검증하는 연결로 간다
    assert net.calls[0]["scheme"] == "https" and net.calls[0]["context"] is not None
    assert (net.calls[0]["host"], net.calls[0]["port"]) == ("testserver", port)
    assert net.calls[0]["context"].verify_mode == ssl.CERT_REQUIRED
    assert net.calls[0]["context"].check_hostname is True
    # 쿼리는 퍼센트 인코딩해서 보낸다
    transport.send("GET", "/q", query={"라인": LINE_1})
    assert net.calls[-1]["target"] == "/base/q?%EB%9D%BC%EC%9D%B8=%EC%A1%B0%EA%B4%801%ED%98%B8"
    # 연결 실패·읽기 시간 초과·깨진 응답 줄: 고정 문구만(주소 없음), 연결은 닫는다
    for failure in ("connect", "timeout", "protocol"):
        net.fail = failure
        with pytest.raises(SourceUnavailable) as error:
            transport.send("GET", "/health")
        assert str(error.value) == ext_status.UNREACHABLE
        assert_clean(str(error.value) + repr(error.value), "testserver", str(port))
        assert error.value.__cause__ is None and error.value.__suppress_context__ is True
        assert net.calls[-1]["closed"] is True
    net.fail = None
    # 응답이 상한보다 크면 버린다(상한 + 1바이트까지만 읽는다)
    monkeypatch.setattr(ext_status, "MAX_RESPONSE_BYTES", 4)
    net.canned = (200, b"12345")
    with pytest.raises(SourceUnavailable) as error:
        transport.send("GET", "/big")
    assert str(error.value) == ext_status.BROKEN_REPLY and net.calls[-1]["read_amount"] == 5
    net.canned = (200, b"1234")
    assert transport.send("GET", "/big").body == b"1234"
    # 깨진 본문(JSON이 아님)은 원본이 SourceUnavailable로 바꾼다
    net.canned = (200, b"<ht")
    with pytest.raises(SourceUnavailable):
        source.login()
