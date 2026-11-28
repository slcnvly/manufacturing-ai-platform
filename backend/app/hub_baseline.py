"""기초데이터 양식(여러 시트) 업로드 API (HUB-01, KD-1).

권한: 조회는 HUB 읽기, 업로드·확정·취소는 HUB 쓰기(현재 권한표에서는 admin만).
단가·금액·원가 열(양식 정의의 price)은 permissions.can_view_prices 역할에만 값을 보여준다.
원본 파일은 개인정보가 들어 있을 수 있어 저장하지 않는다(SHA-256만 저장).
흐름은 수주 업로드(app/hub_orders.py)와 같다: 업로드·검증 → 미리보기 → 확정 시점 재검증 → 저장.
"""

import hashlib
import logging
from collections.abc import Callable
from datetime import datetime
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
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.baseline_form import CODE_LIST_SHEET, SHEET_BY_NAME, SHEET_ORDER, read_workbook
from app.baseline_import import (
    BASELINE_CONFIRM_LOCK_KEY,
    SheetHasErrors,
    confirm_sheets,
    record_revalidation_errors,
    validate_workbook,
)
from app.company import profile_for
from app.config import Settings, get_settings
from app.db import get_db
from app.models import (
    BaselineImportBatch,
    BaselineImportRow,
    BaselineImportSheet,
    User,
)
from app.order_excel import (
    FileRejected,
    UploadLimits,
    check_file_name,
    inspect_container,
    safe_file_name,
)
from app.permissions import PRICE_HIDDEN_TEXT, can_view_prices, require_permission

logger = logging.getLogger(__name__)

FORM_NOT_FOUND_DETAIL = "Not Found"


# 양식 → 그 양식의 회사 조건 검사(양식마다 하나). 자동 테스트가 검사 함수를 가리킬 때도 쓴다.
IMPORT_FORM_GUARDS: dict[str, Callable[[Settings], None]] = {}


def require_import_form(form: str) -> Callable[[Settings], None]:
    """이 회사의 양식이 아니면 404(회사 프로필의 import_forms). 다른 회사의 양식은 열지 않는다."""
    if form not in IMPORT_FORM_GUARDS:

        def check(settings: Annotated[Settings, Depends(get_settings)]) -> None:
            if form not in profile_for(settings).import_forms:
                raise HTTPException(status.HTTP_404_NOT_FOUND, FORM_NOT_FOUND_DETAIL)

        IMPORT_FORM_GUARDS[form] = check
    return IMPORT_FORM_GUARDS[form]


router = APIRouter(
    prefix="/hub", tags=["hub"], dependencies=[Depends(require_import_form("baseline"))]
)

MAX_PAGE_SIZE = 200
MULTIPART_OVERHEAD_BYTES = 64 * 1024
# 같은 배치 표를 자료 요청 표 가져오기(hub_request_import.py)도 쓴다. 여기는 기초데이터 양식만
FORM_KIND = "baseline"

BATCH_NOT_FOUND_DETAIL = "업로드 배치를 찾을 수 없습니다."
NOT_PREVIEW_DETAIL = "미리보기 상태인 배치·시트만 확정하거나 취소할 수 있습니다."
UNKNOWN_SHEET_DETAIL = "이 배치에 없는 시트입니다."
EXCLUDE_NOT_ALLOWED_DETAIL = (
    "오류 행 제외 확정은 실제 데이터(real) 환경의 양식 업로드에만 쓸 수 있습니다."
)
ENV_MISMATCH_DETAIL = "현재 데이터 환경과 다른 출처 등급의 파일은 올릴 수 없습니다."
REVALIDATION_FAILED_DETAIL = (
    "확정 전 재검증에서 오류가 발견되어 확정하지 않았습니다. 오류 행을 확인해 주세요."
)
CONFLICT_DETAIL = "다른 확정과 충돌했습니다. 다시 시도해 주세요."

UploadDataSource = Literal["synthetic", "real"]
RowFilter = Literal["all", "errors", "warnings", "changed", "excluded"]

Reader = Annotated[CurrentUser, Depends(require_permission("HUB", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("HUB", "write"))]
Db = Annotated[Session, Depends(get_db)]


class SheetOut(BaseModel):
    sheet_name: str
    status: str
    total_rows: int
    error_rows: int
    warning_rows: int
    insert_rows: int
    update_rows: int
    unchanged_rows: int
    excluded_rows: int
    confirmed_by_login_id: str | None
    confirmed_at: datetime | None
    # 화면 표시용 열 순서(헤더). 코드목록은 ["그룹", "값"]
    headers: list[str]
    price_headers: list[str]


class SkippedSheet(BaseModel):
    sheet: str
    reason: str


class BaselineBatchOut(BaseModel):
    id: int
    file_name: str
    file_size: int
    file_sha256: str
    data_source: str
    status: str
    uploaded_by_login_id: str | None
    uploaded_at: datetime
    cancelled_by_login_id: str | None
    cancelled_at: datetime | None
    can_exclude_error_rows: bool
    prices_visible: bool
    # 자료 요청 표: 보낸 표를 함께 올려 미리 채운 칸을 대조했는가(기초데이터 양식은 항상 false)
    sent_file_compared: bool = False
    sheets: list[SheetOut]
    skipped_sheets: list[SkippedSheet]


class BaselineBatchSummary(BaseModel):
    id: int
    file_name: str
    data_source: str
    status: str
    sheet_count: int
    total_rows: int
    error_rows: int
    uploaded_by_login_id: str | None
    uploaded_at: datetime


class BaselineBatchPage(BaseModel):
    items: list[BaselineBatchSummary]
    total: int
    page: int
    page_size: int


class Issue(BaseModel):
    field: str | None
    message: str


class Change(BaseModel):
    before: str | None
    after: str | None


class BaselineRowOut(BaseModel):
    row_number: int
    raw_values: dict[str, str]
    errors: list[Issue]
    warnings: list[Issue]
    is_valid: bool
    action: str | None
    changes: dict[str, Change] | None
    excluded: bool


class BaselineRowPage(BaseModel):
    items: list[BaselineRowOut]
    total: int
    page: int
    page_size: int


class ConfirmRequest(BaseModel):
    sheets: list[str] = Field(min_length=1, max_length=len(SHEET_ORDER))
    exclude_error_rows: bool = False


class ConfirmRejected(BaseModel):
    detail: str
    code: Literal["revalidation_failed", "has_errors"]
    sheet: str
    new_error_rows: int


def _headers(sheet_name: str) -> tuple[list[str], list[str]]:
    if sheet_name == CODE_LIST_SHEET:
        return ["그룹", "값"], []
    spec = SHEET_BY_NAME[sheet_name]
    return (
        [c.header for c in spec.read_columns],
        [c.header for c in spec.read_columns if c.price],
    )


def upload_limits(settings: Settings) -> UploadLimits:
    return UploadLimits(
        max_uncompressed_bytes=settings.order_upload_max_uncompressed_bytes,
        max_compression_ratio=settings.order_upload_max_compression_ratio,
        max_rows=settings.order_upload_max_rows,
    )


def too_large(settings: Settings) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail=f"파일 크기가 상한({settings.order_upload_max_file_bytes:,} 바이트)을 넘습니다.",
    )


def batch_snapshot(batch: BaselineImportBatch) -> dict[str, Any]:
    return {
        "id": batch.id,
        "file_name": batch.file_name,
        "file_sha256": batch.file_sha256,
        "data_source": batch.data_source,
        "status": batch.status,
    }


def _sheet_order(name: str) -> int:
    return SHEET_ORDER.index(name) if name in SHEET_ORDER else len(SHEET_ORDER)


def _load_batch_out(db: Session, batch_id: int, current: CurrentUser) -> BaselineBatchOut:
    return load_batch_out(db, batch_id, current, FORM_KIND, _headers, _sheet_order)


def load_batch_out(
    db: Session,
    batch_id: int,
    current: CurrentUser,
    form_kind: str,
    headers_of: Callable[[str], tuple[list[str], list[str]]],
    order_of: Callable[[str], int],
) -> BaselineBatchOut:
    """배치 1건과 시트별 상태. 양식 종류가 다르면 없는 배치로 본다."""
    uploader = aliased(User)
    canceller = aliased(User)
    row = db.execute(
        select(BaselineImportBatch, uploader.login_id, canceller.login_id)
        .outerjoin(uploader, uploader.id == BaselineImportBatch.uploaded_by)
        .outerjoin(canceller, canceller.id == BaselineImportBatch.cancelled_by)
        .where(BaselineImportBatch.id == batch_id, BaselineImportBatch.form_kind == form_kind)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=BATCH_NOT_FOUND_DETAIL)
    batch, uploaded_by, cancelled_by = row
    confirmer = aliased(User)
    sheets = []
    for sheet, confirmed_by in db.execute(
        select(BaselineImportSheet, confirmer.login_id)
        .outerjoin(confirmer, confirmer.id == BaselineImportSheet.confirmed_by)
        .where(BaselineImportSheet.batch_id == batch_id)
        .execution_options(populate_existing=True)
    ):
        headers, price_headers = headers_of(sheet.sheet_name)
        sheets.append(
            SheetOut(
                sheet_name=sheet.sheet_name,
                status=sheet.status,
                total_rows=sheet.total_rows,
                error_rows=sheet.error_rows,
                warning_rows=sheet.warning_rows,
                insert_rows=sheet.insert_rows,
                update_rows=sheet.update_rows,
                unchanged_rows=sheet.unchanged_rows,
                excluded_rows=sheet.excluded_rows,
                confirmed_by_login_id=confirmed_by,
                confirmed_at=sheet.confirmed_at,
                headers=headers,
                price_headers=price_headers,
            )
        )
    sheets.sort(key=lambda s: order_of(s.sheet_name))
    return BaselineBatchOut(
        sent_file_compared=batch.sent_file_sha256 is not None,
        id=batch.id,
        file_name=batch.file_name,
        file_size=batch.file_size,
        file_sha256=batch.file_sha256,
        data_source=batch.data_source,
        status=batch.status,
        uploaded_by_login_id=uploaded_by,
        uploaded_at=batch.uploaded_at,
        cancelled_by_login_id=cancelled_by,
        cancelled_at=batch.cancelled_at,
        can_exclude_error_rows=batch.data_source == "real",
        prices_visible=can_view_prices(current.user.role),
        sheets=sheets,
        skipped_sheets=[SkippedSheet.model_validate(s) for s in batch.skipped_sheets],
    )


def lock_batch(db: Session, batch_id: int, form_kind: str = "baseline") -> BaselineImportBatch:
    batch = db.scalars(
        select(BaselineImportBatch)
        .where(BaselineImportBatch.id == batch_id, BaselineImportBatch.form_kind == form_kind)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=BATCH_NOT_FOUND_DETAIL)
    return batch


@router.post("/baseline-imports", status_code=status.HTTP_201_CREATED)
def upload_baseline_file(
    request: Request,
    current: Writer,
    db: Db,
    settings: Annotated[Settings, Depends(get_settings)],
    file: Annotated[UploadFile, File()],
    data_source: Annotated[UploadDataSource, Form()],
) -> BaselineBatchOut:
    """양식 업로드 → 시트별 검증 → 미리보기 저장. 확정은 시트 단위로 별도 요청."""
    max_bytes = settings.order_upload_max_file_bytes
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdecimal():
        if int(declared) > max_bytes + MULTIPART_OVERHEAD_BYTES:
            raise too_large(settings)
    # 출처 등급은 현재 데이터 환경과 같아야 한다(등급이 다른 데이터를 섞지 않는다).
    if data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=ENV_MISMATCH_DETAIL)

    file_name = safe_file_name(file.filename)
    ctx = AuditContext.from_request(request)
    content = file.file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise too_large(settings)
    sha256 = hashlib.sha256(content).hexdigest()

    try:
        check_file_name(file.filename)
        existing = db.scalar(
            select(BaselineImportBatch.id).where(
                BaselineImportBatch.file_sha256 == sha256,
                BaselineImportBatch.status.in_(("preview", "completed")),
            )
        )
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"같은 파일이 이미 업로드되어 있습니다(배치 #{existing}). "
                "다시 올리려면 기존 배치를 취소해 주세요.",
            )
        limits = upload_limits(settings)
        inspect_container(content, limits)
        data = read_workbook(content, limits)
    except FileRejected as exc:
        db.rollback()
        record_audit(
            db,
            ctx,
            action="baseline_import.rejected",
            target_type="baseline_import_batch",
            actor_user_id=current.user.id,
            after={"file_name": file_name, "file_sha256": sha256, "reason": str(exc)},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None

    results = validate_workbook(db, data, data_source)
    batch = BaselineImportBatch(
        file_name=file_name,
        file_size=len(content),
        file_sha256=sha256,
        data_source=data_source,
        status="preview",
        skipped_sheets=data.skipped,
        uploaded_by=current.user.id,
    )
    db.add(batch)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="같은 파일이 이미 업로드되어 있습니다."
        ) from None
    for result in results:
        valid = [r for r in result.rows if not r.errors]
        db.add(
            BaselineImportSheet(
                batch_id=batch.id,
                sheet_name=result.name,
                status="preview",
                total_rows=len(result.rows),
                error_rows=len(result.rows) - len(valid),
                warning_rows=sum(1 for r in result.rows if r.warnings),
                insert_rows=sum(1 for r in valid if r.action == "insert"),
                update_rows=sum(1 for r in valid if r.action == "update"),
                unchanged_rows=sum(1 for r in valid if r.action == "unchanged"),
                excluded_rows=0,
            )
        )
        if result.rows:
            db.execute(
                insert(BaselineImportRow),
                [
                    {
                        "batch_id": batch.id,
                        "sheet_name": result.name,
                        "row_number": r.row_number,
                        "raw_values": r.raw_values,
                        "parsed": None if r.errors else r.values,
                        "errors": r.errors,
                        "warnings": r.warnings,
                        "is_valid": not r.errors,
                        "action": None if r.errors else r.action,
                        "changes": None if r.errors else r.changes,
                    }
                    for r in result.rows
                ],
            )
    record_audit(
        db,
        ctx,
        action="baseline_import.uploaded",
        target_type="baseline_import_batch",
        target_id=batch.id,
        actor_user_id=current.user.id,
        after={
            **batch_snapshot(batch),
            "sheets": {r.name: len(r.rows) for r in results},
            "error_rows": sum(1 for r in results for row in r.rows if row.errors),
        },
    )
    db.commit()
    return _load_batch_out(db, batch.id, current)


@router.get("/baseline-imports")
def list_baseline_imports(
    _: Reader,
    db: Db,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> BaselineBatchPage:
    """양식 업로드 이력. 최신순."""
    return batch_page(db, FORM_KIND, page, page_size)


def batch_page(db: Session, form_kind: str, page: int, page_size: int) -> BaselineBatchPage:
    total = (
        db.scalar(
            select(func.count())
            .select_from(BaselineImportBatch)
            .where(BaselineImportBatch.form_kind == form_kind)
        )
        or 0
    )
    uploader = aliased(User)
    sheet_stats = (
        select(
            BaselineImportSheet.batch_id,
            func.count().label("sheet_count"),
            func.sum(BaselineImportSheet.total_rows).label("total_rows"),
            func.sum(BaselineImportSheet.error_rows).label("error_rows"),
        )
        .group_by(BaselineImportSheet.batch_id)
        .subquery()
    )
    rows = db.execute(
        select(
            BaselineImportBatch,
            uploader.login_id,
            sheet_stats.c.sheet_count,
            sheet_stats.c.total_rows,
            sheet_stats.c.error_rows,
        )
        .outerjoin(uploader, uploader.id == BaselineImportBatch.uploaded_by)
        .outerjoin(sheet_stats, sheet_stats.c.batch_id == BaselineImportBatch.id)
        .where(BaselineImportBatch.form_kind == form_kind)
        .order_by(BaselineImportBatch.uploaded_at.desc(), BaselineImportBatch.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    items = [
        BaselineBatchSummary(
            id=batch.id,
            file_name=batch.file_name,
            data_source=batch.data_source,
            status=batch.status,
            sheet_count=sheet_count or 0,
            total_rows=int(total_rows or 0),
            error_rows=int(error_rows or 0),
            uploaded_by_login_id=login_id,
            uploaded_at=batch.uploaded_at,
        )
        for batch, login_id, sheet_count, total_rows, error_rows in rows
    ]
    return BaselineBatchPage(items=items, total=total, page=page, page_size=page_size)


@router.get("/baseline-imports/{batch_id}")
def get_baseline_import(batch_id: int, current: Reader, db: Db) -> BaselineBatchOut:
    return _load_batch_out(db, batch_id, current)


def mask_prices(values: dict[str, Any], price_headers: set[str]) -> dict[str, Any]:
    return {
        k: (PRICE_HIDDEN_TEXT if k in price_headers and v not in ("", None) else v)
        for k, v in values.items()
    }


@router.get("/baseline-imports/{batch_id}/rows")
def list_baseline_import_rows(
    batch_id: int,
    current: Reader,
    db: Db,
    sheet: str,
    row_filter: Annotated[RowFilter, Query(alias="filter")] = "all",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> BaselineRowPage:
    """시트 행별 검증 결과. 단가·금액 열은 열람 권한이 없으면 "(권한 없음)"으로 바꾼다."""
    _load_batch_out(db, batch_id, current)
    if sheet not in SHEET_ORDER:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=UNKNOWN_SHEET_DETAIL)
    hidden = set() if can_view_prices(current.user.role) else set(_headers(sheet)[1])
    return row_page(db, batch_id, sheet, row_filter, page, page_size, hidden)


def row_page(
    db: Session,
    batch_id: int,
    sheet: str,
    row_filter: RowFilter,
    page: int,
    page_size: int,
    hidden: set[str],
) -> BaselineRowPage:
    """시트의 행 목록. hidden = 값을 가릴 머리글(금액 열람 권한이 없을 때의 금액 열)."""
    conditions: list[Any] = [
        BaselineImportRow.batch_id == batch_id,
        BaselineImportRow.sheet_name == sheet,
    ]
    if row_filter == "errors":
        conditions.append(BaselineImportRow.is_valid.is_(False))
    elif row_filter == "warnings":
        conditions.append(func.jsonb_array_length(BaselineImportRow.warnings) > 0)
    elif row_filter == "changed":
        conditions.append(BaselineImportRow.action.in_(("insert", "update")))
    elif row_filter == "excluded":
        conditions.append(BaselineImportRow.excluded.is_(True))
    total = db.scalar(select(func.count()).select_from(BaselineImportRow).where(*conditions)) or 0
    rows = db.scalars(
        select(BaselineImportRow)
        .where(*conditions)
        .order_by(BaselineImportRow.row_number)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    items = []
    for r in rows:
        changes = None
        if r.changes is not None:
            changes = {
                header: Change(
                    before=PRICE_HIDDEN_TEXT if header in hidden and c["before"] else c["before"],
                    after=PRICE_HIDDEN_TEXT if header in hidden and c["after"] else c["after"],
                )
                for header, c in r.changes.items()
            }
        items.append(
            BaselineRowOut(
                row_number=r.row_number,
                raw_values=mask_prices(r.raw_values, hidden),
                errors=[Issue.model_validate(e) for e in r.errors],
                warnings=[Issue.model_validate(w) for w in r.warnings],
                is_valid=r.is_valid,
                action=r.action,
                changes=changes,
                excluded=r.excluded,
            )
        )
    return BaselineRowPage(items=items, total=total, page=page, page_size=page_size)


def finish_batch(db: Session, batch: BaselineImportBatch) -> None:
    remaining = db.scalar(
        select(func.count())
        .select_from(BaselineImportSheet)
        .where(BaselineImportSheet.batch_id == batch.id, BaselineImportSheet.status == "preview")
    )
    if remaining == 0:
        confirmed = db.scalar(
            select(func.count())
            .select_from(BaselineImportSheet)
            .where(
                BaselineImportSheet.batch_id == batch.id,
                BaselineImportSheet.status == "confirmed",
            )
        )
        batch.status = "completed" if confirmed else "cancelled"


@router.post(
    "/baseline-imports/{batch_id}/confirm",
    responses={409: {"model": ConfirmRejected}},
)
def confirm_baseline_import(
    batch_id: int, body: ConfirmRequest, request: Request, current: Writer, db: Db
) -> Any:
    """요청한 시트를 확정 순서대로 한 transaction에서 재검증·저장한다."""
    db.execute(select(func.pg_advisory_xact_lock(BASELINE_CONFIRM_LOCK_KEY)))
    batch = lock_batch(db, batch_id)
    if batch.status != "preview":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_PREVIEW_DETAIL)
    if body.exclude_error_rows and batch.data_source != "real":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=EXCLUDE_NOT_ALLOWED_DETAIL
        )
    sheets = list(
        db.scalars(
            select(BaselineImportSheet)
            .where(
                BaselineImportSheet.batch_id == batch.id,
                BaselineImportSheet.sheet_name.in_(body.sheets),
            )
            .with_for_update()
        )
    )
    if len(sheets) != len(set(body.sheets)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=UNKNOWN_SHEET_DETAIL)
    if any(s.status != "preview" for s in sheets):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_PREVIEW_DETAIL)

    ctx = AuditContext.from_request(request)
    try:
        outcome = confirm_sheets(
            db, batch, sheets, exclude=body.exclude_error_rows, actor_id=current.user.id
        )
    except SheetHasErrors as exc:
        db.rollback()
        rejected = ConfirmRejected(
            detail=f"{exc.sheet} 시트에 오류 행이 있어 확정할 수 없습니다.",
            code="has_errors",
            sheet=exc.sheet,
            new_error_rows=0,
        )
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content=rejected.model_dump())
    except IntegrityError:
        db.rollback()
        logger.warning("baseline import confirm conflict: IntegrityError")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CONFLICT_DETAIL) from None

    if outcome.failure is not None:
        # 이번 요청의 저장은 모두 되돌리고, 새 오류만 행에 기록한다(미리보기 상태 유지).
        failure = outcome.failure
        db.rollback()
        db.execute(select(func.pg_advisory_xact_lock(BASELINE_CONFIRM_LOCK_KEY)))
        record_revalidation_errors(db, batch_id, failure)
        record_audit(
            db,
            ctx,
            action="baseline_import.confirm_rejected",
            target_type="baseline_import_batch",
            target_id=batch_id,
            actor_user_id=current.user.id,
            after={"sheet": failure.sheet, "new_error_rows": len(failure.errors)},
        )
        db.commit()
        rejected = ConfirmRejected(
            detail=REVALIDATION_FAILED_DETAIL,
            code="revalidation_failed",
            sheet=failure.sheet,
            new_error_rows=len(failure.errors),
        )
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content=rejected.model_dump())

    finish_batch(db, batch)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        logger.warning("baseline import confirm conflict: IntegrityError")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CONFLICT_DETAIL) from None
    record_audit(
        db,
        ctx,
        action="baseline_import.confirmed",
        target_type="baseline_import_batch",
        target_id=batch.id,
        actor_user_id=current.user.id,
        after={
            **batch_snapshot(batch),
            "exclude_error_rows": body.exclude_error_rows,
            "sheets": outcome.counts,
        },
    )
    db.commit()
    return _load_batch_out(db, batch.id, current)


@router.post("/baseline-imports/{batch_id}/cancel")
def cancel_baseline_import(
    batch_id: int, request: Request, current: Writer, db: Db
) -> BaselineBatchOut:
    """확정하지 않은 시트를 모두 취소한다. 이미 확정한 시트는 되돌리지 않는다."""
    batch = lock_batch(db, batch_id)
    if batch.status != "preview":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_PREVIEW_DETAIL)
    before = batch_snapshot(batch)
    for sheet in db.scalars(
        select(BaselineImportSheet).where(
            BaselineImportSheet.batch_id == batch.id, BaselineImportSheet.status == "preview"
        )
    ):
        sheet.status = "cancelled"
    db.flush()
    finish_batch(db, batch)
    if batch.status == "cancelled":
        batch.cancelled_by = current.user.id
        batch.cancelled_at = func.now()
    record_audit(
        db,
        AuditContext.from_request(request),
        action="baseline_import.cancelled",
        target_type="baseline_import_batch",
        target_id=batch.id,
        actor_user_id=current.user.id,
        before=before,
        after=batch_snapshot(batch),
    )
    db.commit()
    return _load_batch_out(db, batch.id, current)
