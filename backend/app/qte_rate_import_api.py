"""kg 단가표 엑셀 올리기 (QTE-03). 현장 단위 견적 구조를 쓰는 회사에서만 열린다(없으면 404).

- 미리보기(mode=preview): 파일을 읽어 줄마다 값과 오류를 돌려준다. 아무것도 저장하지 않는다.
- 확정(mode=confirm): 같은 파일을 다시 올린다. 오류가 한 줄도 없을 때만 모든 줄을 넣는다
  (일부만 넣지 않는다).
- 금액 자료이므로 QTE 쓰기 + can_view_prices. 감사 로그에는 줄 수만 남긴다(단가 값은 남기지 않는다).
- 양식: 첫 시트, 첫 줄이 머리글(HEADERS 순서 그대로). 거래처 코드가 비면 일반 단가다.
"""

import io
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from openpyxl import load_workbook
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.config import Settings, get_settings
from app.db import get_db
from app.models import Customer, MemberSpec, WeightRate
from app.order_excel import (
    FileRejected,
    UploadLimits,
    _is_blank,
    _parse_date,
    _parse_decimal,
    check_file_name,
    display_value,
    inspect_container,
)
from app.permissions import require_permission
from app.qte_site_api import WeightRateIn, _engine, _price_role

router = APIRouter(prefix="/qte", tags=["qte"])

HEADERS = (
    "규격 코드",
    "거래처 코드",
    "적용 시작일",
    "적용 종료일",
    "kg당 자재원가",
    "kg당 가공비",
    "kg당 조정",
)
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_ROWS = 2000
LIMITS = UploadLimits(
    max_uncompressed_bytes=20 * 1024 * 1024, max_compression_ratio=100, max_rows=MAX_ROWS
)
HEADER_MISMATCH = "첫 줄의 머리글이 양식과 다릅니다: " + ", ".join(HEADERS)
UNREADABLE = "엑셀 파일을 읽을 수 없습니다. xlsx로 다시 저장해서 올려 주세요."
HAS_ERRORS = "오류가 있는 줄이 있어 아무것도 넣지 않았습니다. 고친 파일을 다시 올려 주세요."
EMPTY = "넣을 줄이 없습니다."

WriteUser = Annotated[CurrentUser, Depends(require_permission("QTE", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


class ImportRowOut(BaseModel):
    row_no: int
    values: dict[str, str]
    errors: list[str]


class ImportOut(BaseModel):
    mode: str
    row_count: int
    error_row_count: int
    saved_count: int
    rows: list[ImportRowOut]


def _read_rows(content: bytes) -> list[tuple[int, tuple[Any, ...]]]:
    inspect_container(content, LIMITS)
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception:
        raise FileRejected(UNREADABLE) from None
    try:
        sheet = workbook.worksheets[0]
        rows: list[tuple[int, tuple[Any, ...]]] = []
        for number, cells in enumerate(sheet.iter_rows(values_only=True), start=1):
            width = tuple(cells[: len(HEADERS)]) + (None,) * (len(HEADERS) - len(cells))
            if number == 1:
                if tuple(str(c or "").strip() for c in width) != HEADERS:
                    raise FileRejected(HEADER_MISMATCH)
                continue
            if all(_is_blank(c) for c in width):
                continue
            if len(rows) >= MAX_ROWS:
                raise FileRejected(f"줄 수가 상한({MAX_ROWS:,}줄)을 넘습니다.")
            rows.append((number, width))
        return rows
    except FileRejected:
        raise
    except Exception:
        raise FileRejected(UNREADABLE) from None
    finally:
        workbook.close()


def _text(value: Any) -> str | None:
    return None if _is_blank(value) else str(value).strip()


def _check_row(
    db: Session, kind: str, cells: tuple[Any, ...], seen: set[tuple[int, int | None, date]]
) -> tuple[WeightRate | None, list[str]]:
    errors: list[str] = []
    numbers: dict[str, Decimal | None] = {}
    for header, cell in zip(HEADERS[4:], cells[4:], strict=True):
        value, error = _parse_decimal(cell)
        if error:
            errors.append(f"{header}: {error}")
        numbers[header] = value
    dates: dict[str, date | None] = {}
    for header, cell in zip(HEADERS[2:4], cells[2:4], strict=True):
        day, error = _parse_date(cell)
        if error:
            errors.append(f"{header}: {error}")
        dates[header] = day
    spec_code, customer_code = _text(cells[0]), _text(cells[1])
    for header, missing in (
        ("규격 코드", spec_code is None),
        ("적용 시작일", dates["적용 시작일"] is None),
        ("kg당 자재원가", numbers["kg당 자재원가"] is None),
        ("kg당 가공비", numbers["kg당 가공비"] is None),
    ):
        if missing and not any(e.startswith(header) for e in errors):
            errors.append(f"{header}: 필수 값이 비어 있습니다.")
    if errors:
        return None, errors
    try:
        body = WeightRateIn(
            spec_code=spec_code or "",
            customer_code=customer_code,
            valid_from=dates["적용 시작일"],
            valid_to=dates["적용 종료일"],
            material_cost_per_kg=numbers["kg당 자재원가"],
            processing_cost_per_kg=numbers["kg당 가공비"],
            adjustment_per_kg=numbers["kg당 조정"] or Decimal(0),
        )
    except ValidationError as exc:
        return None, [str(e["msg"]).removeprefix("Value error, ") for e in exc.errors()]
    spec = db.scalar(
        select(MemberSpec).where(
            MemberSpec.spec_code == body.spec_code, MemberSpec.data_source == kind
        )
    )
    if spec is None:
        errors.append("규격 코드: 등록되지 않은 규격입니다.")
    customer = None
    if body.customer_code is not None:
        customer = db.scalar(
            select(Customer).where(
                Customer.customer_code == body.customer_code, Customer.data_source == kind
            )
        )
        if customer is None:
            errors.append("거래처 코드: 등록되지 않은 거래처입니다.")
    if errors or spec is None:
        return None, errors
    customer_id = None if customer is None else customer.id
    key = (spec.id, customer_id, body.valid_from)
    owner = (
        WeightRate.customer_id.is_(None)
        if customer_id is None
        else WeightRate.customer_id == customer_id
    )
    exists = db.scalar(
        select(WeightRate.id).where(
            WeightRate.data_source == kind,
            WeightRate.spec_id == spec.id,
            owner,
            WeightRate.valid_from == body.valid_from,
        )
    )
    if key in seen:
        errors.append("같은 규격·거래처·적용 시작일의 줄이 파일에 두 번 있습니다.")
    elif exists is not None:
        errors.append("같은 규격·거래처·적용 시작일의 단가가 이미 있습니다.")
    seen.add(key)
    if errors:
        return None, errors
    return (
        WeightRate(
            spec_id=spec.id,
            customer_id=customer_id,
            valid_from=body.valid_from,
            valid_to=body.valid_to,
            material_cost_per_kg=body.material_cost_per_kg,
            processing_cost_per_kg=body.processing_cost_per_kg,
            adjustment_per_kg=body.adjustment_per_kg,
            data_source=kind,
        ),
        [],
    )


@router.post("/weight-rates/import")
def import_weight_rates(
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
    file: Annotated[UploadFile, File()],
    mode: Annotated[Literal["preview", "confirm"], Form()],
) -> ImportOut:
    _engine(settings)
    _price_role(current)
    content = file.file.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"파일 크기가 상한({MAX_FILE_BYTES:,} 바이트)을 넘습니다.",
        )
    try:
        check_file_name(file.filename)
        rows = _read_rows(content)
    except FileRejected as rejected:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(rejected)) from None
    if not rows:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=EMPTY)
    seen: set[tuple[int, int | None, date]] = set()
    out: list[ImportRowOut] = []
    made: list[WeightRate] = []
    for number, cells in rows:
        rate, errors = _check_row(db, settings.data_kind, cells, seen)
        if rate is not None:
            made.append(rate)
        values = {h: display_value(c) for h, c in zip(HEADERS, cells, strict=True)}
        out.append(ImportRowOut(row_no=number, values=values, errors=errors))
    bad = sum(1 for row in out if row.errors)
    saved = 0
    if mode == "confirm":
        if bad:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=HAS_ERRORS)
        for rate in made:
            rate.created_by = current.user.id
            db.add(rate)
        db.flush()
        saved = len(made)
        record_audit(
            db,
            AuditContext.from_request(request),
            action="weight_rate.imported",
            target_type="weight_rate",
            actor_user_id=current.user.id,
            after={"row_count": saved},
        )
        db.commit()
    return ImportOut(
        mode=mode, row_count=len(out), error_row_count=bad, saved_count=saved, rows=out
    )
