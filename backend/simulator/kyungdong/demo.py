"""시연 자료(이 회사 전용): 도면 → 견적서 → 수주 → 제작 → 출하와 확정한 지난 견적(QTE-01~04).

simulator/demo_reset.py가 업무 자료를 비운 뒤 부른다. 값은 모두 지은 것이다.
- 도면·견적 흐름 6건(quote_flow): 출하·클레임까지 끝난 건과 공정 중인 건이 섞여 있다.
- 확정한 지난 견적 4건(estimate_history): 새 견적의 제어반·운반·설치 금액이 이 견적들에서 추천된다.
  추천값은 사람이 확인해야 하는 상태로 나온다.
"""

from datetime import datetime

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.config import Settings
from simulator import estimate_history
from simulator.flow_api import Caller
from simulator.kyungdong import quote_flow
from simulator.kyungdong.estimate_history import VALUES


def fill(api: Caller, engine: Engine, settings: Settings, now: datetime) -> list[str]:
    with Session(engine) as db:
        lines = quote_flow.run(api, db, quote_flow.DEFAULT_COUNT, now)
    return lines + estimate_history.run(api, VALUES, now.date())
