"""품질현황 분석 API (DSH-02). 읽기 전용 집계.

검사 종류별 합격·불합격과 불량률, 지금 출하가 막혀 있는 제작 건 수, 클레임 현황, 최근 불합격 목록.
계산 규칙은 app/quality_stats.py. 검사 종류 이름은 회사 프로필에서 받는다.
검사 항목별 측정값·불량 유형은 자료가 없어 보여 주지 않는다. 권한: DSH 읽기. 금액 없음.
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth_deps import CurrentUser
from app.company import CompanyProfile, profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import Claim, Inspection, MaterialLot, ProductionOrder
from app.permissions import require_permission
from app.quality_stats import claim_stat, inspection_stats
from app.trace import completed_shipments, inspection_gaps, order_target_no, shipment_checks

router = APIRouter(prefix="/dsh", tags=["dsh"])

Reader = Annotated[CurrentUser, Depends(require_permission("DSH", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

RECENT_LIMIT = 10


class InspectionStatOut(BaseModel):
    code: str
    name: str
    required_for_shipment: bool
    inspection_count: int
    fail_count: int
    # 불량률(%) = 불합격 ÷ 검사 건수. 검사가 0건이면 null
    fail_rate: Decimal | None
    target_count: int
    first_pass_rate: Decimal | None


class RecentFail(BaseModel):
    inspected_at: datetime
    inspection_name: str
    target_no: str
    details: str | None


class QualityStatus(BaseModel):
    data_kind: DataKind
    inspections: list[InspectionStatOut]
    # 검사를 받았고 출하 완료 전인데 필수 검사에 합격하지 않은 제작 건 수
    blocked_order_count: int
    claim_count: int
    open_claim_count: int
    shipped_count: int
    claim_rate: Decimal | None
    recent_fails: list[RecentFail]


def blocked_order_count(db: Session, profile: CompanyProfile) -> int:
    """검사를 받았고 출하 완료 전인데 필수 검사에 합격하지 않은 건 수."""
    shipped = select(completed_shipments().c.production_order_id)
    inspected = select(Inspection.production_order_id).where(
        Inspection.production_order_id.is_not(None)
    )
    candidates = db.scalars(
        select(ProductionOrder.id).where(
            ProductionOrder.id.in_(inspected), ProductionOrder.id.not_in(shipped)
        )
    ).all()
    required = shipment_checks(profile)
    return sum(1 for order_id in candidates if inspection_gaps(db, order_id, required))


@router.get("/quality")
def get_quality_status(_: Reader, db: Db, settings: AppSettings) -> QualityStatus:
    profile = profile_for(settings)
    names = {t.code: t.name for t in profile.inspection_types}
    many = profile.work_orders_per_order == "many"
    claims = claim_stat(db)
    open_claims = db.scalar(select(func.count()).select_from(Claim).where(Claim.status == "open"))
    fails = db.execute(
        select(
            Inspection,
            MaterialLot.lot_no,
            ProductionOrder.order_no,
            ProductionOrder.work_order_no,
        )
        .outerjoin(MaterialLot, MaterialLot.id == Inspection.material_lot_id)
        .outerjoin(ProductionOrder, ProductionOrder.id == Inspection.production_order_id)
        .where(Inspection.result == "fail")
        .order_by(Inspection.inspected_at.desc(), Inspection.id.desc())
        .limit(RECENT_LIMIT)
    ).all()
    return QualityStatus(
        data_kind=settings.data_kind,
        inspections=[
            InspectionStatOut(
                code=s.code,
                name=s.name,
                required_for_shipment=s.required_for_shipment,
                inspection_count=s.inspection_count,
                fail_count=s.fail_count,
                fail_rate=s.fail_rate,
                target_count=s.target_count,
                first_pass_rate=s.first_pass_rate,
            )
            for s in inspection_stats(db, profile)
        ],
        blocked_order_count=blocked_order_count(db, profile),
        claim_count=claims.claim_count,
        open_claim_count=open_claims or 0,
        shipped_count=claims.shipped_count,
        claim_rate=claims.claim_rate,
        recent_fails=[
            RecentFail(
                inspected_at=row.Inspection.inspected_at,
                inspection_name=names.get(
                    row.Inspection.inspection_type, row.Inspection.inspection_type
                ),
                target_no=row.lot_no
                or order_target_no(many, row.order_no or "", row.work_order_no),
                details=row.Inspection.details,
            )
            for row in fails
        ],
    )
