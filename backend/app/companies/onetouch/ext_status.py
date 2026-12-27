"""펀칭 라인 상태 원본(REQ-IOT, DSH-03, PRC-02): 회사 서버의 HTTP API → 공통 Snapshot.

공통 틀(app/iot/ext_status/source.py)의 약속을 따른다: build_source, DISPLAY_FIELDS.
설계와 결정은 docs/onetouch/mes-integration-design.md. 요청·응답의 필드 이름과 오류 코드는 회사가
보낸 연동 안내서(저장소 밖)의 것이고, 코드가 그대로 써야 하는 약속이라 여기에만 적는다.

- 접속 주소·계정·비밀번호·기기 이름은 설정(EXT_STATUS_*)에서만 온다. 이 파일에는 값이 없다.
- 토큰과 비밀번호는 원본 객체의 메모리에만 둔다. 예외에는 고정 문구만 담는다
  (응답 본문·주소·계정·토큰을 넣지 않는다). 로그에는 건수만 남긴다.
- 실제 서버 원본(LineStatusSource)은 is_simulated = False다. 흉내 서버에 붙는 원본은
  simulator/onetouch/status_server.py에 있고(is_simulated = True) 이 파일의 변환 코드를 그대로
  쓴다(전송 부분만 다르다). 어느 쪽을 만들지는 주소의 스킴으로만 정한다: `sim://`·`sim+http://`
  일 때만 흉내 원본이다(설정을 따로 두지 않는다. 공통 수집기가 종류와 데이터 환경을 맞춰 본다).

[가정] 이력은 안내서의 권장대로 처음에는 `라인`+`시작`, 그 뒤는 `라인`+`이후`로만 부른다.
[가정] 로그인 요청이 400·401·403이면 모두 "로그인을 받지 않았다"로 보고 반복하지 않는다.
[가정] 이력의 400·404는 오류 코드가 있으면 그 라인만 건너뛰고, 오류 코드가 없으면(허용되지 않은
       경로의 응답 모양) 서버에 닿지 못한 것으로 본다. 지금 상태 조회의 400·404도 같다.
[가정] 작업 시작·종료 시각은 ISO 8601로 읽을 수 있을 때만 쓴다(설비가 보낸 형식 그대로 온다).
[가정] 경과 초는 소수점 아래를 버린 정수로 둔다(원본 표의 열이 정수다. 계산에 쓰지 않는다).
[가정] `수집지연`이 없거나 참·거짓이 아니면 수집지연으로 본다(지금 상태로 쓰지 않는 쪽).
"""

import http.client
import json
import logging
import re
import ssl
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

from app.config import Settings
from app.iot.ext_status.source import (
    AuthExpired,
    AuthRejected,
    CurrentLine,
    LineRejected,
    Snapshot,
    SourceConfigError,
    SourceUnavailable,
    StatusSource,
    read_password,
    to_utc,
)

logger = logging.getLogger(__name__)

# ---- 안내서의 경로(코드가 그대로 써야 하는 약속)
PATH_LOGIN = "/api/v1/auth/login"
PATH_LOGOUT = "/api/v1/auth/logout"
PATH_STATUS = "/api/v1/punch-link/status"
PATH_HISTORY = "/api/v1/punch-link/status/history"
PATH_HEALTH = "/health"

# ---- 변환이 읽는 필드 이름. 테스트가 흉내 서버의 응답과 맞춰 본다.
# 스냅샷(라인 하나의 한 순간)
SNAPSHOT_KEYS = frozenset(
    {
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
)
ROW_NO = "행번호"
WORD_NAMES = ("M000", "M001", "M002", "M003")
# 신호 이름(영문 소문자·숫자·_) → 항목 줄의 키
SIGNAL_FIELDS: tuple[tuple[str, str], ...] = (
    ("speed_mpm", "생산속도_mpm"),
    ("length_mm", "제품길이_mm"),
    ("punch1_count", "P1펀치수량"),
    ("punch2_count", "P2펀치수량"),
    ("punch3_count", "P3펀치수량"),
    ("hole_count", "총_홀_수량"),
    ("master_encoder", "마스타_엔코더"),
)
# 신호 이름 → 화면에 보이는 말(회사 프로필의 설비 구성이 쓴다)
SIGNAL_LABELS: Mapping[str, str] = {
    "speed_mpm": "생산 속도(m/min)",
    "length_mm": "제품 길이(mm)",
    "punch1_count": "P1 펀치 수량",
    "punch2_count": "P2 펀치 수량",
    "punch3_count": "P3 펀치 수량",
    "hole_count": "총 홀 수량",
    "master_encoder": "마스터 엔코더",
}
# 항목의 첫 줄에서 읽는 키(위의 신호 + 아래)
ITEM_KEYS = frozenset(
    {
        ROW_NO,
        "파일명",
        "제품수량",
        "작업지시서번호",
        "코일코드",
        "생산시작시간",
        "생산종료시간",
        "상태워드",
        *(f"{name}_HEX" for name in WORD_NAMES),
        *(key for _, key in SIGNAL_FIELDS),
    }
)
# 화면에 쓰는 뜻 → 항목 줄의 키(공통 조회 API가 첫 줄에서 꺼낸다)
DISPLAY_FIELDS: Mapping[str, str] = {
    "file_name": "파일명",
    "length_mm": "제품길이_mm",
    "quantity": "제품수량",
    "speed": "생산속도_mpm",
}

# ---- 시간 제한과 크기 제한 [가정: 안내서의 예제(10초·15초)보다 넉넉하게. 이력 한 번이 5000건이다]
CONNECT_TIMEOUT_SECONDS = 10
READ_TIMEOUT_SECONDS = 30
MAX_RESPONSE_BYTES = 64 * 1024 * 1024

# ---- 값의 범위(우리 표의 열에 들어갈 수 있는 값만 쓴다)
MAX_SNAPSHOT_ID = 2**63 - 1
MAX_STATUS_WORD = 2**64 - 1
MAX_ELAPSED_SECONDS = 2**31 - 1
MAX_PRODUCED_COUNT = 2_000_000_000
MAX_SIGNAL = Decimal("1e12")
_HEX_WORD = re.compile(r"[0-9A-Fa-f]{1,4}")

# ---- 고정 문구(값·주소·응답 본문을 넣지 않는다)
NO_BASE_URL = "EXT_STATUS_BASE_URL이 비어 있습니다."
BAD_BASE_URL = "EXT_STATUS_BASE_URL의 형식이 올바르지 않습니다."
NO_SIMULATOR = "이 배포본에는 흉내 서버(simulator)가 없어 sim 주소를 쓸 수 없습니다."
NO_ACCOUNT = "연동 계정 설정(계정·비밀번호·기기 이름)이 비어 있습니다."
LOGIN_REJECTED = "상태 서버가 로그인을 받지 않았습니다."
NOT_LOGGED_IN = "로그인돼 있지 않습니다."
TOKEN_REJECTED = "상태 서버가 토큰을 받지 않았습니다."
FORBIDDEN = "상태 서버가 이 계정의 조회를 허락하지 않았습니다."
LINE_REJECTED = "상태 서버가 이 라인의 요청을 받지 않았습니다."
UNREACHABLE = "상태 서버에 연결하지 못했습니다."
BAD_STATUS = "상태 서버가 뜻밖의 응답 코드를 돌려주었습니다."
BROKEN_REPLY = "상태 서버의 응답을 읽지 못했습니다."

SIMULATED_SCHEMES = ("sim", "sim+http")


@dataclass(frozen=True)
class Reply:
    """HTTP 응답 하나(상태 코드와 본문)."""

    status: int
    body: bytes


class Transport(Protocol):
    """요청 하나를 보내고 응답을 받는다. 연결하지 못하면 SourceUnavailable(고정 문구)."""

    def send(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, str] | None = None,
        body: bytes | None = None,
        token: str | None = None,
    ) -> Reply: ...


@dataclass(frozen=True)
class BaseAddress:
    """EXT_STATUS_BASE_URL을 나눈 것. repr에 주소가 나오지 않게 한다."""

    scheme: str
    host: str
    port: int | None
    prefix: str

    def __repr__(self) -> str:
        return "<BaseAddress>"


def parse_base_url(value: str) -> BaseAddress:
    """주소를 나눈다. 비었거나 형식이 틀리면 SourceConfigError(값을 담지 않는다)."""
    text = value.strip()
    if not text:
        raise SourceConfigError(NO_BASE_URL)
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        raise SourceConfigError(BAD_BASE_URL) from None
    scheme = parts.scheme.lower()
    if scheme == "sim":
        # 프로세스 안의 흉내 서버(주소가 없다)
        return BaseAddress(scheme, "", None, "")
    if scheme not in ("http", "https", "sim+http") or not parts.hostname:
        raise SourceConfigError(BAD_BASE_URL)
    # 주소에 계정·비밀번호, 물음표 뒤, # 뒤를 넣지 않는다
    if parts.username or parts.password or parts.query or parts.fragment:
        raise SourceConfigError(BAD_BASE_URL)
    return BaseAddress(scheme, parts.hostname, port, parts.path.rstrip("/"))


class HttpTransport:
    """표준 라이브러리 HTTP. 요청마다 새 연결, 연결·읽기 시간 제한, 리다이렉트를 따라가지 않는다.

    (http.client는 리다이렉트를 따라가지 않고 프록시 환경변수도 보지 않는다. 3xx는 응답 코드로
    돌려주고, 부르는 쪽이 "뜻밖의 응답 코드"로 본다.)
    """

    def __init__(self, address: BaseAddress) -> None:
        self._address = address

    def __repr__(self) -> str:
        return "<HttpTransport>"

    def _connection(self) -> http.client.HTTPConnection:
        address = self._address
        if address.scheme == "https":
            return http.client.HTTPSConnection(
                address.host,
                address.port,
                timeout=CONNECT_TIMEOUT_SECONDS,
                context=ssl.create_default_context(),
            )
        return http.client.HTTPConnection(
            address.host, address.port, timeout=CONNECT_TIMEOUT_SECONDS
        )

    def send(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, str] | None = None,
        body: bytes | None = None,
        token: str | None = None,
    ) -> Reply:
        target = self._address.prefix + path
        if query:
            target += "?" + urlencode(query)
        headers = {"Accept": "application/json", "Connection": "close"}
        if body is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        try:
            connection = self._connection()
        except (OSError, ValueError):
            raise SourceUnavailable(UNREACHABLE) from None
        try:
            connection.connect()
            if connection.sock is not None:
                connection.sock.settimeout(READ_TIMEOUT_SECONDS)
            connection.request(method, target, body=body, headers=headers)
            response = connection.getresponse()
            data = response.read(MAX_RESPONSE_BYTES + 1)
            status = response.status
        except (OSError, http.client.HTTPException):
            # 예외 원문에는 주소가 들어 있다. 이어 붙이지 않는다.
            raise SourceUnavailable(UNREACHABLE) from None
        finally:
            connection.close()
        if len(data) > MAX_RESPONSE_BYTES:
            raise SourceUnavailable(BROKEN_REPLY)
        return Reply(status, data)


# ---------------------------------------------------------------- 응답 → Snapshot


def _reject_constant(_name: str) -> Any:
    raise ValueError("NaN·Infinity는 받지 않는다")


def parse_json(body: bytes) -> Any:
    """응답 본문 → 값. 소수는 Decimal로 읽는다(float를 쓰지 않는다). 못 읽으면 ValueError."""
    try:
        return json.loads(
            body.decode("utf-8"), parse_float=Decimal, parse_constant=_reject_constant
        )
    except RecursionError:
        raise ValueError("너무 깊은 응답") from None


def _decimal(value: object) -> Decimal | None:
    """숫자 한 칸. 숫자이거나 숫자로 읽히는 글자만 받는다. 참·거짓, NaN, 무한대는 None."""
    number: Decimal
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, str):
        try:
            number = Decimal(value.strip())
        except InvalidOperation:
            return None
    else:
        return None
    return number if number.is_finite() else None


def _integer(value: object, maximum: int) -> int | None:
    """0 이상 maximum 이하의 정수 한 칸. 소수 부분이 있거나 범위 밖이면 None."""
    number = _decimal(value)
    if number is None or number != number.to_integral_value():
        return None
    if not 0 <= number <= maximum:
        return None
    return int(number)


def _label(value: object) -> str | None:
    """번호·코드 한 칸(글자). 빈 값은 None. 숫자로 온 번호는 글자로 바꾼다."""
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _time(value: object, time_zone: str) -> datetime | None:
    """시각 한 칸 → UTC. ISO 8601로 읽히지 않으면 None. 시간대가 없으면 서버의 시간대로 본다."""
    if not isinstance(value, str):
        return None
    try:
        return to_utc(datetime.fromisoformat(value.strip()), time_zone)
    except (ValueError, OverflowError):
        return None


def _plain(value: Any) -> Any:
    """원본 줄의 값을 JSON으로 저장할 수 있는 값으로. 숫자를 float로 바꾸지 않는다:
    정수는 정수로, 소수는 받은 자릿수 그대로의 글자로 둔다(보관·표시용이고 계산에 쓰지 않는다)."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def _rows(value: object) -> list[dict[str, Any]]:
    """항목 배열 → 줄 목록. 행번호 순으로 놓는다(행번호 0이 첫 줄. 행번호가 없는 줄은 뒤로)."""
    if not isinstance(value, list):
        return []
    rows = [row for row in value if isinstance(row, dict)]

    def order(row: dict[str, Any]) -> tuple[int, int]:
        number = _integer(row.get(ROW_NO), MAX_SNAPSHOT_ID)
        return (1, 0) if number is None else (0, number)

    return sorted(rows, key=order)


def to_snapshot(raw: object, time_zone: str) -> Snapshot | None:
    """응답의 스냅샷 하나 → Snapshot. 스냅샷ID·라인코드·수집시각이 없거나 틀리면 None(건너뛴다).

    그 밖의 칸은 없거나 형식이 틀리면 그 칸만 비운다(스냅샷은 버리지 않는다).
    """
    if not isinstance(raw, dict):
        return None
    line_code = _label(raw.get("라인코드"))
    snapshot_id = _integer(raw.get("스냅샷ID"), MAX_SNAPSHOT_ID)
    collected_at = _time(raw.get("수집시각"), time_zone)
    if line_code is None or snapshot_id is None or collected_at is None:
        return None
    rows = _rows(raw.get("항목"))
    first: dict[str, Any] = rows[0] if rows else {}
    elapsed = _decimal(raw.get("경과_초"))
    words: dict[str, str] = {}
    for name in WORD_NAMES:
        text = first.get(f"{name}_HEX")
        if isinstance(text, str) and _HEX_WORD.fullmatch(text.strip()):
            words[name] = text.strip().upper().zfill(4)
    signals: dict[str, Decimal] = {}
    for key, field in SIGNAL_FIELDS:
        number = _decimal(first.get(field))
        if number is not None and abs(number) <= MAX_SIGNAL:
            signals[key] = number
    state = raw.get("라인상태코드")
    return Snapshot(
        line_code=line_code,
        snapshot_id=snapshot_id,
        collected_at=collected_at,
        elapsed_seconds=(
            int(elapsed) if elapsed is not None and 0 <= elapsed <= MAX_ELAPSED_SECONDS else None
        ),
        stale=raw.get("수집지연") is not False,
        line_state=state.strip() if isinstance(state, str) else "",
        last_alarm_code=_label(raw.get("마지막알람코드")),
        status_word=_integer(first.get("상태워드"), MAX_STATUS_WORD),
        words=words,
        job_no=_label(first.get("작업지시서번호")),
        coil_code=_label(first.get("코일코드")),
        job_started_at=_time(first.get("생산시작시간"), time_zone),
        job_ended_at=_time(first.get("생산종료시간"), time_zone),
        produced_count=_integer(first.get("제품수량"), MAX_PRODUCED_COUNT),
        signals=signals,
        items=[_plain(row) for row in rows],
        line_name=_label(raw.get("라인명")),
    )


def to_current(raw: object, time_zone: str) -> CurrentLine | None:
    """지금 상태 응답의 라인 하나 → CurrentLine. 라인코드가 없을 때만 None(건너뛴다).

    값을 받은 적이 없는 라인은 수집시각(과 스냅샷ID)이 비어 있다(2026-12-25 사용자 확인).
    그 라인도 빼지 않는다. 수집시각의 형식이 틀린 것도 빈 것으로 본다.
    """
    if not isinstance(raw, dict):
        return None
    line_code = _label(raw.get("라인코드"))
    if line_code is None:
        return None
    collected_at = _time(raw.get("수집시각"), time_zone)
    state = raw.get("라인상태코드")
    return CurrentLine(
        line_code=line_code,
        line_state=state.strip() if isinstance(state, str) else "",
        stale=collected_at is None or raw.get("수집지연") is not False,
        collected_at=collected_at,
        item_count=len(_rows(raw.get("항목"))),
        line_name=_label(raw.get("라인명")),
        snapshot_id=_integer(raw.get("스냅샷ID"), MAX_SNAPSHOT_ID),
    )


# ---------------------------------------------------------------- 원본


class LineStatusSource:
    """회사 서버의 라인 상태 원본. 만들 때는 접속하지 않는다."""

    # 실제 서버다(실제 데이터 환경에서만 수집한다). 흉내 서버에 붙는 원본은 이 값만 True로 바꾼
    # 하위 클래스다(simulator/onetouch/status_server.py).
    is_simulated: bool = False

    def __init__(
        self,
        transport: Transport,
        *,
        login_id: str,
        password: str,
        device_id: str,
        time_zone: str,
    ) -> None:
        self._transport = transport
        self._login_id = login_id
        self._password = password
        self._device_id = device_id
        self._time_zone = time_zone
        self._token: str | None = None

    def __repr__(self) -> str:
        # 계정·비밀번호·토큰이 repr로 새지 않게 한다
        return f"<{type(self).__name__}>"

    # ---- 인증

    def login(self) -> None:
        self._token = None
        if not (self._login_id and self._password and self._device_id):
            # 접속하지 않고 끝낸다. 수집기는 멈춘 상태가 되고 화면에 보인다.
            raise AuthRejected(NO_ACCOUNT)
        body = json.dumps(
            {"사번": self._login_id, "비밀번호": self._password, "디바이스ID": self._device_id},
            ensure_ascii=False,
        ).encode("utf-8")
        reply = self._transport.send("POST", PATH_LOGIN, body=body)
        if reply.status in (400, 401, 403):
            raise AuthRejected(LOGIN_REJECTED)
        data = _data(reply)
        token = data.get("AccessToken") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise SourceUnavailable(BROKEN_REPLY)
        self._token = token

    def logout(self) -> None:
        """토큰을 돌려준다. 서버가 무엇이라 답하든 이쪽 토큰은 버린다."""
        token, self._token = self._token, None
        if token is not None:
            self._transport.send("POST", PATH_LOGOUT, token=token)

    def health(self) -> bool:
        return self._transport.send("GET", PATH_HEALTH).status == 200

    # ---- 조회

    def current(self) -> list[CurrentLine]:
        data = self._get(PATH_STATUS, None, per_line=False)
        if not isinstance(data, list):
            raise SourceUnavailable(BROKEN_REPLY)
        lines = [line for raw in data if (line := to_current(raw, self._time_zone)) is not None]
        if len(lines) < len(data):
            logger.warning(
                "라인코드가 없어 건너뛴 지금 상태 %d건(받은 %d건).",
                len(data) - len(lines),
                len(data),
            )
        return lines

    def history(
        self, line_code: str, *, after: int | None, start: datetime | None, limit: int
    ) -> list[Snapshot]:
        query = {"라인": line_code, "최대": str(limit)}
        if after is not None:
            query["이후"] = str(after)
        elif start is not None:
            # 서버의 현지 시각(시간대 표시 없이)으로 보낸다
            local = start.astimezone(ZoneInfo(self._time_zone)).replace(tzinfo=None)
            query["시작"] = local.isoformat(timespec="seconds")
        return self._snapshots(self._get(PATH_HISTORY, query, per_line=True), line_code)

    def _get(self, path: str, query: Mapping[str, str] | None, *, per_line: bool) -> Any:
        if self._token is None:
            raise AuthExpired(NOT_LOGGED_IN)
        reply = self._transport.send("GET", path, query=query, token=self._token)
        if reply.status == 401:
            self._token = None
            raise AuthExpired(TOKEN_REJECTED)
        if reply.status == 403:
            raise AuthRejected(FORBIDDEN)
        if reply.status in (400, 404):
            if per_line and _error_code(reply) is not None:
                raise LineRejected(LINE_REJECTED)
            raise SourceUnavailable(BAD_STATUS)
        return _data(reply)

    def _snapshots(self, data: Any, line_code: str) -> list[Snapshot]:
        if not isinstance(data, list):
            raise SourceUnavailable(BROKEN_REPLY)
        snapshots: list[Snapshot] = []
        for raw in data:
            snapshot = to_snapshot(raw, self._time_zone)
            # 물은 라인의 것이 아닌 스냅샷도 쓰지 않는다
            if snapshot is not None and snapshot.line_code == line_code:
                snapshots.append(snapshot)
        skipped = len(data) - len(snapshots)
        if skipped:
            logger.warning("형식이 맞지 않아 건너뛴 스냅샷 %d건(받은 %d건).", skipped, len(data))
        return snapshots


def _envelope(reply: Reply) -> dict[str, Any] | None:
    try:
        parsed = parse_json(reply.body)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _error_code(reply: Reply) -> str | None:
    """응답 봉투의 오류 코드. 봉투가 아니거나 코드가 없으면 None."""
    envelope = _envelope(reply)
    error = envelope.get("오류") if envelope is not None else None
    code = error.get("코드") if isinstance(error, dict) else None
    return code if isinstance(code, str) and code else None


def _data(reply: Reply) -> Any:
    """성공 응답의 봉투에서 `데이터`를 꺼낸다. 200이 아니거나 봉투가 깨졌으면 SourceUnavailable."""
    if reply.status != 200:
        raise SourceUnavailable(BAD_STATUS)
    envelope = _envelope(reply)
    if envelope is None or envelope.get("성공") is not True or "데이터" not in envelope:
        raise SourceUnavailable(BROKEN_REPLY)
    return envelope["데이터"]


def build_source(settings: Settings) -> StatusSource:
    """상태 원본을 만든다(접속하지 않는다). 주소가 비었거나 틀리면 SourceConfigError."""
    address = parse_base_url(settings.ext_status_base_url)
    if address.scheme in SIMULATED_SCHEMES:
        try:
            from simulator.onetouch import status_server
        except ModuleNotFoundError as exc:
            if not (exc.name or "").startswith("simulator"):
                raise
            raise SourceConfigError(NO_SIMULATOR) from None
        simulated: StatusSource = status_server.build_simulated_source(settings, address)
        return simulated
    return LineStatusSource(
        HttpTransport(address),
        login_id=settings.ext_status_login_id,
        password=read_password(settings),
        device_id=settings.ext_status_device_id,
        time_zone=settings.ext_status_time_zone,
    )
