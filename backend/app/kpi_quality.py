"""품질 KPI 조회 API (KPI-02) + KPI 관리 API (KPI-03).

KPI-02: 검사 종류별 불량률·첫 검사 합격률, 클레임 발생률, 클레임의 원인 공정 × 유형 건수. 읽기 전용.
  계산 규칙은 app/quality_stats.py. "공정별 불량 유형"은 검사 기록에 불량 유형·발생 공정이 없어
  계산하지 않는다(defect_types_available = false). 대신 클레임의 원인 공정 × 유형을 돌려준다.
KPI-03: KPI 목록의 기준값·목표값을 정하고 이력을 본다. 줄을 더하기만 한다(수정·삭제 없음).
  정한 값은 KPI-01·KPI-02·데이터시각화의 기준·목표에 바로 쓰인다.
권한: 조회는 KPI 읽기, 설정은 KPI 쓰기(관리자). 금액은 다루지 않는다.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import CompanyProfile, profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.kpi_targets import (
    CLAIM_RATE,
    KpiDefinition,
    KpiValue,
    catalog,
    effective,
    fail_rate_code,
    first_pass_rate_code,
)
from app.models import Claim, Inspection, KpiTarget, Shipment, User
from app.permissions import has_permission, require_permission
from app.quality_stats import claim_stat, inspection_stats
from app.trace import local_date

router = APIRouter(prefix="/kpi", tags=["kpi"])

Reader = Annotated[CurrentUser, Depends(require_permission("KPI", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("KPI", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

Value = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
UNDECIDED = "미정"
MAX_MONTHS = 12

PERIOD_DETAIL = "기간의 시작일이 종료일보다 뒤입니다."
UNKNOWN_KPI_DETAIL = "이 회사의 KPI 목록에 없는 코드입니다."
PERCENT_DETAIL = "비율(%) KPI의 값은 100을 넘을 수 없습니다."


class MonthlyRate(BaseModel):
    month: str
    value: Decimal
    denominator: int


class RateKpi(BaseModel):
    """비율 KPI 하나: 현재값과 기준·목표. 분모가 0이면 value는 null."""

    code: str
    name: str
    value: Decimal | None
    numerator: int
    denominator: int
    baseline: Decimal | None
    target: Decimal | None
    # lower = 낮을수록 좋다, higher = 높을수록 좋다
    direction: str
    # 월별 값(업무 시간대). 그 달의 분모가 0이면 그 달은 없다
    monthly: list[MonthlyRate] = []


class InspectionKpi(BaseModel):
    code: str
    name: str
    required_for_shipment: bool
    fail_rate: RateKpi
    first_pass_rate: RateKpi


class CauseBucket(BaseModel):
    process_name: str
    claim_type_name: str
    count: int


class QualityKpis(BaseModel):
    data_kind: DataKind
    date_from: date | None
    date_to: date | None
    inspections: list[InspectionKpi]
    claim_rate: RateKpi
    claim_count: int
    # 검사 기록에 불량 유형·발생 공정이 있는가(지금은 없다 → 공정별 불량 유형을 계산하지 않는다)
    defect_types_available: bool
    claims_by_cause: list[CauseBucket]


class TargetOut(BaseModel):
    code: str
    name: str
    group: str
    unit: str
    direction: str
    baseline: Decimal | None
    target: Decimal | None
    # 화면에서 정한 적이 없으면 null(회사 설정의 기본값을 쓰는 중)
    set_at: datetime | None
    set_by: str | None
    note: str | None


class TargetsOut(BaseModel):
    data_kind: DataKind
    can_edit: bool
    items: list[TargetOut]


class TargetSet(BaseModel):
    """기준값·목표값을 함께 정한다. 비우면 "정하지 않음"."""

    model_config = ConfigDict(extra="forbid")

    baseline: Value | None = None
    target: Value | None = None
    note: Note | None = None


class HistoryRow(BaseModel):
    baseline: Decimal | None
    target: Decimal | None
    note: str | None
    set_at: datetime
    set_by: str | None


def _rate(
    definition: KpiDefinition,
    value: Decimal | None,
    part: int,
    total: int,
    current: KpiValue,
    monthly: list[MonthlyRate],
) -> RateKpi:
    return RateKpi(
        code=definition.code,
        name=definition.name,
        value=value,
        numerator=part,
        denominator=total,
        baseline=current.baseline,
        target=current.target,
        direction=definition.direction,
        monthly=monthly,
    )


def _target_out(definition: KpiDefinition, current: KpiValue) -> TargetOut:
    return TargetOut(
        code=definition.code,
        name=definition.name,
        group=definition.group,
        unit=definition.unit,
        direction=definition.direction,
        baseline=current.baseline,
        target=current.target,
        set_at=current.set_at,
        set_by=current.set_by,
        note=current.note,
    )


def _monthly(
    db: Session, profile: CompanyProfile, date_from: date | None, date_to: date | None
) -> dict[str, list[MonthlyRate]]:
    """KPI 코드 → 월별 값. 화면 전체 값과 같은 함수로 달마다 센다(최근 MAX_MONTHS달까지)."""
    days = [
        db.execute(select(func.min(column), func.max(column))).one()
        for column in (
            local_date(Inspection.inspected_at),
            local_date(Shipment.shipped_at),
            Claim.received_on,
        )
    ]
    firsts = [row[0] for row in days if row[0] is not None]
    lasts = [row[1] for row in days if row[1] is not None]
    result: dict[str, list[MonthlyRate]] = defaultdict(list)
    if not firsts:
        return result
    first, last = max([min(firsts), *([date_from] if date_from else [])]), max(lasts)
    if date_to is not None:
        last = min(last, date_to)
    month = last.replace(day=1)
    spans: list[tuple[date, date]] = []
    while month >= first.replace(day=1) and len(spans) < MAX_MONTHS:
        following = (month + timedelta(days=32)).replace(day=1)
        spans.append((max(month, first), min(following - timedelta(days=1), last)))
        month = (month - timedelta(days=1)).replace(day=1)
    for start, end in reversed(spans):
        found: list[tuple[str, Decimal | None, int]] = []
        for stat in inspection_stats(db, profile, start, end):
            found.append((fail_rate_code(stat.code), stat.fail_rate, stat.inspection_count))
            found.append((first_pass_rate_code(stat.code), stat.first_pass_rate, stat.target_count))
        claims = claim_stat(db, start, end)
        found.append((CLAIM_RATE, claims.claim_rate, claims.shipped_count))
        for code, value, denominator in found:
            if value is not None:
                result[code].append(
                    MonthlyRate(month=f"{start:%Y-%m}", value=value, denominator=denominator)
                )
    return result


@router.get("/quality")
def get_quality_kpis(
    _: Reader,
    db: Db,
    settings: AppSettings,
    date_from: Annotated[date | None, Query()] = None,
    date_to: Annotated[date | None, Query()] = None,
) -> QualityKpis:
    """품질 KPI. 기간은 검사 시각·클레임 접수일·출하 완료일의 날짜(업무 시간대)로 거른다."""
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, PERIOD_DETAIL)
    profile = profile_for(settings)
    definitions = {d.code: d for d in catalog(profile)}
    targets = effective(db, profile)
    monthly = _monthly(db, profile, date_from, date_to)
    inspections = []
    for stat in inspection_stats(db, profile, date_from, date_to):
        fail_code, pass_code = fail_rate_code(stat.code), first_pass_rate_code(stat.code)
        if fail_code not in definitions:
            continue  # 회사 프로필에 없는 검사 종류는 KPI 목록에 없다
        inspections.append(
            InspectionKpi(
                code=stat.code,
                name=stat.name,
                required_for_shipment=stat.required_for_shipment,
                fail_rate=_rate(
                    definitions[fail_code],
                    stat.fail_rate,
                    stat.fail_count,
                    stat.inspection_count,
                    targets[fail_code],
                    monthly[fail_code],
                ),
                first_pass_rate=_rate(
                    definitions[pass_code],
                    stat.first_pass_rate,
                    stat.first_pass_count,
                    stat.target_count,
                    targets[pass_code],
                    monthly[pass_code],
                ),
            )
        )
    claims = claim_stat(db, date_from, date_to)
    process_names = {p.code: p.name for p in profile.standard_processes}
    conditions: list[Any] = []
    if date_from is not None:
        conditions.append(Claim.received_on >= date_from)
    if date_to is not None:
        conditions.append(Claim.received_on <= date_to)
    buckets: dict[tuple[str, str], int] = {}
    for cause, claim_type in db.execute(
        select(Claim.cause_process_code, Claim.claim_type).where(*conditions)
    ):
        key = (
            process_names.get(cause, cause) if cause else UNDECIDED,
            profile.claim_types.get(claim_type, claim_type),
        )
        buckets[key] = buckets.get(key, 0) + 1
    return QualityKpis(
        data_kind=settings.data_kind,
        date_from=date_from,
        date_to=date_to,
        inspections=inspections,
        claim_rate=_rate(
            definitions[CLAIM_RATE],
            claims.claim_rate,
            claims.claimed_shipment_count,
            claims.shipped_count,
            targets[CLAIM_RATE],
            monthly[CLAIM_RATE],
        ),
        claim_count=claims.claim_count,
        defect_types_available=False,
        claims_by_cause=[
            CauseBucket(process_name=k[0], claim_type_name=k[1], count=n)
            for k, n in sorted(buckets.items(), key=lambda item: (-item[1], item[0]))
        ],
    )


@router.get("/targets")
def list_targets(current: Reader, db: Db, settings: AppSettings) -> TargetsOut:
    """KPI 목록과 지금 쓰는 기준값·목표값(KPI-03)."""
    profile = profile_for(settings)
    targets = effective(db, profile)
    return TargetsOut(
        data_kind=settings.data_kind,
        can_edit=has_permission(current.user.role, "KPI", "write"),
        items=[_target_out(d, targets[d.code]) for d in catalog(profile)],
    )


@router.get("/targets/{kpi_code}/history")
def target_history(kpi_code: str, _: Reader, db: Db, settings: AppSettings) -> list[HistoryRow]:
    """그 KPI에 정했던 값들(최근 먼저). 회사 설정의 기본값은 이력에 없다."""
    if kpi_code not in {d.code for d in catalog(profile_for(settings))}:
        raise HTTPException(status.HTTP_404_NOT_FOUND, UNKNOWN_KPI_DETAIL)
    rows = db.execute(
        select(KpiTarget, User.display_name)
        .outerjoin(User, User.id == KpiTarget.created_by)
        .where(KpiTarget.kpi_code == kpi_code)
        .order_by(KpiTarget.id.desc())
    ).all()
    return [
        HistoryRow(
            baseline=row.baseline_value,
            target=row.target_value,
            note=row.note,
            set_at=row.created_at,
            set_by=user_name,
        )
        for row, user_name in rows
    ]


@router.put("/targets/{kpi_code}")
def set_target(
    kpi_code: str,
    body: TargetSet,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
) -> TargetOut:
    profile = profile_for(settings)
    definition = next((d for d in catalog(profile) if d.code == kpi_code), None)
    if definition is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, UNKNOWN_KPI_DETAIL)
    if definition.unit == "percent" and any(
        value is not None and value > 100 for value in (body.baseline, body.target)
    ):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, PERCENT_DETAIL)
    before = effective(db, profile)[kpi_code]
    row = KpiTarget(
        kpi_code=kpi_code,
        baseline_value=body.baseline,
        target_value=body.target,
        note=body.note or None,
        created_by=current.user.id,
    )
    db.add(row)
    db.flush()

    def text(value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    record_audit(
        db,
        AuditContext.from_request(request),
        action="kpi_target.set",
        target_type="kpi_target",
        target_id=row.id,
        actor_user_id=current.user.id,
        before={
            "kpi_code": kpi_code,
            "baseline": text(before.baseline),
            "target": text(before.target),
        },
        after={"kpi_code": kpi_code, "baseline": text(body.baseline), "target": text(body.target)},
    )
    db.commit()
    return _target_out(definition, effective(db, profile)[kpi_code])
