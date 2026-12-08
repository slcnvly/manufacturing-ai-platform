"""이 회사의 가상 생산 시나리오로 도는 테스트의 도우미(값은 모두 가상이다).

공통 테스트는 테스트 전용 회사의 시나리오로 돈다(tests/test_eto_simulator.py). 이 폴더의 테스트
가운데 도면·견적이 이어진 가상 흐름을 보는 것은 이 회사의 설정과 시나리오로 돈다.
"""

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from simulator.eto import EtoData, load
from tests.test_eto_simulator import make_data

COMPANY = "kyungdong"


def scenario_company() -> str:
    return COMPANY


def seed_generated(engine: Engine, count: int = 80) -> EtoData:
    """이 회사 시나리오의 가상 데이터 생성기 결과를 테스트 DB에 넣는다."""
    data = make_data(count=count, company=COMPANY)
    with Session(engine) as db, db.begin():
        load(db, data, "synthetic")
    return data
