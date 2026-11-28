"""공정 데이터 모니터링 API (PRC-02). 읽기 전용.

설비에서 수집한 작업(시작·종료 시각, 생산 수량)과 최근 표본, 형식 오류 기록을 보여준다.
형식 오류 메시지의 본문은 돌려주지 않는다(사유와 크기만). 권한: PRC 읽기.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.iot.contract import STATE_LABELS, TOPIC_LEVEL
from app.iot.ingest import REASONS
from app.iot.monitoring import recent_jobs, recent_samples, rejected_summary
from app.permissions import require_permission

router = APIRouter(prefix="/prc", tags=["prc"])

Reader = Annotated[CurrentUser, Depends(require_permission("PRC", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


class JobOut(BaseModel):
    equipment_code: str
    job_no: str
    started_at: datetime | None
    ended_at: datetime | None
    duration_seconds: int | None
    produced_count: int
    alarm_samples: int


class SampleOut(BaseModel):
    equipment_code: str
    seq: int
    equipment_time: datetime
    received_at: datetime
    state: str
    state_label: str
    job_no: str | None
    produced_count: int
    # 측정값 묶음 {신호 이름: 숫자}. 측정값을 읽지 않는 설비는 null
    signals: dict[str, float] | None
    data_source: str


class RejectedOut(BaseModel):
    id: int
    received_at: datetime
    topic: str
    reason: str
    reason_label: str
    payload_bytes: int


class ProcessDataPage(BaseModel):
    data_kind: DataKind
    jobs: list[JobOut]
    samples: list[SampleOut]
    rejected_total: int
    rejected: list[RejectedOut]


@router.get("/process-data")
def process_data(
    _user: Reader,
    db: Db,
    settings: AppSettings,
    equipment_code: Annotated[str | None, Query(pattern=TOPIC_LEVEL.pattern)] = None,
    job_limit: Annotated[int, Query(ge=1, le=200)] = 20,
    sample_limit: Annotated[int, Query(ge=1, le=500)] = 60,
) -> ProcessDataPage:
    rejected_total, rejected = rejected_summary(db, 20)
    return ProcessDataPage(
        data_kind=settings.data_kind,
        jobs=[
            JobOut(**{k: getattr(j, k) for k in j.__dataclass_fields__})
            for j in recent_jobs(db, equipment_code, job_limit)
        ],
        samples=[
            SampleOut(
                equipment_code=s.equipment_code,
                seq=s.seq,
                equipment_time=s.equipment_time,
                received_at=s.received_at,
                state=s.state,
                state_label=STATE_LABELS[s.state],
                job_no=s.job_no,
                produced_count=s.produced_count,
                signals=s.signals,
                data_source=s.data_source,
            )
            for s in recent_samples(db, equipment_code, sample_limit)
        ],
        rejected_total=rejected_total,
        rejected=[
            RejectedOut(
                id=r.id,
                received_at=r.received_at,
                topic=r.topic,
                reason=r.reason,
                reason_label=REASONS.get(r.reason, r.reason),
                payload_bytes=r.payload_bytes,
            )
            for r in rejected
        ],
    )
