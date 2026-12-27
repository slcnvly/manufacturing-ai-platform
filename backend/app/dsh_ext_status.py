"""바깥 상태 서버에서 읽은 라인 상태 조회 API (DSH-03, REQ-IOT). 읽기 전용.

회사 프로필에 상태 원본 모듈(ext_status_module)이 없는 회사에서는 404다. 권한: DSH 읽기.

- 화면 상태: 지금 상태가 수집지연이거나, 마지막 확인이 iot_stale_after_seconds보다 오래됐거나,
  수집기가 멈췄으면(halted) "통신 끊김"(disconnected). 한 번도 확인하지 못했으면 unknown.
- 라인의 값(길이·수량·속도)은 가장 최근의 수집지연 아닌 스냅샷의 첫 줄에서 꺼낸다.
  어느 키인지는 회사의 상태 원본 모듈(DISPLAY_FIELDS)이 정한다. 없으면 그 칸은 null.
  가공하는 파일은 이름을 주지 않고, 가동 중일 때 파일이 있는지만 준다(processing).
- 작업지시 번호 ↔ 우리 작업지시, 코일 코드 ↔ 원자재 LOT은 조회할 때 글자로만 이어 본다
  (앞뒤 빈칸 제거, 대소문자 무시). 원자재 사용 기록을 만들지 않는다.
- 설비 상태 표는 설비 상태 쪽 DB에서 읽는다(app/iot/ext_status/store.py: 가상 데이터 환경이면
  전용 DB, 아니면 지금 DB). 작업지시·원자재 LOT은 언제나 지금 DB에서 읽는다.
- "아직 연결되지 않음"(connected = false): 수집기가 한 번도 돌지 않았거나, 전용 DB를 쓰는
  환경에서 수집이 꺼져 있거나(EXT_STATUS_ENABLED), 설비 상태 쪽 DB를 읽지 못할 때다. 이때도
  200으로 답한다(오류 화면을 내지 않는다). 라인은 프로필 순서로, 상태는 unknown, 값은 null이다.
"""

import logging
from datetime import date, datetime
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.company import profile_for
from app.config import Settings, get_settings
from app.db import get_db
from app.iot.ext_status.source import DISPLAY_KEYS, display_fields
from app.iot.ext_status.store import get_status_db, split_name
from app.models import (
    EquipmentStatusBit,
    ExtStatusAlarmEvent,
    ExtStatusCursor,
    ExtStatusSnapshot,
    MaterialLot,
    ProductionOrder,
)
from app.permissions import require_permission

logger = logging.getLogger(__name__)


def require_ext_status(settings: Annotated[Settings, Depends(get_settings)]) -> None:
    """회사 프로필에 상태 원본 모듈이 없으면 404(이 기능이 없는 회사)."""
    if not profile_for(settings).ext_status_module:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")


router = APIRouter(
    prefix="/dsh/ext-status", tags=["dsh"], dependencies=[Depends(require_ext_status)]
)

Reader = Annotated[CurrentUser, Depends(require_permission("DSH", "read"))]
Db = Annotated[Session, Depends(get_db)]
StatusDb = Annotated[Session, Depends(get_status_db)]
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
    # 지금 가동 중이고 가공하는 파일이 있는가. 파일 이름에는 현장 이름이 들어 있을 수 있어
    # 이름은 응답에 넣지 않는다(사용자 지시 2026-12-27)
    processing: bool
    # 가장 최근의 수집지연 아닌 스냅샷의 값(원본 줄의 값을 글자로). 없으면 null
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
    # 거짓이면 화면은 "아직 연결되지 않음"만 보여 준다(위 설명)
    connected: bool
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


def collection_switched_off(settings: Settings) -> bool:
    """전용 DB를 쓰는 환경에서 수집이 꺼져 있는가(그러면 있는 값도 보여 주지 않는다)."""
    return split_name(settings) is not None and not settings.ext_status_enabled


def _tried(cursor: ExtStatusCursor) -> bool:
    """수집기가 이 라인을 한 번이라도 돌았는가(성공·실패·멈춤 어느 것이든)."""
    return cursor.halted or any(
        value is not None
        for value in (cursor.current_checked_at, cursor.last_success_at, cursor.last_error_at)
    )


def _read_state(
    status_db: Session, line_codes: list[str]
) -> tuple[dict[str, ExtStatusCursor], dict[str, ExtStatusSnapshot]] | None:
    """커서와 라인별 가장 최근(수집지연 아닌) 스냅샷. 설비 상태 쪽 DB를 읽지 못하면 None."""
    try:
        cursors = {c.line_code: c for c in status_db.scalars(select(ExtStatusCursor)).all()}
        latest: dict[str, ExtStatusSnapshot] = {}
        for line_code in line_codes:
            found = status_db.scalars(
                select(ExtStatusSnapshot)
                .where(ExtStatusSnapshot.line_code == line_code, ~ExtStatusSnapshot.stale)
                .order_by(ExtStatusSnapshot.snapshot_id.desc())
                .limit(1)
            ).one_or_none()
            if found is not None:
                latest[line_code] = found
    except SQLAlchemyError as exc:
        # 예외 원문에는 접속 정보가 있을 수 있다(클래스 이름만 남긴다)
        logger.warning("설비 상태 쪽 DB를 읽지 못했습니다(%s).", type(exc).__name__)
        status_db.rollback()
        return None
    return cursors, latest


@router.get("/lines")
def ext_status_lines(
    _user: Reader, db: Db, status_db: StatusDb, settings: AppSettings
) -> ExtLinesPage:
    profile = profile_for(settings)
    fields = display_fields(settings)
    now: datetime = db.scalar(select(func.now()))  # type: ignore[assignment]
    state = (
        None
        if collection_switched_off(settings)
        else _read_state(status_db, [line.line_code for line in profile.ext_status_lines])
    )
    cursors, snapshots = state if state is not None else ({}, {})
    connected = any(_tried(cursor) for cursor in cursors.values())
    lines: list[ExtLineOut] = []
    for line in profile.ext_status_lines:
        cursor = cursors.get(line.line_code)
        latest = snapshots.get(line.line_code)
        first: dict[str, Any] = {}
        if latest is not None and latest.items and isinstance(latest.items[0], dict):
            first = latest.items[0]
        shown = {
            key: _text(first.get(fields[key])) if key in fields else None for key in DISPLAY_KEYS
        }
        has_file = shown.pop("file_name") is not None
        line_status = _status(cursor, now, settings.iot_stale_after_seconds)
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
                status=line_status,
                raw_state=cursor.current_state if cursor else None,
                processing=has_file and line_status == "running",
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
        connected=connected,
        stale_after_seconds=settings.iot_stale_after_seconds,
        halted=bool(halted),
        halt_reason=halted[0].halt_reason if halted else None,
        lines=lines,
    )


@router.get("/alarms")
def ext_status_alarms(
    _user: Reader,
    status_db: StatusDb,
    settings: AppSettings,
    line_code: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> ExtAlarmsPage:
    if collection_switched_off(settings):
        return ExtAlarmsPage(alarms=[])
    try:
        return _alarms(status_db, settings, line_code, limit)
    except SQLAlchemyError as exc:
        logger.warning("설비 상태 쪽 DB를 읽지 못했습니다(%s).", type(exc).__name__)
        status_db.rollback()
        return ExtAlarmsPage(alarms=[])


def _alarms(db: Session, settings: Settings, line_code: str | None, limit: int) -> ExtAlarmsPage:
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
