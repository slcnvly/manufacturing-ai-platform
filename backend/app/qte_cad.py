"""CAD 도면 업로드·처리 상태·Feature 검토·수정 API (QTE-01, QTE-02).

권한: 조회는 QTE 읽기, 업로드·수정·재처리는 QTE 쓰기(admin, estimator).
도면 원본은 DB(cad_file_contents)에 두고 API로 내려주지 않는다. 미리보기는 서버가 만든 SVG만 준다.
처리(변환·추출)는 cad-worker가 한다(app/cad_worker.py). 업로드는 작업을 대기열에 넣기만 한다.
"""

import hashlib
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.cad_features import DrawingSpec
from app.cad_pdf import pdf_page_count
from app.company import drawing_spec, with_cad_limits
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import (
    CadExtraction,
    CadFeature,
    CadFeatureEdit,
    CadFile,
    CadFileContent,
    CadJob,
    CadVisionRun,
    User,
)
from app.order_excel import safe_file_name
from app.permissions import require_permission

router = APIRouter(prefix="/qte", tags=["qte"])

MAX_PAGE_SIZE = 100
MULTIPART_OVERHEAD_BYTES = 64 * 1024

FILE_NOT_FOUND = "도면 파일을 찾을 수 없습니다."
FEATURE_NOT_FOUND = "Feature를 찾을 수 없습니다."
EXTENSION_DETAIL = ".dwg, .dxf 또는 .pdf 파일만 올릴 수 있습니다."
PDF_UNREADABLE = "PDF를 열 수 없습니다(손상됐거나 암호가 걸려 있습니다)."
PDF_MAGIC = b"%PDF-"
PREVIEW_HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
CONTENT_MISMATCH = "파일 내용이 DWG/DXF/PDF 형식이 아니거나 확장자와 다릅니다."
ENV_MISMATCH_DETAIL = "현재 데이터 환경과 다른 출처 등급의 파일은 올릴 수 없습니다."
NO_PREVIEW = "미리보기가 없습니다."
NOT_REPROCESSABLE = "처리 중이거나 대기 중인 도면은 다시 처리할 수 없습니다."

# DWG 머리 6바이트: AC1009(R12) ~ AC1032(2018)
DWG_MAGIC = re.compile(rb"^AC10\d\d")
DXF_BINARY = b"AutoCAD Binary DXF\r\n\x1a\x00"
# ASCII DXF: (선택) 999 주석 뒤 "0" / "SECTION"
DXF_ASCII = re.compile(r"^﻿?\s*(?:999\s*\r?\n[^\n]*\r?\n\s*)*0\s*\r?\n\s*SECTION\s*\r?\n")

# 화면 미리보기 응답 헤더: SVG 안의 스크립트·외부 자원을 막는다.
SVG_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}

Reader = Annotated[CurrentUser, Depends(require_permission("QTE", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("QTE", "write"))]
Db = Annotated[Session, Depends(get_db)]


NO_DRAWING_DEFINITION = "도면에서 읽을 항목 정의(회사 도면 정의)"


def current_drawing_spec(settings: Annotated[Settings, Depends(get_settings)]) -> DrawingSpec:
    """이 회사의 도면 정의(읽는 항목). 회사 프로필에서 온다."""
    return drawing_spec(settings)


Spec = Annotated[DrawingSpec, Depends(current_drawing_spec)]


class JobOut(BaseModel):
    status: str
    attempts: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    convert_ms: int | None
    convert_peak_rss_kb: int | None
    extract_ms: int | None
    extract_peak_rss_kb: int | None


class FeatureOut(BaseModel):
    name: str
    label: str
    kind: str
    unit: str | None
    required_for_bom: bool
    value: str | None
    source: str | None
    confidence: str | None
    status: str
    evidence: list[dict[str, Any]]
    candidates: list[dict[str, Any]]
    # 두 방법이 읽은 값(나란히 보여 준다). Vision 결과가 없으면 agreement는 null
    rule_value: str | None
    vision_value: str | None
    vision_where: str | None
    agreement: str | None
    # 두 값이 달라 사람이 봐야 하는 칸(아직 확정·수정하지 않은 것)
    needs_review: bool
    method_choice: str | None
    updated_by_login_id: str | None
    updated_at: datetime | None
    edit_count: int


class ExtractionOut(BaseModel):
    dxf_version: str | None
    insunits: int | None
    entity_counts: dict[str, int]
    text_count: int
    dimension_count: int
    layer_count: int
    extents: dict[str, Any] | None
    warnings: list[str]
    has_preview: bool
    preview_bytes: int | None
    preview_note: str | None
    # Vision이 고른 도면 종류(없으면 null). 종류에서 읽지 않는 항목은 "해당 없음"이 된다
    drawing_kind: str | None
    drawing_kind_name: str | None


class VisionRunOut(BaseModel):
    """가장 최근 Vision 호출(도면당 1회, 다시 처리할 때만 다시 부른다)."""

    status: str  # ok / error / skipped
    reason: str | None
    model: str | None
    image_count: int
    input_tokens: int | None
    output_tokens: int | None
    # 설정 단가 기준 서버 계산 비용(USD). 단가가 없으면 null
    cost_usd: Decimal | None
    created_at: datetime


class CadFileSummary(BaseModel):
    id: int
    file_name: str
    file_size: int
    file_format: str
    dwg_version: str | None
    data_source: str
    uploaded_by_login_id: str | None
    uploaded_at: datetime
    job_status: str
    error_message: str | None
    drawing_no: str | None
    model_code: str | None
    confirmed_features: int


class CadFileOut(CadFileSummary):
    file_sha256: str
    job: JobOut
    extraction: ExtractionOut | None
    vision: VisionRunOut | None
    features: list[FeatureOut]
    # BOM 생성(QTE-04)에 필요한 Feature가 모두 확정됐는지
    bom_ready: bool
    missing_for_bom: list[str]


class CadFilePage(BaseModel):
    items: list[CadFileSummary]
    total: int
    page: int
    page_size: int


class FeatureUpdate(BaseModel):
    # 값을 바꿀 때만 보낸다. null이면 값을 지운다. 보내지 않으면 값은 그대로.
    value: str | None = None
    set_value: bool = False
    confirm: bool = False
    # 두 방법(규칙 / Vision) 가운데 어느 쪽이 맞았는지. 학습 데이터로 쌓인다(HUB-05).
    method_choice: Literal["rule", "vision", "both", "neither"] | None = None
    comment: str | None = Field(default=None, max_length=500)


class FeatureEditOut(BaseModel):
    edited_by_login_id: str | None
    edited_at: datetime
    before: dict[str, Any]
    after: dict[str, Any]
    comment: str | None


def _feature_value(feature: CadFeature | None) -> str | None:
    if feature is None:
        return None
    if feature.value_number is not None:
        return f"{feature.value_number.normalize():f}"
    return feature.value_text


def _side_value(text: str | None, number: Decimal | None) -> str | None:
    return f"{number.normalize():f}" if number is not None else text


def _detect_format(name: str, content: bytes) -> tuple[str, str | None]:
    suffix = PurePosixPath(name).suffix.lower()
    if suffix not in (".dwg", ".dxf", ".pdf"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=EXTENSION_DETAIL)
    if suffix == ".pdf":
        if not content.startswith(PDF_MAGIC):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=CONTENT_MISMATCH)
        return "pdf", None
    if suffix == ".dwg":
        if not DWG_MAGIC.match(content[:6]):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=CONTENT_MISMATCH)
        return "dwg", content[:6].decode("ascii")
    head = content[:4096]
    if head.startswith(DXF_BINARY) or DXF_ASCII.match(head.decode("latin-1")):
        return "dxf", None
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=CONTENT_MISMATCH)


def _load(db: Session, file_id: int) -> tuple[CadFile, str | None, CadJob]:
    uploader = aliased(User)
    row = db.execute(
        select(CadFile, uploader.login_id, CadJob)
        .outerjoin(uploader, uploader.id == CadFile.uploaded_by)
        .join(CadJob, CadJob.file_id == CadFile.id)
        .where(CadFile.id == file_id)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=FILE_NOT_FOUND)
    return row[0], row[1], row[2]


def _summary_fields(
    db: Session, cad_file: CadFile, uploaded_by: str | None, job: CadJob
) -> dict[str, Any]:
    features = {
        f.name: f for f in db.scalars(select(CadFeature).where(CadFeature.file_id == cad_file.id))
    }
    return {
        "id": cad_file.id,
        "file_name": cad_file.file_name,
        "file_size": cad_file.file_size,
        "file_format": cad_file.file_format,
        "dwg_version": cad_file.dwg_version,
        "data_source": cad_file.data_source,
        "uploaded_by_login_id": uploaded_by,
        "uploaded_at": cad_file.uploaded_at,
        "job_status": job.status,
        "error_message": job.error_message,
        "drawing_no": _feature_value(features.get("drawing_no")),
        "model_code": _feature_value(features.get("model_code")),
        "confirmed_features": sum(1 for f in features.values() if f.status == "confirmed"),
    }


def _detail(db: Session, spec: DrawingSpec, file_id: int) -> CadFileOut:
    cad_file, uploaded_by, job = _load(db, file_id)
    editor = aliased(User)
    rows = db.execute(
        select(CadFeature, editor.login_id)
        .outerjoin(editor, editor.id == CadFeature.updated_by)
        .where(CadFeature.file_id == file_id)
        .execution_options(populate_existing=True)
    ).all()
    by_name = {f.name: (f, login) for f, login in rows}
    edit_counts = dict(
        db.execute(
            select(CadFeature.name, func.count(CadFeatureEdit.id))
            .join(CadFeatureEdit, CadFeatureEdit.feature_id == CadFeature.id)
            .where(CadFeature.file_id == file_id)
            .group_by(CadFeature.name)
        ).all()
    )
    features: list[FeatureOut] = []
    for definition in spec.features:
        feature, login = by_name.get(definition.name, (None, None))
        features.append(
            FeatureOut(
                name=definition.name,
                label=definition.label,
                kind=definition.kind,
                unit=definition.unit,
                required_for_bom=definition.required_for_bom,
                value=_feature_value(feature),
                source=feature.source if feature else None,
                confidence=feature.confidence if feature else None,
                status=feature.status if feature else "missing",
                evidence=feature.evidence if feature else [],
                candidates=feature.candidates if feature else [],
                rule_value=_side_value(
                    feature.rule_value_text if feature else None,
                    feature.rule_value_number if feature else None,
                ),
                vision_value=_side_value(
                    feature.vision_value_text if feature else None,
                    feature.vision_value_number if feature else None,
                ),
                vision_where=feature.vision_where if feature else None,
                agreement=feature.agreement if feature else None,
                needs_review=bool(
                    feature
                    and feature.agreement == "differ"
                    and feature.status not in ("edited", "confirmed", "not_applicable")
                ),
                method_choice=feature.method_choice if feature else None,
                updated_by_login_id=login,
                updated_at=feature.updated_at if feature else None,
                edit_count=int(edit_counts.get(definition.name, 0)),
            )
        )
    missing = [
        f.label for f in features if f.required_for_bom and (f.status != "confirmed" or not f.value)
    ]
    if not spec.features:
        # 이 회사의 도면 정의가 없으면 읽는 항목이 없어 BOM을 만들 수 없다
        missing = [NO_DRAWING_DEFINITION]
    extraction = db.get(CadExtraction, file_id)
    extraction_out = None
    if extraction is not None:
        extraction_out = ExtractionOut(
            dxf_version=extraction.dxf_version,
            insunits=extraction.insunits,
            entity_counts=extraction.entity_counts,
            text_count=extraction.text_count,
            dimension_count=extraction.dimension_count,
            layer_count=extraction.layer_count,
            extents=extraction.extents,
            warnings=extraction.warnings,
            has_preview=extraction.preview_svg is not None or extraction.preview_png is not None,
            preview_bytes=extraction.preview_bytes,
            preview_note=extraction.preview_note,
            drawing_kind=extraction.drawing_kind,
            drawing_kind_name=spec.kinds.get(extraction.drawing_kind or ""),
        )
    run = db.scalars(
        select(CadVisionRun)
        .where(CadVisionRun.file_id == file_id)
        .order_by(CadVisionRun.id.desc())
        .limit(1)
    ).first()
    return CadFileOut(
        **_summary_fields(db, cad_file, uploaded_by, job),
        file_sha256=cad_file.file_sha256,
        job=JobOut.model_validate(job, from_attributes=True),
        extraction=extraction_out,
        vision=None if run is None else VisionRunOut.model_validate(run, from_attributes=True),
        features=features,
        bom_ready=job.status == "succeeded" and not missing,
        missing_for_bom=missing,
    )


@router.post("/cad-files", status_code=status.HTTP_201_CREATED)
def upload_cad_file(
    request: Request,
    current: Writer,
    db: Db,
    settings: Annotated[Settings, Depends(get_settings)],
    file: Annotated[UploadFile, File()],
    data_source: Annotated[DataKind, Form()],
) -> CadFileOut:
    """도면 업로드 → 원본 저장 → 처리 작업 대기. 처리 결과는 상세 조회로 확인한다."""
    if data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=ENV_MISMATCH_DETAIL)
    cad_file = store_upload(request, current, db, settings, file)
    db.commit()
    return _detail(db, drawing_spec(settings), cad_file.id)


def store_upload(
    request: Request, current: CurrentUser, db: Session, settings: Settings, file: UploadFile
) -> CadFile:
    """올린 파일을 검사하고 원본·처리 작업·감사 로그를 넣는다(commit은 부른 쪽이 한다)."""
    data_source = settings.data_kind
    max_bytes = with_cad_limits(settings).cad_upload_max_file_bytes
    too_large = HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail=f"파일 크기가 상한({max_bytes:,} 바이트)을 넘습니다.",
    )
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdecimal():
        if int(declared) > max_bytes + MULTIPART_OVERHEAD_BYTES:
            raise too_large
    file_name = safe_file_name(file.filename)
    content = file.file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise too_large
    if not content:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=CONTENT_MISMATCH)
    file_format, dwg_version = _detect_format(file_name, content)
    if file_format == "pdf":
        # 쪽 수는 자식 프로세스에서 센다(손상된 PDF가 API 프로세스를 죽이지 않게)
        pages = pdf_page_count(settings, content)
        if pages is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=PDF_UNREADABLE)
        if pages > settings.cad_pdf_max_pages:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"PDF 쪽 수({pages})가 상한({settings.cad_pdf_max_pages}쪽)을 넘습니다.",
            )
    sha256 = hashlib.sha256(content).hexdigest()
    existing = db.scalar(select(CadFile.id).where(CadFile.file_sha256 == sha256))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"같은 도면 파일이 이미 있습니다(도면 #{existing}).",
        )
    cad_file = CadFile(
        file_name=file_name,
        file_size=len(content),
        file_sha256=sha256,
        file_format=file_format,
        dwg_version=dwg_version,
        data_source=data_source,
        uploaded_by=current.user.id,
    )
    db.add(cad_file)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="같은 도면 파일이 이미 있습니다."
        ) from None
    db.add(CadFileContent(file_id=cad_file.id, content=content))
    db.add(CadJob(file_id=cad_file.id, status="queued"))
    record_audit(
        db,
        AuditContext.from_request(request),
        action="cad_file.uploaded",
        target_type="cad_file",
        target_id=cad_file.id,
        actor_user_id=current.user.id,
        after={
            "file_name": file_name,
            "file_sha256": sha256,
            "file_format": file_format,
            "data_source": data_source,
        },
    )
    return cad_file


@router.get("/cad-files")
def list_cad_files(
    _: Reader,
    db: Db,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> CadFilePage:
    total = db.scalar(select(func.count()).select_from(CadFile)) or 0
    uploader = aliased(User)
    rows = db.execute(
        select(CadFile, uploader.login_id, CadJob)
        .outerjoin(uploader, uploader.id == CadFile.uploaded_by)
        .join(CadJob, CadJob.file_id == CadFile.id)
        .order_by(CadFile.uploaded_at.desc(), CadFile.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    items = [CadFileSummary(**_summary_fields(db, f, login, job)) for f, login, job in rows]
    return CadFilePage(items=items, total=total, page=page, page_size=page_size)


@router.get("/cad-files/{file_id}")
def get_cad_file(file_id: int, _: Reader, db: Db, spec: Spec) -> CadFileOut:
    return _detail(db, spec, file_id)


@router.get("/cad-files/{file_id}/preview")
def get_cad_preview(file_id: int, _: Reader, db: Db) -> Response:
    """서버가 만든 SVG 미리보기. 화면은 <img>로만 보여준다(스크립트 실행 안 됨)."""
    _load(db, file_id)
    extraction = db.get(CadExtraction, file_id)
    if extraction is not None and extraction.preview_png is not None:
        # PDF 도면: 첫 쪽을 그린 PNG
        return Response(
            content=extraction.preview_png, media_type="image/png", headers=PREVIEW_HEADERS
        )
    if extraction is None or extraction.preview_svg is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NO_PREVIEW)
    return Response(content=extraction.preview_svg, media_type="image/svg+xml", headers=SVG_HEADERS)


def _parse_value(kind: str, raw: str | None) -> tuple[str | None, Decimal | None]:
    if raw is None or not raw.strip():
        return None, None
    text = raw.strip()
    if kind == "number":
        try:
            number = Decimal(text.replace(",", ""))
        except InvalidOperation:
            number = None
        if number is None or not number.is_finite() or number < 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="0 이상의 숫자로 입력해 주세요."
            )
        return None, number
    if kind == "yn":
        if text.upper() not in ("Y", "N"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Y 또는 N으로 입력해 주세요."
            )
        return text.upper(), None
    if len(text) > 500:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="500자 이하로 입력해 주세요."
        )
    return text, None


def _snapshot(feature: CadFeature) -> dict[str, Any]:
    return {
        "value": _feature_value(feature),
        "status": feature.status,
        "source": feature.source,
        # 맞은 방법은 고른 뒤에만 이력에 나온다(고르지 않은 칸의 이력 형식은 그대로 둔다)
        **({"method_choice": feature.method_choice} if feature.method_choice else {}),
    }


@router.patch("/cad-files/{file_id}/features/{name}")
def update_cad_feature(
    file_id: int,
    name: str,
    body: FeatureUpdate,
    request: Request,
    current: Writer,
    db: Db,
    spec: Spec,
) -> CadFileOut:
    """Feature 수정·확정(QTE-02). 바뀐 것이 있으면 수정 이력과 감사 로그를 남긴다."""
    definition = spec.by_name.get(name)
    if definition is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=FEATURE_NOT_FOUND)
    _, _, job = _load(db, file_id)
    if job.status != "succeeded":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="처리가 끝난 도면만 Feature를 수정할 수 있습니다.",
        )
    feature = db.scalars(
        select(CadFeature)
        .where(CadFeature.file_id == file_id, CadFeature.name == name)
        .with_for_update()
    ).one_or_none()
    if feature is None:
        feature = CadFeature(
            file_id=file_id,
            name=name,
            source="manual",
            confidence="none",
            evidence=[],
            candidates=[],
            status="missing",
        )
        db.add(feature)
        db.flush()
    before = _snapshot(feature)
    if body.set_value:
        value_text, value_number = _parse_value(definition.kind, body.value)
        changed = (value_text, value_number) != (feature.value_text, feature.value_number)
        if changed:
            feature.value_text, feature.value_number = value_text, value_number
            feature.source = "manual"
            feature.status = "edited"
    if body.method_choice is not None:
        if feature.agreement is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Vision 결과가 없는 항목에는 맞은 방법을 고를 수 없습니다.",
            )
        feature.method_choice = body.method_choice
    if body.confirm:
        if _feature_value(feature) is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="값이 없는 Feature는 확정할 수 없습니다.",
            )
        feature.status = "confirmed"
    after = _snapshot(feature)
    if after != before:
        feature.updated_by = current.user.id
        feature.updated_at = func.now()
        db.add(
            CadFeatureEdit(
                feature_id=feature.id,
                edited_by=current.user.id,
                before=before,
                after=after,
                comment=body.comment,
            )
        )
        record_audit(
            db,
            AuditContext.from_request(request),
            action="cad_feature.updated",
            target_type="cad_file",
            target_id=file_id,
            actor_user_id=current.user.id,
            before={"name": name, **before},
            after={"name": name, **after},
        )
    db.commit()
    return _detail(db, spec, file_id)


@router.get("/cad-files/{file_id}/features/{name}/edits")
def list_cad_feature_edits(file_id: int, name: str, _: Reader, db: Db) -> list[FeatureEditOut]:
    _load(db, file_id)
    editor = aliased(User)
    rows = db.execute(
        select(CadFeatureEdit, editor.login_id)
        .join(CadFeature, CadFeature.id == CadFeatureEdit.feature_id)
        .outerjoin(editor, editor.id == CadFeatureEdit.edited_by)
        .where(CadFeature.file_id == file_id, CadFeature.name == name)
        .order_by(CadFeatureEdit.id.desc())
    ).all()
    return [
        FeatureEditOut(
            edited_by_login_id=login,
            edited_at=edit.edited_at,
            before=edit.before,
            after=edit.after,
            comment=edit.comment,
        )
        for edit, login in rows
    ]


@router.post("/cad-files/{file_id}/reprocess")
def reprocess_cad_file(
    file_id: int, request: Request, current: Writer, db: Db, spec: Spec
) -> CadFileOut:
    """실패했거나 끝난 도면을 다시 처리 대기로 돌린다. 사람이 고친·확정한 Feature는 유지된다."""
    _load(db, file_id)
    job = db.scalars(select(CadJob).where(CadJob.file_id == file_id).with_for_update()).one()
    if job.status not in ("failed", "succeeded"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_REPROCESSABLE)
    before = job.status
    job.status = "queued"
    job.attempts = 0
    job.error_code = None
    job.error_message = None
    # "다시 처리"는 Vision도 다시 부른다(도면당 1회 원칙의 예외)
    job.vision_requested = True
    record_audit(
        db,
        AuditContext.from_request(request),
        action="cad_file.reprocess_requested",
        target_type="cad_file",
        target_id=file_id,
        actor_user_id=current.user.id,
        before={"job_status": before},
        after={"job_status": "queued"},
    )
    db.commit()
    return _detail(db, spec, file_id)
