"""Agent 읽기 전용 도구(2차): 클레임, LOT 추적, 리드타임 KPI, 견적 설명, 납기 위험.

요구사항: AGT-01·02, INB-05, SHP-05.

- 모두 화면과 같은 조회 함수를 부른다(화면과 Agent가 다른 숫자를 내지 않게).
  클레임 = shp_claims, LOT 추적 = shp_lot_trace·trace, 리드타임 = kpi_lead_time,
  납기 위험 = dsh_shipping, 견적 = 규칙 원가(RuleQuote) 줄.
- 회사별 이름(공정·검사·클레임 유형)은 회사 프로필에서 받는다. 이 파일에 회사별 값은 없다.
- 금액: permissions.can_view_prices 역할에게만. 권한이 없으면 금액·단가는 물론 원가 비중(%)과 순위도
  주지 않고 prices_hidden=true를 넣는다(비중과 한 줄의 금액으로 합계를 역산할 수 있으므로).
- 비율·비중·합계는 서버가 계산해서 준다(모델이 계산하지 않게).
- 납기 위험 [가정]: 납기가 지난 미출하 건(overdue) + 납기까지 soon_days일 이내인데 마지막 공정이
  끝나지 않은 건(due_soon_unfinished). 검사 미합격·실적 없음은 위험 판정이 아닌 참고 정보다.

이 모듈은 app.agent_tools만 import한다(맨 아래에서 도구 목록에 더한다).
"""

import importlib
from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import business_settings
from app.agent_tools import (
    CODE_MAX_LENGTH,
    CodeText,
    DateText,
    ToolContext,
    ToolOutcome,
    _Args,
    _DateRange,
    _function,
    fit_rows,
)
from app.company import final_process_code, final_stage_label, profile_for
from app.config import Settings, get_settings
from app.dsh_shipping import shipping_status
from app.kpi_lead_time import lead_times
from app.models import (
    CadFeature,
    ProcessResult,
    ProductionOrder,
    QuoteDocument,
    RuleQuote,
    RuleQuoteLine,
    User,
)
from app.permissions import can_view_prices
from app.shp_claims import claim_analysis, claim_rows
from app.shp_lot_trace import SeveralWorkOrders, build_lot_trace
from app.trace import TIME_ZONE, inspection_gaps, lot_history, shipment_checks

ROW_LIMIT = 30
SHARE_STEP = Decimal("0.1")
_NULLABLE_DATE = {"type": ["string", "null"], "pattern": r"^\d{4}-\d{2}-\d{2}$"}
_NULLABLE_TEXT = {"type": ["string", "null"]}


def tool_settings(ctx: ToolContext) -> Settings:
    return ctx.settings or get_settings()


def price_visible(db: Session, ctx: ToolContext) -> bool:
    settings = tool_settings(ctx)
    if settings.data_kind == "real" and profile_for(settings).agent_real_tools is not None:
        # 이 회사의 실제 자료에서는 금액 권한이 있는 사용자에게도 Agent로 보내지 않는다
        return False
    role = db.scalar(select(User.role).where(User.id == ctx.user_id))
    return role is not None and can_view_prices(role)


def _day(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)


def _iso(value: Any) -> str | None:
    """날짜는 YYYY-MM-DD, 시각은 업무 시간대의 'YYYY-MM-DD HH:MM'(숫자 대조가 아는 형식)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(ZoneInfo(TIME_ZONE)).strftime("%Y-%m-%d %H:%M")
    return str(value.isoformat())


def plain(value: Any) -> Any:
    """pydantic 결과(dict)를 도구 결과용으로: 시각·날짜·Decimal을 문자열로."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    if isinstance(value, datetime | date):
        return _iso(value)
    if isinstance(value, Decimal):
        return str(value)
    return value


# ---------------------------------------------------------------- 인자


class ClaimSearchArgs(_DateRange):
    received_date_from: DateText
    received_date_to: DateText
    customer_code: CodeText
    status: Literal["open", "closed"] | None

    @model_validator(mode="after")
    def _check_range(self) -> "ClaimSearchArgs":
        self._range_ok(self.received_date_from, self.received_date_to)
        return self


class ClaimSummaryArgs(_DateRange):
    received_date_from: DateText
    received_date_to: DateText
    group_by: Literal["customer", "type", "cause_process", "month"]

    @model_validator(mode="after")
    def _check_range(self) -> "ClaimSummaryArgs":
        self._range_ok(self.received_date_from, self.received_date_to)
        return self


class NumberArgs(_Args):
    number: str

    @field_validator("number")
    @classmethod
    def _number(cls, value: str) -> str:
        stripped = value.strip()
        if not 1 <= len(stripped) <= CODE_MAX_LENGTH:
            raise ValueError("length")
        return stripped


class PeriodArgs(_DateRange):
    date_from: DateText
    date_to: DateText

    @model_validator(mode="after")
    def _check_range(self) -> "PeriodArgs":
        self._range_ok(self.date_from, self.date_to)
        return self


class RiskArgs(_Args):
    soon_days: Annotated[int | None, Field(ge=0, le=365)]


# ---------------------------------------------------------------- 클레임 (SHP 읽기)


def _search_claims(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    assert isinstance(args, ClaimSearchArgs)
    profile = profile_for(tool_settings(ctx))
    processes = {p.code: p.name for p in profile.standard_processes}
    rows = claim_rows(
        db,
        date_from=_day(args.received_date_from),
        date_to=_day(args.received_date_to),
        customer_code=args.customer_code,
        state=args.status,
    )
    items = [
        {
            "claim_no": r.Claim.claim_no,
            "received_on": r.Claim.received_on.isoformat(),
            "customer_code": r.customer_code,
            "customer_name": r.customer_name,
            "product_lot_no": r.product_lot_no,
            "order_no": r.order_no,
            "product_name": r.product_name,
            "claim_type_name": profile.claim_types.get(r.Claim.claim_type, r.Claim.claim_type),
            "description": r.Claim.description,
            "cause_process_name": (
                processes.get(r.Claim.cause_process_code, r.Claim.cause_process_code)
                if r.Claim.cause_process_code
                else None
            ),
            "status": "처리 중" if r.Claim.status == "open" else "종결",
        }
        for r in rows[:ROW_LIMIT]
    ]
    payload: dict[str, Any] = {
        "tool": "search_claims",
        "data_source": ctx.data_environment,
        "filters": args.model_dump(mode="json"),
        "count": len(rows),
        "total_count": len(rows),
        # 조건에 맞는 전체에서 센 값(잘린 목록에서 직접 세지 않게 서버가 준다)
        "open_count": sum(1 for r in rows if r.Claim.status == "open"),
        "closed_count": sum(1 for r in rows if r.Claim.status != "open"),
        "returned_count": len(items),
        "truncated": len(rows) > len(items),
        "sorted_by": "접수일 최근 먼저",
        "rows": items,
    }
    fit_rows(payload, "rows", ctx.max_result_chars)
    return ToolOutcome(
        status="ok",
        output=payload,
        result_count=len(payload["rows"]),
        total_count=len(rows),
        truncated=bool(payload["truncated"]),
        evidence={"kind": "claim", "ids": [r["claim_no"] for r in payload["rows"]]},
    )


def _summarize_claims(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    assert isinstance(args, ClaimSummaryArgs)
    settings = tool_settings(ctx)
    analysis = claim_analysis(
        db,
        profile_for(settings),
        settings.data_kind,
        _day(args.received_date_from),
        _day(args.received_date_to),
    )
    groups = {
        "customer": analysis.by_customer,
        "type": analysis.by_type,
        "cause_process": analysis.by_cause_process,
        "month": analysis.monthly,
    }[args.group_by]
    payload: dict[str, Any] = {
        "tool": "summarize_claims",
        "data_source": ctx.data_environment,
        "filters": args.model_dump(mode="json"),
        "count": analysis.claim_count,
        "claim_count": analysis.claim_count,
        "open_claim_count": analysis.open_count,
        "shipped_count": analysis.shipped_count,
        "claimed_shipment_count": analysis.claimed_shipment_count,
        # 클레임률(%) = 클레임이 있는 출하 ÷ 출하 완료. 출하 완료가 0건이면 null
        "claim_rate_percent": None if analysis.claim_rate is None else str(analysis.claim_rate),
        "group_by": args.group_by,
        "groups": [{"name": b.name, "claim_count": b.count} for b in groups],
    }
    return ToolOutcome(
        status="ok",
        output=payload,
        result_count=len(groups),
        total_count=analysis.claim_count,
        evidence={"kind": "claim_summary", "group_by": args.group_by},
    )


# ---------------------------------------------------------------- LOT 추적 (SHP / INB 읽기)


def _trace_lot(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    """제품 LOT·출하번호·수주번호 → 제작 건, 공정, 검사, 원자재 LOT, 클레임, 도면·견적."""
    assert isinstance(args, NumberArgs)
    visible = price_visible(db, ctx)
    try:
        trace = build_lot_trace(db, tool_settings(ctx), args.number, visible)
    except SeveralWorkOrders as several:
        # 수주번호 하나에 만드는 일이 여러 건: 한 건을 고르지 않고 번호를 좁히라고 알려 준다
        return ToolOutcome(
            status="ok",
            output={
                "tool": "trace_lot",
                "data_source": ctx.data_environment,
                "number": args.number,
                "count": 0,
                "message": several.detail,
            },
            result_count=0,
            total_count=0,
        )
    if trace is None:
        return ToolOutcome(
            status="ok",
            output={
                "tool": "trace_lot",
                "data_source": ctx.data_environment,
                "number": args.number,
                "count": 0,
                "message": "일치하는 제품 LOT·출하번호·수주번호가 없습니다(번호 전체 일치).",
            },
            result_count=0,
            total_count=0,
        )
    body = plain(trace.model_dump())
    order = body["order"]
    amount = order.pop("quote_total_amount")
    order.pop("quote_amount_visible")
    order.pop("drawing_file_id")
    order.pop("quote_document_id")
    order.pop("site_id")
    estimate_amount = order.pop("estimate_total_amount")
    if order.pop("estimate_id") is not None:
        if visible:
            order["estimate_total_amount"] = estimate_amount
        else:
            order["prices_hidden"] = True
    if order["quote_cost_status"] is not None:
        if visible:
            order["quote_total_amount"] = amount
        else:
            order["prices_hidden"] = True
    payload: dict[str, Any] = {
        "tool": "trace_lot",
        "data_source": ctx.data_environment,
        "number": args.number,
        "count": 1,
        "matched_by": body["matched_by"],
        "order": order,
        "shipment": body["shipment"],
        "process_count": len(body["processes"]),
        "processes": body["processes"],
        "inspections": body["inspections"],
        "material_lots": body["materials"],
        "claim_count": len(body["claims"]),
        "claims": body["claims"],
    }
    return ToolOutcome(
        status="ok",
        output=payload,
        result_count=1,
        total_count=1,
        evidence={"kind": "production_order", "ids": [order["order_no"]]},
    )


def _trace_material_lot(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    """원자재 LOT → 입고·입고검사 → 그 LOT을 쓴 제작 건·출하·클레임 건수(영향 범위)."""
    assert isinstance(args, NumberArgs)
    history = lot_history(db, args.number)
    if history is None:
        return ToolOutcome(
            status="ok",
            output={
                "tool": "trace_material_lot",
                "data_source": ctx.data_environment,
                "number": args.number,
                "count": 0,
                "message": "일치하는 원자재 LOT 번호가 없습니다(번호 전체가 같아야 한다).",
            },
            result_count=0,
            total_count=0,
        )
    names = {t.code: t.name for t in profile_for(tool_settings(ctx)).inspection_types}
    lot = history.lot
    orders = [
        {
            "order_no": o.order_no,
            "product_name": o.product_name,
            "customer_name": o.customer_name,
            "due_date": _iso(o.due_date),
            "product_lot_no": o.product_lot_no,
            "shipped_at": _iso(o.shipped_at),
            "claim_count": o.claim_count,
        }
        for o in history.orders
    ]
    payload: dict[str, Any] = {
        "tool": "trace_material_lot",
        "data_source": ctx.data_environment,
        "number": args.number,
        "count": 1,
        # 단가는 주지 않는다(입고관리 화면에서 권한 있는 역할만 본다)
        "lot": {
            "lot_no": lot.lot_no,
            "received_on": lot.received_on.isoformat(),
            "supplier_name": history.supplier_name,
            "material_grade": lot.material_grade,
            "spec": lot.spec,
            "weight_kg": str(lot.weight_kg),
        },
        "inspections": [
            {
                "inspection_name": names.get(i.inspection_type, i.inspection_type),
                "result": "합격" if i.result == "pass" else "불합격",
                "inspected_at": _iso(i.inspected_at),
            }
            for i in history.inspections
        ],
        "impact": {
            "used_order_count": len({o["order_no"] for o in orders}),
            "shipped_order_count": sum(1 for o in orders if o["shipped_at"] is not None),
            "customer_count": len({o["customer_name"] for o in orders}),
            "claim_count": sum(o["claim_count"] for o in orders),
        },
        "orders": orders[:ROW_LIMIT],
        "truncated": len(orders) > ROW_LIMIT,
    }
    fit_rows(payload, "orders", ctx.max_result_chars)
    return ToolOutcome(
        status="ok",
        output=payload,
        result_count=1,
        total_count=1,
        truncated=bool(payload["truncated"]),
        evidence={"kind": "material_lot", "ids": [lot.lot_no]},
    )


# ---------------------------------------------------------------- 리드타임 KPI (KPI 읽기)


def _lead_time_kpis(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    assert isinstance(args, PeriodArgs)
    results, delivery = lead_times(
        db, profile_for(tool_settings(ctx)), _day(args.date_from), _day(args.date_to)
    )

    def text(value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    payload: dict[str, Any] = {
        "tool": "get_lead_time_kpis",
        "data_source": ctx.data_environment,
        "filters": args.model_dump(mode="json"),
        "count": sum(r.count for r in results),
        "note": "평균은 시작·끝 시각이 모두 있는 건만으로 계산한다. 빠진 건은 excluded에 센다.",
        "lead_times": [
            {
                "name": r.name,
                "definition": r.definition,
                # 대상 건수가 0이면 average_hours는 null(0시간이 아니다)
                "average_hours": text(r.average_hours),
                # "며칠"을 물으면 모델이 나누지 않고 이 값을 쓴다(24시간 = 1일)
                "average_days": text(
                    None
                    if r.average_hours is None
                    else (r.average_hours / 24).quantize(Decimal("0.1"), ROUND_HALF_UP)
                ),
                "baseline_hours": text(r.baseline_hours),
                "target_hours": text(r.target_hours),
                "measured_order_count": r.count,
                "excluded_missing_time_count": r.excluded_missing,
                "excluded_invalid_time_count": r.excluded_invalid,
            }
            for r in results
        ],
    }
    if business_settings.delivery_rate_visible(db, tool_settings(ctx)):
        payload["delivery"] = {
            "shipped_count": delivery.shipped_count,
            "on_time_count": delivery.on_time_count,
            "late_count": delivery.late_count,
            "no_due_date_count": delivery.no_due_date_count,
            # 납기 준수율(%) = 납기 안 ÷ (납기 안 + 납기 넘김). 판단한 건이 0이면 null
            "on_time_rate_percent": text(delivery.on_time_rate),
        }
    else:
        payload["delivery_rate_hidden"] = True
    return ToolOutcome(
        status="ok",
        output=payload,
        result_count=len(results),
        total_count=len(results),
        evidence={"kind": "lead_time_kpi"},
    )


# ---------------------------------------------------------------- 견적 설명 (QTE 읽기)

BASE_KIND_NAMES = {
    "material": "자재",
    "labor": "공정(사내)",
    "outsource": "외주 가공",
    "indirect": "간접비",
}


def _kind_names(settings: Settings) -> dict[str, str]:
    """원가 줄 종류의 이름. 견적 구조의 줄 이름은 회사 모듈이 정한다(없으면 공통 이름만)."""
    path = profile_for(settings).cost_structure_module
    if not path:
        return BASE_KIND_NAMES
    return {**BASE_KIND_NAMES, **importlib.import_module(path).KIND_NAMES}


# "공정 줄"로 보는 종류: 공정 공수 구조의 임률·외주, 견적 구조의 제작 작업
PROCESS_KINDS = ("labor", "outsource", "fabrication")


def _quote_breakdown(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    """도면번호 또는 견적번호 → 견적서의 원가 구성(줄별 금액·비중)과 가장 큰 줄."""
    assert isinstance(args, NumberArgs)
    kind_names = _kind_names(tool_settings(ctx))
    document = db.scalars(
        select(QuoteDocument).where(QuoteDocument.quote_no == args.number)
    ).one_or_none()
    if document is None:
        file_id = db.scalar(
            select(CadFeature.file_id)
            .where(CadFeature.name == "drawing_no", CadFeature.value_text == args.number)
            .order_by(CadFeature.file_id.desc())
            .limit(1)
        )
        if file_id is not None:
            document = db.scalars(
                select(QuoteDocument)
                .where(QuoteDocument.file_id == file_id)
                .order_by(QuoteDocument.id.desc())
                .limit(1)
            ).one_or_none()
    if document is None:
        return ToolOutcome(
            status="ok",
            output={
                "tool": "get_quote_breakdown",
                "data_source": ctx.data_environment,
                "number": args.number,
                "count": 0,
                "message": "일치하는 견적번호·도면번호의 견적서가 없습니다(번호 전체 일치).",
            },
            result_count=0,
            total_count=0,
        )
    visible = price_visible(db, ctx)
    quote = db.get(RuleQuote, document.rule_quote_id)
    lines = (
        db.scalars(
            select(RuleQuoteLine)
            .where(RuleQuoteLine.quote_id == document.rule_quote_id)
            .order_by(RuleQuoteLine.line_no)
        ).all()
        if quote is not None
        else []
    )
    drawing_no = db.scalar(
        select(CadFeature.value_text).where(
            CadFeature.file_id == document.file_id, CadFeature.name == "drawing_no"
        )
    )
    # 비중·순위는 합계에 들어가는 줄로만 계산한다(추가 옵션은 합계 밖이라 줄 목록에만 보인다)
    priced = [(line, line.amount) for line in lines if line.amount is not None and line.in_total]
    total = sum((amount for _line, amount in priced), Decimal(0))
    missing = [
        {"description": line.description, "missing": line.missing}
        for line in lines
        if line.amount is None or line.missing
    ]
    payload: dict[str, Any] = {
        "tool": "get_quote_breakdown",
        "data_source": ctx.data_environment,
        "number": args.number,
        "count": 1,
        "quote_no": document.quote_no,
        "drawing_no": drawing_no,
        "customer_name": document.customer_name,
        "quantity": document.quantity,
        # complete = 모든 줄에 금액이 있다, incomplete = 빠진 입력값이 있어 합계가 불완전하다
        "cost_status": document.cost_status,
        "needs_review": document.needs_review,
        "review_notes": document.notes,
        "line_count": len(lines),
        "missing_input_line_count": len(missing),
        "missing_input_lines": missing,
    }
    if not visible:
        # 금액 권한이 없으면 금액·단가·비중·순위를 주지 않는다. 어떤 줄이 있는지만 준다.
        payload["prices_hidden"] = True
        payload["lines"] = [
            {"kind": kind_names.get(line.kind, line.kind), "description": line.description}
            for line in lines
        ]
    else:

        def share(amount: Decimal | None) -> str | None:
            if amount is None or total <= 0:
                return None
            return str((amount * 100 / total).quantize(SHARE_STEP, ROUND_HALF_UP))

        by_kind: dict[str, Decimal] = {}
        for line, amount in priced:
            by_kind[line.kind] = by_kind.get(line.kind, Decimal(0)) + amount
        ranked = [line for line, _amount in sorted(priced, key=lambda p: (-p[1], p[0].line_no))]
        process_lines = [line for line in ranked if line.kind in PROCESS_KINDS]
        payload.update(
            {
                "unit_price_amount": None
                if document.unit_price is None
                else str(document.unit_price),
                "total_amount": (
                    None if document.total_amount is None else str(document.total_amount)
                ),
                # 합계에 들어가는 줄 가운데 금액이 있는 줄의 합. 줄 금액이 빠져 있으면 실제보다 작다
                "priced_line_total_amount": str(total),
                "share_basis": "합계에 들어가는 줄 가운데 금액이 있는 줄의 합에서 차지하는 비율(%)",
                "by_kind": [
                    {
                        "kind": kind_names.get(kind, kind),
                        "amount": str(amount),
                        "share_percent": share(amount),
                    }
                    for kind, amount in sorted(
                        by_kind.items(), key=lambda item: (-item[1], item[0])
                    )
                ],
                "largest_line": (
                    None
                    if not ranked
                    else {
                        "kind": kind_names.get(ranked[0].kind, ranked[0].kind),
                        "description": ranked[0].description,
                        "amount": str(ranked[0].amount),
                        "share_percent": share(ranked[0].amount),
                    }
                ),
                # 공정(사내·외주) 줄 가운데 금액이 가장 큰 것. 공정 줄에 금액이 하나도 없으면 null
                "most_expensive_process": (
                    None
                    if not process_lines
                    else {
                        "kind": kind_names.get(process_lines[0].kind, process_lines[0].kind),
                        "description": process_lines[0].description,
                        "amount": str(process_lines[0].amount),
                        "share_percent": share(process_lines[0].amount),
                    }
                ),
                "lines": [
                    {
                        "kind": kind_names.get(line.kind, line.kind),
                        "description": line.description,
                        "amount": None if line.amount is None else str(line.amount),
                        "share_percent": share(line.amount) if line.in_total else None,
                        "in_total": line.in_total,
                    }
                    for line in lines
                ],
            }
        )
    fit_rows(payload, "lines", ctx.max_result_chars)
    return ToolOutcome(
        status="ok",
        output=payload,
        result_count=1,
        total_count=1,
        truncated=bool(payload.get("truncated", False)),
        evidence={"kind": "quote_document", "ids": [document.quote_no]},
    )


# ---------------------------------------------------------------- 납기 위험 (PRC 읽기 + SHP 읽기)


def _delivery_risks(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    assert isinstance(args, RiskArgs)
    payload = delivery_risk_payload(db, tool_settings(ctx), args.soon_days, ctx.data_environment)
    total = payload["total_count"]
    fit_rows(payload, "rows", ctx.max_result_chars)
    return ToolOutcome(
        status="ok",
        output=payload,
        result_count=len(payload["rows"]),
        total_count=total,
        truncated=bool(payload["truncated"]),
        evidence={"kind": "production_order", "ids": [r["order_no"] for r in payload["rows"]]},
    )


def delivery_risk_payload(
    db: Session,
    settings: Settings,
    soon_days: int | None,
    data_environment: str,
    row_limit: int = ROW_LIMIT,
) -> dict[str, Any]:
    """납기 위험 건과 근거. Agent 도구와 의사결정 지원 화면(AGT-03)이 같은 함수를 쓴다."""
    profile = profile_for(settings)
    status = shipping_status(db, settings, soon_days=soon_days, limit=10_000)
    names = {p.code: p.name for p in profile.standard_processes}
    position = {p.code: i for i, p in enumerate(profile.standard_processes)}
    required = shipment_checks(profile)
    final = final_process_code(profile)
    final_stage = final_stage_label(profile)
    many_work_orders = profile.work_orders_per_order == "many"
    risks = []
    for item in status.pending:
        overdue = item.days_to_due < 0
        if not overdue and item.packed:
            continue  # 납기가 가깝지만 포장까지 끝난 건은 위험으로 보지 않는다
        order = db.get(ProductionOrder, item.order_id)
        assert order is not None
        rows = db.scalars(
            select(ProcessResult).where(ProcessResult.production_order_id == order.id)
        ).all()
        done = {r.process_code for r in rows if r.ended_at is not None}
        running = sorted(
            (r for r in rows if r.started_at is not None and r.ended_at is None),
            key=lambda r: position.get(r.process_code, len(position)),
        )
        risks.append(
            {
                "order_no": item.order_no,
                # 수주 1건에 만드는 일이 여러 건인 회사만 작업지시번호를 함께 준다
                **({"work_order_no": order.work_order_no} if many_work_orders else {}),
                "product_name": item.product_name,
                "customer_name": item.customer_name,
                "due_date": item.due_date.isoformat(),
                # 납기까지 남은 날(음수 = 지난 날 수)
                "days_to_due": item.days_to_due,
                "reason": "overdue" if overdue else "due_soon_unfinished",
                "reason_text": (
                    "납기가 지났는데 출하하지 않았다"
                    if overdue
                    else f"납기가 가까운데 {final_stage} 공정이 끝나지 않았다"
                ),
                "packed": item.packed,
                "current_process_name": (
                    names.get(running[-1].process_code, running[-1].process_code)
                    if running
                    else None
                ),
                # 참고 정보(위험 판정에는 쓰지 않는다)
                "remaining_process_count": (
                    None if not rows else sum(1 for code in names if code not in done)
                ),
                "no_process_records": not rows,
                "not_passed_inspections": [t.name for t in inspection_gaps(db, order.id, required)],
            }
        )
    total = len(risks)
    return {
        "tool": "list_delivery_risks",
        "data_source": data_environment,
        "today": status.today.isoformat(),
        "soon_days": status.soon_days,
        # 본 기간의 마지막 날(오늘 + soon_days). 답변이 기간을 날짜로 말할 때 근거가 된다
        "period_end": (status.today + timedelta(days=status.soon_days)).isoformat(),
        "definition": (
            "위험 = 납기가 지난 미출하 건 + "
            "납기까지 soon_days일 이내인데 마지막 공정이 끝나지 않은 건"
        ),
        "packing_process_name": names.get(final or "", final),
        "count": total,
        "total_count": total,
        "overdue_count": sum(1 for r in risks if r["reason"] == "overdue"),
        "due_soon_unfinished_count": sum(1 for r in risks if r["reason"] == "due_soon_unfinished"),
        # 납기일이 없어 판단하지 않은 미출하 건 수
        "no_due_date_count": status.no_due_date_unshipped_count,
        "returned_count": min(total, row_limit),
        "truncated": total > row_limit,
        "sorted_by": "납기 이른 순",
        "rows": risks[:row_limit],
    }


# ---------------------------------------------------------------- 등록 정보

_NUMBER = {"number": {"type": "string", "description": "번호 전체(일부만으로는 찾지 않는다)"}}

DEFINITIONS: list[dict[str, Any]] = [
    _function(
        "search_claims",
        "클레임 목록. 접수일 최근 먼저 최대 30건. 고객사, 제품 LOT, 수주번호, 유형, 원인 공정, "
        "상태. "
        "최근 클레임이 들어온 업체를 물으면 이 도구를 쓴다.",
        {
            "received_date_from": {**_NULLABLE_DATE, "description": "접수일 시작(포함)"},
            "received_date_to": {**_NULLABLE_DATE, "description": "접수일 끝(포함)"},
            "customer_code": {**_NULLABLE_TEXT, "description": "거래처코드(정확히 일치)"},
            "status": {
                "type": ["string", "null"],
                "enum": ["open", "closed", None],
                "description": "open=처리 중, closed=종결",
            },
        },
    ),
    _function(
        "summarize_claims",
        "클레임 집계. 고객사·유형·원인 공정·접수 월별 건수와 클레임률(%)을 서버가 계산한다.",
        {
            "received_date_from": {**_NULLABLE_DATE, "description": "접수일 시작(포함)"},
            "received_date_to": {**_NULLABLE_DATE, "description": "접수일 끝(포함)"},
            "group_by": {"type": "string", "enum": ["customer", "type", "cause_process", "month"]},
        },
    ),
    _function(
        "trace_lot",
        # {production_order}는 회사별 말로 채운다(app.agent_tools.tool_definitions)
        "제품 LOT 번호·출하번호·수주번호 하나로 그 {production_order}의 출하, 공정 실적, 검사, "
        "사용한 원자재 LOT, "
        "클레임, 도면번호·견적번호를 조회한다.",
        _NUMBER,
    ),
    _function(
        "trace_material_lot",
        "원자재 LOT 번호 하나로 입고·입고검사와, 그 LOT을 쓴 {production_order}·출하·클레임 건수"
        "(영향 범위)를 조회한다.",
        _NUMBER,
    ),
    _function(
        "get_lead_time_kpis",
        "리드타임 KPI(제조 리드타임, 수주출하 리드타임)의 평균·기준값·목표값·대상 건수·빠진 건수와 "
        "납기 준수율(%). 기간은 끝난 날짜 기준이며 둘 다 null이면 전체 기간.",
        {
            "date_from": {**_NULLABLE_DATE, "description": "끝난 날짜 시작(포함)"},
            "date_to": {**_NULLABLE_DATE, "description": "끝난 날짜 끝(포함)"},
        },
    ),
    _function(
        "get_quote_breakdown",
        "견적번호 또는 도면번호 하나로 견적서의 원가 구성을 조회한다. 원가 줄별 금액과 비중(%), "
        "가장 큰 줄, 가장 비싼 공정, 빠진 입력값. 견적이 왜 그렇게 나왔는지 물으면 이 도구를 쓴다. "
        "금액 열람 권한이 없는 사용자에게는 금액·비중 없이 prices_hidden=true만 준다.",
        _NUMBER,
    ),
    _function(
        "list_delivery_risks",
        "납기 위험이 있는 미출하 {production_order}. 위험 = 납기가 지난 건(overdue) + 납기까지 "
        "soon_days일 이내인데 마지막 공정이 끝나지 않은 건(due_soon_unfinished). "
        "납기 이른 순 최대 30건. "
        "'납기가 지난 건'만 물으면 reason이 overdue인 줄만 답하고 납기가 남은 건은 적지 않는다. "
        "'이번 주 납기 위험'처럼 기간을 말하면 오늘부터 그 기간 끝까지의 날 수를 soon_days로 준다. "
        "기간을 말하지 않으면 null(설정 기본값).",
        {
            "soon_days": {
                "type": ["integer", "null"],
                "minimum": 0,
                "maximum": 365,
                "description": "오늘부터 며칠 이내의 납기를 볼지. null이면 설정 기본값",
            }
        },
    ),
]

# 도구 → 읽기 권한이 필요한 메뉴들(모두 있어야 한다). AGT 읽기는 공통으로 필요하다.
MENUS: dict[str, tuple[str, ...]] = {
    "search_claims": ("SHP",),
    "summarize_claims": ("SHP",),
    "trace_lot": ("SHP",),
    "trace_material_lot": ("INB",),
    "get_lead_time_kpis": ("KPI",),
    "get_quote_breakdown": ("QTE",),
    "list_delivery_risks": ("PRC", "SHP"),
}
ARGS: dict[str, type[_Args]] = {
    "search_claims": ClaimSearchArgs,
    "summarize_claims": ClaimSummaryArgs,
    "trace_lot": NumberArgs,
    "trace_material_lot": NumberArgs,
    "get_lead_time_kpis": PeriodArgs,
    "get_quote_breakdown": NumberArgs,
    "list_delivery_risks": RiskArgs,
}
RUNNERS: dict[str, Callable[[Session, Any, ToolContext], ToolOutcome]] = {
    "search_claims": _search_claims,
    "summarize_claims": _summarize_claims,
    "trace_lot": _trace_lot,
    "trace_material_lot": _trace_material_lot,
    "get_lead_time_kpis": _lead_time_kpis,
    "get_quote_breakdown": _quote_breakdown,
    "list_delivery_risks": _delivery_risks,
}
