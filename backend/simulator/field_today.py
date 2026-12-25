"""현장 화면(/pop)의 "오늘 작업"을 채운다(PRC-01, SHP-03).

공정별로 지금 진행 중인 가상 작업지시를 골라 화면과 같은 API로 도면 승인 → 자재·준비 확인 →
시작까지 해 둔다. 처음 열리는 공정(회사 프로필의 default_process)에는 오늘 완료 1건, 중지 1건,
작업 중 1건을 두고 다른 공정에는 시작했다가 종료한(마감 전) 작업을 1건씩 둔다. 대기는 작업지시만
확정된 건이 저절로 채운다. 현장 화면을 쓰지 않는 회사에서는 아무것도 하지 않는다.
가상 데이터 환경에서만 부른다.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, exists, select, update
from sqlalchemy.orm import Session

from app.models import FieldWorkSegment, Inspection, MaterialLot, ProcessResult, ProductionOrder
from app.trace import order_finished
from simulator.eto import KEY_PREFIX
from simulator.flow_api import Caller

# 처음 열리는 공정에 두는 작업(순서대로). 한 사람이 동시에 두 작업을 할 수 없어 "작업 중"은 마지막
# 하나다. 진행 중인 작업지시가 모자라면 뒤에서부터 채운다
DEFAULT_STATES = ("done", "pause", "work")
STATE_NAMES = {
    "work": "작업 중",
    "pause": "중지",
    "stop": "종료(마감 전)",
    "done": "오늘 완료",
    "check": "검사 중",
}
REVISION = "A"
# 작업한 시간과 중지한 시간(분). 오늘 0시보다 앞으로 가지 않게 자른다
WORKED_MINUTES = {"done": 210, "pause": 140, "work": 95, "stop": 120}
PAUSED_MINUTES = 20
DEFECT_SHARE = Decimal("0.01")


def _running_orders(
    db: Session, processes: list[str], final: str, limit: int, used: set[int]
) -> list[int]:
    """앞에 적은 공정부터, 시작했고 끝나지 않은 가상 작업지시(납기가 이른 것 먼저)."""
    found: list[int] = []
    for process_code in processes:
        rows = db.scalars(
            select(ProductionOrder.id)
            .join(ProcessResult, ProcessResult.production_order_id == ProductionOrder.id)
            .where(
                ProductionOrder.order_no.like(f"{KEY_PREFIX}%"),
                ProductionOrder.work_order_confirmed_at.is_not(None),
                ProcessResult.process_code == process_code,
                ProcessResult.started_at.is_not(None),
                ProcessResult.ended_at.is_(None),
                ~order_finished(final),
            )
            .order_by(ProductionOrder.due_date, ProductionOrder.id)
        )
        found += [order_id for order_id in rows if order_id not in used and order_id not in found]
        if len(found) >= limit:
            break
    return found[:limit]


def _good_lot(db: Session) -> str | None:
    """가장 최근에 들어온 가상 원자재 LOT 가운데 불합격이 아닌 것."""
    failed = exists().where(
        Inspection.material_lot_id == MaterialLot.id, Inspection.result == "fail"
    )
    return db.scalar(
        select(MaterialLot.lot_no)
        .where(MaterialLot.lot_no.like(f"{KEY_PREFIX}RM-%"), ~failed)
        .order_by(MaterialLot.received_on.desc(), MaterialLot.id.desc())
        .limit(1)
    )


def _move_back(db: Session, job_id: int, minutes: int) -> None:
    """이 작업의 시간 기록을 모두 과거로 옮긴다(시간이 흐른 것처럼)."""
    gap = timedelta(minutes=minutes)
    db.rollback()
    db.execute(
        update(FieldWorkSegment)
        .where(FieldWorkSegment.job_id == job_id)
        .values(
            started_at=FieldWorkSegment.started_at - gap, ended_at=FieldWorkSegment.ended_at - gap
        )
    )
    db.commit()


def _check(api: Caller, job: dict[str, Any], stage: str) -> None:
    for item in job["checks"]:
        if item["stage"] == stage and item["result"] is None:
            api.call("PUT", f"/field/jobs/{job['id']}/checks/{item['code']}", {"result": "ok"})


def _start(api: Caller, db: Session, order_id: int, process: str, setup: dict[str, Any]) -> int:
    """도면 승인 → 작업 고르기(부위나 줄이 있으면 첫 번째 것) → 자재 → 확인 → 시작."""
    _, choices = api.call("GET", f"/field/orders/{order_id}?process_code={process}")
    order = db.get(ProductionOrder, order_id)
    assert order is not None
    drawing_no = order.drawing_no or order.work_order_no or order.order_no
    api.call(
        "POST",
        f"/field/orders/{order_id}/drawing",
        {"drawing_no": drawing_no, "revision": REVISION},
    )
    body: dict[str, Any] = {"production_order_id": order_id, "process_code": process}
    if choices["parts"]:
        body["part"] = choices["parts"][0]
    if choices["lines"]:
        body["work_order_line_id"] = choices["lines"][0]["id"]
    _, job = api.call("POST", "/field/jobs", body)
    job_id: int = job["id"]
    if process == setup["inspection_process"]:
        return job_id  # 검사 공정은 고르면 진행 중이다(시간을 기록하지 않는다)
    lot_no = _good_lot(db) if job["needs_material"] and not job["materials"] else None
    if lot_no is not None:
        api.call("POST", f"/field/jobs/{job_id}/materials", {"lot_no": lot_no})
    _check(api, job, "start")
    api.call("POST", f"/field/jobs/{job_id}/start")
    return job_id


def _close(api: Caller, db: Session, order_id: int, job_id: int, setup: dict[str, Any]) -> None:
    """수량(적는 회사만) → 확인 → 마감. 마감 시각이 지금이라 "완료(오늘)"에 나온다."""
    if setup["uses_quantity"]:
        planned = db.scalar(
            select(ProductionOrder.planned_quantity).where(ProductionOrder.id == order_id)
        )
        total = int(planned or 100)
        defect = int(total * DEFECT_SHARE)
        quantity = {
            "total_qty": str(total),
            "good_qty": str(total - defect),
            "defect_qty": str(defect),
            "pending_qty": "0",
        }
        api.call("PUT", f"/field/jobs/{job_id}/quantity", quantity)
    _, job = api.call("GET", f"/field/jobs/{job_id}")
    _check(api, job, "close")
    body: dict[str, Any] = {"process_done": True}
    if setup["locations"]:
        body["location_id"] = setup["locations"][0]["id"]
    api.call("POST", f"/field/jobs/{job_id}/close", body)


def run(api: Caller, engine: Engine, now: datetime, final_process: str) -> list[str]:
    """현장 화면이 있는 회사에서만 부른다. now는 업무 시간대의 지금이다."""
    _, setup = api.call("GET", "/field/setup")
    since_midnight = now.hour * 60 + now.minute
    default = setup["default_process"]
    codes = [p["code"] for p in setup["processes"] if not p["outsourced"]]
    counts = dict.fromkeys(STATE_NAMES, 0)
    used: set[int] = set()

    def place(process: str, order_id: int, state: str) -> None:
        used.add(order_id)
        job_id = _start(api, db, order_id, process, setup)
        if process == setup["inspection_process"]:
            counts["check"] += 1
            return
        paused = min(PAUSED_MINUTES, since_midnight) if state == "pause" else 0
        _move_back(db, job_id, min(WORKED_MINUTES[state], since_midnight - paused))
        if state == "pause":
            reason = setup["pause_reasons"][0]["code"]
            api.call("POST", f"/field/jobs/{job_id}/pause", {"reason_code": reason})
            _move_back(db, job_id, paused)
        elif state != "work":
            api.call("POST", f"/field/jobs/{job_id}/stop")
        if state == "done":
            _close(api, db, order_id, job_id, setup)
        counts[state] += 1

    with Session(engine) as db:
        # 처음 열리는 공정부터. 그 공정에 있는 건이 모자라면 바로 앞 공정에 있는 건으로 채운다
        before = codes[: codes.index(default)][::-1]
        order_ids = _running_orders(db, [default, *before], final_process, 3, used)
        used.update(order_ids)
        # "작업 중"이 열려 있으면 다른 작업을 시작할 수 없으므로 처음 열리는 공정을 마지막에 만든다
        for process in codes:
            if process != default:
                for order_id in _running_orders(db, [process], final_process, 1, used):
                    place(process, order_id, "stop")
        states = DEFAULT_STATES[len(DEFAULT_STATES) - len(order_ids) :]
        # 납기가 가장 늦은 건을 완료로 둔다(납기 지난 건을 끝내 버리면 그 수가 줄어든다)
        for order_id, state in zip(reversed(order_ids), states, strict=True):
            place(default, order_id, state)
    shown = [f"{STATE_NAMES[state]} {n}건" for state, n in counts.items() if n]
    return ["현장 화면: " + (", ".join(shown) or "진행 중인 작업지시가 없습니다")]
