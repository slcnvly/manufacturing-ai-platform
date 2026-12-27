"""테스트 전용 회사의 가짜 상태 원본(REQ-IOT). 메모리 안의 목록으로 답한다(서버가 없다).

app/iot/ext_status/source.py의 약속(build_source, DISPLAY_FIELDS)을 따른다. 테스트는 FAKE를 고쳐
스냅샷을 넣고, 인증 만료·로그인 거절·연결 실패·라인 거절·"한 계정 한 접속"을 흉내 낸다.
원본 줄의 키(prog, len, qty, spd)는 지어낸 것이다(어느 회사의 필드 이름도 아니다).
"""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from app.config import Settings
from app.iot.ext_status.source import AuthExpired, CurrentLine, Snapshot, StatusSource

DISPLAY_FIELDS: Mapping[str, str] = {
    "file_name": "prog",
    "length_mm": "len",
    "quantity": "qty",
    "speed": "spd",
}


class FakeSource:
    is_simulated: bool = True

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.is_simulated = True
        # 라인 코드 → 스냅샷(번호 오름차순으로 넣는다)
        self.snapshots: dict[str, list[Snapshot]] = {}
        # 지금 상태(비워 두면 라인마다 가장 최근 스냅샷)
        self.current_snapshots: Sequence[Snapshot | CurrentLine] | None = None
        # 호출 기록(이름만). 한 번도 접속하지 않았으면 빈 목록이다.
        self.calls: list[str] = []
        self.history_calls: list[dict[str, Any]] = []
        # 다음 호출에서 올릴 예외: 호출 이름("login", "history", "current", "health") → 예외들
        self.failures: dict[str, list[Exception]] = {}
        # 그 라인의 history에서만 올릴 예외
        self.line_failures: dict[str, list[Exception]] = {}
        self.logged_in = False

    def fail(self, name: str, *errors: Exception) -> None:
        self.failures.setdefault(name, []).extend(errors)

    def kick(self) -> None:
        """다른 곳에서 같은 계정으로 로그인했다(이쪽 접속이 끊긴다)."""
        self.logged_in = False

    def count(self, name: str) -> int:
        return self.calls.count(name)

    def _step(self, name: str) -> None:
        self.calls.append(name)
        queued = self.failures.get(name)
        if queued:
            raise queued.pop(0)

    def login(self) -> None:
        self._step("login")
        self.logged_in = True

    def logout(self) -> None:
        self._step("logout")
        self.logged_in = False

    def health(self) -> bool:
        self._step("health")
        return True

    def current(self) -> list[CurrentLine]:
        self._step("current")
        if not self.logged_in:
            raise AuthExpired
        found: Sequence[Snapshot | CurrentLine] = (
            [rows[-1] for rows in self.snapshots.values() if rows]
            if self.current_snapshots is None
            else self.current_snapshots
        )
        return [
            snap
            if isinstance(snap, CurrentLine)
            else CurrentLine(
                line_code=snap.line_code,
                line_state=snap.line_state,
                stale=snap.stale,
                collected_at=snap.collected_at,
                item_count=len(snap.items),
                line_name=snap.line_name,
                snapshot_id=snap.snapshot_id,
            )
            for snap in found
        ]

    def history(
        self, line_code: str, *, after: int | None, start: datetime | None, limit: int
    ) -> list[Snapshot]:
        self._step("history")
        self.history_calls.append(
            {"line_code": line_code, "after": after, "start": start, "limit": limit}
        )
        if not self.logged_in:
            raise AuthExpired
        queued = self.line_failures.get(line_code)
        if queued:
            raise queued.pop(0)
        rows = [
            snap
            for snap in self.snapshots.get(line_code, [])
            if (snap.snapshot_id > after if after is not None else True)
            and (after is not None or start is None or snap.collected_at >= start)
        ]
        return rows[:limit]


FAKE = FakeSource()


def build_source(settings: Settings) -> StatusSource:
    """만들기만 한다(접속하지 않는다). 테스트가 FAKE를 직접 고친다."""
    return FAKE
