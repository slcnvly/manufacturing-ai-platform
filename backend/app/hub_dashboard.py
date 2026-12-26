"""데이터시각화 대시보드 API (HUB-03, V1 수준 C). 읽기 전용 집계만 한다.

현재 DB에 있는 데이터(DB 하나 = 데이터 환경 하나)를 집계한다. 상태를 바꾸지 않는다.
권한: HUB 읽기. 금액(수주 금액, 견적 금액 합계)은 permissions.can_view_prices 역할에만
값을 넣고, 그 밖의 역할에는 null로 보낸다.
(정렬 기준도 금액이 아닌 라인 수라 순서로 금액을 알 수 없다.)

[가정] 거래처·품목 상위 5는 수주 라인 수 기준(같으면 코드 순).
[가정] 수주 금액 = 수량 × 단가 합계. 단가가 비어 있는 라인은 금액에서 빼고 개수를 따로 센다.
[가정] 견적 금액 합계는 원가 완료 견적서만 더한다. 대상이 0건이면 null(0으로 보이지 않게).
[가정] 견적 원가 상태: 불완전(cost_status=incomplete), 확인 필요(complete + needs_review),
       완료(complete + needs_review 아님). 세 값은 겹치지 않는다.
[가정] Agent 집계는 모든 사용자의 질문 수·비율·토큰 합계만(질문 내용·사용자는 보내지 않는다).
"""

from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import business_settings
from app.auth_deps import CurrentUser
from app.cad_features import DrawingSpec
from app.company import CompanyProfile, profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.hub_data_quality import data_quality
from app.kpi_lead_time import lead_times
from app.models import (
    AgentModelRequest,
    AgentQuestion,
    CadFeature,
    CadFile,
    CadJob,
    Customer,
    Item,
    QuoteDocument,
    SalesOrder,
)
from app.permissions import can_view_prices, require_permission

router = APIRouter(prefix="/hub", tags=["hub"])

Reader = Annotated[CurrentUser, Depends(require_permission("HUB", "read"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

TOP_N = 5
CAD_STATUSES = ("queued", "running", "succeeded", "failed")
CONFIDENCES = ("high", "medium", "low", "none")


class MonthlyOrders(BaseModel):
    month: str  # YYYY-MM
    line_count: int
    unpriced_line_count: int
    amount: Decimal | None


class TopEntry(BaseModel):
    code: str
    name: str
    line_count: int
    amount: Decimal | None


class OrdersSummary(BaseModel):
    line_count: int
    unpriced_line_count: int
    amount: Decimal | None
    monthly: list[MonthlyOrders]
    top_customers: list[TopEntry]
    top_items: list[TopEntry]


class FeatureConfidence(BaseModel):
    name: str
    label: str
    high: int
    medium: int
    low: int
    none: int


class CadSummary(BaseModel):
    file_count: int
    # 처리 작업 상태별 개수. 작업 행이 없는 파일은 no_job
    status_counts: dict[str, int]
    feature_confidence: list[FeatureConfidence]


class QuoteSummary(BaseModel):
    document_count: int
    complete: int
    incomplete: int
    needs_review: int
    # 합계에 넣은 견적서 수(원가 완료이고 금액이 있음). 권한과 관계없이 보낸다(개수는 금액이 아님)
    amount_count: int
    # 원가 완료 견적서의 금액 합계(can_view_prices만). 합계에 넣은 견적서가 0건이면 null
    # (원가 불완전만 있을 때 0으로 보이지 않게 한다)
    total_amount: Decimal | None
    # 합계에서 뺀 견적서 수(원가 불완전 또는 금액 없음)
    amount_missing_count: int


class AgentSummary(BaseModel):
    question_count: int
    status_counts: dict[str, int]
    needs_evidence_check_count: int
    model_request_count: int
    # 토큰 기록이 있는 요청이 없으면 모두 null
    input_tokens: int | None
    cached_input_tokens: int | None
    output_tokens: int | None
    reasoning_tokens: int | None


class LeadTimeBrief(BaseModel):
    """리드타임 KPI 요약(KPI-01과 같은 계산). 자세한 값은 KPI 화면에서 본다."""

    code: str
    name: str
    baseline_hours: Decimal | None
    target_hours: Decimal | None
    # 대상 건수(평균에 넣은 건). 0이면 average_hours는 null
    count: int
    average_hours: Decimal | None
    # 시각 누락·순서 오류로 평균에서 뺀 건수
    excluded_count: int


class DashboardOut(BaseModel):
    data_kind: DataKind
    prices_visible: bool
    orders: OrdersSummary
    cad: CadSummary
    quotes: QuoteSummary
    agent: AgentSummary
    lead_times: list[LeadTimeBrief]
    # 거짓이면 납기 준수율을 숨기는 환경이다(화면은 그 칸을 그리지 않는다)
    delivery_rate_visible: bool
    # 납기 준수율(%). 판단한 출하가 0건이면 null
    on_time_rate: Decimal | None
    on_time_judged_count: int
    # 데이터 유효성 지표(회사 프로필에 목표가 있는 회사만. 없으면 빈 목록)
    data_quality: list["DataQualityOut"] = []


class DataQualityOut(BaseModel):
    """데이터 유효성 지표 하나(DQ-01~05). 계산식은 [가정]이고 basis에 적혀 있다."""

    code: str
    name: str
    # 목표(%). 숫자 목표가 없는 판정 항목이면 null
    target_percent: Decimal | None
    # 현재 값(%). 계산할 자료가 없으면 null이고 note에 이유가 있다
    value_percent: Decimal | None
    numerator: int | None
    denominator: int | None
    # 목표 달성 여부. 목표나 현재 값이 없으면 null
    met: bool | None
    basis: str
    note: str | None
    # 근거(회사 계획서의 쪽 번호)
    reference: str


def _amount(value: Any, visible: bool) -> Decimal | None:
    if not visible:
        return None
    return Decimal(value) if value is not None else Decimal(0)


def _orders(db: Session, visible: bool) -> OrdersSummary:
    line_amount = SalesOrder.quantity * SalesOrder.unit_price
    unpriced = func.count().filter(SalesOrder.unit_price.is_(None))
    total = db.execute(select(func.count(), unpriced, func.sum(line_amount))).one()

    month = func.to_char(SalesOrder.order_date, "YYYY-MM")
    monthly_rows = db.execute(
        select(month, func.count(), unpriced, func.sum(line_amount)).group_by(month).order_by(month)
    ).all()

    def top(code_col: Any, name_col: Any, join_target: Any, fk: Any) -> list[TopEntry]:
        count = func.count(SalesOrder.id)
        rows = db.execute(
            select(code_col, name_col, count, func.sum(line_amount))
            .select_from(SalesOrder)
            .join(join_target, join_target.id == fk)
            .group_by(code_col, name_col)
            .order_by(count.desc(), code_col)
            .limit(TOP_N)
        ).all()
        return [
            TopEntry(code=c, name=n, line_count=k, amount=_amount(a, visible))
            for c, n, k, a in rows
        ]

    return OrdersSummary(
        line_count=total[0],
        unpriced_line_count=total[1],
        amount=_amount(total[2], visible),
        monthly=[
            MonthlyOrders(month=m, line_count=k, unpriced_line_count=u, amount=_amount(a, visible))
            for m, k, u, a in monthly_rows
        ],
        top_customers=top(
            Customer.customer_code, Customer.customer_name, Customer, SalesOrder.customer_id
        ),
        top_items=top(Item.item_code, Item.item_name, Item, SalesOrder.item_id),
    )


def _cad(db: Session, spec: DrawingSpec) -> CadSummary:
    file_count = db.scalar(select(func.count()).select_from(CadFile)) or 0
    counts: dict[str, int] = {s: 0 for s in CAD_STATUSES}
    for job_status, n in db.execute(select(CadJob.status, func.count()).group_by(CadJob.status)):
        counts[job_status] = n
    counts["no_job"] = max(file_count - sum(counts.values()), 0)

    by_name: dict[str, dict[str, int]] = {}
    for name, confidence, n in db.execute(
        select(CadFeature.name, CadFeature.confidence, func.count()).group_by(
            CadFeature.name, CadFeature.confidence
        )
    ):
        by_name.setdefault(name, {c: 0 for c in CONFIDENCES})[confidence] = n
    # Feature 정의 순서(도면 화면과 같은 순서), 정의에 없는 이름은 뒤에 이름 순
    order = {f.name: i for i, f in enumerate(spec.features)}
    by_def = spec.by_name
    names = sorted(by_name, key=lambda k: (order.get(k, len(order)), k))
    return CadSummary(
        file_count=file_count,
        status_counts=counts,
        feature_confidence=[
            FeatureConfidence(
                name=k,
                label=by_def[k].label if k in by_def else k,
                **by_name[k],
            )
            for k in names
        ],
    )


def _quotes(db: Session, visible: bool) -> QuoteSummary:
    incomplete = QuoteDocument.cost_status == "incomplete"
    review = (QuoteDocument.cost_status == "complete") & QuoteDocument.needs_review
    # 합계 대상: 원가 완료 + 금액 있음. 원가 불완전 견적서는 합계에서 뺀다
    summed = (QuoteDocument.cost_status == "complete") & QuoteDocument.total_amount.is_not(None)
    row = db.execute(
        select(
            func.count(),
            func.count().filter(~incomplete & ~QuoteDocument.needs_review),
            func.count().filter(incomplete),
            func.count().filter(review),
            func.count().filter(summed),
            func.sum(QuoteDocument.total_amount).filter(summed),
        )
    ).one()
    amount_count = row[4]
    return QuoteSummary(
        document_count=row[0],
        complete=row[1],
        incomplete=row[2],
        needs_review=row[3],
        amount_count=amount_count,
        total_amount=_amount(row[5], visible) if amount_count > 0 else None,
        amount_missing_count=row[0] - amount_count,
    )


def _agent(db: Session) -> AgentSummary:
    counts = {
        s: n
        for s, n in db.execute(
            select(AgentQuestion.status, func.count()).group_by(AgentQuestion.status)
        )
    }
    evidence = (
        db.scalar(select(func.count()).where(AgentQuestion.needs_evidence_check.is_(True))) or 0
    )
    tokens = db.execute(
        select(
            func.count(),
            func.count(AgentModelRequest.input_tokens),
            func.sum(AgentModelRequest.input_tokens),
            func.sum(AgentModelRequest.cached_input_tokens),
            func.sum(AgentModelRequest.output_tokens),
            func.sum(AgentModelRequest.reasoning_tokens),
        )
    ).one()
    recorded = tokens[1] > 0

    def tok(v: Any) -> int | None:
        return int(v or 0) if recorded else None

    return AgentSummary(
        question_count=sum(counts.values()),
        status_counts=counts,
        needs_evidence_check_count=evidence,
        model_request_count=tokens[0],
        input_tokens=tok(tokens[2]),
        cached_input_tokens=tok(tokens[3]),
        output_tokens=tok(tokens[4]),
        reasoning_tokens=tok(tokens[5]),
    )


def build_dashboard(
    db: Session,
    *,
    data_kind: DataKind,
    role: str,
    profile: CompanyProfile,
    delivery_visible: bool = True,
) -> DashboardOut:
    visible = can_view_prices(role)
    results, delivery = lead_times(db, profile)
    return DashboardOut(
        data_kind=data_kind,
        prices_visible=visible,
        orders=_orders(db, visible),
        cad=_cad(db, profile.drawing),
        quotes=_quotes(db, visible),
        agent=_agent(db),
        lead_times=[
            LeadTimeBrief(
                code=r.code,
                name=r.name,
                baseline_hours=r.baseline_hours,
                target_hours=r.target_hours,
                count=r.count,
                average_hours=r.average_hours,
                excluded_count=r.excluded_missing + r.excluded_invalid,
            )
            for r in results
        ],
        delivery_rate_visible=delivery_visible,
        on_time_rate=delivery.on_time_rate if delivery_visible else None,
        on_time_judged_count=(
            delivery.on_time_count + delivery.late_count if delivery_visible else 0
        ),
    )


@router.get("/dashboard")
def get_dashboard(current: Reader, db: Db, settings: AppSettings) -> DashboardOut:
    """데이터시각화 집계(HUB-03). 읽기 전용."""
    profile = profile_for(settings)
    dashboard = build_dashboard(
        db,
        data_kind=settings.data_kind,
        role=current.user.role,
        profile=profile,
        delivery_visible=business_settings.delivery_rate_visible(db, settings),
    )
    dashboard.data_quality = [
        DataQualityOut(
            code=m.code,
            name=m.name,
            target_percent=m.target_percent,
            value_percent=m.value.percent,
            numerator=m.value.numerator,
            denominator=m.value.denominator,
            met=(
                None
                if m.target_percent is None or m.value.percent is None
                else m.value.percent >= m.target_percent
            ),
            basis=m.value.basis,
            note=m.value.note,
            reference=m.reference,
        )
        for m in data_quality(db, settings, profile)
    ]
    return dashboard
