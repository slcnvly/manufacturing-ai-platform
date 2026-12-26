"""Agent 읽기 전용 도구(4차): 생산·품질·설비·출하 현황과 견적 목록 (AGT-01, DSH-01~04, QTE-03).

- 현황 도구는 화면과 같은 함수(dsh_charts·dsh_timeline)를 부른다. 합계·비율·요약은 서버가 계산한다.
- 견적 목록의 금액은 금액 열람 권한이 있는 역할에게만 준다. 없으면 prices_hidden=true.
- 납기를 지킨 비율을 숨기는 환경에서는 그 값을 보내지 않고 delivery_rate_hidden=true만 준다.

이 모듈은 app.agent_tools의 이름을 쓴다(그 모듈의 맨 아래에서 도구 목록에 더한다).
"""

from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent_tools import ToolContext, ToolOutcome, _Args, _function, fit_rows
from app.agent_tools_trace import plain, price_visible, tool_settings
from app.dsh_charts import DEFAULT_DAYS, production_charts, quality_charts, shipping_charts
from app.dsh_timeline import equipment_charts
from app.iot.ext_status.store import status_engine
from app.models import Estimate

ROW_LIMIT = 20
DEFAULT_WINDOW_MINUTES = 480


class DaysArgs(_Args):
    days: Annotated[int | None, Field(ge=7, le=366)]


class WindowArgs(_Args):
    window_minutes: Annotated[int | None, Field(ge=10, le=1440)]


class NoArgs(_Args):
    pass


def _outcome(
    payload: dict[str, Any], ctx: ToolContext, count: int, key: str = "rows"
) -> ToolOutcome:
    payload = plain(payload)
    fit_rows(payload, key, ctx.max_result_chars)
    return ToolOutcome(
        status="ok",
        output=payload,
        result_count=len(payload[key]),
        total_count=count,
        truncated=bool(payload.get("truncated", False)),
        evidence={"kind": payload["tool"]},
    )


def _head(name: str, args: _Args, ctx: ToolContext) -> dict[str, Any]:
    return {
        "tool": name,
        "data_source": ctx.data_environment,
        "filters": args.model_dump(mode="json"),
    }


def _kg(value: Decimal | None) -> str | None:
    return None if value is None else str(value.quantize(Decimal(1), ROUND_HALF_UP))


def _production(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    assert isinstance(args, DaysArgs)
    data = production_charts(db, tool_settings(ctx), args.days or DEFAULT_DAYS)
    late = [r for r in data.rows if r.overdue]
    total = data.not_started_count + data.in_progress_count + data.completed_count
    payload = {
        **_head("get_production_status", args, ctx),
        "period_from": data.date_from,
        "period_to": data.date_to,
        "period_days": data.days,
        "count": total,
        "summary": data.summary,
        "now": {
            "not_started_count": data.not_started_count,
            "in_progress_count": data.in_progress_count,
            "overdue_unfinished_count": data.overdue_count,
        },
        "finished_in_period_count": data.finished_count,
        "finished_in_period_quantity": data.finished_quantity,
        "processes": [
            {
                "process_name": p.process_name,
                "in_progress_now_count": p.running_count,
                "finished_total_count": p.done_count,
            }
            for p in data.processes
        ],
        "daily_finished": [
            {"day": d.day, "finished_count": d.finished_count, "quantity": d.quantity}
            for d in data.daily
            if d.finished_count
        ][-31:],
        "overdue_unfinished": [
            {
                "order_no": r.order_no,
                "work_order_no": r.work_order_no,
                "customer_name": r.customer_name,
                "product_name": r.product_name,
                "due_date": r.due_date,
                "current_process_name": r.process_name,
            }
            for r in late[:ROW_LIMIT]
        ],
    }
    return _outcome(payload, ctx, total, "overdue_unfinished")


def _quality(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    assert isinstance(args, DaysArgs)
    data = quality_charts(db, tool_settings(ctx), args.days or DEFAULT_DAYS)
    payload = {
        **_head("get_quality_status", args, ctx),
        "period_from": data.date_from,
        "period_to": data.date_to,
        "period_days": data.days,
        "count": data.inspection_count,
        "summary": data.summary,
        "inspection_count": data.inspection_count,
        "fail_count": data.fail_count,
        "fail_rate_percent": data.fail_rate,
        "shipment_blocked_order_count": data.blocked_order_count,
        "open_claim_count": data.open_claim_count,
        "inspections": [
            {
                "inspection_name": i.name,
                "inspection_count": i.inspection_count,
                "fail_count": i.fail_count,
                "fail_rate_percent": i.fail_rate,
                "target_fail_rate_percent": i.target,
            }
            for i in data.inspections
        ],
        "defect_types": [
            {
                "defect_type": d.name,
                "count": d.count,
                "cumulative_percent": d.cumulative_percent,
            }
            for d in data.defects
        ],
        "recent_fails": [
            {
                "inspected_on": r.inspected_on,
                "inspection_name": r.inspection_name,
                "target_no": r.target_no,
                "defect_type": r.defect_type,
            }
            for r in data.rows[:ROW_LIMIT]
        ],
    }
    return _outcome(payload, ctx, data.inspection_count, "recent_fails")


def _equipment(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    assert isinstance(args, WindowArgs)
    settings = tool_settings(ctx)
    minutes = args.window_minutes or DEFAULT_WINDOW_MINUTES
    # 바깥 라인의 상태는 설비 상태 쪽 DB에 있다(전용 DB를 쓰지 않으면 지금 DB)
    with Session(status_engine(settings, ctx.engine)) as status_db:
        data = equipment_charts(db, status_db, settings, minutes)
        status_db.rollback()
    payload = {
        **_head("get_equipment_status", args, ctx),
        "window_minutes": minutes,
        "count": len(data.lines),
        "summary": data.summary,
        "running_count": data.running_count,
        "disconnected_count": data.disconnected_count,
        "alarm_count": data.alarm_count,
        "average_availability_percent": data.availability_percent,
        "never_connected_count": len(data.never_connected),
        "equipment": [
            {
                "name": line.name,
                "state": line.state_name,
                "last_seen_at": line.last_seen_at,
                "availability_percent": line.availability_percent,
                "alarm_count": line.alarm_count,
                "latest_speed": line.speeds[-1].speed if line.speeds else None,
            }
            for line in data.lines
        ],
    }
    return _outcome(payload, ctx, len(data.lines), "equipment")


def _shipping(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    assert isinstance(args, DaysArgs)
    data = shipping_charts(db, tool_settings(ctx), args.days or DEFAULT_DAYS)
    payload = {
        **_head("get_shipping_status", args, ctx),
        "period_from": data.date_from,
        "period_to": data.date_to,
        "period_days": data.days,
        "count": data.shipped_count,
        "summary": data.summary,
        "shipped_count": data.shipped_count,
        "shipped_weight_kg": _kg(data.weight_kg),
        "overdue_unshipped_count": data.overdue_count,
        "due_soon_unshipped_count": data.due_soon_count,
        "due_soon_days": data.soon_days,
        "date_check_needed_count": data.date_check_count,
        "date_check_needed_orders": [r.order_no for r in data.rows if r.date_check_needed][
            :ROW_LIMIT
        ],
        "customers_sorted_by": "중량이 많은 순서(건수 순서와 다를 수 있다)",
        "customers": [
            {
                "customer_name": c.customer_name,
                "shipped_count": c.shipped_count,
                "weight_kg": _kg(c.weight_kg),
            }
            for c in data.customers[:ROW_LIMIT]
        ],
        "daily": [
            {"day": d.day, "shipped_count": d.shipped_count, "weight_kg": _kg(d.weight_kg)}
            for d in data.daily
            if d.shipped_count
        ][-31:],
        "recent_shipments": [
            {
                "order_no": r.order_no,
                "customer_name": r.customer_name,
                "product_name": r.product_name,
                "due_date": r.due_date,
                "shipped_on": r.shipped_on,
                "weight_kg": _kg(r.weight_kg),
            }
            for r in data.rows[:ROW_LIMIT]
        ],
    }
    if data.delivery_rate_visible:
        payload["delivery"] = {
            "judged_count": data.judged_count,
            "on_time_count": data.on_time_count,
            "on_time_rate_percent": data.on_time_rate,
            "average_delay_days": data.average_delay_days,
            "median_delay_days": data.median_delay_days,
        }
    else:
        payload["delivery_rate_hidden"] = True
    return _outcome(payload, ctx, data.shipped_count, "recent_shipments")


def _estimates(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    visible = price_visible(db, ctx)
    total, drafts = db.execute(
        select(func.count(), func.count().filter(Estimate.status == "draft"))
    ).one()
    rows = db.scalars(
        select(Estimate).order_by(Estimate.quote_date.desc(), Estimate.id.desc()).limit(ROW_LIMIT)
    ).all()
    payload: dict[str, Any] = {
        **_head("list_estimates", args, ctx),
        "count": total,
        "draft_count": drafts,
        "confirmed_count": total - drafts,
        "returned_count": len(rows),
        "truncated": total > len(rows),
        "sorted_by": "견적일 최근 먼저",
        "rows": [
            {
                "estimate_no": e.estimate_no,
                "revision": e.revision,
                "title": e.title,
                "customer_name": e.customer_name,
                "quote_date": e.quote_date,
                "status": "작성 중" if e.status == "draft" else "확정",
                "unchecked_estimated_value_count": e.estimated_count,
                "missing_value_count": e.missing_count,
                **({"total_amount_won": e.total_amount} if visible else {}),
            }
            for e in rows
        ],
    }
    if not visible:
        payload["prices_hidden"] = True
    return _outcome(payload, ctx, total)


_DAYS = {
    "days": {
        "type": ["integer", "null"],
        "minimum": 7,
        "maximum": 366,
        "description": "오늘까지 최근 며칠을 볼지. 기간을 말하지 않으면 null(30일)",
    }
}

DEFINITIONS: list[dict[str, Any]] = [
    _function(
        "get_production_status",
        "생산 현황: 시작 전·진행 중 {production_order} 수, 공정마다 지금 진행 중인 수, "
        "기간 안에 끝낸 수와 수량, 날짜별 끝낸 수, 납기가 지났는데 끝나지 않은 건. "
        "생산이 어떻게 되고 있는지, 어느 공정에 몰려 있는지 물으면 이 도구를 쓴다.",
        _DAYS,
    ),
    _function(
        "get_quality_status",
        "품질 현황: 기간 안의 검사 건수·불합격 건수·불량률(%), 검사 종류별 불량률과 목표, "
        "불량 유형이 많은 순서, 출하가 막힌 건수, 처리 중인 클레임 수.",
        _DAYS,
    ),
    _function(
        "get_equipment_status",
        "설비 현황: 설비(라인)마다 지금 상태(가동·대기·정지·알람·통신 끊김), 가동률(%), 알람 횟수, "
        "생산속도. count가 0이면 신호를 받은 설비가 없는 것이다.",
        {
            "window_minutes": {
                "type": ["integer", "null"],
                "minimum": 10,
                "maximum": 1440,
                "description": "지금까지 최근 몇 분을 볼지. 말하지 않으면 null(8시간)",
            }
        },
    ),
    _function(
        "get_shipping_status",
        "출하 현황: 기간 안의 출하 건수와 중량(kg), 거래처별·날짜별 출하 건수와 중량(많은 순서), "
        "최근 출하 목록, 납기가 지났거나 가까운 미출하 건수, 날짜 확인이 필요한 건. "
        "어느 거래처에 많이 나갔는지, 얼마나 출하했는지 물으면 이 도구를 쓴다.",
        _DAYS,
    ),
    _function(
        "list_estimates",
        "견적 목록: 견적번호, 현장·건 이름, 거래처, 견적일, 상태(작성 중·확정)와 건수. 견적일 최근 "
        "먼저 최대 20건. 최근 견적이나 견적이 몇 건인지 물으면 이 도구를 쓴다. 금액 열람 권한이 "
        "없으면 prices_hidden=true이고 금액이 없다.",
        {},
    ),
]
MENUS: dict[str, tuple[str, ...]] = {
    "get_production_status": ("DSH",),
    "get_quality_status": ("DSH",),
    "get_equipment_status": ("DSH",),
    "get_shipping_status": ("DSH",),
    "list_estimates": ("QTE",),
}
ARGS: dict[str, type[_Args]] = {
    "get_production_status": DaysArgs,
    "get_quality_status": DaysArgs,
    "get_equipment_status": WindowArgs,
    "get_shipping_status": DaysArgs,
    "list_estimates": NoArgs,
}
RUNNERS: dict[str, Callable[[Session, Any, ToolContext], ToolOutcome]] = {
    "get_production_status": _production,
    "get_quality_status": _quality,
    "get_equipment_status": _equipment,
    "get_shipping_status": _shipping,
    "list_estimates": _estimates,
}
