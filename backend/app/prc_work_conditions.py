"""작업조건관리 API (PRC-03). 공정별 표준 작업 조건의 등록·수정·삭제·조회와 실제 값 비교.

조건 1줄 = 공정 × 제품 모델 × 조건 이름 + 표준값.
실제 값을 어디서 가져오는지(basis)를 줄마다 정한다:
- process_hours: 공정 실적(PRC-01)의 소요 시간(종료 − 시작, 시간).
  제품 모델을 적으면 그 모델의 제작 건만.
- job_seconds / job_count: 설비 수집(PRC-02)에서 끝난 작업의 작업 시간(초) / 작업당 생산 수량(개).
  설비 코드가 필요하다. 최근 작업 JOB_LIMIT건을 본다.
- none: 견줄 실제 값이 없다(레이저 출력·속도 같은 가공 조건 칸). 표준만 적어 둔다 [가정].
비교 [가정]:
- 차이(%) = (실제 − 표준) ÷ 표준 × 100.
  평균의 차이와, 건마다의 차이가 기준 비율을 넘는 건을 보여 준다.
- 기준 비율은 설정값(시스템 설정의 "표준 대비 차이 기준", 기본 20%).
- 시각이 빠진 공정 실적·끝나지 않은 설비 작업은 평균에 넣지 않고 건수만 따로 센다
  (0으로 치지 않는다).
  견줄 건이 없으면 평균·차이는 값 없음이다.
권한: 조회 PRC 읽기, 등록·수정·삭제 PRC 쓰기.
"""

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import business_settings
from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import CompanyProfile, profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.iot.contract import TOPIC_LEVEL
from app.iot.monitoring import recent_jobs
from app.models import ProcessResult, ProductionOrder, WorkCondition
from app.permissions import require_permission

router = APIRouter(prefix="/prc", tags=["prc"])

Reader = Annotated[CurrentUser, Depends(require_permission("PRC", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("PRC", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

JOB_LIMIT = 500
OUTLIER_LIMIT = 10
STEP = Decimal("0.1")
Basis = Literal["process_hours", "job_seconds", "job_count", "none"]
BASIS_LABELS: dict[str, str] = {
    "process_hours": "공정 실적의 소요 시간",
    "job_seconds": "설비 수집의 작업 시간",
    "job_count": "설비 수집의 작업당 수량",
    "none": "실제 값 없음(표준만)",
}
# 실제 값의 단위(basis가 none이면 사용자가 적은 단위)
BASIS_UNITS: dict[str, str] = {"process_hours": "시간", "job_seconds": "초", "job_count": "개"}

Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
ModelCode = Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Equipment = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=64, pattern=TOPIC_LEVEL.pattern)
]
Unit = Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Standard = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=4)]

NOT_FOUND_DETAIL = "작업 조건을 찾을 수 없습니다."
DUPLICATE_DETAIL = "같은 공정·제품 모델에 같은 이름의 조건이 이미 있습니다."
UNKNOWN_PROCESS_DETAIL = "등록되지 않은 공정입니다."
EQUIPMENT_REQUIRED_DETAIL = "설비 수집 값과 견주려면 설비 코드가 필요합니다."
REQUIRED_DETAIL = "필수 항목은 비울 수 없습니다."


class ConditionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    process_code: Code
    model_code: ModelCode = ""
    item_name: Name
    basis: Basis
    equipment_code: Equipment | None = None
    standard_value: Standard
    unit: Unit | None = None
    note: Note | None = None


class ConditionUpdate(BaseModel):
    """보낸 항목만 바꾼다."""

    model_config = ConfigDict(extra="forbid")

    process_code: Code | None = None
    model_code: ModelCode | None = None
    item_name: Name | None = None
    basis: Basis | None = None
    equipment_code: Equipment | None = None
    standard_value: Standard | None = None
    unit: Unit | None = None
    note: Note | None = None


class Outlier(BaseModel):
    # 수주번호(공정 실적) 또는 설비 작업 번호
    reference: str
    actual: Decimal
    deviation_percent: Decimal
    ended_at: datetime | None


class Comparison(BaseModel):
    # 견준 건수. 0이면 평균·차이는 null(0이 아니다)
    count: int
    average: Decimal | None
    deviation_percent: Decimal | None
    # 평균의 차이가 기준 비율을 넘는가(견준 건이 없으면 null)
    over_threshold: bool | None
    # 건마다의 차이가 기준 비율을 넘는 건수와 그 가운데 차이가 큰 OUTLIER_LIMIT건
    outlier_count: int
    outliers: list[Outlier]
    # 시각이 빠졌거나 끝나지 않아 견주지 못한 건수
    excluded_count: int


class ConditionOut(BaseModel):
    id: int
    process_code: str
    process_name: str
    process_known: bool
    model_code: str
    item_name: str
    basis: str
    basis_label: str
    equipment_code: str | None
    standard_value: Decimal
    unit: str | None
    note: str | None
    data_source: str
    # basis가 none이면 null(견줄 실제 값이 없다)
    comparison: Comparison | None


class ProcessOption(BaseModel):
    code: str
    name: str
    condition_count: int


class ConditionList(BaseModel):
    data_kind: DataKind
    threshold_percent: Decimal
    processes: list[ProcessOption]
    basis_options: list[dict[str, str]]
    over_threshold_count: int
    items: list[ConditionOut]


def _snapshot(row: WorkCondition) -> dict[str, Any]:
    return {
        "process_code": row.process_code,
        "model_code": row.model_code,
        "item_name": row.item_name,
        "basis": row.basis,
        "equipment_code": row.equipment_code,
        "standard_value": str(row.standard_value),
        "unit": row.unit,
        "note": row.note,
    }


def _round(value: Decimal) -> Decimal:
    return value.quantize(STEP, ROUND_HALF_UP)


def _actuals(
    db: Session, row: WorkCondition
) -> tuple[list[tuple[str, Decimal, datetime | None]], int]:
    """(견줄 실제 값 목록[(참조, 값, 끝난 시각)], 견주지 못한 건수)."""
    if row.basis == "process_hours":
        statement = (
            select(ProductionOrder.order_no, ProcessResult.started_at, ProcessResult.ended_at)
            .join(ProductionOrder, ProductionOrder.id == ProcessResult.production_order_id)
            .where(ProcessResult.process_code == row.process_code)
        )
        if row.model_code:
            statement = statement.where(ProductionOrder.model_code == row.model_code)
        values: list[tuple[str, Decimal, datetime | None]] = []
        excluded = 0
        for order_no, started, ended in db.execute(statement):
            if started is None or ended is None or ended < started:
                excluded += 1
                continue
            hours = Decimal(int((ended - started).total_seconds())) / Decimal(3600)
            values.append((order_no, hours, ended))
        return values, excluded
    jobs = recent_jobs(db, row.equipment_code, JOB_LIMIT)
    finished = [j for j in jobs if j.duration_seconds is not None]
    excluded = len(jobs) - len(finished)
    if row.basis == "job_seconds":
        return [
            (j.job_no, Decimal(j.duration_seconds or 0), j.ended_at) for j in finished
        ], excluded
    return [(j.job_no, Decimal(j.produced_count), j.ended_at) for j in finished], excluded


def compare(db: Session, row: WorkCondition, threshold: Decimal) -> Comparison | None:
    if row.basis == "none":
        return None
    values, excluded = _actuals(db, row)
    if not values:
        return Comparison(
            count=0,
            average=None,
            deviation_percent=None,
            over_threshold=None,
            outlier_count=0,
            outliers=[],
            excluded_count=excluded,
        )
    standard = row.standard_value

    def deviation(actual: Decimal) -> Decimal:
        return (actual - standard) * 100 / standard

    average = sum((v for _ref, v, _at in values), Decimal(0)) / len(values)
    over = [(ref, v, deviation(v), at) for ref, v, at in values if abs(deviation(v)) > threshold]
    over.sort(key=lambda item: (-abs(item[2]), item[0]))
    return Comparison(
        count=len(values),
        average=_round(average),
        deviation_percent=_round(deviation(average)),
        over_threshold=abs(deviation(average)) > threshold,
        outlier_count=len(over),
        outliers=[
            Outlier(reference=ref, actual=_round(v), deviation_percent=_round(d), ended_at=at)
            for ref, v, d, at in over[:OUTLIER_LIMIT]
        ],
        excluded_count=excluded,
    )


def _out(
    db: Session, row: WorkCondition, profile: CompanyProfile, threshold: Decimal
) -> ConditionOut:
    process = next((p for p in profile.standard_processes if p.code == row.process_code), None)
    return ConditionOut(
        id=row.id,
        process_code=row.process_code,
        process_name=process.name if process else row.process_code,
        process_known=process is not None,
        model_code=row.model_code,
        item_name=row.item_name,
        basis=row.basis,
        basis_label=BASIS_LABELS[row.basis],
        equipment_code=row.equipment_code,
        standard_value=row.standard_value,
        unit=BASIS_UNITS.get(row.basis, row.unit),
        note=row.note,
        data_source=row.data_source,
        comparison=compare(db, row, threshold),
    )


def _check(profile: CompanyProfile, process_code: str, basis: str, equipment: str | None) -> None:
    if process_code not in {p.code for p in profile.standard_processes}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, UNKNOWN_PROCESS_DETAIL)
    if basis in ("job_seconds", "job_count") and not equipment:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, EQUIPMENT_REQUIRED_DETAIL)


def condition_list(
    db: Session, settings: Settings, process_code: str | None = None
) -> ConditionList:
    profile = profile_for(settings)
    threshold = business_settings.decimal_value(db, settings, "work_deviation_percent")
    statement = select(WorkCondition)
    if process_code:
        statement = statement.where(WorkCondition.process_code == process_code)
    rows = list(db.scalars(statement).all())
    position = {p.code: i for i, p in enumerate(profile.standard_processes)}
    rows.sort(
        key=lambda r: (
            position.get(r.process_code, len(position)),
            r.process_code,
            r.model_code,
            r.item_name,
        )
    )
    counts = dict(
        db.execute(
            select(WorkCondition.process_code, func.count()).group_by(WorkCondition.process_code)
        ).all()
    )
    items = [_out(db, row, profile, threshold) for row in rows]
    return ConditionList(
        data_kind=settings.data_kind,
        threshold_percent=threshold,
        processes=[
            ProcessOption(code=p.code, name=p.name, condition_count=counts.get(p.code, 0))
            for p in profile.standard_processes
        ],
        basis_options=[{"value": k, "label": v} for k, v in BASIS_LABELS.items()],
        over_threshold_count=sum(
            1 for i in items if i.comparison is not None and i.comparison.over_threshold
        ),
        items=items,
    )


@router.get("/work-conditions")
def list_conditions(
    _: Reader,
    db: Db,
    settings: AppSettings,
    process_code: Annotated[str | None, Query(max_length=32)] = None,
) -> ConditionList:
    """작업 조건 목록(공정 순서 → 제품 모델 → 이름)과 조건마다 실제 값 비교."""
    return condition_list(db, settings, process_code)


@router.post("/work-conditions", status_code=status.HTTP_201_CREATED)
def create_condition(
    body: ConditionCreate, request: Request, current: Writer, db: Db, settings: AppSettings
) -> ConditionOut:
    profile = profile_for(settings)
    _check(profile, body.process_code, body.basis, body.equipment_code)
    row = WorkCondition(
        process_code=body.process_code,
        model_code=body.model_code,
        item_name=body.item_name,
        basis=body.basis,
        equipment_code=body.equipment_code or None,
        standard_value=body.standard_value,
        unit=body.unit or None,
        note=body.note or None,
        data_source=settings.data_kind,
        created_by=current.user.id,
        updated_by=current.user.id,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, DUPLICATE_DETAIL) from None
    db.refresh(row)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="work_condition.created",
        target_type="work_condition",
        target_id=row.id,
        actor_user_id=current.user.id,
        after=_snapshot(row),
    )
    db.commit()
    threshold = business_settings.decimal_value(db, settings, "work_deviation_percent")
    return _out(db, row, profile, threshold)


@router.patch("/work-conditions/{condition_id}")
def update_condition(
    condition_id: int,
    body: ConditionUpdate,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> ConditionOut:
    profile = profile_for(settings)
    threshold = business_settings.decimal_value(db, settings, "work_deviation_percent")
    changes = body.model_dump(exclude_unset=True)
    row = db.scalars(
        select(WorkCondition).where(WorkCondition.id == condition_id).with_for_update()
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND_DETAIL)
    for name in ("process_code", "item_name", "basis", "standard_value"):
        if name in changes and changes[name] is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, REQUIRED_DETAIL)
    before = _snapshot(row)
    for name, value in changes.items():
        if name == "model_code":
            value = value or ""
        elif name in ("equipment_code", "unit", "note"):
            value = value or None
        setattr(row, name, value)
    try:
        _check(profile, row.process_code, row.basis, row.equipment_code)
    except HTTPException:
        db.rollback()
        raise
    if _snapshot(row) == before:
        db.rollback()
        return _out(db, row, profile, threshold)
    row.updated_by = current.user.id
    row.updated_at = func.now()
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, DUPLICATE_DETAIL) from None
    db.refresh(row)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="work_condition.updated",
        target_type="work_condition",
        target_id=row.id,
        actor_user_id=current.user.id,
        before=before,
        after=_snapshot(row),
    )
    db.commit()
    return _out(db, row, profile, threshold)


@router.delete("/work-conditions/{condition_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_condition(condition_id: int, request: Request, current: Writer, db: Db) -> Response:
    row = db.scalars(
        select(WorkCondition).where(WorkCondition.id == condition_id).with_for_update()
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND_DETAIL)
    before = _snapshot(row)
    db.delete(row)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="work_condition.deleted",
        target_type="work_condition",
        target_id=condition_id,
        actor_user_id=current.user.id,
        before=before,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
