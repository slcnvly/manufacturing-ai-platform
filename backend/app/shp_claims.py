"""클레임분석 API (SHP-04): 클레임 등록·수정·조회와 유형·고객사·원인 공정·월별 집계.

- 클레임 1건은 출하(제품 LOT) 1건에 이어진다. 출하 완료된 제품 LOT에만 등록할 수 있다.
  거기서 공정·검사·원자재 이력은 LOT추적관리(SHP-02)로 따라간다.
- 클레임 유형과 원인 공정의 이름은 회사 프로필에서 받는다. 표에는 코드만 있다.
- 클레임 번호를 비우면 서버가 부여한다(`<접두어>-<접수일 YYMMDD>-<순번>`, 접두어는 설정값).
- 집계에서 원인 공정이 비어 있는 건은 "미정"으로 따로 센다(어느 공정에도 넣지 않는다).
- 클레임률 = 클레임이 1건 이상 있는 출하 수 ÷ 출하 완료 수 [가정]. 출하 완료가 0건이면 null.
- 삭제 API는 없다. 금액(보상·재작업 비용)은 다루지 않는다.
권한: SHP 읽기 / 쓰기.
"""

from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import CompanyProfile, profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.list_summary import focus_conditions
from app.models import Claim, Customer, ProductionOrder, Shipment
from app.numbering import next_day_number
from app.permissions import require_permission
from app.trace import local_date

router = APIRouter(prefix="/shp", tags=["shp"])

MAX_PAGE_SIZE = 200
NUMBER_TRIES = 5
RATE_STEP = Decimal("0.1")
UNDECIDED = "미정"

Reader = Annotated[CurrentUser, Depends(require_permission("SHP", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("SHP", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

No = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50, pattern=r"^[^\s]+$")
]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
Description = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
]

CLAIM_NOT_FOUND_DETAIL = "클레임을 찾을 수 없습니다."
LOT_NOT_FOUND_DETAIL = "제품 LOT 번호를 찾을 수 없습니다."
NOT_SHIPPED_DETAIL = "출하 완료 전인 제품 LOT에는 클레임을 등록할 수 없습니다."
UNKNOWN_TYPE_DETAIL = "이 회사의 클레임 유형에 없는 코드입니다."
UNKNOWN_PROCESS_DETAIL = "이 회사의 공정 목록에 없는 공정 코드입니다."
FUTURE_DETAIL = "접수일은 오늘보다 뒤일 수 없습니다."
DUPLICATE_DETAIL = "이미 등록된 클레임 번호입니다."
NUMBER_FAILED_DETAIL = "클레임 번호를 부여하지 못했습니다. 다시 시도해 주세요."


class ClaimCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_no: No | None = None
    product_lot_no: No
    received_on: date
    claim_type: Code
    description: Description
    cause_process_code: Code | None = None


class ClaimUpdate(BaseModel):
    """보낸 항목만 바꾼다. 클레임 번호·제품 LOT·접수일은 바꾸지 않는다."""

    model_config = ConfigDict(extra="forbid")

    claim_type: Code | None = None
    description: Description | None = None
    cause_process_code: Code | None = None
    status: Literal["open", "closed"] | None = None


class ClaimOut(BaseModel):
    id: int
    claim_no: str
    received_on: date
    claim_type: str
    claim_type_name: str
    description: str
    cause_process_code: str | None
    cause_process_name: str | None
    status: str
    product_lot_no: str
    shipment_no: str
    order_no: str
    product_name: str
    customer_name: str
    shipped_at: datetime | None
    data_source: str
    created_at: datetime


class Option(BaseModel):
    code: str
    name: str


class ClaimPage(BaseModel):
    data_kind: DataKind
    types: list[Option]
    processes: list[Option]
    items: list[ClaimOut]
    total: int
    page: int
    page_size: int


class Bucket(BaseModel):
    key: str
    name: str
    count: int


class ClaimAnalysis(BaseModel):
    data_kind: DataKind
    claim_count: int
    open_count: int
    shipped_count: int
    claimed_shipment_count: int
    # 클레임률(%) = 클레임이 있는 출하 ÷ 출하 완료. 출하 완료가 0건이면 null
    claim_rate: Decimal | None
    by_type: list[Bucket]
    by_customer: list[Bucket]
    # 원인 공정이 비어 있는 건은 key "" / 이름 "미정"
    by_cause_process: list[Bucket]
    monthly: list[Bucket]


def _query() -> Any:
    return (
        select(
            Claim,
            Shipment.product_lot_no,
            Shipment.shipment_no,
            Shipment.shipped_at,
            ProductionOrder.order_no,
            ProductionOrder.product_name,
            ProductionOrder.data_source,
            Customer.customer_code,
            Customer.customer_name,
        )
        .join(Shipment, Shipment.id == Claim.shipment_id)
        .join(ProductionOrder, ProductionOrder.id == Shipment.production_order_id)
        .join(Customer, Customer.id == ProductionOrder.customer_id)
    )


def _process_names(profile: CompanyProfile) -> dict[str, str]:
    return {p.code: p.name for p in profile.standard_processes}


def _out(row: Any, profile: CompanyProfile) -> ClaimOut:
    claim: Claim = row.Claim
    cause = claim.cause_process_code
    return ClaimOut(
        id=claim.id,
        claim_no=claim.claim_no,
        received_on=claim.received_on,
        claim_type=claim.claim_type,
        claim_type_name=profile.claim_types.get(claim.claim_type, claim.claim_type),
        description=claim.description,
        cause_process_code=cause,
        cause_process_name=_process_names(profile).get(cause, cause) if cause else None,
        status=claim.status,
        product_lot_no=row.product_lot_no,
        shipment_no=row.shipment_no,
        order_no=row.order_no,
        product_name=row.product_name,
        customer_name=row.customer_name,
        shipped_at=row.shipped_at,
        data_source=row.data_source,
        created_at=claim.created_at,
    )


def _one(db: Session, claim_id: int, profile: CompanyProfile) -> ClaimOut:
    return _out(db.execute(_query().where(Claim.id == claim_id)).one(), profile)


def _snapshot(claim: Claim) -> dict[str, Any]:
    return {
        "id": claim.id,
        "claim_no": claim.claim_no,
        "shipment_id": claim.shipment_id,
        "received_on": claim.received_on.isoformat(),
        "claim_type": claim.claim_type,
        "description": claim.description,
        "cause_process_code": claim.cause_process_code,
        "status": claim.status,
    }


def _check_codes(profile: CompanyProfile, claim_type: str | None, cause: str | None) -> None:
    if claim_type is not None and claim_type not in profile.claim_types:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, UNKNOWN_TYPE_DETAIL)
    if cause is not None and profile.standard_processes and cause not in _process_names(profile):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, UNKNOWN_PROCESS_DETAIL)


@router.get("/claims")
def list_claims(
    _: Reader,
    db: Db,
    settings: AppSettings,
    q: Annotated[str | None, Query(max_length=100)] = None,
    state: Annotated[Literal["all", "open", "closed"], Query()] = "all",
    focus: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> ClaimPage:
    """클레임 목록(최근 접수 먼저). q는 클레임 번호·제품 LOT·수주번호·고객사 이름의 일부.

    focus는 화면 위 요약의 칸(app/list_summary.py)이다.
    """
    profile = profile_for(settings)
    conditions = focus_conditions("claims", focus, db, settings)
    if q and q.strip():
        like = f"%{q.strip()}%"
        conditions.append(
            or_(
                Claim.claim_no.ilike(like),
                Shipment.product_lot_no.ilike(like),
                ProductionOrder.order_no.ilike(like),
                Customer.customer_name.ilike(like),
            )
        )
    if state != "all":
        conditions.append(Claim.status == state)
    base = _query().where(*conditions)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(
        base.order_by(Claim.received_on.desc(), Claim.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    return ClaimPage(
        data_kind=settings.data_kind,
        types=[Option(code=c, name=n) for c, n in profile.claim_types.items()],
        processes=[Option(code=p.code, name=p.name) for p in profile.standard_processes],
        items=[_out(row, profile) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/claim-analysis")
def get_claim_analysis(_: Reader, db: Db, settings: AppSettings) -> ClaimAnalysis:
    """클레임 집계: 유형·고객사·원인 공정·접수 월별 건수와 클레임률. 읽기 전용."""
    return claim_analysis(db, profile_for(settings), settings.data_kind)


def claim_rows(
    db: Session,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    customer_code: str | None = None,
    claim_type: str | None = None,
    state: str | None = None,
) -> list[Any]:
    """조건에 맞는 클레임(접수일 최근 먼저). 화면 집계와 Agent 도구가 함께 쓴다."""
    conditions: list[Any] = []
    if date_from is not None:
        conditions.append(Claim.received_on >= date_from)
    if date_to is not None:
        conditions.append(Claim.received_on <= date_to)
    if customer_code:
        conditions.append(Customer.customer_code == customer_code)
    if claim_type:
        conditions.append(Claim.claim_type == claim_type)
    if state:
        conditions.append(Claim.status == state)
    return list(
        db.execute(
            _query().where(*conditions).order_by(Claim.received_on.desc(), Claim.id.desc())
        ).all()
    )


def claim_analysis(
    db: Session,
    profile: CompanyProfile,
    data_kind: DataKind,
    date_from: date | None = None,
    date_to: date | None = None,
) -> ClaimAnalysis:
    """클레임 집계(화면과 Agent 도구가 같은 계산을 쓴다).

    기간을 주면 클레임은 접수일, 출하 완료 수는 출하 완료일(업무 시간대)로 거른다.
    """
    rows = claim_rows(db, date_from=date_from, date_to=date_to)
    process_names = _process_names(profile)
    shipped_conditions: list[Any] = [Shipment.shipped_at.is_not(None)]
    if date_from is not None:
        shipped_conditions.append(local_date(Shipment.shipped_at) >= date_from)
    if date_to is not None:
        shipped_conditions.append(local_date(Shipment.shipped_at) <= date_to)

    def buckets(pairs: list[tuple[str, str]]) -> list[Bucket]:
        counts: dict[str, int] = {}
        names: dict[str, str] = {}
        for key, name in pairs:
            counts[key] = counts.get(key, 0) + 1
            names[key] = name
        ordered = sorted(counts, key=lambda k: (-counts[k], k))
        return [Bucket(key=k, name=names[k], count=counts[k]) for k in ordered]

    shipped_count = (
        db.scalar(select(func.count()).select_from(Shipment).where(*shipped_conditions)) or 0
    )
    claimed = len({row.Claim.shipment_id for row in rows})
    rate = None
    if shipped_count:
        rate = (Decimal(claimed) * 100 / shipped_count).quantize(RATE_STEP, ROUND_HALF_UP)
    months = sorted(f"{row.Claim.received_on:%Y-%m}" for row in rows)
    return ClaimAnalysis(
        data_kind=data_kind,
        claim_count=len(rows),
        open_count=sum(1 for row in rows if row.Claim.status == "open"),
        shipped_count=shipped_count,
        claimed_shipment_count=claimed,
        claim_rate=rate,
        by_type=buckets(
            [
                (
                    r.Claim.claim_type,
                    profile.claim_types.get(r.Claim.claim_type, r.Claim.claim_type),
                )
                for r in rows
            ]
        ),
        by_customer=buckets([(r.customer_code, r.customer_name) for r in rows]),
        by_cause_process=buckets(
            [
                (
                    r.Claim.cause_process_code or "",
                    process_names.get(r.Claim.cause_process_code, r.Claim.cause_process_code)
                    if r.Claim.cause_process_code
                    else UNDECIDED,
                )
                for r in rows
            ]
        ),
        monthly=[Bucket(key=m, name=m, count=months.count(m)) for m in dict.fromkeys(months)],
    )


@router.post("/claims", status_code=status.HTTP_201_CREATED)
def create_claim(
    body: ClaimCreate, request: Request, current: Writer, db: Db, settings: AppSettings
) -> ClaimOut:
    profile = profile_for(settings)
    _check_codes(profile, body.claim_type, body.cause_process_code)
    today: date = db.scalar(select(local_date(func.now())))  # type: ignore[assignment]
    if body.received_on > today:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, FUTURE_DETAIL)
    shipment = db.scalars(
        select(Shipment).where(Shipment.product_lot_no == body.product_lot_no)
    ).one_or_none()
    if shipment is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, LOT_NOT_FOUND_DETAIL)
    if shipment.shipped_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, NOT_SHIPPED_DETAIL)
    claim: Claim | None = None
    for attempt in range(1 if body.claim_no else NUMBER_TRIES):
        candidate = Claim(
            claim_no=body.claim_no
            or next_day_number(
                db, Claim.claim_no, settings.claim_prefix, body.received_on, attempt
            ),
            shipment_id=shipment.id,
            received_on=body.received_on,
            claim_type=body.claim_type,
            description=body.description,
            cause_process_code=body.cause_process_code,
            created_by=current.user.id,
        )
        try:
            with db.begin_nested():
                db.add(candidate)
                db.flush()
        except IntegrityError:
            if body.claim_no:
                raise HTTPException(status.HTTP_409_CONFLICT, DUPLICATE_DETAIL) from None
            continue
        claim = candidate
        break
    if claim is None:
        raise HTTPException(status.HTTP_409_CONFLICT, NUMBER_FAILED_DETAIL)
    db.refresh(claim)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="claim.created",
        target_type="claim",
        target_id=claim.id,
        actor_user_id=current.user.id,
        after=_snapshot(claim),
    )
    db.commit()
    return _one(db, claim.id, profile)


@router.patch("/claims/{claim_id}")
def update_claim(
    claim_id: int,
    body: ClaimUpdate,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> ClaimOut:
    profile = profile_for(settings)
    changes = body.model_dump(exclude_unset=True)
    claim = db.scalars(select(Claim).where(Claim.id == claim_id).with_for_update()).one_or_none()
    if claim is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CLAIM_NOT_FOUND_DETAIL)
    for name in ("claim_type", "description", "status"):
        if name in changes and changes[name] is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "필수 항목은 비울 수 없습니다."
            )
    _check_codes(profile, changes.get("claim_type"), changes.get("cause_process_code"))
    before = _snapshot(claim)
    for name, value in changes.items():
        setattr(claim, name, value)
    if _snapshot(claim) == before:
        db.rollback()
        return _one(db, claim_id, profile)
    db.flush()
    record_audit(
        db,
        AuditContext.from_request(request),
        action="claim.updated",
        target_type="claim",
        target_id=claim.id,
        actor_user_id=current.user.id,
        before=before,
        after=_snapshot(claim),
    )
    db.commit()
    return _one(db, claim_id, profile)
