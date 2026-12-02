"""현장 도면 API (QTE-01). 현장 단위 견적 구조를 쓰는 회사에서만 열린다(없으면 404).

- 현장에 도면을 올리면 도면 처리(변환·추출)가 대기열에 들어가고, 끝나면 그 현장의 부재 목록 초안이
  만들어진다(app.qte_site_draft). 올리기는 도면 업로드(/qte/cad-files)와 같은 검사를 거친다.
- 조회 QTE 읽기, 올리기·초안 다시 만들기 QTE 쓰기. 금액이 없는 자료다.
"""

from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.config import Settings, get_settings
from app.db import get_db
from app.models import CadExtraction, CadFile, CadJob, Site, SiteDrawing
from app.permissions import require_permission
from app.qte_cad import store_upload
from app.qte_site_api import _engine
from app.qte_site_draft import rebuild_draft

router = APIRouter(prefix="/qte", tags=["qte"])

SITE_NOT_FOUND = "현장을 찾을 수 없습니다."
NO_MEMBER_LINES = "처리가 끝난 도면에서 부재 줄을 찾지 못했습니다."

ReadUser = Annotated[CurrentUser, Depends(require_permission("QTE", "read"))]
WriteUser = Annotated[CurrentUser, Depends(require_permission("QTE", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


class SiteDrawingOut(BaseModel):
    id: int
    cad_file_id: int
    file_name: str
    file_size: int
    kind: str
    file_date: date | None
    # 처리 상태: queued / running / succeeded / failed
    job_status: str
    error_message: str | None
    # 규칙이 뽑은 부재 줄 수(처리 전이거나 실패했으면 None)
    member_line_count: int | None
    rule_version: str | None
    created_at: datetime


def _site(db: Session, settings: Settings, site_id: int) -> Site:
    _engine(settings)
    row = db.get(Site, site_id)
    if row is None or row.data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=SITE_NOT_FOUND)
    return row


def _out(db: Session, drawing: SiteDrawing, cad_file: CadFile) -> SiteDrawingOut:
    job = db.scalar(
        select(CadJob).where(CadJob.file_id == cad_file.id).order_by(CadJob.id.desc()).limit(1)
    )
    extraction = db.get(CadExtraction, cad_file.id)
    lines = None if extraction is None else extraction.member_lines
    return SiteDrawingOut(
        id=drawing.id,
        cad_file_id=cad_file.id,
        file_name=cad_file.file_name,
        file_size=cad_file.file_size,
        kind=drawing.kind,
        file_date=drawing.file_date,
        job_status="queued" if job is None else job.status,
        error_message=None if job is None else job.error_message,
        member_line_count=None if lines is None else len(lines),
        rule_version=None if extraction is None else extraction.member_rule_version,
        created_at=drawing.created_at,
    )


@router.get("/sites/{site_id}/drawings")
def list_site_drawings(
    site_id: int, current: ReadUser, db: Db, settings: AppSettings
) -> dict[str, list[SiteDrawingOut]]:
    site = _site(db, settings, site_id)
    rows = db.execute(
        select(SiteDrawing, CadFile)
        .join(CadFile, CadFile.id == SiteDrawing.cad_file_id)
        .where(SiteDrawing.site_id == site.id)
        .order_by(SiteDrawing.id)
    ).all()
    return {"items": [_out(db, drawing, cad_file) for drawing, cad_file in rows]}


@router.post("/sites/{site_id}/drawings", status_code=status.HTTP_201_CREATED)
def upload_site_drawing(
    site_id: int,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
    file: Annotated[UploadFile, File()],
    kind: Annotated[Literal["original", "work_copy"], Form()],
    file_date: Annotated[date | None, Form()] = None,
) -> SiteDrawingOut:
    """현장에 도면을 올린다. kind: original = 고객 원본, work_copy = 회사 작업본."""
    site = _site(db, settings, site_id)
    cad_file = store_upload(request, current, db, settings, file)
    drawing = SiteDrawing(
        site_id=site.id,
        cad_file_id=cad_file.id,
        kind=kind,
        file_date=file_date,
        created_by=current.user.id,
    )
    db.add(drawing)
    db.flush()
    record_audit(
        db,
        AuditContext.from_request(request),
        action="site_drawing.added",
        target_type="site",
        target_id=site.id,
        actor_user_id=current.user.id,
        after={"site_no": site.site_no, "cad_file_id": cad_file.id, "kind": kind},
    )
    db.commit()
    db.refresh(drawing)
    return _out(db, drawing, cad_file)


@router.post("/sites/{site_id}/member-lists/draft", status_code=status.HTTP_201_CREATED)
def rebuild_member_list_draft(
    site_id: int, current: WriteUser, db: Db, settings: AppSettings
) -> dict[str, int]:
    """처리가 끝난 도면으로 초안을 다시 만든다(손대지 않은 초안은 바꾸고, 아니면 새 판)."""
    site = _site(db, settings, site_id)
    made = rebuild_draft(db, settings, site, current.user.id)
    if made is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NO_MEMBER_LINES)
    db.commit()
    return {"id": made.id}
