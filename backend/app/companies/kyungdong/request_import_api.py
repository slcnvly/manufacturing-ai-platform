"""자료 요청 표(엑셀) 가져오기 API (HUB-01). 채워서 돌아온 표를 올려 시트별로 시스템에 넣는다.

흐름은 기초데이터 양식 업로드(app/hub_baseline.py)와 같다: 업로드·검증 → 미리보기 → 확정(시트 단위).
배치·시트·행 표도 같은 것을 쓴다(양식 종류 form_kind = request).
- 권한: 조회는 HUB 읽기, 업로드·확정·취소는 HUB 쓰기. 금액 열은 금액 열람 권한이 없으면 가린다.
- "보낸 표"를 함께 올리면 미리 채운 칸이 바뀐 줄에 경고를 단다. 올리지 않으면 대조하지 않는다.
- 원본 파일은 저장하지 않는다(SHA-256만). 줄의 값은 미리보기를 위해 배치의 행으로 남는다.
- 오류 줄이 있는 시트는 확정하지 않는다. "오류 줄 빼고 확정"을 고르면 오류 줄만 빼고 넣는다.
- 확정할 때 다시 넣어 본다. 그 사이 자료가 바뀌어 넣을 수 없는 줄이 생기면 아무것도 넣지 않고
  그 줄에 오류를 적는다.
"""

import hashlib
import logging
from dataclasses import dataclass
from typing import Annotated, Any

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
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.companies.kyungdong.request_form import (
    ALL_SHEET_ORDER,
    SHEET_BY_NAME,
    RequestWorkbook,
    mark_prefill_changes,
    parse_workbook,
    read_workbook,
)
from app.companies.kyungdong.request_import import (
    REQUEST_CONFIRM_LOCK_KEY,
    Context,
    RowRejected,
    apply_row,
    attach_seeds,
    preview,
)
from app.company_api import require_company_api
from app.config import Settings, get_settings
from app.db import get_db
from app.hub_baseline import (
    CONFLICT_DETAIL,
    ENV_MISMATCH_DETAIL,
    MAX_PAGE_SIZE,
    MULTIPART_OVERHEAD_BYTES,
    NOT_PREVIEW_DETAIL,
    REVALIDATION_FAILED_DETAIL,
    UNKNOWN_SHEET_DETAIL,
    BaselineBatchOut,
    BaselineBatchPage,
    BaselineRowPage,
    ConfirmRejected,
    RowFilter,
    UploadDataSource,
    batch_page,
    batch_snapshot,
    finish_batch,
    load_batch_out,
    lock_batch,
    require_import_form,
    row_page,
    too_large,
    upload_limits,
)
from app.models import BaselineImportBatch, BaselineImportRow, BaselineImportSheet
from app.order_excel import FileRejected, check_file_name, inspect_container, safe_file_name
from app.permissions import can_view_prices, require_permission

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/hub",
    tags=["hub"],
    dependencies=[
        Depends(require_company_api(__name__)),
        Depends(require_import_form("request_table")),
    ],
)

FORM_KIND = "request"
SENT_FILE_REJECTED = "보낸 표 파일을 읽을 수 없습니다. 보낸 그대로의 표인지 확인해 주세요."

Reader = Annotated[CurrentUser, Depends(require_permission("HUB", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("HUB", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


class RequestConfirm(BaseModel):
    sheets: list[str] = Field(min_length=1, max_length=len(ALL_SHEET_ORDER))
    exclude_error_rows: bool = False


@dataclass(frozen=True)
class Failure:
    sheet: str
    # (엑셀 행 번호, 문구)
    errors: list[tuple[int, str]]


def _headers(sheet_name: str) -> tuple[list[str], list[str]]:
    sheet = SHEET_BY_NAME[sheet_name]
    return sheet.headers, sheet.price_headers


def _order(sheet_name: str) -> int:
    if sheet_name in ALL_SHEET_ORDER:
        return ALL_SHEET_ORDER.index(sheet_name)
    return len(ALL_SHEET_ORDER)


def _out(db: Session, batch_id: int, current: CurrentUser) -> BaselineBatchOut:
    return load_batch_out(db, batch_id, current, FORM_KIND, _headers, _order)


def _read_upload(file: UploadFile, max_bytes: int, settings: Settings) -> bytes:
    content = file.file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise too_large(settings)
    return content


def _counts(rows: list[Any]) -> dict[str, int]:
    valid = [r for r in rows if not r.errors]
    return {
        "total_rows": len(rows),
        "error_rows": len(rows) - len(valid),
        "warning_rows": sum(1 for r in rows if r.warnings),
        "insert_rows": sum(1 for r in valid if r.action == "insert"),
        "update_rows": sum(1 for r in valid if r.action == "update"),
        "unchanged_rows": sum(1 for r in valid if r.action == "unchanged"),
    }


@router.post("/request-imports", status_code=status.HTTP_201_CREATED)
def upload_request_file(
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
    file: Annotated[UploadFile, File()],
    data_source: Annotated[UploadDataSource, Form()],
    sent_file: Annotated[UploadFile | None, File()] = None,
) -> BaselineBatchOut:
    """채운 표 업로드 → 시트별 검증 → 미리보기 저장. sent_file = 회사에 보낸 그대로의 표(선택)."""
    max_bytes = settings.order_upload_max_file_bytes
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdecimal():
        if int(declared) > 2 * (max_bytes + MULTIPART_OVERHEAD_BYTES):
            raise too_large(settings)
    if data_source != settings.data_kind:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=ENV_MISMATCH_DETAIL)

    file_name = safe_file_name(file.filename)
    ctx = AuditContext.from_request(request)
    content = _read_upload(file, max_bytes, settings)
    sha256 = hashlib.sha256(content).hexdigest()
    sent_content = _read_upload(sent_file, max_bytes, settings) if sent_file is not None else None
    limits = upload_limits(settings)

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
        inspect_container(content, limits)
        data = read_workbook(content, limits)
        sent: RequestWorkbook | None = None
        if sent_content is not None:
            try:
                inspect_container(sent_content, limits)
                sent = read_workbook(sent_content, limits)
            except FileRejected:
                raise FileRejected(SENT_FILE_REJECTED) from None
    except FileRejected as exc:
        db.rollback()
        record_audit(
            db,
            ctx,
            action="request_import.rejected",
            target_type="baseline_import_batch",
            actor_user_id=current.user.id,
            after={"file_name": file_name, "file_sha256": sha256, "reason": str(exc)},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None

    parse_workbook(data)
    attach_seeds(data)
    changed_rows = mark_prefill_changes(data, sent) if sent is not None else 0
    preview(Context(db, settings, data_source, current.user.id), data)

    batch = BaselineImportBatch(
        file_name=file_name,
        file_size=len(content),
        file_sha256=sha256,
        data_source=data_source,
        status="preview",
        form_kind=FORM_KIND,
        sent_file_sha256=(
            hashlib.sha256(sent_content).hexdigest() if sent_content is not None else None
        ),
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
    for name in ALL_SHEET_ORDER:
        rows = data.sheets.get(name)
        if not rows:
            continue
        db.add(
            BaselineImportSheet(
                batch_id=batch.id,
                sheet_name=name,
                status="preview",
                excluded_rows=0,
                **_counts(rows),
            )
        )
        db.execute(
            insert(BaselineImportRow),
            [
                {
                    "batch_id": batch.id,
                    "sheet_name": name,
                    "row_number": r.row_number,
                    "raw_values": r.raw_values,
                    "parsed": None if r.errors else r.values,
                    "errors": r.errors,
                    "warnings": r.warnings,
                    "is_valid": not r.errors,
                    "action": None if r.errors else r.action,
                    "changes": None if r.errors else r.changes,
                }
                for r in rows
            ],
        )
    record_audit(
        db,
        ctx,
        action="request_import.uploaded",
        target_type="baseline_import_batch",
        target_id=batch.id,
        actor_user_id=current.user.id,
        after={
            **batch_snapshot(batch),
            "sheets": {name: len(rows) for name, rows in data.sheets.items()},
            "error_rows": sum(1 for rows in data.sheets.values() for r in rows if r.errors),
            "sent_file_compared": sent is not None,
            "prefill_changed_rows": changed_rows,
        },
    )
    db.commit()
    return _out(db, batch.id, current)


@router.get("/request-imports")
def list_request_imports(
    _: Reader,
    db: Db,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> BaselineBatchPage:
    """자료 요청 표 업로드 이력. 최신순."""
    return batch_page(db, FORM_KIND, page, page_size)


@router.get("/request-imports/{batch_id}")
def get_request_import(batch_id: int, current: Reader, db: Db) -> BaselineBatchOut:
    return _out(db, batch_id, current)


@router.get("/request-imports/{batch_id}/rows")
def list_request_import_rows(
    batch_id: int,
    current: Reader,
    db: Db,
    sheet: str,
    row_filter: Annotated[RowFilter, Query(alias="filter")] = "all",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> BaselineRowPage:
    """시트 줄별 검증 결과. filter=warnings면 경고(미리 채운 칸이 바뀐 줄 포함)가 있는 줄만."""
    _out(db, batch_id, current)
    if sheet not in SHEET_BY_NAME:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=UNKNOWN_SHEET_DETAIL)
    hidden = set() if can_view_prices(current.user.role) else set(_headers(sheet)[1])
    page_out = row_page(db, batch_id, sheet, row_filter, page, page_size, hidden)
    if hidden:
        # 변경 전후에도 금액이 들어 있다(실제 원가·단가). 금액 열람 권한이 없으면 통째로 뺀다
        for item in page_out.items:
            item.changes = None
    return page_out


def _confirm(
    ctx: Context,
    batch: BaselineImportBatch,
    sheets: list[BaselineImportSheet],
    *,
    exclude: bool,
) -> tuple[Failure | None, dict[str, dict[str, int]], str | None]:
    """(다시 넣어 보다 실패한 것, 시트별 건수, 오류 줄 때문에 막힌 시트)"""
    counts: dict[str, dict[str, int]] = {}
    now = ctx.db.execute(select(func.now())).scalar_one()
    for sheet in sorted(sheets, key=lambda s: _order(s.sheet_name)):
        stored = list(
            ctx.db.scalars(
                select(BaselineImportRow)
                .where(
                    BaselineImportRow.batch_id == batch.id,
                    BaselineImportRow.sheet_name == sheet.sheet_name,
                )
                .order_by(BaselineImportRow.row_number)
                .with_for_update()
            )
        )
        if any(not r.is_valid for r in stored) and not exclude:
            return None, counts, sheet.sheet_name
        failures = []
        result = {"insert": 0, "update": 0, "unchanged": 0}
        for row in stored:
            if not row.is_valid or row.parsed is None:
                row.excluded = True
                continue
            try:
                outcome = apply_row(ctx, sheet.sheet_name, row.parsed)
            except RowRejected as exc:
                failures.append((row.row_number, str(exc)))
                continue
            row.action = outcome.action
            row.changes = outcome.changes or None
            result[outcome.action] += 1
        if failures:
            return Failure(sheet.sheet_name, failures), counts, None
        sheet.insert_rows = result["insert"]
        sheet.update_rows = result["update"]
        sheet.unchanged_rows = result["unchanged"]
        sheet.excluded_rows = sum(1 for r in stored if r.excluded)
        sheet.status = "confirmed"
        sheet.confirmed_by = ctx.actor_id
        sheet.confirmed_at = now
        counts[sheet.sheet_name] = {**result, "excluded": sheet.excluded_rows}
    return None, counts, None


def _record_failure(db: Session, batch_id: int, failure: Failure) -> None:
    """확정을 되돌린 뒤, 넣지 못한 줄에 오류를 적는다(미리보기 상태는 그대로)."""
    messages = dict(failure.errors)
    rows = db.scalars(
        select(BaselineImportRow).where(
            BaselineImportRow.batch_id == batch_id,
            BaselineImportRow.sheet_name == failure.sheet,
            BaselineImportRow.row_number.in_(messages),
        )
    )
    for row in rows:
        row.errors = [*row.errors, {"field": None, "message": messages[row.row_number]}]
        row.is_valid = False
        row.parsed = None
        row.action = None
        row.changes = None
    sheet = db.scalars(
        select(BaselineImportSheet).where(
            BaselineImportSheet.batch_id == batch_id,
            BaselineImportSheet.sheet_name == failure.sheet,
        )
    ).one()
    sheet.error_rows += len(messages)


@router.post("/request-imports/{batch_id}/confirm", responses={409: {"model": ConfirmRejected}})
def confirm_request_import(
    batch_id: int,
    body: RequestConfirm,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> Any:
    """고른 시트를 한 transaction에서 다시 넣어 보고 저장한다."""
    db.execute(select(func.pg_advisory_xact_lock(REQUEST_CONFIRM_LOCK_KEY)))
    batch = lock_batch(db, batch_id, FORM_KIND)
    if batch.status != "preview":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_PREVIEW_DETAIL)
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

    audit = AuditContext.from_request(request)
    ctx = Context(db, settings, batch.data_source, current.user.id, batch.id)
    try:
        failure, counts, blocked = _confirm(ctx, batch, sheets, exclude=body.exclude_error_rows)
        if failure is None and blocked is None:
            finish_batch(db, batch)
            db.flush()
    except IntegrityError:
        db.rollback()
        logger.warning("request import confirm conflict: IntegrityError")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CONFLICT_DETAIL) from None

    if blocked is not None:
        db.rollback()
        rejected = ConfirmRejected(
            detail=f"{blocked} 시트에 오류 줄이 있어 확정할 수 없습니다.",
            code="has_errors",
            sheet=blocked,
            new_error_rows=0,
        )
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content=rejected.model_dump())
    if failure is not None:
        db.rollback()
        db.execute(select(func.pg_advisory_xact_lock(REQUEST_CONFIRM_LOCK_KEY)))
        _record_failure(db, batch_id, failure)
        record_audit(
            db,
            audit,
            action="request_import.confirm_rejected",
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

    record_audit(
        db,
        audit,
        action="request_import.confirmed",
        target_type="baseline_import_batch",
        target_id=batch.id,
        actor_user_id=current.user.id,
        after={
            **batch_snapshot(batch),
            "exclude_error_rows": body.exclude_error_rows,
            "sheets": counts,
        },
    )
    db.commit()
    return _out(db, batch.id, current)


@router.post("/request-imports/{batch_id}/cancel")
def cancel_request_import(
    batch_id: int, request: Request, current: Writer, db: Db
) -> BaselineBatchOut:
    """확정하지 않은 시트를 모두 취소한다. 이미 확정한 시트는 되돌리지 않는다."""
    batch = lock_batch(db, batch_id, FORM_KIND)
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
        action="request_import.cancelled",
        target_type="baseline_import_batch",
        target_id=batch.id,
        actor_user_id=current.user.id,
        before=before,
        after=batch_snapshot(batch),
    )
    db.commit()
    return _out(db, batch.id, current)
