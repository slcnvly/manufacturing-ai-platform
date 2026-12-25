"""펀칭 라인 상태 서버 흉내(이 회사 전용, REQ-IOT): 연동 안내서와 같은 모양으로 답한다.

값은 모두 지은 것이다.

  python -m simulator.onetouch.status_server seed [--minutes 60]
      가상 데이터 환경의 DB에 흉내 자료를 넣는다: 지어낸 비트표 → 공통 수집기 한 바퀴(프로세스 안의
      흉내 서버에서 최근 N분). 여러 번 돌려도 같은 스냅샷은 한 번만 들어간다.
  python -m simulator.onetouch.status_server serve [--port 0]
      같은 흉내 서버를 127.0.0.1에만 묶은 HTTP로 띄운다(전송 부분까지 확인할 때).

- 실제 서버와 같은 것: 경로, 응답 봉투, 필드 이름, 오류 코드, 한 계정 한 접속(새 로그인이 앞의
  토큰을 끊는다), 토큰 유효시간 8시간, 원본 10일 보관, 이력의 `이후`·`최대`(기본 500, 상한 5000)·
  `시작`·`종료`(기본 최근 1시간), 수집이 끊긴 라인의 `수집지연`.
- 다른 것: 스냅샷은 1초가 아니라 5초마다 하나다(스냅샷ID는 틱마다 1씩 는다). 저장하지 않고 시각에서
  바로 계산한다(같은 시각이면 언제나 같은 값). 라인 이름·작업 번호·파일 이름·비트의 뜻은 지어낸
  것이다. 생성기 자료의 번호는 V로 시작한다(내부 표식). 이름에 "가상"을 쓰지 않는다.
- 안내서에 없어 지은 것 [가정]: /health의 본문, 400(라인·기간 밖의 잘못된 인자)의 오류 코드
  `VAL-000`, 권한 없는 계정의 403 본문, 수집이 끊긴 동안에는 이력에 스냅샷이 없다는 것, `이후`를
  주면 기간의 기본값(최근 1시간)을 적용하지 않는다는 것.
- 흉내 서버에 붙는 원본(SimulatedLineStatusSource)은 실제 원본의 변환 코드를 그대로 쓰고
  is_simulated만 True다. 공통 수집기는 이 원본을 가상 데이터 환경에서만 돌린다.
"""

import argparse
import json
import secrets
import sys
import tempfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.companies.onetouch import status_bits
from app.companies.onetouch.ext_status import (
    PATH_HEALTH,
    PATH_HISTORY,
    PATH_LOGIN,
    PATH_LOGOUT,
    PATH_STATUS,
    BaseAddress,
    HttpTransport,
    LineStatusSource,
    Reply,
    Transport,
)
from app.config import Settings
from app.iot.ext_status.source import SourceConfigError, read_password

COMPANY = "onetouch"

# ---- 흉내 서버의 규칙(안내서와 같은 값)
TICK_SECONDS = 5
TOKEN_HOURS = 8
RETENTION_DAYS = 10
DEFAULT_LIMIT = 500
MAX_LIMIT = 5000
DEFAULT_WINDOW = timedelta(hours=1)
STALE_AFTER_SECONDS = 30
# 틱 0의 시각(서버 현지 시각). 스냅샷ID = 라인의 첫 번호 + 틱
EPOCH = datetime(2026, 1, 1)
BITS_EFFECTIVE_FROM = date(2026, 1, 1)
BITS_FILE = Path(__file__).with_name("status_bits.csv")
# seed가 기본으로 받는 범위(분): 흐름 세 바퀴. 어느 라인이든 알람 구간이 한 번은 들어 있다.
SEED_MINUTES = 60

# ---- 지어낸 계정(설정에 계정이 없을 때 흉내 서버와 흉내 원본이 함께 쓴다. 비밀값이 아니다)
SIM_LOGIN_ID = "sim-reader"
SIM_PASSWORD = "sim-only-password"
SIM_DEVICE_ID = "SIM-COLLECTOR"
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")
ONLY_LOOPBACK = "sim+http 주소는 이 컴퓨터 안(127.0.0.1)만 쓸 수 있습니다."

# ---- 한 바퀴(틱 240개)의 흐름: 대기 → 운전 → 일시정지 → 운전 → 알람 → 운전
CYCLE = 240
IDLE_END = 24
HOLD = range(120, 132)
ALARM = range(180, 192)
SECOND_ALARM = range(183, 189)
# 수집이 끊기는 구간(끊기는 라인만). 이 동안 이력에 스냅샷이 없고 지금 상태는 수집지연이 된다.
GAP = range(200, 216)
LINE_OFFSET = 60
TICKS_PER_PRODUCT = 6
# 지어낸 비트(status_bits.csv와 같다)
BIT_RUN = 0x0008  # M000 비트 3
BIT_HOLD = 0x0020  # M000 비트 5
BIT_ALARM = 0x0004  # M001 비트 2
BIT_SECOND_ALARM = 0x0020  # M002 비트 5
BIT_READY = 0x0002  # M003 비트 1
LENGTHS = (Decimal("2400.00"), Decimal("3150.50"), Decimal("4200.00"))

# mark()에서 "이 키를 응답에서 뺀다"는 뜻으로 쓰는 값
MISSING: Any = object()


@dataclass(frozen=True)
class SimLine:
    line_id: int
    code: str
    name: str
    # 지은 규격(파일 이름에 쓴다)
    spec: str
    first_snapshot_id: int
    # 주기적으로 수집이 끊기는 라인인가
    has_gap: bool = False
    # 수집을 멈춰 둔 라인인가(지금 상태에만 수집지연으로 나오고 이력이 없다)
    collecting: bool = True
    # 값을 받은 적이 있는 라인인가. 아니면 지금 상태의 수집시각·스냅샷ID가 비어 있고 이력이 없다
    received: bool = True


LINES: tuple[SimLine, ...] = (
    SimLine(1, "조관1호", "조관 1호기", "SQ-80x80x3.0", 1_000_000_000),
    SimLine(2, "C형강1호", "C형강 1호기", "C-120x60x2.8", 2_000_000_000),
    SimLine(3, "C형강2호", "C형강 2호기", "C-120x60x3.0", 3_000_000_000),
    SimLine(4, "C형강3호", "C형강 3호기", "C-120x60x2.6", 4_000_000_000, has_gap=True),
    # 값을 받은 적이 없고 비트표에도 없는 라인(실제 서버에 이런 라인이 있다)
    SimLine(5, "조관2호", "조관 2호기", "SQ-100x100x3.0", 5_000_000_000, received=False),
    # 우리 프로필에 없는 라인(수집 정지). 수집기는 이 라인을 건너뛴다.
    SimLine(9, "LN-STOP", "수집 정지 라인", "SQ-80x80x3.0", 9_000_000_000, collecting=False),
)


@dataclass
class Account:
    password: str
    # 바깥에서 로그인할 수 있는 "연동 조회" 계정인가(아니면 로그인이 403 · AUTH-006)
    external: bool = True
    # 조회 권한이 있는가(없으면 조회가 403)
    permitted: bool = True


@dataclass
class _Injected:
    status: int
    body: bytes
    path: str | None


@dataclass
class _Mark:
    top: dict[str, Any] = field(default_factory=dict)
    item: dict[str, Any] = field(default_factory=dict)


def _json(value: Any) -> Any:
    if isinstance(value, Decimal):
        # 전송 형식(JSON 숫자)으로만 바꾼다. 받는 쪽은 Decimal로 읽는다.
        return float(value)
    raise TypeError(type(value).__name__)


def _run_ticks(phase: int) -> int:
    """이 바퀴에서 phase까지 운전한 틱 수."""
    if phase < IDLE_END:
        return 0
    ticks = phase - IDLE_END + 1
    for pause in (HOLD, ALARM):
        ticks -= max(0, min(phase + 1, pause.stop) - pause.start)
    return ticks


class StatusServer:
    """프로세스 안의 흉내 서버. handle()이 요청 하나에 (상태 코드, 본문)으로 답한다."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime],
        accounts: Mapping[str, Account],
        time_zone: str = "Asia/Seoul",
        tick_seconds: int = TICK_SECONDS,
        lines: Sequence[SimLine] = LINES,
    ) -> None:
        self._clock = clock
        self.accounts = dict(accounts)
        self._zone = ZoneInfo(time_zone)
        self._tick = timedelta(seconds=tick_seconds)
        self.lines = tuple(lines)
        # 토큰 → (계정, 만료 시각)
        self._tokens: dict[str, tuple[str, datetime]] = {}
        self._marks: dict[tuple[str, int], _Mark] = {}
        self._injected: list[_Injected] = []
        # 받은 요청(메서드와 경로만). 테스트가 횟수를 센다.
        self.requests: list[str] = []
        # 받은 이력 요청의 쿼리(테스트가 `이후`·`시작`·`최대`를 본다)
        self.history_queries: list[dict[str, str]] = []

    # ---- 시각과 틱

    def now(self) -> datetime:
        """서버의 현지 시각(시간대 표시 없음)."""
        return self._clock().astimezone(self._zone).replace(tzinfo=None)

    def tick_time(self, tick: int) -> datetime:
        return EPOCH + tick * self._tick

    def tick_at(self, local: datetime) -> int:
        """그 시각까지 만들어진 마지막 틱."""
        return (local - EPOCH) // self._tick

    def line(self, code: str) -> SimLine:
        return next(line for line in self.lines if line.code == code)

    def snapshot_id(self, line_code: str, tick: int) -> int:
        return self.line(line_code).first_snapshot_id + tick

    # ---- 테스트가 쓰는 조작

    def mark(
        self,
        line_code: str,
        ticks: Iterable[int],
        *,
        top: Mapping[str, Any] | None = None,
        item: Mapping[str, Any] | None = None,
    ) -> None:
        """그 틱의 스냅샷에서 일부 값을 바꾼다(top = 스냅샷의 키, item = 항목 첫 줄의 키).

        값이 MISSING이면 그 키를 응답에서 뺀다.
        """
        for tick in ticks:
            mark = self._marks.setdefault((line_code, tick), _Mark())
            mark.top.update(top or {})
            mark.item.update(item or {})

    def inject(
        self, status: int, body: bytes = b"", *, times: int = 1, path: str | None = None
    ) -> None:
        """다음 요청 times개(path를 주면 그 경로의 요청만)에 이 응답을 그대로 돌려준다."""
        self._injected.extend(_Injected(status, body, path) for _ in range(times))

    def login_elsewhere(self, login_id: str) -> None:
        """다른 곳에서 같은 계정으로 로그인했다(앞의 토큰이 끊긴다)."""
        self._issue(login_id)

    def expire_tokens(self) -> None:
        self._tokens = {token: (who, EPOCH) for token, (who, _) in self._tokens.items()}

    # ---- 스냅샷 만들기

    def _phase(self, line: SimLine, tick: int) -> tuple[int, int]:
        shifted = tick + self.lines.index(line) * LINE_OFFSET
        return shifted // CYCLE, shifted % CYCLE

    def _collected(self, line: SimLine, tick: int) -> bool:
        if tick < 0 or not line.collecting:
            return False
        return not (line.has_gap and self._phase(line, tick)[1] in GAP)

    def _snapshot(self, line: SimLine, tick: int) -> dict[str, Any]:
        cycle, phase = self._phase(line, tick)
        m000, m001, m002 = 0, 0, 0
        alarm_code: str | None = None
        if phase < IDLE_END:
            state = "IDLE"
        elif phase in HOLD:
            state, m000 = "HOLD", BIT_HOLD
        elif phase in ALARM:
            state, m001, alarm_code = "ALARM", BIT_ALARM, "M001-2"
            if cycle % 2 and phase in SECOND_ALARM:
                m002, alarm_code = BIT_SECOND_ALARM, "M002-5"
        else:
            state, m000 = "RUN", BIT_RUN
        words = (m000, m001, m002, BIT_READY)
        status_word = sum(word << (16 * index) for index, word in enumerate(words))
        length = LENGTHS[cycle % len(LENGTHS)]
        file_name = f"{line.spec}_{int(length)}.csv"
        made = _run_ticks(phase) // TICKS_PER_PRODUCT
        running = state == "RUN"
        speed = (
            Decimal(385 + (tick * 7 + line.line_id * 3) % 40) / 10 if running else Decimal("0.0")
        )
        encoder = (tick * 97 + line.line_id) % 65536
        started = self.tick_time(tick - phase + IDLE_END)
        item: dict[str, Any] = {
            "행번호": 0,
            "File_No": str(100 + cycle % 50),
            "파일명": file_name,
            "제품길이_mm": length,
            "제품수량": made,
            "전송상태": "0",
            "생산속도_mpm": speed,
            "생산속도_원문": speed,
            "컷팅추가_포인트": 0,
            "라인엔코더_스케일": 1000,
            "카운터번호": cycle % 1000,
            "작업지시서번호": f"VWO-{line.line_id}{cycle:06d}",
            "생산시작시간": started.strftime("%Y-%m-%d %H:%M:%S") if phase >= IDLE_END else None,
            "생산종료시간": None,
            "코일코드": f"VCOIL-{line.line_id}{cycle // 3:05d}",
            "상태워드": status_word,
            "상태워드_HEX": f"{status_word:016X}",
            "M000_HEX": f"{m000:04X}",
            "M001_HEX": f"{m001:04X}",
            "M002_HEX": f"{m002:04X}",
            "M003_HEX": f"{BIT_READY:04X}",
            "IsChecked": True,
            "FullPath": f"D:\\punch\\{file_name}",
            "StartPiont": 0,
            "P1펀치수량": made * 4,
            "P2펀치수량": made * 2,
            "P3펀치수량": 0,
            "총_홀_수량": made * 6,
            "마스타_엔코더_HEX": f"{encoder:08X}",
            "마스타_엔코더": encoder,
        }
        snapshot: dict[str, Any] = {
            "생산라인ID": line.line_id,
            "라인코드": line.code,
            "라인명": line.name,
            "스냅샷ID": line.first_snapshot_id + tick,
            "수집시각": self.tick_time(tick).strftime("%Y-%m-%dT%H:%M:%S") + ".0",
            "경과_초": Decimal("0.8"),
            "수집지연": False,
            "라인상태코드": state,
            "마지막알람코드": alarm_code,
            "항목": [item],
        }
        mark = self._marks.get((line.code, tick))
        if mark is not None:
            for target, changes in ((snapshot, mark.top), (item, mark.item)):
                for key, value in changes.items():
                    if value is MISSING:
                        target.pop(key, None)
                    else:
                        target[key] = value
        return snapshot

    def _latest(self, line: SimLine, now: datetime) -> dict[str, Any]:
        """지금 상태: 마지막으로 수집된 스냅샷. 30초 넘게 지났으면 수집지연이다."""
        if not line.received:
            # [가정] 수집시각이 비어 있다는 것만 확인됐다. 나머지 칸도 비어 있다고 본다.
            return {
                "생산라인ID": line.line_id,
                "라인코드": line.code,
                "라인명": line.name,
                "스냅샷ID": None,
                "수집시각": None,
                "경과_초": None,
                "수집지연": True,
                "라인상태코드": None,
                "마지막알람코드": None,
                "항목": [],
            }
        tick = self.tick_at(now)
        if not line.collecting:
            # 수집을 멈춘 라인: 아주 오래된 값 하나만 있다
            tick = 0
        else:
            while tick > 0 and not self._collected(line, tick):
                tick -= 1
        snapshot = self._snapshot(line, max(tick, 0))
        mark = self._marks.get((line.code, tick))
        age = Decimal(int((now - self.tick_time(max(tick, 0))).total_seconds() * 10)) / 10
        if mark is None or "경과_초" not in mark.top:
            snapshot["경과_초"] = age
        if mark is None or "수집지연" not in mark.top:
            snapshot["수집지연"] = age > STALE_AFTER_SECONDS
        return snapshot

    # ---- 응답

    def _reply(
        self, status: int, data: Any = None, code: str | None = None, message: str = ""
    ) -> Reply:
        envelope = {
            "성공": status == 200,
            "데이터": data,
            "오류": None if status == 200 else {"코드": code, "메시지": message},
            "응답시각": self.now().isoformat(timespec="seconds"),
        }
        return Reply(
            status, json.dumps(envelope, ensure_ascii=False, default=_json).encode("utf-8")
        )

    def _issue(self, login_id: str) -> tuple[str, datetime]:
        # 한 계정 한 접속: 그 계정의 앞 토큰을 모두 끊는다
        self._tokens = {t: v for t, v in self._tokens.items() if v[0] != login_id}
        token = secrets.token_urlsafe(24)
        expires = self.now() + timedelta(hours=TOKEN_HOURS)
        self._tokens[token] = (login_id, expires)
        return token, expires

    def _login(self, body: bytes | None) -> Reply:
        try:
            sent = json.loads((body or b"").decode("utf-8"))
        except ValueError:
            sent = None
        login_id = sent.get("사번") if isinstance(sent, dict) else None
        if not isinstance(login_id, str) or not login_id:
            return self._reply(400, code="VAL-000", message="사번이 비어 있습니다.")
        account = self.accounts.get(login_id)
        if account is None or sent.get("비밀번호") != account.password:
            return self._reply(401, code="AUTH-002", message="사번 또는 비밀번호가 맞지 않습니다.")
        if not account.external:
            return self._reply(403, code="AUTH-006", message="바깥에서 쓸 수 없는 계정입니다.")
        token, expires = self._issue(login_id)
        return self._reply(
            200,
            {
                "AccessToken": token,
                "Access만료시각": expires.isoformat(timespec="seconds"),
                "작업자정보": {"사번": login_id, "권한": "R", "허용권한": ["외부연동조회"]},
            },
        )

    def _session(self, headers: Mapping[str, str]) -> tuple[str, str] | None:
        """(토큰, 계정). 토큰이 없거나 끊겼거나 만료됐으면 None."""
        scheme, _, token = headers.get("authorization", "").partition(" ")
        found = self._tokens.get(token) if scheme == "Bearer" else None
        if found is None or found[1] <= self.now():
            return None
        return token, found[0]

    def _find_line(self, wanted: str) -> SimLine | None:
        return next((line for line in self.lines if wanted in (line.code, str(line.line_id))), None)

    def _status(self, query: Mapping[str, str]) -> Reply:
        now = self.now()
        wanted = query.get("라인", "").strip()
        if not wanted:
            return self._reply(200, [self._latest(line, now) for line in self.lines])
        line = self._find_line(wanted)
        if line is None:
            return self._reply(404, code="NF-PL-001", message="라인을 찾을 수 없습니다.")
        return self._reply(200, [self._latest(line, now)])

    def _history(self, query: Mapping[str, str]) -> Reply:
        self.history_queries.append(dict(query))
        wanted = query.get("라인", "").strip()
        if not wanted:
            return self._reply(400, code="VAL-PL-001", message="라인을 지정해 주세요.")
        line = self._find_line(wanted)
        if line is None:
            return self._reply(404, code="NF-PL-001", message="라인을 찾을 수 없습니다.")
        now = self.now()
        try:
            limit = int(query.get("최대", DEFAULT_LIMIT))
            after = int(query["이후"]) if "이후" in query else None
            start = datetime.fromisoformat(query["시작"]) if "시작" in query else None
            end = datetime.fromisoformat(query["종료"]) if "종료" in query else None
        except ValueError:
            return self._reply(400, code="VAL-000", message="인자의 형식이 올바르지 않습니다.")
        if limit < 1 or (start and start.tzinfo) or (end and end.tzinfo):
            return self._reply(400, code="VAL-000", message="인자의 형식이 올바르지 않습니다.")
        if start is not None and end is not None and start > end:
            return self._reply(400, code="VAL-PL-002", message="시작이 종료보다 늦습니다.")
        # 보관 기간(10일)보다 오래된 것은 없다
        first = -((EPOCH - (now - timedelta(days=RETENTION_DAYS))) // self._tick)
        last = self.tick_at(now)
        if after is not None:
            first = max(first, after - line.first_snapshot_id + 1)
        elif start is None:
            start = (end or now) - DEFAULT_WINDOW
        if start is not None:
            first = max(first, -((EPOCH - start) // self._tick))
        if end is not None:
            last = min(last, self.tick_at(end))
        found: list[dict[str, Any]] = []
        if line.collecting and line.received:
            for tick in range(max(first, 0), last + 1):
                if self._collected(line, tick):
                    found.append(self._snapshot(line, tick))
                    if len(found) >= min(limit, MAX_LIMIT):
                        break
        return self._reply(200, found)

    def handle(
        self,
        method: str,
        path: str,
        query: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
    ) -> Reply:
        """요청 하나에 답한다. headers의 키는 소문자로 준다."""
        self.requests.append(f"{method} {path}")
        for index, injected in enumerate(self._injected):
            if injected.path in (None, path):
                del self._injected[index]
                return Reply(injected.status, injected.body)
        query = query or {}
        headers = headers or {}
        if (method, path) == ("GET", PATH_HEALTH):
            return self._reply(200, {"상태": "정상"})
        if (method, path) == ("POST", PATH_LOGIN):
            return self._login(body)
        if (method, path) not in (
            ("POST", PATH_LOGOUT),
            ("GET", PATH_STATUS),
            ("GET", PATH_HISTORY),
        ):
            # 허용되지 않은 경로는 봉투가 아니다(오류 코드가 없다)
            blocked = {"성공": False, "메시지": "바깥에서는 현재상태 연동 기능만 쓸 수 있습니다."}
            return Reply(404, json.dumps(blocked, ensure_ascii=False).encode("utf-8"))
        session = self._session(headers)
        if session is None:
            return self._reply(401, code="AUTH-005", message="토큰이 없거나 만료됐습니다.")
        token, login_id = session
        if path == PATH_LOGOUT:
            del self._tokens[token]
            return self._reply(200, None)
        if not self.accounts[login_id].permitted:
            return self._reply(403, code=None, message="조회 권한이 없습니다.")
        return self._status(query) if path == PATH_STATUS else self._history(query)


# ---------------------------------------------------------------- 흉내 서버에 붙는 원본


class InProcessTransport:
    """HTTP 대신 프로세스 안의 흉내 서버를 바로 부른다(요청·응답의 본문은 같은 바이트다)."""

    def __init__(self, server: StatusServer) -> None:
        self.server = server

    def send(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, str] | None = None,
        body: bytes | None = None,
        token: str | None = None,
    ) -> Reply:
        headers = {} if token is None else {"authorization": f"Bearer {token}"}
        return self.server.handle(method, path, query, headers, body)


class SimulatedLineStatusSource(LineStatusSource):
    """흉내 서버에 붙는 원본. 변환은 실제 원본과 같고, 가상 데이터 환경에서만 수집된다."""

    is_simulated: bool = True


def _account(settings: Settings) -> tuple[str, str, str]:
    """(계정, 비밀번호, 기기 이름). 설정에 없으면 지어낸 값."""
    return (
        settings.ext_status_login_id or SIM_LOGIN_ID,
        read_password(settings) or SIM_PASSWORD,
        settings.ext_status_device_id or SIM_DEVICE_ID,
    )


def new_server(settings: Settings, clock: Callable[[], datetime] | None = None) -> StatusServer:
    """설정의 계정(없으면 지어낸 계정) 하나만 받는 흉내 서버."""
    login_id, password, _ = _account(settings)
    return StatusServer(
        clock=clock or (lambda: datetime.now(UTC)),
        accounts={login_id: Account(password)},
        time_zone=settings.ext_status_time_zone,
    )


def simulated_source(settings: Settings, transport: Transport) -> SimulatedLineStatusSource:
    login_id, password, device_id = _account(settings)
    return SimulatedLineStatusSource(
        transport,
        login_id=login_id,
        password=password,
        device_id=device_id,
        time_zone=settings.ext_status_time_zone,
    )


def build_simulated_source(settings: Settings, address: BaseAddress) -> SimulatedLineStatusSource:
    """회사 원본 모듈이 sim 주소일 때 부른다.

    `sim://` = 프로세스 안의 흉내 서버, `sim+http://` = 이 컴퓨터(127.0.0.1)에 띄운 HTTP 껍데기.
    """
    if address.scheme == "sim":
        return simulated_source(settings, InProcessTransport(new_server(settings)))
    if address.host not in LOOPBACK_HOSTS:
        raise SourceConfigError(ONLY_LOOPBACK)
    plain = BaseAddress("http", address.host, address.port, address.prefix)
    return simulated_source(settings, HttpTransport(plain))


# ---------------------------------------------------------------- HTTP 껍데기(127.0.0.1에만)


class _HttpServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, status_server: StatusServer) -> None:
        super().__init__(("127.0.0.1", port), _Handler)
        self.status_server = status_server


MAX_BODY_BYTES = 1024 * 1024


def body_length(value: str | None) -> int:
    """Content-Length 머리글 → 읽을 본문 길이(없거나 틀리면 0, 상한 MAX_BODY_BYTES)."""
    try:
        return max(0, min(int(value or 0), MAX_BODY_BYTES))
    except ValueError:
        return 0


def answer(
    status_server: StatusServer,
    method: str,
    target: str,
    headers: Iterable[tuple[str, str]],
    body: bytes | None,
) -> tuple[Reply, list[tuple[str, str]]]:
    """HTTP 요청 하나(요청 줄의 대상·머리글·본문) → 흉내 서버의 답과 응답 머리글.

    소켓을 쓰지 않는다(HTTP 껍데기와 테스트가 같이 쓴다).
    """
    parts = urlsplit(target)
    query = {key: values[0] for key, values in parse_qs(parts.query).items()}
    lowered = {key.lower(): value for key, value in headers}
    reply = status_server.handle(method, parts.path, query, lowered, body)
    reply_headers = [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Content-Length", str(len(reply.body))),
        ("Connection", "close"),
    ]
    return reply, reply_headers


class _Handler(BaseHTTPRequestHandler):
    """얇은 껍데기: 소켓에서 읽어 answer()에 넘기고 그 답을 쓴다."""

    server: _HttpServer

    def _serve(self) -> None:
        length = body_length(self.headers.get("Content-Length"))
        body = self.rfile.read(length) if length > 0 else None
        reply, reply_headers = answer(
            self.server.status_server, self.command, self.path, self.headers.items(), body
        )
        self.send_response(reply.status)
        for name, value in reply_headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(reply.body)

    # 표준 라이브러리가 정한 이름이다
    do_GET = _serve
    do_POST = _serve

    def log_message(self, format: str, *args: Any) -> None:
        """요청 줄을 찍지 않는다."""


def http_server(status_server: StatusServer, port: int = 0) -> ThreadingHTTPServer:
    """흉내 서버를 127.0.0.1의 HTTP로 감싼다(port 0 = 빈 포트). 돌리는 것은 부르는 쪽이 한다."""
    return _HttpServer(port, status_server)


# ---------------------------------------------------------------- 가상 환경에 흉내 자료 넣기


def bits_csv() -> str:
    """지어낸 비트표를 공통 명령(import-status-bits)의 열 형식으로."""
    return status_bits.convert(BITS_FILE.read_text(encoding="utf-8"), BITS_EFFECTIVE_FROM)[0]


def seed(engine: Engine, settings: Settings, minutes: int, out: TextIO = sys.stdout) -> int:
    """지어낸 비트표를 넣고, 프로세스 안의 흉내 서버에서 최근 minutes분을 공통 수집기로 받는다.

    가상 데이터 환경에서만 한다. 수집기가 돌고 있으면(같은 DB의 잠금) 하지 않는다.
    돌려주는 값: 종료 코드(0 = 넣음, 1 = 수집 실패, 2 = 할 수 없는 환경).
    """
    from app.cli import import_status_bits
    from app.company import profile_for
    from app.data_environment import DataEnvironmentMismatch, check_or_claim
    from app.iot.ext_status.collector import COLLECTOR_LOCK_KEY, CollectorState, run_once

    if settings.company != COMPANY or settings.data_kind != "synthetic":
        print("이 회사의 가상 데이터 환경(DATA_KIND=synthetic)에서만 실행합니다.", file=sys.stderr)
        return 2
    try:
        check_or_claim(engine, settings.company, settings.data_kind)
    except DataEnvironmentMismatch as exc:
        print(str(exc), file=sys.stderr)
        return 2
    source = simulated_source(settings, InProcessTransport(new_server(settings)))
    round_settings = settings.model_copy(update={"ext_status_first_window_minutes": minutes})
    with engine.connect() as lock:
        locked = lock.scalar(select(func.pg_try_advisory_lock(COLLECTOR_LOCK_KEY)))
        lock.commit()
        if not locked:
            print("이 DB에서 수집기가 돌고 있어 넣지 않았습니다.", file=sys.stderr)
            return 2
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "bits.csv"
                path.write_text(bits_csv(), encoding="utf-8")
                with Session(engine) as db:
                    bit_rows = import_status_bits(db, str(path))
            result = run_once(
                engine,
                source,
                round_settings,
                profile_for(settings),
                datetime.now(UTC),
                CollectorState(),
            )
            source.logout()
        finally:
            lock.execute(select(func.pg_advisory_unlock(COLLECTOR_LOCK_KEY)))
            lock.commit()
    print(
        f"라인 상태 흉내 자료: 비트표 {bit_rows}줄, 스냅샷 {result.snapshots}건, "
        f"상태 행 {result.states}건, 결과 {result.outcome}",
        file=out,
    )
    return 0 if result.outcome == "ok" and not result.line_errors else 1


def main(argv: Sequence[str] | None = None) -> int:
    from app.config import get_settings
    from app.db import get_engine

    parser = argparse.ArgumentParser(prog="python -m simulator.onetouch.status_server")
    sub = parser.add_subparsers(dest="command", required=True)
    seed_parser = sub.add_parser("seed", help="가상 데이터 환경에 흉내 자료를 넣는다")
    seed_parser.add_argument("--minutes", type=int, default=SEED_MINUTES)
    serve_parser = sub.add_parser("serve", help="흉내 서버를 127.0.0.1의 HTTP로 띄운다")
    serve_parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args(argv)
    settings = get_settings()
    if args.command == "seed":
        if args.minutes < 1:
            parser.error("--minutes는 1 이상이어야 합니다.")
        return seed(get_engine(), settings, args.minutes)
    if settings.data_kind != "synthetic":
        print("가상 데이터 환경(DATA_KIND=synthetic)에서만 실행합니다.", file=sys.stderr)
        return 2
    server = http_server(new_server(settings), args.port)
    print(f"흉내 상태 서버: 127.0.0.1:{server.server_address[1]} (Ctrl+C로 끝냄)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
