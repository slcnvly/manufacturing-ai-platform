"""생산현황 분석 API (DSH-01). 읽기 전용 집계.

제작 건의 진행 상태(시작 전 / 진행 중 / 완료)와 공정별 재공(지금 그 공정에 있는 건수),
납기가 지났거나 가까운 진행 중인 건을 돌려준다. 공정 이름은 회사 프로필에서 받는다.
- 상태 정의는 공정실적관리(PRC-01)와 같다(마지막 공정의 종료 시각이 있으면 완료).
- "지금 공정" = 시작했고 끝나지 않은 공정. 그런 공정이 없는 진행 중인 건은 "공정 사이 대기"로 센다.
- 납기일이 없는 건은 납기 판단에서 빼고 건수를 따로 돌려준다(0일 남은 것으로 치지 않는다).
- 설비 가동 상태는 설비상태 모니터링(DSH-03)에 있다. 생산 수량·목표 대비 실적은 자료가 없다.
권한: DSH 읽기. 금액은 다루지 않는다.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.company import final_process_code, profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import Customer, ProcessResult, ProductionOrder
from app.permissions import require_permission
from app.trace import local_date

router = APIRouter(prefix="/dsh", tags=["dsh"])

Reader = Annotated[CurrentUser, Depends(require_permission("DSH", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

LIST_LIMIT = 15
WAITING = "공정 사이 대기"


class ProcessWip(BaseModel):
    process_code: str
    process_name: str
    is_outsourced: bool
    # 지금 이 공정에 있는 제작 건 수, 이 공정을 끝낸 제작 건 수
    running_count: int
    done_count: int


class OpenOrder(BaseModel):
    order_no: str
    # 수주 1건에 만드는 일이 여러 건일 수 있어 작업지시번호를 함께 준다
    work_order_no: str | None
    product_name: str
    customer_name: str
    due_date: date | None
    # 납기까지 남은 날(음수 = 지남). 납기일이 없으면 null
    days_to_due: int | None
    current_process_name: str
    done_count: int


class ProductionStatus(BaseModel):
    data_kind: DataKind
    today: date
    order_count: int
    not_started_count: int
    in_progress_count: int
    completed_count: int
    waiting_count: int
    overdue_open_count: int
    no_due_date_open_count: int
    process_count: int
    processes: list[ProcessWip]
    # 진행 중인 건(납기가 이른 순, 납기일 없는 건은 뒤)
    open_orders: list[OpenOrder]


@router.get("/production")
def get_production_status(_: Reader, db: Db, settings: AppSettings) -> ProductionStatus:
    profile = profile_for(settings)
    final = final_process_code(profile)
    today: date = db.scalar(select(local_date(func.now())))  # type: ignore[assignment]
    orders = db.execute(
        select(ProductionOrder, Customer.customer_name).join(
            Customer, Customer.id == ProductionOrder.customer_id
        )
    ).all()
    rows: dict[int, list[ProcessResult]] = {}
    for row in db.scalars(select(ProcessResult)):
        rows.setdefault(row.production_order_id, []).append(row)
    names = {p.code: p.name for p in profile.standard_processes}
    position = {p.code: i for i, p in enumerate(profile.standard_processes)}
    running = dict.fromkeys(names, 0)
    done = dict.fromkeys(names, 0)
    counts = {"not_started": 0, "in_progress": 0, "completed": 0}
    waiting = overdue = no_due = 0
    open_orders: list[OpenOrder] = []
    for order, customer_name in orders:
        own = rows.get(order.id, [])
        for r in own:
            if r.ended_at is not None and r.process_code in done:
                done[r.process_code] += 1
        if not own:
            counts["not_started"] += 1
            continue
        if any(r.process_code == final and r.ended_at is not None for r in own):
            counts["completed"] += 1
            continue
        counts["in_progress"] += 1
        active = sorted(
            (r for r in own if r.started_at is not None and r.ended_at is None),
            key=lambda r: position.get(r.process_code, len(position)),
        )
        if active:
            code = active[-1].process_code
            if code in running:
                running[code] += 1
            current = names.get(code, code)
        else:
            waiting += 1
            current = WAITING
        days = None if order.due_date is None else (order.due_date - today).days
        if days is None:
            no_due += 1
        elif days < 0:
            overdue += 1
        open_orders.append(
            OpenOrder(
                order_no=order.order_no,
                work_order_no=order.work_order_no,
                product_name=order.product_name,
                customer_name=customer_name,
                due_date=order.due_date,
                days_to_due=days,
                current_process_name=current,
                done_count=sum(1 for r in own if r.ended_at is not None),
            )
        )
    open_orders.sort(key=lambda o: (o.days_to_due is None, o.days_to_due or 0, o.order_no))
    return ProductionStatus(
        data_kind=settings.data_kind,
        today=today,
        order_count=len(orders),
        not_started_count=counts["not_started"],
        in_progress_count=counts["in_progress"],
        completed_count=counts["completed"],
        waiting_count=waiting,
        overdue_open_count=overdue,
        no_due_date_open_count=no_due,
        process_count=len(profile.standard_processes),
        processes=[
            ProcessWip(
                process_code=p.code,
                process_name=p.name,
                is_outsourced=p.outsourced,
                running_count=running[p.code],
                done_count=done[p.code],
            )
            for p in profile.standard_processes
        ],
        open_orders=open_orders[:LIST_LIMIT],
    )
