"""제작 작업량 기준 API (QTE-03, 견적 구조). 견적자동산출 메뉴의 탭이 쓴다.

권한: 조회는 QTE 읽기, 등록·수정은 QTE 쓰기. 금액이 없는 표라 금액 권한은 보지 않는다
(1인 1일 단가는 단가 기준에 있고 원가 화면에서만 보인다).
지우는 기능은 없다. 쓰지 않는 줄은 is_active = false로 둔다.
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.companies.kyungdong.quote_structure import work_standards
from app.company import cost_structure
from app.company_api import require_company_api
from app.config import Settings, get_settings
from app.db import get_db
from app.models import QuoteWorkStandard
from app.permissions import require_permission

router = APIRouter(
    prefix="/qte", tags=["qte"], dependencies=[Depends(require_company_api(__name__))]
)

STANDARD_NOT_FOUND = "작업량 기준을 찾을 수 없습니다."
BAD_SIZE_RANGE = "크기 구간의 끝은 시작보다 커야 합니다."

ReadUser = Annotated[CurrentUser, Depends(require_permission("QTE", "read"))]
WriteUser = Annotated[CurrentUser, Depends(require_permission("QTE", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


class WorkStandardIn(BaseModel):
    work_type_code: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9가-힣_.\-]+$")
    work_type_name: str = Field(min_length=1, max_length=100)
    product_family: str | None = Field(default=None, max_length=50)
    size_min: Decimal | None = Field(default=None, ge=0, le=10_000_000)
    size_max: Decimal | None = Field(default=None, ge=0, le=10_000_000)
    persons: Decimal = Field(ge=0, le=1000)
    days: Decimal = Field(ge=0, le=10_000)
    rate_code: str = Field(min_length=1, max_length=100)
    sort_order: int = Field(default=0, ge=0, le=9999)
    is_active: bool = True

    @field_validator("work_type_name", "rate_code")
    @classmethod
    def _required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("값을 적어 주세요.")
        return value

    @field_validator("product_family")
    @classmethod
    def _optional_text(cls, value: str | None) -> str | None:
        return (value or "").strip() or None


class WorkStandardOut(BaseModel):
    id: int
    work_type_code: str
    work_type_name: str
    product_family: str | None
    size_min: str | None
    size_max: str | None
    persons: str
    days: str
    rate_code: str
    sort_order: int
    is_active: bool
    data_source: str
    updated_at: datetime


class WorkStandardList(BaseModel):
    # 이 환경의 원가 계산이 견적 구조인가(아니면 화면이 이 탭을 보여 주지 않는다)
    enabled: bool
    items: list[WorkStandardOut]


def _num(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.normalize():f}"


def _out(row: QuoteWorkStandard) -> WorkStandardOut:
    return WorkStandardOut(
        id=row.id,
        work_type_code=row.work_type_code,
        work_type_name=row.work_type_name,
        product_family=row.product_family,
        size_min=_num(row.size_min),
        size_max=_num(row.size_max),
        persons=_num(row.persons) or "0",
        days=_num(row.days) or "0",
        rate_code=row.rate_code,
        sort_order=row.sort_order,
        is_active=row.is_active,
        data_source=row.data_source,
        updated_at=row.updated_at,
    )


def _check(body: WorkStandardIn) -> None:
    if body.size_min is not None and body.size_max is not None and body.size_max <= body.size_min:
        raise HTTPException(status_code=422, detail=BAD_SIZE_RANGE)


def _snapshot(row: QuoteWorkStandard) -> dict[str, Any]:
    return {
        "work_type_code": row.work_type_code,
        "product_family": row.product_family,
        "size_min": _num(row.size_min),
        "size_max": _num(row.size_max),
        "persons": _num(row.persons),
        "days": _num(row.days),
        "rate_code": row.rate_code,
        "is_active": row.is_active,
    }


@router.get("/work-standards")
def list_work_standards(current: ReadUser, db: Db, settings: AppSettings) -> WorkStandardList:
    rows = work_standards(db, settings.data_kind, active_only=False)
    return WorkStandardList(
        enabled=cost_structure(settings) == "quote_structure", items=[_out(r) for r in rows]
    )


@router.post("/work-standards", status_code=status.HTTP_201_CREATED)
def create_work_standard(
    body: WorkStandardIn, request: Request, current: WriteUser, db: Db, settings: AppSettings
) -> WorkStandardOut:
    _check(body)
    row = QuoteWorkStandard(
        **body.model_dump(), data_source=settings.data_kind, created_by=current.user.id
    )
    db.add(row)
    db.flush()
    record_audit(
        db,
        AuditContext.from_request(request),
        action="quote_work_standard.created",
        target_type="quote_work_standard",
        target_id=row.id,
        actor_user_id=current.user.id,
        after=_snapshot(row),
    )
    db.commit()
    db.refresh(row)
    return _out(row)


@router.put("/work-standards/{standard_id}")
def update_work_standard(
    standard_id: int,
    body: WorkStandardIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> WorkStandardOut:
    row = db.get(QuoteWorkStandard, standard_id, with_for_update=True)
    if row is None or row.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=STANDARD_NOT_FOUND)
    _check(body)
    before = _snapshot(row)
    for name, value in body.model_dump().items():
        setattr(row, name, value)
    row.updated_by = current.user.id
    row.updated_at = db.execute(select(func.now())).scalar_one()
    record_audit(
        db,
        AuditContext.from_request(request),
        action="quote_work_standard.updated",
        target_type="quote_work_standard",
        target_id=row.id,
        actor_user_id=current.user.id,
        before=before,
        after=_snapshot(row),
    )
    db.commit()
    db.refresh(row)
    return _out(row)
