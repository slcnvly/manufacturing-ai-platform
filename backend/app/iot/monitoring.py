"""설비 상태·가동률·작업 집계(DSH-03, PRC-02). 읽기 전용.

도착 순서가 아니라 설비 시각(equipment_time)과 일련번호(seq) 순서로 계산한다.

[가정] 표본 하나의 상태는 다음 표본의 설비 시각까지 이어진 것으로 본다.
[가정] 다음 표본까지의 간격이 iot_gap_seconds보다 길면 그 구간은 "수신 없음"이다(분모에서 뺀다).
[가정] 가동률 = 가동(RUN) 시간 ÷ 관측 시간(가동 + 대기 + 정지 + 알람). 관측 시간이 0이면 값 없음.
[가정] 알람 횟수 = 알람이 아닌 상태에서 알람으로 바뀐 횟수.
[가정] 작업의 생산 수량 = 그 작업 번호로 온 표본의 생산 수량 최댓값.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.iot.contract import STATES
from app.models import EquipmentTelemetry as T
from app.models import IotRejectedMessage

PERCENT_QUANTUM = Decimal("0.1")


@dataclass(frozen=True)
class EquipmentStatus:
    equipment_code: str
    state: str
    equipment_time: datetime
    last_received_at: datetime
    seconds_since_received: int
    stale: bool
    job_no: str | None
    produced_count: int
    state_seconds: dict[str, int]
    observed_seconds: int
    no_data_seconds: int
    availability_percent: Decimal | None
    alarm_count: int
    sample_count: int
    # 가장 최근 표본의 측정값 묶음(측정값을 읽지 않는 설비는 None)
    signals: dict[str, float] | None = None


def _seconds(value: object) -> int:
    return int(Decimal(str(value or 0)).to_integral_value(rounding=ROUND_HALF_UP))


def equipment_statuses(
    db: Session, settings: Settings, window_minutes: int
) -> list[EquipmentStatus]:
    now: datetime = db.scalar(select(func.now()))  # type: ignore[assignment]
    since = now - timedelta(minutes=window_minutes)
    order = (T.equipment_time, T.seq)
    codes = db.scalars(select(T.equipment_code).distinct().order_by(T.equipment_code)).all()
    results: list[EquipmentStatus] = []
    for code in codes:
        latest = db.scalars(
            select(T)
            .where(T.equipment_code == code)
            .order_by(T.equipment_time.desc(), T.seq.desc())
            .limit(1)
        ).one()
        last_received: datetime = db.scalar(  # type: ignore[assignment]
            select(func.max(T.received_at)).where(T.equipment_code == code)
        )
        # 창 안의 표본마다: 다음 표본까지의 간격(마지막 표본은 0), 직전 상태
        gap = func.extract(
            "epoch", func.lead(T.equipment_time).over(order_by=order)
        ) - func.extract("epoch", T.equipment_time)
        samples = (
            select(
                T.state.label("state"),
                func.coalesce(gap, 0).label("gap"),
                func.lag(T.state).over(order_by=order).label("previous"),
            )
            .where(T.equipment_code == code, T.equipment_time >= since)
            .subquery()
        )
        within = samples.c.gap <= settings.iot_gap_seconds
        rows = db.execute(
            select(
                samples.c.state,
                func.coalesce(func.sum(samples.c.gap).filter(within), 0),
                func.coalesce(func.sum(samples.c.gap).filter(~within), 0),
                func.count().filter(
                    samples.c.state == "ALARM",
                    func.coalesce(samples.c.previous, "") != "ALARM",
                ),
                func.count(),
            ).group_by(samples.c.state)
        ).all()
        state_seconds = {state: 0 for state in STATES}
        no_data = alarms = count = 0
        for state, seconds, missing, alarm, n in rows:
            state_seconds[state] = _seconds(seconds)
            no_data += _seconds(missing)
            alarms += int(alarm)
            count += int(n)
        observed = sum(state_seconds.values())
        availability = (
            (Decimal(state_seconds["RUN"]) * 100 / Decimal(observed)).quantize(
                PERCENT_QUANTUM, rounding=ROUND_HALF_UP
            )
            if observed
            else None
        )
        since_received = max(0, int((now - last_received).total_seconds()))
        results.append(
            EquipmentStatus(
                equipment_code=code,
                state=latest.state,
                equipment_time=latest.equipment_time,
                last_received_at=last_received,
                seconds_since_received=since_received,
                stale=since_received > settings.iot_stale_after_seconds,
                job_no=latest.job_no,
                produced_count=latest.produced_count,
                state_seconds=state_seconds,
                observed_seconds=observed,
                no_data_seconds=no_data,
                availability_percent=availability,
                alarm_count=alarms,
                sample_count=count,
                signals=latest.signals,
            )
        )
    return results


@dataclass(frozen=True)
class Job:
    equipment_code: str
    job_no: str
    started_at: datetime | None
    ended_at: datetime | None
    duration_seconds: int | None
    produced_count: int
    alarm_samples: int


def recent_jobs(db: Session, equipment_code: str | None, limit: int) -> list[Job]:
    last_seen = func.max(T.equipment_time)
    statement = (
        select(
            T.equipment_code,
            T.job_no,
            func.min(T.job_started_at),
            func.max(T.job_ended_at),
            func.max(T.produced_count),
            func.count().filter(T.state == "ALARM"),
        )
        .where(T.job_no.is_not(None))
        .group_by(T.equipment_code, T.job_no)
        .order_by(last_seen.desc(), T.job_no.desc())
        .limit(limit)
    )
    if equipment_code:
        statement = statement.where(T.equipment_code == equipment_code)
    jobs = []
    for code, job_no, started, ended, produced, alarms in db.execute(statement).all():
        duration = max(0, int((ended - started).total_seconds())) if started and ended else None
        jobs.append(Job(code, str(job_no), started, ended, duration, int(produced), int(alarms)))
    return jobs


def recent_samples(db: Session, equipment_code: str | None, limit: int) -> list[T]:
    statement = select(T).order_by(T.equipment_time.desc(), T.seq.desc()).limit(limit)
    if equipment_code:
        statement = statement.where(T.equipment_code == equipment_code)
    return list(db.scalars(statement).all())


def rejected_summary(db: Session, limit: int) -> tuple[int, list[IotRejectedMessage]]:
    total = int(db.scalar(select(func.count()).select_from(IotRejectedMessage)) or 0)
    rows = db.scalars(
        select(IotRejectedMessage).order_by(IotRejectedMessage.id.desc()).limit(limit)
    ).all()
    return total, list(rows)
