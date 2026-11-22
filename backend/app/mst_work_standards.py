"""작업표준관리 API (MST-02). 공정별 작업 절차의 등록·수정·삭제·조회.

작업 표준 1줄 = 공정 × 제품 모델 × 순서(단계). 공정은 회사 프로필의 표준 공정만 받는다.
- 제품 모델을 비우면 모든 제품에 공통인 절차다 [가정].
- 단계마다 작업 이름, 절차 문구, 주의 사항(선택)을 둔다.
- 숫자로 관리하는 작업 조건(온도·압력·속도 등)과 실제 데이터 비교는 작업조건관리(PRC-03)의 몫이다.
- 문서(작업표준서 파일) 보관·검색은 하지 않는다(Agent 문서 검색을 만들 때 다룬다).
- 삭제는 줄을 지운다. 지운 내용은 감사 로그에 남는다.
권한: 조회 MST 읽기, 등록·수정·삭제 MST 쓰기.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import CompanyProfile, profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import WorkStandard
from app.permissions import require_permission

router = APIRouter(prefix="/mst", tags=["mst"])

Reader = Annotated[CurrentUser, Depends(require_permission("MST", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("MST", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

LIST_LIMIT = 500
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
ModelCode = Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)]
StepNo = Annotated[int, Field(gt=0, le=999)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Procedure = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Caution = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]

NOT_FOUND_DETAIL = "작업 표준을 찾을 수 없습니다."
DUPLICATE_DETAIL = "같은 공정·제품 모델에 같은 순서의 단계가 이미 있습니다."
UNKNOWN_PROCESS_DETAIL = "등록되지 않은 공정입니다."
REQUIRED_DETAIL = "필수 항목은 비울 수 없습니다."


class WorkStandardCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    process_code: Code
    model_code: ModelCode = ""
    step_no: StepNo
    title: Title
    procedure: Procedure
    caution: Caution | None = None


class WorkStandardUpdate(BaseModel):
    """보낸 항목만 바꾼다."""

    model_config = ConfigDict(extra="forbid")

    process_code: Code | None = None
    model_code: ModelCode | None = None
    step_no: StepNo | None = None
    title: Title | None = None
    procedure: Procedure | None = None
    caution: Caution | None = None


class WorkStandardOut(BaseModel):
    id: int
    process_code: str
    process_name: str
    # 회사 프로필에 있는 공정인가(프로필에서 빠진 공정의 옛 줄이면 false)
    process_known: bool
    is_outsourced: bool
    model_code: str
    step_no: int
    title: str
    procedure: str
    caution: str | None
    data_source: str


class ProcessOption(BaseModel):
    code: str
    name: str
    is_outsourced: bool
    step_count: int


class WorkStandardList(BaseModel):
    data_kind: DataKind
    total: int
    truncated: bool
    processes: list[ProcessOption]
    items: list[WorkStandardOut]


def _snapshot(row: WorkStandard) -> dict[str, Any]:
    return {
        "process_code": row.process_code,
        "model_code": row.model_code,
        "step_no": row.step_no,
        "title": row.title,
        "procedure": row.procedure,
        "caution": row.caution,
    }


def _out(row: WorkStandard, profile: CompanyProfile) -> WorkStandardOut:
    process = next((p for p in profile.standard_processes if p.code == row.process_code), None)
    return WorkStandardOut(
        id=row.id,
        process_code=row.process_code,
        process_name=process.name if process else row.process_code,
        process_known=process is not None,
        is_outsourced=process.outsourced if process else False,
        model_code=row.model_code,
        step_no=row.step_no,
        title=row.title,
        procedure=row.procedure,
        caution=row.caution,
        data_source=row.data_source,
    )


def _check_process(profile: CompanyProfile, code: str) -> None:
    if code not in {p.code for p in profile.standard_processes}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, UNKNOWN_PROCESS_DETAIL)


@router.get("/work-standards")
def list_work_standards(
    _: Reader,
    db: Db,
    settings: AppSettings,
    process_code: Annotated[str | None, Query(max_length=32)] = None,
    model_code: Annotated[str | None, Query(max_length=50)] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> WorkStandardList:
    """작업 표준 목록(공정 순서 → 제품 모델 → 단계 순). model_code를 주면 그 모델과 공통 절차."""
    profile = profile_for(settings)
    conditions: list[Any] = []
    if process_code:
        conditions.append(WorkStandard.process_code == process_code)
    if model_code and model_code.strip():
        conditions.append(WorkStandard.model_code.in_([model_code.strip(), ""]))
    if q and q.strip():
        like = f"%{q.strip()}%"
        conditions.append(
            or_(
                WorkStandard.title.ilike(like),
                WorkStandard.procedure.ilike(like),
                WorkStandard.caution.ilike(like),
            )
        )
    rows = list(db.scalars(select(WorkStandard).where(*conditions)).all())
    position = {p.code: i for i, p in enumerate(profile.standard_processes)}
    rows.sort(
        key=lambda r: (
            position.get(r.process_code, len(position)),
            r.process_code,
            r.model_code,
            r.step_no,
        )
    )
    counts = dict(
        db.execute(
            select(WorkStandard.process_code, func.count()).group_by(WorkStandard.process_code)
        ).all()
    )
    return WorkStandardList(
        data_kind=settings.data_kind,
        total=len(rows),
        truncated=len(rows) > LIST_LIMIT,
        processes=[
            ProcessOption(
                code=p.code,
                name=p.name,
                is_outsourced=p.outsourced,
                step_count=counts.get(p.code, 0),
            )
            for p in profile.standard_processes
        ],
        items=[_out(row, profile) for row in rows[:LIST_LIMIT]],
    )


@router.post("/work-standards", status_code=status.HTTP_201_CREATED)
def create_work_standard(
    body: WorkStandardCreate, request: Request, current: Writer, db: Db, settings: AppSettings
) -> WorkStandardOut:
    profile = profile_for(settings)
    _check_process(profile, body.process_code)
    row = WorkStandard(
        process_code=body.process_code,
        model_code=body.model_code,
        step_no=body.step_no,
        title=body.title,
        procedure=body.procedure,
        caution=body.caution or None,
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
        action="work_standard.created",
        target_type="work_standard",
        target_id=row.id,
        actor_user_id=current.user.id,
        after=_snapshot(row),
    )
    db.commit()
    return _out(row, profile)


@router.patch("/work-standards/{standard_id}")
def update_work_standard(
    standard_id: int,
    body: WorkStandardUpdate,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> WorkStandardOut:
    profile = profile_for(settings)
    changes = body.model_dump(exclude_unset=True)
    row = db.scalars(
        select(WorkStandard).where(WorkStandard.id == standard_id).with_for_update()
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND_DETAIL)
    for name in ("process_code", "step_no", "title", "procedure"):
        if name in changes and changes[name] is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, REQUIRED_DETAIL)
    if "process_code" in changes:
        _check_process(profile, changes["process_code"])
    before = _snapshot(row)
    for name, value in changes.items():
        if name == "model_code":
            value = value or ""
        elif name == "caution":
            value = value or None
        setattr(row, name, value)
    if _snapshot(row) == before:
        db.rollback()
        return _out(row, profile)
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
        action="work_standard.updated",
        target_type="work_standard",
        target_id=row.id,
        actor_user_id=current.user.id,
        before=before,
        after=_snapshot(row),
    )
    db.commit()
    return _out(row, profile)


@router.delete("/work-standards/{standard_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_work_standard(standard_id: int, request: Request, current: Writer, db: Db) -> Response:
    row = db.scalars(
        select(WorkStandard).where(WorkStandard.id == standard_id).with_for_update()
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND_DETAIL)
    before = _snapshot(row)
    db.delete(row)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="work_standard.deleted",
        target_type="work_standard",
        target_id=standard_id,
        actor_user_id=current.user.id,
        before=before,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
