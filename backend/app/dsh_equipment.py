"""설비상태 모니터링 API (DSH-03). 읽기 전용.

설비별 지금 가동상태, 가동률, 마지막 수신 시각, 수신 끊김 경고를 돌려준다.
계산 규칙과 [가정]은 app/iot/monitoring.py에 있다. 권한: DSH 읽기.
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.iot.contract import STATE_LABELS
from app.iot.monitoring import equipment_statuses
from app.permissions import require_permission

router = APIRouter(prefix="/dsh", tags=["dsh"])

Reader = Annotated[CurrentUser, Depends(require_permission("DSH", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


class EquipmentStatusOut(BaseModel):
    equipment_code: str
    state: str
    state_label: str
    equipment_time: datetime
    last_received_at: datetime
    seconds_since_received: int
    # 마지막 수신 뒤 stale_after_seconds가 지났다(수신 끊김 경고)
    stale: bool
    job_no: str | None
    produced_count: int
    # 집계 창 안의 상태별 시간(초)과 가동률(%). 관측 시간이 0이면 가동률은 null
    state_seconds: dict[str, int]
    observed_seconds: int
    no_data_seconds: int
    availability_percent: Decimal | None
    alarm_count: int
    sample_count: int


class EquipmentStatusPage(BaseModel):
    data_kind: DataKind
    window_minutes: int
    stale_after_seconds: int
    gap_seconds: int
    equipment: list[EquipmentStatusOut]


@router.get("/equipment-status")
def equipment_status(
    _user: Reader,
    db: Db,
    settings: AppSettings,
    window_minutes: Annotated[int, Query(ge=1, le=1440)] = 60,
) -> EquipmentStatusPage:
    return EquipmentStatusPage(
        data_kind=settings.data_kind,
        window_minutes=window_minutes,
        stale_after_seconds=settings.iot_stale_after_seconds,
        gap_seconds=settings.iot_gap_seconds,
        equipment=[
            EquipmentStatusOut(
                **{k: getattr(s, k) for k in s.__dataclass_fields__},
                state_label=STATE_LABELS[s.state],
            )
            for s in equipment_statuses(db, settings, window_minutes)
        ],
    )
