"""수주 엑셀 업로드(HUB-01)와 수주 조회(HUB-02) API.

권한: 조회는 HUB 읽기, 업로드·확정·취소는 HUB 쓰기(V0.5 권한표에서는 admin만).
업로드 원본은 DB(order_import_files)에 저장하고 API로 내려주지 않는다.
"""

import hashlib
import logging
from datetime import date, datetime
from decimal import Decimal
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
from pydantic import BaseModel
from sqlalchemy import func, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import profile_for
from app.config import Settings, get_settings
from app.db import get_db
from app.dsh_charts import date_check_needed
from app.list_summary import focus_conditions
from app.models import (
    ACTIVE_IMPORT_STATUSES,
    Customer,
    Item,
    OrderImportBatch,
    OrderImportFile,
    OrderImportRow,
    ProductionOrder,
    SalesOrder,
    User,
)
from app.order_delivery import (
    existing_errors,
    is_delivery_row,
    notices,
    read_delivery_sheet,
    validate_delivery_row,
)
from app.order_delivery import headers as delivery_headers
from app.order_excel import (
    HEADERS,
    FileRejected,
    UploadLimits,
    check_file_name,
    inspect_container,
    read_sheet,
    safe_file_name,
    validate_row,
)
from app.order_import import (
    ORDER_CONFIRM_LOCK_KEY,
    ValidatedRow,
    confirm_batch,
    confirmed_key_errors,
    duplicate_key_errors_in_file,
    merge_errors,
    reference_errors,
)
from app.permissions import can_view_prices, require_action, require_permission
from app.trace import completed_shipments, local_date

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/hub", tags=["hub"])

MAX_PAGE_SIZE = 200
# 공통 템플릿에서 금액 권한이 있어야 보이는 열
PRICE_HEADER = "단가"
# multipart 경계·필드 등 파일 외 본문 여유분(Content-Length 사전 검사용)
MULTIPART_OVERHEAD_BYTES = 64 * 1024

BATCH_NOT_FOUND_DETAIL = "업로드 배치를 찾을 수 없습니다."
NOT_PREVIEW_DETAIL = "미리보기 상태인 배치만 확정하거나 취소할 수 있습니다."
HAS_ERRORS_DETAIL = "오류 행이 있어 확정할 수 없습니다. 엑셀을 고쳐 다시 업로드해 주세요."
REVALIDATION_FAILED_DETAIL = (
    "확정 전 재검증에서 오류가 발견되어 확정하지 않았습니다. "
    "오류 행을 확인한 뒤 취소하고 다시 업로드해 주세요."
)
CONFLICT_DETAIL = "다른 확정과 충돌했습니다. 다시 시도해 주세요."
SYNTHETIC_ONLY_DETAIL = "이 환경에는 실제 데이터 등급의 파일을 올릴 수 없습니다."
ENV_MISMATCH_DETAIL = "현재 데이터 환경과 다른 출처 등급의 파일은 올릴 수 없습니다."

UploadDataSource = Literal["synthetic", "real"]

Reader = Annotated[CurrentUser, Depends(require_permission("HUB", "read"))]
# 수주 엑셀 올리기·확정·취소는 동작 권한으로 본다(관리자와 견적 담당)
Writer = Annotated[CurrentUser, Depends(require_action("order_import.write"))]
Db = Annotated[Session, Depends(get_db)]


class BatchOut(BaseModel):
    id: int
    file_name: str
    file_size: int
    file_sha256: str
    sheet_name: str
    data_source: str
    status: str
    total_rows: int
    valid_rows: int
    error_rows: int
    uploaded_by_login_id: str | None
    uploaded_at: datetime
    confirmed_by_login_id: str | None
    confirmed_at: datetime | None
    cancelled_by_login_id: str | None
    cancelled_at: datetime | None


class BatchPage(BaseModel):
    items: list[BatchOut]
    total: int
    page: int
    page_size: int


class RowError(BaseModel):
    field: str | None
    message: str


class RowOut(BaseModel):
    row_number: int
    raw_values: dict[str, str]
    errors: list[RowError]
    # 오류는 아니지만 사람이 볼 것(날짜 확인 필요 등). 확정을 막지 않는다
    notices: list[str]
    is_valid: bool


class RowPage(BaseModel):
    items: list[RowOut]
    total: int
    page: int
    page_size: int
    # 이 파일의 양식에 있는 열(화면에 보이는 순서). 단가는 금액 권한이 있을 때만
    columns: list[str]
    # 파일 전체에서 "날짜 확인 필요"인 줄 수와 중량 합계(납기·출하일 양식만. 아니면 0·null)
    date_check_count: int
    total_weight_kg: Decimal | None


class ConfirmRejected(BaseModel):
    detail: str
    code: Literal["revalidation_failed"]
    new_error_rows: int


class SalesOrderOut(BaseModel):
    id: int
    order_no: str
    line_no: int
    order_date: date
    customer_code: str
    customer_name: str
    item_code: str
    item_name: str
    quantity: Decimal
    unit: str
    unit_price: Decimal | None
    due_date: date | None
    drawing_no: str | None
    quote_no: str | None
    remarks: str | None
    batch_id: int
    data_source: str
    # 이 수주번호의 출하가 모두 나간 날(업무 시간대). 없으면 null
    shipped_on: date | None
    # 수주일이 납기나 출하일보다 뒤여서 사람이 확인할 건
    date_check_needed: bool


class SalesOrderPage(BaseModel):
    # 거짓이면 단가를 볼 수 없는 역할이다(unit_price는 항상 null)
    prices_visible: bool
    items: list[SalesOrderOut]
    total: int
    page: int
    page_size: int


def _batch_snapshot(batch: OrderImportBatch) -> dict[str, Any]:
    # 키 이름에 "hash"가 들어가면 감사 로그에서 제거되므로 file_sha256으로 둔다.
    return {
        "id": batch.id,
        "file_name": batch.file_name,
        "file_sha256": batch.file_sha256,
        "sheet_name": batch.sheet_name,
        "data_source": batch.data_source,
        "status": batch.status,
        "total_rows": batch.total_rows,
        "valid_rows": batch.valid_rows,
        "error_rows": batch.error_rows,
    }


def _batch_query() -> Any:
    uploader = aliased(User)
    confirmer = aliased(User)
    canceller = aliased(User)
    return (
        select(OrderImportBatch, uploader.login_id, confirmer.login_id, canceller.login_id)
        .outerjoin(uploader, uploader.id == OrderImportBatch.uploaded_by)
        .outerjoin(confirmer, confirmer.id == OrderImportBatch.confirmed_by)
        .outerjoin(canceller, canceller.id == OrderImportBatch.cancelled_by)
    )


def _batch_out(row: Any) -> BatchOut:
    batch, uploaded_by, confirmed_by, cancelled_by = row
    return BatchOut(
        id=batch.id,
        file_name=batch.file_name,
        file_size=batch.file_size,
        file_sha256=batch.file_sha256,
        sheet_name=batch.sheet_name,
        data_source=batch.data_source,
        status=batch.status,
        total_rows=batch.total_rows,
        valid_rows=batch.valid_rows,
        error_rows=batch.error_rows,
        uploaded_by_login_id=uploaded_by,
        uploaded_at=batch.uploaded_at,
        confirmed_by_login_id=confirmed_by,
        confirmed_at=batch.confirmed_at,
        cancelled_by_login_id=cancelled_by,
        cancelled_at=batch.cancelled_at,
    )


def _load_batch_out(db: Session, batch_id: int) -> BatchOut:
    row = db.execute(
        _batch_query()
        .where(OrderImportBatch.id == batch_id)
        .execution_options(populate_existing=True)
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=BATCH_NOT_FOUND_DETAIL)
    return _batch_out(row)


def _lock_batch(db: Session, batch_id: int) -> OrderImportBatch:
    batch = db.scalars(
        select(OrderImportBatch)
        .where(OrderImportBatch.id == batch_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=BATCH_NOT_FOUND_DETAIL)
    return batch


def _limits(settings: Settings) -> UploadLimits:
    return UploadLimits(
        max_uncompressed_bytes=settings.order_upload_max_uncompressed_bytes,
        max_compression_ratio=settings.order_upload_max_compression_ratio,
        max_rows=settings.order_upload_max_rows,
    )


def _too_large(settings: Settings) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail=f"파일 크기가 상한({settings.order_upload_max_file_bytes:,} 바이트)을 넘습니다.",
    )


def _check_data_source(data_source: str, settings: Settings) -> None:
    # 출처 등급은 현재 데이터 환경과 같아야 한다(등급이 다른 데이터를 섞지 않는다) [가정].
    if data_source == settings.data_kind:
        return
    detail = (
        SYNTHETIC_ONLY_DETAIL
        if settings.data_kind == "synthetic" and data_source == "real"
        else ENV_MISMATCH_DETAIL
    )
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


@router.post("/order-imports", status_code=status.HTTP_201_CREATED)
def upload_order_file(
    request: Request,
    current: Writer,
    db: Db,
    settings: Annotated[Settings, Depends(get_settings)],
    file: Annotated[UploadFile, File()],
    data_source: Annotated[UploadDataSource, Form()],
) -> BatchOut:
    """업로드 → 형식·기준정보·중복 검증 → 미리보기 배치 저장. 확정은 별도 요청."""
    max_bytes = settings.order_upload_max_file_bytes
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdecimal():
        if int(declared) > max_bytes + MULTIPART_OVERHEAD_BYTES:
            raise _too_large(settings)
    _check_data_source(data_source, settings)

    file_name = safe_file_name(file.filename)
    ctx = AuditContext.from_request(request)
    content = file.file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise _too_large(settings)
    sha256 = hashlib.sha256(content).hexdigest()

    try:
        check_file_name(file.filename)
        existing = db.execute(
            select(OrderImportBatch.id, OrderImportBatch.status).where(
                OrderImportBatch.file_sha256 == sha256,
                OrderImportBatch.status.in_(ACTIVE_IMPORT_STATUSES),
            )
        ).first()
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"같은 파일이 이미 업로드되어 있습니다(배치 #{existing.id}). "
                "다시 올리려면 기존 배치를 취소해 주세요.",
            )
        limits = _limits(settings)
        inspect_container(content, limits)
        form = profile_for(settings).delivery_form
        delivery = None if form is None else read_delivery_sheet(content, form, limits)
        sheet = delivery or read_sheet(content, limits)
    except FileRejected as exc:
        db.rollback()
        record_audit(
            db,
            ctx,
            action="order_import.rejected",
            target_type="order_import_batch",
            actor_user_id=current.user.id,
            after={"file_name": file_name, "file_sha256": sha256, "reason": str(exc)},
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from None

    rows: list[ValidatedRow] = []
    for row_number, cells in sheet.rows:
        result = (
            validate_delivery_row(cells, form)
            if form is not None and delivery is not None
            else validate_row(cells)
        )
        rows.append(ValidatedRow(row_number, result.raw_values, result.values, result.errors))
    merge_errors(
        rows,
        duplicate_key_errors_in_file(rows),
        reference_errors(db, rows, data_source=data_source, lock=False),
        confirmed_key_errors(db, rows),
    )
    if form is not None and delivery is not None:
        merge_errors(rows, existing_errors(db, rows, form, data_source=data_source))
    error_rows = sum(1 for r in rows if r.errors)

    batch = OrderImportBatch(
        file_name=file_name,
        file_size=len(content),
        file_sha256=sha256,
        sheet_name=sheet.sheet_name[:100],
        data_source=data_source,
        status="validating",
        total_rows=len(rows),
        valid_rows=len(rows) - error_rows,
        error_rows=error_rows,
        uploaded_by=current.user.id,
    )
    db.add(batch)
    try:
        db.flush()
    except IntegrityError:
        # 같은 파일을 동시에 올린 경우(부분 고유 인덱스)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="같은 파일이 이미 업로드되어 있습니다."
        ) from None
    db.add(OrderImportFile(batch_id=batch.id, content=content))
    db.execute(
        insert(OrderImportRow),
        [
            {
                "batch_id": batch.id,
                "row_number": r.row_number,
                "raw_values": r.raw_values,
                "parsed": None if r.errors else r.values,
                "errors": r.errors,
                "is_valid": not r.errors,
            }
            for r in rows
        ],
    )
    # 검증은 이 요청 안에서 끝나므로 "검증 중"은 transaction 안에서만 존재한다.
    batch.status = "preview"
    record_audit(
        db,
        ctx,
        action="order_import.uploaded",
        target_type="order_import_batch",
        target_id=batch.id,
        actor_user_id=current.user.id,
        after=_batch_snapshot(batch),
    )
    db.commit()
    return _load_batch_out(db, batch.id)


@router.get("/order-imports")
def list_order_imports(
    _: Reader,
    db: Db,
    batch_status: Annotated[str | None, Query(alias="status")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> BatchPage:
    """업로드 이력. 최신순."""
    conditions = []
    if batch_status is not None:
        conditions.append(OrderImportBatch.status == batch_status)
    total = db.scalar(select(func.count()).select_from(OrderImportBatch).where(*conditions)) or 0
    rows = db.execute(
        _batch_query()
        .where(*conditions)
        .order_by(OrderImportBatch.uploaded_at.desc(), OrderImportBatch.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    return BatchPage(
        items=[_batch_out(r) for r in rows], total=total, page=page, page_size=page_size
    )


@router.get("/order-imports/{batch_id}")
def get_order_import(batch_id: int, _: Reader, db: Db) -> BatchOut:
    return _load_batch_out(db, batch_id)


@router.get("/order-imports/{batch_id}/rows")
def list_order_import_rows(
    batch_id: int,
    current: Reader,
    db: Db,
    settings: Annotated[Settings, Depends(get_settings)],
    errors_only: bool = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> RowPage:
    """행별 검증 결과(미리보기). 엑셀 행 번호 순."""
    _load_batch_out(db, batch_id)
    conditions = [OrderImportRow.batch_id == batch_id]
    if errors_only:
        conditions.append(OrderImportRow.is_valid.is_(False))
    total = db.scalar(select(func.count()).select_from(OrderImportRow).where(*conditions)) or 0
    rows = db.scalars(
        select(OrderImportRow)
        .where(*conditions)
        .order_by(OrderImportRow.row_number)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    everything = db.execute(
        select(OrderImportRow.raw_values, OrderImportRow.parsed).where(
            OrderImportRow.batch_id == batch_id
        )
    ).all()
    form = profile_for(settings).delivery_form
    is_delivery = bool(everything) and is_delivery_row(form, everything[0].raw_values)
    columns = list(delivery_headers(form)) if form is not None and is_delivery else list(HEADERS)
    if not can_view_prices(current.user.role):
        columns = [c for c in columns if c != PRICE_HEADER]
    parsed = [r.parsed for r in everything if r.parsed is not None] if is_delivery else []
    items = [
        RowOut(
            row_number=r.row_number,
            raw_values={k: v for k, v in r.raw_values.items() if k in columns},
            errors=[RowError.model_validate(e) for e in r.errors],
            notices=notices(r.parsed),
            is_valid=r.is_valid,
        )
        for r in rows
    ]
    return RowPage(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        columns=columns,
        date_check_count=sum(1 for p in parsed if notices(p)),
        total_weight_kg=sum((Decimal(p["quantity"]) for p in parsed), Decimal(0))
        if parsed
        else None,
    )


@router.post(
    "/order-imports/{batch_id}/confirm",
    responses={409: {"model": ConfirmRejected}},
)
def confirm_order_import(
    batch_id: int,
    request: Request,
    current: Writer,
    db: Db,
    settings: Annotated[Settings, Depends(get_settings)],
) -> Any:
    """하나의 transaction에서 재검증 후 저장. 재검증 오류면 409(code=revalidation_failed)."""
    # 확정 작업을 직렬화한다. lock은 이 transaction이 끝날 때 풀린다.
    db.execute(select(func.pg_advisory_xact_lock(ORDER_CONFIRM_LOCK_KEY)))
    batch = _lock_batch(db, batch_id)
    if batch.status != "preview":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_PREVIEW_DETAIL)
    if batch.error_rows > 0:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=HAS_ERRORS_DETAIL)

    before = _batch_snapshot(batch)
    ctx = AuditContext.from_request(request)
    try:
        result = confirm_batch(
            db, batch, actor_id=current.user.id, form=profile_for(settings).delivery_form
        )
    except IntegrityError:
        # 납기·출하일 양식은 저장하면서 번호를 매긴다(다른 화면이 같은 번호를 막 쓴 경우)
        db.rollback()
        logger.warning("order import confirm conflict: IntegrityError")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CONFLICT_DETAIL) from None
    if not result.confirmed:
        record_audit(
            db,
            ctx,
            action="order_import.confirm_rejected",
            target_type="order_import_batch",
            target_id=batch.id,
            actor_user_id=current.user.id,
            before=before,
            after=_batch_snapshot(batch),
        )
        db.commit()
        rejected = ConfirmRejected(
            detail=REVALIDATION_FAILED_DETAIL,
            code="revalidation_failed",
            new_error_rows=result.new_error_rows,
        )
        return JSONResponse(status_code=status.HTTP_409_CONFLICT, content=rejected.model_dump())
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        logger.warning("order import confirm conflict: IntegrityError")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CONFLICT_DETAIL) from None
    record_audit(
        db,
        ctx,
        action="order_import.confirmed",
        target_type="order_import_batch",
        target_id=batch.id,
        actor_user_id=current.user.id,
        before=before,
        after={**_batch_snapshot(batch), "saved_rows": result.saved_rows},
    )
    db.commit()
    return _load_batch_out(db, batch.id)


@router.post("/order-imports/{batch_id}/cancel")
def cancel_order_import(batch_id: int, request: Request, current: Writer, db: Db) -> BatchOut:
    """미리보기 배치를 취소한다. 확정된 배치는 취소할 수 없다 [가정]."""
    batch = _lock_batch(db, batch_id)
    if batch.status != "preview":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_PREVIEW_DETAIL)
    before = _batch_snapshot(batch)
    db.execute(
        update(OrderImportBatch)
        .where(OrderImportBatch.id == batch.id)
        .values(status="cancelled", cancelled_by=current.user.id, cancelled_at=func.now())
        .execution_options(synchronize_session="fetch")
    )
    record_audit(
        db,
        AuditContext.from_request(request),
        action="order_import.cancelled",
        target_type="order_import_batch",
        target_id=batch.id,
        actor_user_id=current.user.id,
        before=before,
        after=_batch_snapshot(batch),
    )
    db.commit()
    return _load_batch_out(db, batch.id)


@router.get("/sales-orders")
def list_sales_orders(
    current: Reader,
    db: Db,
    settings: Annotated[Settings, Depends(get_settings)],
    order_date_from: date | None = None,
    order_date_to: date | None = None,
    customer_code: str | None = None,
    item_code: str | None = None,
    batch_id: int | None = None,
    focus: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> SalesOrderPage:
    """확정된 수주 조회(HUB-02). 기간은 수주일자 기준 from 이상 to 이하.

    focus는 화면 위 요약의 칸(app/list_summary.py)이다.
    """
    conditions: list[Any] = focus_conditions("sales_orders", focus, db, settings)
    if order_date_from is not None:
        conditions.append(SalesOrder.order_date >= order_date_from)
    if order_date_to is not None:
        conditions.append(SalesOrder.order_date <= order_date_to)
    if customer_code:
        conditions.append(Customer.customer_code == customer_code.strip())
    if item_code:
        conditions.append(Item.item_code == item_code.strip())
    if batch_id is not None:
        conditions.append(SalesOrder.batch_id == batch_id)

    base = (
        select(SalesOrder, Customer, Item)
        .join(Customer, Customer.id == SalesOrder.customer_id)
        .join(Item, Item.id == SalesOrder.item_id)
        .where(*conditions)
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(
        base.order_by(SalesOrder.order_date.desc(), SalesOrder.order_no, SalesOrder.line_no)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    visible = can_view_prices(current.user.role)
    done = completed_shipments()
    shipped: dict[str, date | None] = {
        order_no: day
        for order_no, day in db.execute(
            select(ProductionOrder.order_no, func.max(local_date(done.c.shipped_at)))
            .outerjoin(done, done.c.production_order_id == ProductionOrder.id)
            .where(ProductionOrder.order_no.in_({order.order_no for order, _, _ in rows}))
            .group_by(ProductionOrder.order_no)
            .having(func.bool_and(done.c.shipped_at.is_not(None)))
        )
    }
    items = [
        SalesOrderOut(
            id=order.id,
            order_no=order.order_no,
            line_no=order.line_no,
            order_date=order.order_date,
            customer_code=customer.customer_code,
            customer_name=customer.customer_name,
            item_code=item.item_code,
            item_name=item.item_name,
            quantity=order.quantity,
            unit=order.unit,
            unit_price=order.unit_price if visible else None,
            due_date=order.due_date,
            drawing_no=order.drawing_no,
            quote_no=order.quote_no,
            remarks=order.remarks,
            batch_id=order.batch_id,
            data_source=order.data_source,
            shipped_on=shipped.get(order.order_no),
            date_check_needed=date_check_needed(
                order.order_date, order.due_date, shipped.get(order.order_no)
            ),
        )
        for order, customer, item in rows
    ]
    return SalesOrderPage(
        prices_visible=visible, items=items, total=total, page=page, page_size=page_size
    )
