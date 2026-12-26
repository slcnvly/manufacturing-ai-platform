"""서버가 부여하는 번호: `<접두어>-<YYMMDD>-<순번 3자리>` (INB-01, SHP-01).

접두어는 설정값이다 [가정: 실제 번호 체계 확인 전]. 같은 날 번호 가운데 가장 큰 순번 + 1을 준다.
동시에 두 건이 같은 번호를 받으면 고유 제약이 막고, 호출한 쪽이 attempt를 올려 다시 시도한다.
"""

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.models import ProductionOrder

NUMBER_TRIES = 5


def next_day_number(
    db: Session,
    column: InstrumentedAttribute[Any],
    prefix: str,
    day: date,
    attempt: int = 0,
) -> str:
    head = f"{prefix}-{day:%y%m%d}-"
    numbers = db.scalars(select(column).where(column.like(f"{head}%")))
    used = [int(tail) for no in numbers if (tail := str(no)[len(head) :]).isdigit()]
    return f"{head}{max(used, default=0) + 1 + attempt:03d}"


def number_work_order(db: Session, order: ProductionOrder, prefix: str, day: date) -> bool:
    """작업지시번호를 매겨 저장한다(commit은 부르는 쪽). 여러 번 겹치면 False."""
    for attempt in range(NUMBER_TRIES):
        order.work_order_no = next_day_number(
            db, ProductionOrder.work_order_no, prefix, day, attempt
        )
        try:
            with db.begin_nested():
                db.flush()
        except IntegrityError:
            continue
        return True
    return False
