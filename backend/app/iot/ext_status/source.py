"""상태 원본의 약속(REQ-IOT): 회사 폴더의 모듈이 구현하고 수집기가 쓴다.

회사 모듈(회사 프로필의 ext_status_module)이 내놓는 것:
  build_source(settings) -> StatusSource   원본을 만든다. 만들기만 하고 접속하지 않는다.
  DISPLAY_FIELDS: Mapping[str, str]        (선택) 화면에 쓰는 뜻 → 원본 줄(items)의 키.
                                           뜻: DISPLAY_KEYS. 없는 뜻의 칸은 화면에서 비어 있다.

원본은 바깥 서버의 응답을 아래 Snapshot으로 바꿔 내놓고, 오류는 네 가지 예외로 바꿔 올린다.
예외에는 고정 문구만 담는다(응답 본문·주소·계정·토큰을 넣지 않는다).
토큰과 비밀번호는 원본 객체의 메모리에만 둔다.
"""

import importlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Any, Protocol
from zoneinfo import ZoneInfo

from app.company import profile_for

if TYPE_CHECKING:
    from app.config import Settings

# 화면이 원본 줄(items의 첫 줄)에서 꺼내는 값의 뜻
DISPLAY_KEYS: tuple[str, ...] = ("file_name", "length_mm", "quantity", "speed")
# 비밀번호가 값과 파일 두 군데에 다 있을 때의 고정 문구
PASSWORD_CONFLICT = "EXT_STATUS_PASSWORD와 EXT_STATUS_PASSWORD_FILE 가운데 하나만 설정해 주세요."


@dataclass(frozen=True)
class Snapshot:
    """정규화된 스냅샷 하나.

    collected_at·job_started_at·job_ended_at은 시간대가 있는 시각이어야 한다(to_utc로 바꾼다).
    line_state는 받은 값 그대로 준다(우리 상태로 바꾸는 일은 수집기가 한다).
    signals의 이름은 영문 소문자·숫자·_ (app/iot/contract.py의 SIGNAL_KEY)로 준다.
    """

    line_code: str
    snapshot_id: int
    collected_at: datetime
    elapsed_seconds: int | None
    # 원본이 "수집지연"이라고 한 값인가
    stale: bool
    line_state: str
    last_alarm_code: str | None
    # 64비트 상태 값
    status_word: int | None
    # 워드 이름 → 16진 문자열
    words: Mapping[str, str]
    job_no: str | None
    coil_code: str | None
    job_started_at: datetime | None
    job_ended_at: datetime | None
    produced_count: int | None
    # 속도·길이·수량 같은 측정값
    signals: Mapping[str, Decimal]
    # 원본의 줄 목록 그대로(JSON으로 저장할 수 있는 값만)
    items: Sequence[Mapping[str, Any]]
    line_name: str | None = None


@dataclass(frozen=True)
class CurrentLine:
    """지금 상태 조회에서 라인 하나가 준 값. 화면의 상태 꼬리표에 쓴다.

    이력 응답에 상태가 비어 오는 라인은 이 값의 상태와 시각을 상태 이력으로도 쌓는다(collector.py).
    collected_at이 None = 원본이 이 라인의 값을 받은 적이 없다(수집 시각이 비어 있다). 오류가
    아니다: 수집기는 이 라인을 "수신 없음"으로 적고 다른 라인을 계속 본다.
    """

    line_code: str
    line_state: str
    stale: bool
    collected_at: datetime | None
    # 원본의 줄 수(사람이 한 번 확인할 때만 보여 준다)
    item_count: int = 0
    line_name: str | None = None
    # 그 값의 스냅샷 번호(이력의 번호와 같은 번호). 없으면 None
    snapshot_id: int | None = None


class StatusSource(Protocol):
    # True = 흉내 서버(가상 데이터 환경에서만 수집), False = 실제 서버(실제 데이터 환경에서만)
    is_simulated: bool

    def login(self) -> None: ...

    def logout(self) -> None: ...

    def health(self) -> bool:
        """로그인 없이 되는 확인."""
        ...

    def current(self) -> list[CurrentLine]:
        """라인 전부의 지금 상태. 수집 시각이 빈 라인도 빼지 않고 준다."""
        ...

    def history(
        self, line_code: str, *, after: int | None, start: datetime | None, limit: int
    ) -> list[Snapshot]:
        """그 라인의 이력. 스냅샷 번호 오름차순, 많아야 limit개.

        after = 이 번호보다 큰 것만. start = 이 시각부터(after가 없을 때, 처음 한 번).
        """
        ...


class SourceError(Exception):
    """상태 원본 오류의 바탕. code = 로그·커서에 남기는 고정 낱말."""

    code = "source_error"


class AuthExpired(SourceError):
    """토큰이 만료됐거나 다른 곳에서 로그인했다. 다시 로그인 한 번 뒤 같은 요청을 한 번 더 한다."""

    code = "auth_expired"


class AuthRejected(SourceError):
    """비밀번호가 틀리거나 권한이 없다. 반복하지 않고 멈춘다."""

    code = "auth_rejected"


class SourceUnavailable(SourceError):
    """연결 실패·서버 오류. 쉬었다가 다시 한다."""

    code = "unavailable"


class LineRejected(SourceError):
    """그 라인의 요청만 거절됐다. 그 라인만 건너뛴다."""

    code = "line_rejected"


class SourceConfigError(ValueError):
    """상태 원본 설정 오류(고정 문구만 담는다)."""


def to_utc(value: datetime, time_zone: str) -> datetime:
    """바깥 서버의 시각 → UTC. 시간대 없는 시각은 time_zone(EXT_STATUS_TIME_ZONE)의 것으로 본다."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo(time_zone))
    return value.astimezone(UTC)


def source_module(settings: "Settings") -> ModuleType | None:
    """이 실행 환경(회사)의 상태 원본 모듈. 회사 프로필에 없으면 None(이 기능이 없는 회사)."""
    path = profile_for(settings).ext_status_module
    if not path:
        return None
    return importlib.import_module(path)


def build_source(settings: "Settings") -> StatusSource | None:
    """상태 원본을 만든다(접속하지 않는다). 회사 프로필에 모듈이 없으면 None."""
    module = source_module(settings)
    if module is None:
        return None
    source: StatusSource = module.build_source(settings)
    return source


def display_fields(settings: "Settings") -> Mapping[str, str]:
    """화면에 쓰는 뜻 → 원본 줄의 키. 모듈이 없거나 내놓지 않으면 빈 사전."""
    module = source_module(settings)
    fields: Mapping[str, str] = getattr(module, "DISPLAY_FIELDS", {}) if module else {}
    return fields


def password_conflict(settings: "Settings") -> bool:
    """비밀번호가 값과 파일 두 군데에 다 있는가(둘 다 있으면 수집기가 뜨지 않는다)."""
    return bool(
        settings.ext_status_password.get_secret_value() and settings.ext_status_password_file
    )


def read_password(settings: "Settings") -> str:
    """바깥 서버 비밀번호(값 또는 파일). 회사 모듈의 build_source가 쓴다. 로그에 찍지 않는다."""
    if password_conflict(settings):
        raise SourceConfigError(PASSWORD_CONFLICT)
    if settings.ext_status_password_file:
        try:
            return Path(settings.ext_status_password_file).read_text(encoding="utf-8").strip()
        except OSError:
            raise SourceConfigError("EXT_STATUS_PASSWORD_FILE의 파일을 읽지 못했습니다.") from None
    return settings.ext_status_password.get_secret_value()
