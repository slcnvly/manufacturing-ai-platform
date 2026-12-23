"""바깥 상태 서버에서 읽은 라인 상태 조회 API (DSH-03, REQ-IOT). 읽기 전용.

회사 프로필에 상태 원본 모듈(ext_status_module)이 없는 회사에서는 404다. 권한: DSH 읽기.

- 화면 상태: 지금 상태가 수집지연이거나, 마지막 확인이 iot_stale_after_seconds보다 오래됐거나,
  수집기가 멈췄으면(halted) "통신 끊김"(disconnected). 한 번도 확인하지 못했으면 unknown.
- 라인의 값(가공 중인 파일·길이·수량·속도)은 가장 최근의 수집지연 아닌 스냅샷의 첫 줄에서 꺼낸다.
  어느 키인지는 회사의 상태 원본 모듈(DISPLAY_FIELDS)이 정한다. 없으면 그 칸은 null.
- 작업지시 번호 ↔ 우리 작업지시, 코일 코드 ↔ 원자재 LOT은 조회할 때 글자로만 이어 본다
  (앞뒤 빈칸 제거, 대소문자 무시). 원자재 사용 기록을 만들지 않는다.
"""

from datetime import date, datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.company import profile_for
from app.config import Settings, get_settings
from app.db import get_db
from app.iot.ext_status.source import DISPLAY_KEYS, display_fields
from app.models import (
    EquipmentStatusBit,
    ExtStatusAlarmEvent,
    ExtStatusCursor,
    ExtStatusSnapshot,
    MaterialLot,
    ProductionOrder,
)
from app.permissions import require_permission


def require_ext_status(settings: Annotated[Settings, Depends(get_settings)]) -> None:
    """회사 프로필에 상태 원본 모듈이 없으면 404(이 기능이 없는 회사)."""
    if not profile_for(settings).ext_status_module:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")


router = APIRouter(
    prefix="/dsh/ext-status", tags=["dsh"], dependencies=[Depends(require_ext_status)]
)

Reader = Annotated[CurrentUser, Depends(require_permission("DSH", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

LineStatus = Literal["running", "idle", "alarm", "disconnected", "unknown"]
# 받은 상태 → 화면 상태. HOLD(일시정지)는 대기로 본다. 여기 없는 값은 unknown.
STATUS_OF: dict[str, LineStatus] = {
    "RUN": "running",
    "IDLE": "idle",
    "HOLD": "idle",
    "ALARM": "alarm",
}


class ExtLineOut(BaseModel):
    line_code: str
    line_name: str | None
    equipment_code: str
    status: LineStatus
    # 받은 상태 원문(지금 상태 조회 결과). 한 번도 확인하지 못했으면 null
    raw_state: str | None
    # 가장 최근의 수집지연 아닌 스냅샷의 값(원본 줄의 값을 글자로). 없으면 null
    file_name: str | None
    length_mm: str | None
    quantity: str | None
    speed: str | None
    job_no: str | None
    # 작업지시 번호가 우리 작업지시와 이어지면 그 수주번호·제품명
    order_no: str | None
    product_name: str | None
    coil_code: str | None
    # 코일 코드가 원자재 LOT과 이어지면 그 LOT 번호
    material_lot_no: str | None
    collected_at: datetime | None
    # 수집기 상태(이 라인의 커서)
    halted: bool
    halt_reason: str | None
    last_success_at: datetime | None


class ExtLinesPage(BaseModel):
    stale_after_seconds: int
    # 어느 라인이든 수집기가 멈춘 상태인가와 그 이유(고정 문구)
    halted: bool
    halt_reason: str | None
    lines: list[ExtLineOut]


class ExtAlarmOut(BaseModel):
    id: int
    line_code: str
    word: str
    bit: int
    # 비트표의 이름·설명(비트표에 없으면 null)
    code_name: str | None
    description: str | None
    started_at: datetime
    ended_at: datetime | None
    duration_seconds: int
    active: bool


class ExtAlarmsPage(BaseModel):
    alarms: list[ExtAlarmOut]


def _status(cursor: ExtStatusCursor | None, now: datetime, stale_after: int) -> LineStatus:
    if cursor is None:
        return "unknown"
    if cursor.halted:
        return "disconnected"
    if cursor.current_checked_at is None:
        return "unknown"
    if cursor.current_stale or (now - cursor.current_checked_at).total_seconds() > stale_after:
        return "disconnected"
    return STATUS_OF.get((cursor.current_state or "").strip().upper(), "unknown")


def _text(value: Any) -> str | None:
    """원본 줄의 값 하나를 글자로. 숫자·글자만 보여 주고 나머지(묶음·빈 값)는 null."""
    if value is None or isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    shown = str(value).strip()
    return shown or None


def _norm(value: str) -> str:
    return value.strip().lower()


@router.get("/lines")
def ext_status_lines(_user: Reader, db: Db, settings: AppSettings) -> ExtLinesPage:
    profile = profile_for(settings)
    fields = display_fields(settings)
    now: datetime = db.scalar(select(func.now()))  # type: ignore[assignment]
    cursors = {c.line_code: c for c in db.scalars(select(ExtStatusCursor)).all()}
    lines: list[ExtLineOut] = []
    for line in profile.ext_status_lines:
        cursor = cursors.get(line.line_code)
        latest = db.scalars(
            select(ExtStatusSnapshot)
            .where(ExtStatusSnapshot.line_code == line.line_code, ~ExtStatusSnapshot.stale)
            .order_by(ExtStatusSnapshot.snapshot_id.desc())
            .limit(1)
        ).one_or_none()
        first: dict[str, Any] = {}
        if latest is not None and latest.items and isinstance(latest.items[0], dict):
            first = latest.items[0]
        shown = {
            key: _text(first.get(fields[key])) if key in fields else None for key in DISPLAY_KEYS
        }
        job_key = _norm(latest.job_no) if latest is not None and latest.job_no else ""
        coil_key = _norm(latest.coil_code) if latest is not None and latest.coil_code else ""
        order = None
        if job_key:
            order = db.execute(
                select(ProductionOrder.order_no, ProductionOrder.product_name)
                .where(func.lower(func.btrim(ProductionOrder.work_order_no)) == job_key)
                .limit(1)
            ).one_or_none()
        lot_no = None
        if coil_key:
            lot_no = db.scalar(
                select(MaterialLot.lot_no)
                .where(func.lower(func.btrim(MaterialLot.lot_no)) == coil_key)
                .limit(1)
            )
        lines.append(
            ExtLineOut(
                line_code=line.line_code,
                line_name=cursor.line_name if cursor else None,
                equipment_code=line.equipment_code,
                status=_status(cursor, now, settings.iot_stale_after_seconds),
                raw_state=cursor.current_state if cursor else None,
                **shown,
                job_no=latest.job_no if latest else None,
                order_no=order.order_no if order else None,
                product_name=order.product_name if order else None,
                coil_code=latest.coil_code if latest else None,
                material_lot_no=lot_no,
                collected_at=latest.collected_at if latest else None,
                halted=bool(cursor and cursor.halted),
                halt_reason=cursor.halt_reason if cursor and cursor.halted else None,
                last_success_at=cursor.last_success_at if cursor else None,
            )
        )
    halted = [line for line in lines if line.halted]
    return ExtLinesPage(
        stale_after_seconds=settings.iot_stale_after_seconds,
        halted=bool(halted),
        halt_reason=halted[0].halt_reason if halted else None,
        lines=lines,
    )


@router.get("/alarms")
def ext_status_alarms(
    _user: Reader,
    db: Db,
    settings: AppSettings,
    line_code: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ExtAlarmsPage:
    now: datetime = db.scalar(select(func.now()))  # type: ignore[assignment]
    statement = (
        select(ExtStatusAlarmEvent)
        .order_by(ExtStatusAlarmEvent.started_at.desc(), ExtStatusAlarmEvent.id.desc())
        .limit(limit)
    )
    if line_code:
        statement = statement.where(ExtStatusAlarmEvent.line_code == line_code)
    events = db.scalars(statement).all()
    # 비트의 뜻: 알람이 시작한 날(바깥 서버 시간대) 이전의 가장 최근 적용 시작일 것
    meanings: dict[tuple[str, str, int], list[EquipmentStatusBit]] = {}
    if events:
        for row in db.scalars(
            select(EquipmentStatusBit)
            .where(EquipmentStatusBit.line_code.in_({e.line_code for e in events}))
            .order_by(EquipmentStatusBit.effective_from)
        ):
            meanings.setdefault((row.line_code, row.word, row.bit), []).append(row)
    zone = ZoneInfo(settings.ext_status_time_zone)
    alarms: list[ExtAlarmOut] = []
    for event in events:
        day: date = event.started_at.astimezone(zone).date()
        rows = meanings.get((event.line_code, event.word, event.bit), [])
        meaning = next((r for r in reversed(rows) if r.effective_from <= day), None)
        end = event.ended_at or now
        alarms.append(
            ExtAlarmOut(
                id=event.id,
                line_code=event.line_code,
                word=event.word,
                bit=event.bit,
                code_name=meaning.code_name if meaning else None,
                description=meaning.description if meaning else None,
                started_at=event.started_at,
                ended_at=event.ended_at,
                duration_seconds=max(0, int((end - event.started_at).total_seconds())),
                active=event.ended_at is None,
            )
        )
    return ExtAlarmsPage(alarms=alarms)
