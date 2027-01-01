"""서버가 부여하는 번호: `<접두어>-<YYMMDD>-<순번 3자리>` (INB-01, SHP-01).

접두어는 설정값이다 [가정: 실제 번호 체계 확인 전]. 같은 날 번호 가운데 가장 큰 순번 + 1을 준다.
동시에 두 건이 같은 번호를 받으면 고유 제약이 막고, 호출한 쪽이 attempt를 올려 다시 시도한다.
"""

from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.models import (
    ProductionOrder,
    Shipment,
    ShipmentLine,
    WorkOrderLine,
    WorkOrderRevision,
)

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


def bundle_number(db: Session, order: ProductionOrder, wanted: str | None) -> str:
    """제품이 나온 한 줄(= 한 다발 [가정])의 다발번호: `<작업지시번호>-<순번 2자리>`.

    작업지시 줄에 사람이 적어 둔 번호가 있고 아직 쓰지 않았으면 그것을 쓴다.
    이미 붙인 번호는 바꾸지 않는다. 작업지시 행을 잠그는 것은 부르는 쪽이 한다.
    """
    db.flush()
    used = set(
        db.scalars(
            select(ShipmentLine.bundle_no)
            .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
            .where(Shipment.production_order_id == order.id, ShipmentLine.bundle_no.is_not(None))
        )
    )
    if wanted and wanted not in used:
        return wanted
    written = db.scalars(
        select(WorkOrderLine.bundle_no).where(
            WorkOrderLine.production_order_id == order.id, WorkOrderLine.bundle_no.is_not(None)
        )
    )
    head = f"{order.work_order_no or f'{order.order_no}-{order.work_order_seq}'}-"
    tails = [str(no)[len(head) :] for no in used | set(written) if str(no).startswith(head)]
    last = max((int(tail) for tail in tails if tail.isdigit()), default=0)
    return f"{head}{last + 1:02d}"


def number_work_order(db: Session, order: ProductionOrder, prefix: str, day: date) -> bool:
    """작업지시번호를 매겨 저장한다(commit은 부르는 쪽). 여러 번 겹치면 False."""
    for attempt in range(NUMBER_TRIES):
        # 새 판에서 없어진 작업지시의 번호도 다시 쓰지 않는다(종이로 나간 번호가 겹치지 않게)
        columns = (ProductionOrder.work_order_no, WorkOrderRevision.work_order_no)
        numbers = [next_day_number(db, column, prefix, day, attempt) for column in columns]
        # 순번이 네 자리가 되어도 큰 쪽을 고른다
        order.work_order_no = max(numbers, key=lambda number: (len(number), number))
        try:
            with db.begin_nested():
                db.flush()
        except IntegrityError:
            continue
        return True
    return False
