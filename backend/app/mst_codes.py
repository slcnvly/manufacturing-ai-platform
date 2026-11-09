"""기준정보 코드관리 최소 범위(MST-03): 품목·거래처 등록, 조회, 사용 여부 변경.

V0.5에서는 수주가 참조하는 품목·거래처만 다룬다(공정·설비·창고 코드는 이후 작업).
삭제 API는 없다. 사용 중지(is_active=false)로 대신한다.
출처 등급(data_source)은 현재 데이터 환경(DATA_ENVIRONMENT) 값으로 저장한다.
"""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.config import Settings, get_settings
from app.db import get_db
from app.models import Customer, Item
from app.permissions import require_permission

router = APIRouter(prefix="/mst", tags=["mst"])

MAX_PAGE_SIZE = 200

Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Unit = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)]

Reader = Annotated[CurrentUser, Depends(require_permission("MST", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("MST", "write"))]
Db = Annotated[Session, Depends(get_db)]

DUPLICATE_ITEM_DETAIL = "이미 등록된 품목코드입니다."
DUPLICATE_CUSTOMER_DETAIL = "이미 등록된 거래처코드입니다."
ITEM_NOT_FOUND_DETAIL = "품목을 찾을 수 없습니다."
CUSTOMER_NOT_FOUND_DETAIL = "거래처를 찾을 수 없습니다."


class ItemCreate(BaseModel):
    item_code: Code
    item_name: Name
    default_unit: Unit


class CustomerCreate(BaseModel):
    customer_code: Code
    customer_name: Name


class ActiveUpdate(BaseModel):
    is_active: bool


class ItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    item_code: str
    item_name: str
    default_unit: str
    is_active: bool
    data_source: str
    created_at: datetime
    updated_at: datetime


class CustomerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    customer_code: str
    customer_name: str
    is_active: bool
    data_source: str
    created_at: datetime
    updated_at: datetime


class ItemPage(BaseModel):
    items: list[ItemOut]
    total: int
    page: int
    page_size: int


class CustomerPage(BaseModel):
    items: list[CustomerOut]
    total: int
    page: int
    page_size: int


def _item_snapshot(item: Item) -> dict[str, Any]:
    return {
        "id": item.id,
        "item_code": item.item_code,
        "item_name": item.item_name,
        "default_unit": item.default_unit,
        "is_active": item.is_active,
        "data_source": item.data_source,
    }


def _customer_snapshot(customer: Customer) -> dict[str, Any]:
    return {
        "id": customer.id,
        "customer_code": customer.customer_code,
        "customer_name": customer.customer_name,
        "is_active": customer.is_active,
        "data_source": customer.data_source,
    }


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def _not_found(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)


@router.get("/items")
def list_items(
    _: Reader,
    db: Db,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> ItemPage:
    total = db.scalar(select(func.count()).select_from(Item)) or 0
    items = db.scalars(
        select(Item).order_by(Item.item_code).limit(page_size).offset((page - 1) * page_size)
    ).all()
    return ItemPage(
        items=[ItemOut.model_validate(i) for i in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("/items", status_code=status.HTTP_201_CREATED)
def create_item(
    body: ItemCreate,
    request: Request,
    current: Writer,
    db: Db,
    settings: Annotated[Settings, Depends(get_settings)],
) -> ItemOut:
    if db.scalar(select(Item.id).where(Item.item_code == body.item_code)) is not None:
        raise _conflict(DUPLICATE_ITEM_DETAIL)
    item = Item(
        item_code=body.item_code,
        item_name=body.item_name,
        default_unit=body.default_unit,
        data_source=settings.data_environment,
        created_by=current.user.id,
        updated_by=current.user.id,
    )
    db.add(item)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise _conflict(DUPLICATE_ITEM_DETAIL) from None
    db.refresh(item)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="item.created",
        target_type="item",
        target_id=item.id,
        actor_user_id=current.user.id,
        after=_item_snapshot(item),
    )
    db.commit()
    return ItemOut.model_validate(item)


@router.patch("/items/{item_id}")
def update_item_active(
    item_id: int, body: ActiveUpdate, request: Request, current: Writer, db: Db
) -> ItemOut:
    """사용 여부 변경. 확정 중인 수주가 이 품목을 FOR SHARE로 잠그고 있으면 끝날 때까지 기다린다."""
    item = db.scalars(
        select(Item)
        .where(Item.id == item_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if item is None:
        raise _not_found(ITEM_NOT_FOUND_DETAIL)
    if item.is_active == body.is_active:
        db.rollback()
        return ItemOut.model_validate(item)
    before = _item_snapshot(item)
    db.execute(
        update(Item)
        .where(Item.id == item.id)
        .values(is_active=body.is_active, updated_by=current.user.id, updated_at=func.now())
        .execution_options(synchronize_session="fetch")
    )
    db.refresh(item)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="item.activated" if body.is_active else "item.deactivated",
        target_type="item",
        target_id=item.id,
        actor_user_id=current.user.id,
        before=before,
        after=_item_snapshot(item),
    )
    db.commit()
    return ItemOut.model_validate(item)


@router.get("/customers")
def list_customers(
    _: Reader,
    db: Db,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> CustomerPage:
    total = db.scalar(select(func.count()).select_from(Customer)) or 0
    customers = db.scalars(
        select(Customer)
        .order_by(Customer.customer_code)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    return CustomerPage(
        items=[CustomerOut.model_validate(c) for c in customers],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("/customers", status_code=status.HTTP_201_CREATED)
def create_customer(
    body: CustomerCreate,
    request: Request,
    current: Writer,
    db: Db,
    settings: Annotated[Settings, Depends(get_settings)],
) -> CustomerOut:
    exists = db.scalar(select(Customer.id).where(Customer.customer_code == body.customer_code))
    if exists is not None:
        raise _conflict(DUPLICATE_CUSTOMER_DETAIL)
    customer = Customer(
        customer_code=body.customer_code,
        customer_name=body.customer_name,
        data_source=settings.data_environment,
        created_by=current.user.id,
        updated_by=current.user.id,
    )
    db.add(customer)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise _conflict(DUPLICATE_CUSTOMER_DETAIL) from None
    db.refresh(customer)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="customer.created",
        target_type="customer",
        target_id=customer.id,
        actor_user_id=current.user.id,
        after=_customer_snapshot(customer),
    )
    db.commit()
    return CustomerOut.model_validate(customer)


@router.patch("/customers/{customer_id}")
def update_customer_active(
    customer_id: int, body: ActiveUpdate, request: Request, current: Writer, db: Db
) -> CustomerOut:
    customer = db.scalars(
        select(Customer)
        .where(Customer.id == customer_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if customer is None:
        raise _not_found(CUSTOMER_NOT_FOUND_DETAIL)
    if customer.is_active == body.is_active:
        db.rollback()
        return CustomerOut.model_validate(customer)
    before = _customer_snapshot(customer)
    db.execute(
        update(Customer)
        .where(Customer.id == customer.id)
        .values(is_active=body.is_active, updated_by=current.user.id, updated_at=func.now())
        .execution_options(synchronize_session="fetch")
    )
    db.refresh(customer)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="customer.activated" if body.is_active else "customer.deactivated",
        target_type="customer",
        target_id=customer.id,
        actor_user_id=current.user.id,
        before=before,
        after=_customer_snapshot(customer),
    )
    db.commit()
    return CustomerOut.model_validate(customer)
