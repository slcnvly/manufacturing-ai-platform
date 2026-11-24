"""견적서 API (QTE-03). 업무 로직은 app/qte_quote_doc.py.

권한: 작성은 QTE 쓰기 + can_view_prices(admin·estimator), 조회는 QTE 읽기 + can_view_prices
(admin·production·estimator). 권한 검사는 존재 확인보다 먼저 한다(금액·존재 여부를 알려주지 않음).
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.config import Settings, get_settings
from app.db import get_db
from app.models import CadFile, QuoteDocument, User
from app.permissions import can_view_prices, require_permission
from app.qte_bom_api import BOM_NOT_FOUND, PRICE_FORBIDDEN
from app.qte_quote_doc import QuoteNotFound, create, snapshot

router = APIRouter(prefix="/qte", tags=["qte"])

DOCUMENT_NOT_FOUND = "견적서를 찾을 수 없습니다."
MAX_QUANTITY = 100_000

ReadUser = Annotated[CurrentUser, Depends(require_permission("QTE", "read"))]
WriteUser = Annotated[CurrentUser, Depends(require_permission("QTE", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def _num(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.normalize():f}"


class QuoteDocumentIn(BaseModel):
    quantity: int = Field(ge=1, le=MAX_QUANTITY)
    customer_name: str | None = Field(default=None, max_length=200)
    remarks: str | None = Field(default=None, max_length=500)

    @field_validator("customer_name", "remarks")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class QuoteDocumentOut(BaseModel):
    id: int
    quote_no: str
    bom_id: int
    file_id: int
    file_name: str
    customer_name: str | None
    quantity: int
    unit_price: str | None
    total_amount: str | None
    cost_status: str
    needs_review: bool
    notes: list[str]
    # 견적 구조의 금액 구성(1대 기준). 공정 공수 구조의 견적서는 빈 값
    breakdown: dict[str, Any]
    valid_until: date
    remarks: str | None
    data_source: str
    created_by: str
    created_at: datetime


def _require_prices(current: CurrentUser) -> None:
    if not can_view_prices(current.user.role):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=PRICE_FORBIDDEN)


def _out(db: Session, document: QuoteDocument) -> QuoteDocumentOut:
    cad_file = db.get(CadFile, document.file_id)
    creator = db.get(User, document.created_by)
    assert cad_file is not None and creator is not None
    return QuoteDocumentOut(
        id=document.id,
        quote_no=document.quote_no,
        bom_id=document.bom_id,
        file_id=document.file_id,
        file_name=cad_file.file_name,
        customer_name=document.customer_name,
        quantity=document.quantity,
        unit_price=_num(document.unit_price),
        total_amount=_num(document.total_amount),
        cost_status=document.cost_status,
        needs_review=document.needs_review,
        notes=document.notes,
        breakdown=document.breakdown,
        valid_until=document.valid_until,
        remarks=document.remarks,
        data_source=document.data_source,
        created_by=creator.display_name,
        created_at=document.created_at,
    )


@router.post("/boms/{bom_id}/quote-documents", status_code=status.HTTP_201_CREATED)
def create_document(
    bom_id: int,
    body: QuoteDocumentIn,
    request: Request,
    current: WriteUser,
    db: Db,
    settings: AppSettings,
) -> QuoteDocumentOut:
    _require_prices(current)
    try:
        document = create(
            db,
            settings,
            bom_id,
            current.user.id,
            quantity=body.quantity,
            customer_name=body.customer_name,
            remarks=body.remarks,
        )
    except QuoteNotFound as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=BOM_NOT_FOUND) from exc
    record_audit(
        db,
        AuditContext.from_request(request),
        action="quote_document.created",
        target_type="quote_document",
        target_id=document.id,
        actor_user_id=current.user.id,
        after=snapshot(document),
    )
    db.commit()
    db.refresh(document)
    return _out(db, document)


@router.get("/boms/{bom_id}/quote-documents")
def list_documents(bom_id: int, current: ReadUser, db: Db) -> list[QuoteDocumentOut]:
    _require_prices(current)
    documents = db.scalars(
        select(QuoteDocument)
        .where(QuoteDocument.bom_id == bom_id)
        .order_by(QuoteDocument.id.desc())
    ).all()
    return [_out(db, d) for d in documents]


@router.get("/quote-documents/{document_id}")
def get_document(document_id: int, current: ReadUser, db: Db) -> QuoteDocumentOut:
    _require_prices(current)
    document = db.get(QuoteDocument, document_id)
    if document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=DOCUMENT_NOT_FOUND)
    return _out(db, document)
