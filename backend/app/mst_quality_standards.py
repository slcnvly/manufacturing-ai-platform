"""품질기준 관리 API (MST-01). 제품별 품질·검사 기준의 등록·수정·삭제·조회.

기준 1줄 = 검사 종류 × 제품 모델 × 검사 항목. 검사 종류는 회사 프로필의 것만 받는다.
- 제품 모델을 비우면 모든 제품에 공통인 기준이다 [가정].
- 하한·상한·단위는 숫자로 판정하는 항목에만 넣는다. 둘 다 비면 기준 문구로만 판정한다.
- 이 기준으로 검사 결과를 자동 판정하지는 않는다(검사결과관리는 사람이 합격·불합격을 넣는다).
  실제 측정값과 견주는 일은 측정값을 받기 시작한 뒤의 일이다 [가정].
- 삭제는 줄을 지운다(기준을 참조하는 다른 표가 없다). 지운 내용은 감사 로그에 남는다.
권한: 조회 MST 읽기, 등록·수정·삭제 MST 쓰기.
"""

from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import CompanyProfile, profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import QualityStandard
from app.permissions import require_permission

router = APIRouter(prefix="/mst", tags=["mst"])

Reader = Annotated[CurrentUser, Depends(require_permission("MST", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("MST", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

LIST_LIMIT = 500
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
ModelCode = Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Criterion = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Method = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Unit = Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)]
Limit = Annotated[Decimal, Field(max_digits=14, decimal_places=4)]

NOT_FOUND_DETAIL = "품질기준을 찾을 수 없습니다."
DUPLICATE_DETAIL = "같은 검사 종류·제품 모델·검사 항목의 기준이 이미 있습니다."
UNKNOWN_TYPE_DETAIL = "등록되지 않은 검사 종류입니다."
LIMIT_ORDER_DETAIL = "하한이 상한보다 클 수 없습니다."
REQUIRED_DETAIL = "필수 항목은 비울 수 없습니다."


class StandardCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    inspection_type: Code
    model_code: ModelCode = ""
    item_name: Name
    criterion: Criterion
    method: Method | None = None
    lower_limit: Limit | None = None
    upper_limit: Limit | None = None
    unit: Unit | None = None

    @model_validator(mode="after")
    def _limits(self) -> "StandardCreate":
        if (
            self.lower_limit is not None
            and self.upper_limit is not None
            and self.lower_limit > self.upper_limit
        ):
            raise ValueError(LIMIT_ORDER_DETAIL)
        return self


class StandardUpdate(BaseModel):
    """보낸 항목만 바꾼다."""

    model_config = ConfigDict(extra="forbid")

    inspection_type: Code | None = None
    model_code: ModelCode | None = None
    item_name: Name | None = None
    criterion: Criterion | None = None
    method: Method | None = None
    lower_limit: Limit | None = None
    upper_limit: Limit | None = None
    unit: Unit | None = None


class StandardOut(BaseModel):
    id: int
    inspection_type: str
    inspection_name: str
    # 검사 대상(원자재 LOT / 제작 건). 프로필에 없는 종류면 null
    target: str | None
    model_code: str
    item_name: str
    criterion: str
    method: str | None
    lower_limit: Decimal | None
    upper_limit: Decimal | None
    unit: str | None
    data_source: str


class InspectionTypeOption(BaseModel):
    code: str
    name: str
    target: str
    standard_count: int


class StandardList(BaseModel):
    data_kind: DataKind
    total: int
    truncated: bool
    inspection_types: list[InspectionTypeOption]
    items: list[StandardOut]


def _snapshot(row: QualityStandard) -> dict[str, Any]:
    return {
        "inspection_type": row.inspection_type,
        "model_code": row.model_code,
        "item_name": row.item_name,
        "criterion": row.criterion,
        "method": row.method,
        "lower_limit": None if row.lower_limit is None else str(row.lower_limit),
        "upper_limit": None if row.upper_limit is None else str(row.upper_limit),
        "unit": row.unit,
    }


def _out(row: QualityStandard, profile: CompanyProfile) -> StandardOut:
    kind = next((t for t in profile.inspection_types if t.code == row.inspection_type), None)
    return StandardOut(
        id=row.id,
        inspection_type=row.inspection_type,
        inspection_name=kind.name if kind else row.inspection_type,
        target=kind.target if kind else None,
        model_code=row.model_code,
        item_name=row.item_name,
        criterion=row.criterion,
        method=row.method,
        lower_limit=row.lower_limit,
        upper_limit=row.upper_limit,
        unit=row.unit,
        data_source=row.data_source,
    )


def _check_type(profile: CompanyProfile, code: str) -> None:
    if code not in {t.code for t in profile.inspection_types}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, UNKNOWN_TYPE_DETAIL)


@router.get("/quality-standards")
def list_standards(
    _: Reader,
    db: Db,
    settings: AppSettings,
    inspection_type: Annotated[str | None, Query(max_length=32)] = None,
    model_code: Annotated[str | None, Query(max_length=50)] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> StandardList:
    """기준 목록(검사 종류 → 제품 모델 → 항목 순). model_code를 주면 그 모델의 기준과 공통 기준."""
    profile = profile_for(settings)
    conditions: list[Any] = []
    if inspection_type:
        conditions.append(QualityStandard.inspection_type == inspection_type)
    if model_code:
        conditions.append(QualityStandard.model_code.in_([model_code.strip(), ""]))
    if q and q.strip():
        like = f"%{q.strip()}%"
        conditions.append(
            or_(QualityStandard.item_name.ilike(like), QualityStandard.criterion.ilike(like))
        )
    total = db.scalar(select(func.count()).select_from(QualityStandard).where(*conditions)) or 0
    rows = db.scalars(
        select(QualityStandard)
        .where(*conditions)
        .order_by(
            QualityStandard.inspection_type, QualityStandard.model_code, QualityStandard.item_name
        )
        .limit(LIST_LIMIT)
    ).all()
    counts = dict(
        db.execute(
            select(QualityStandard.inspection_type, func.count()).group_by(
                QualityStandard.inspection_type
            )
        ).all()
    )
    return StandardList(
        data_kind=settings.data_kind,
        total=total,
        truncated=total > len(rows),
        inspection_types=[
            InspectionTypeOption(
                code=t.code, name=t.name, target=t.target, standard_count=counts.get(t.code, 0)
            )
            for t in profile.inspection_types
        ],
        items=[_out(row, profile) for row in rows],
    )


@router.post("/quality-standards", status_code=status.HTTP_201_CREATED)
def create_standard(
    body: StandardCreate, request: Request, current: Writer, db: Db, settings: AppSettings
) -> StandardOut:
    profile = profile_for(settings)
    _check_type(profile, body.inspection_type)
    row = QualityStandard(
        inspection_type=body.inspection_type,
        model_code=body.model_code,
        item_name=body.item_name,
        criterion=body.criterion,
        method=body.method or None,
        lower_limit=body.lower_limit,
        upper_limit=body.upper_limit,
        unit=body.unit or None,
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
        action="quality_standard.created",
        target_type="quality_standard",
        target_id=row.id,
        actor_user_id=current.user.id,
        after=_snapshot(row),
    )
    db.commit()
    return _out(row, profile)


@router.patch("/quality-standards/{standard_id}")
def update_standard(
    standard_id: int,
    body: StandardUpdate,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> StandardOut:
    profile = profile_for(settings)
    changes = body.model_dump(exclude_unset=True)
    row = db.scalars(
        select(QualityStandard).where(QualityStandard.id == standard_id).with_for_update()
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND_DETAIL)
    for name in ("inspection_type", "item_name", "criterion"):
        if name in changes and changes[name] is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, REQUIRED_DETAIL)
    if "inspection_type" in changes:
        _check_type(profile, changes["inspection_type"])
    before = _snapshot(row)
    for name, value in changes.items():
        if name == "model_code":
            value = value or ""
        elif name in ("method", "unit"):
            value = value or None
        setattr(row, name, value)
    if (
        row.lower_limit is not None
        and row.upper_limit is not None
        and row.lower_limit > row.upper_limit
    ):
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, LIMIT_ORDER_DETAIL)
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
        action="quality_standard.updated",
        target_type="quality_standard",
        target_id=row.id,
        actor_user_id=current.user.id,
        before=before,
        after=_snapshot(row),
    )
    db.commit()
    return _out(row, profile)


@router.delete("/quality-standards/{standard_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_standard(standard_id: int, request: Request, current: Writer, db: Db) -> Response:
    row = db.scalars(
        select(QualityStandard).where(QualityStandard.id == standard_id).with_for_update()
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND_DETAIL)
    before = _snapshot(row)
    db.delete(row)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="quality_standard.deleted",
        target_type="quality_standard",
        target_id=standard_id,
        actor_user_id=current.user.id,
        before=before,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
