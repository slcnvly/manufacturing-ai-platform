"""업무상 "오늘"은 업무 시간대(한국 시간)의 날짜다 (HUB-02, INB-01, QTE-03 등 "오늘"을 쓰는 화면).

앱은 "오늘"을 DB 시각에서 낸다: `local_date(func.now())`. 가상 자료 도구는 `business_today()`다.
한국 시간 새벽(00:00~09:00)은 UTC로는 전날이므로, UTC 날짜를 쓰면 그 시간대에 하루가 밀린다.

DB의 now()는 테스트에서 고정할 수 없어서, 같은 식(`local_date`)에 고정한 시각을 넣어 본다.
그리고 코드에 UTC 날짜를 "오늘"로 쓰는 표현이 다시 생기지 않는지 소스를 훑는다.
"""

import re
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, literal, select, text
from sqlalchemy.dialects.postgresql import TIMESTAMP

from app.trace import local_date
from simulator.eto import business_today

# 한국 시간 2026-12-15 01:00 = UTC 2026-12-14 16:00
DAWN = datetime(2026, 12, 14, 16, 0, tzinfo=UTC)
BACKEND = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("session_zone", ["UTC", "Asia/Seoul", "America/New_York"])
def test_today_at_dawn_is_the_korean_day(test_engine: Engine, session_zone: str) -> None:
    """시계를 한국 시간 새벽 01:00에 고정하면 "오늘"은 그날이다(DB 세션 시간대와 상관없이)."""
    with test_engine.connect() as connection:
        connection.execute(text(f"SET TIME ZONE '{session_zone}'"))
        at = literal(DAWN, type_=TIMESTAMP(timezone=True))
        assert connection.execute(select(local_date(at))).scalar_one() == date(2026, 12, 15)
        # 자정 바로 앞뒤
        before = literal(datetime(2026, 12, 14, 14, 59, tzinfo=UTC), type_=TIMESTAMP(timezone=True))
        after = literal(datetime(2026, 12, 14, 15, 0, tzinfo=UTC), type_=TIMESTAMP(timezone=True))
        assert connection.execute(select(local_date(before))).scalar_one() == date(2026, 12, 14)
        assert connection.execute(select(local_date(after))).scalar_one() == date(2026, 12, 15)


def test_generator_today_at_dawn_is_the_korean_day() -> None:
    """가상 자료 도구의 기준일도 같은 날이다(실패하던 경우: UTC 날짜를 써서 하루 전)."""
    assert business_today(DAWN) == date(2026, 12, 15)
    assert DAWN.date() == date(2026, 12, 14)  # UTC 날짜를 그대로 쓰면 틀린다는 뜻


# "오늘"을 UTC(또는 컨테이너 시계)의 날짜로 잡는 표현. 시각(순간)인 datetime.now(UTC)는 괜찮다
FORBIDDEN = (
    re.compile(r"\bdate\.today\(\)"),
    re.compile(r"datetime\.now\([^)]*\)\.date\(\)"),
    re.compile(r"\butcnow\(\)"),
    re.compile(r"func\.current_date\b|CURRENT_DATE"),
)


def test_no_code_takes_today_from_the_utc_clock() -> None:
    """실패 경로를 막는다: 앱과 가상 자료 도구에 UTC 날짜를 "오늘"로 쓰는 표현이 없다."""
    found = []
    for folder in ("app", "simulator", "data_requests"):
        for path in sorted((BACKEND / folder).rglob("*.py")):
            for number, line in enumerate(path.read_text("utf-8").splitlines(), 1):
                if any(pattern.search(line) for pattern in FORBIDDEN):
                    found.append(f"{path.relative_to(BACKEND)}:{number}: {line.strip()}")
    assert found == []
