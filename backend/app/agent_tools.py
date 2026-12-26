"""AI Agent 읽기 전용 도구 (AGT-01).

- 도구 이름과 인자는 신뢰하지 않는 입력이다. 목록에 없는 도구,
  스키마에 맞지 않는 인자는 실행하지 않는다.
- 실행 직전마다 질문한 사용자의 현재 권한(users 테이블)을 다시 검사한다:
  AGT 읽기 + 도구별 데이터 메뉴 읽기.
  권한이 없으면 모델에는 "권한 없음"만 전달한다.
- 조회는 읽기 전용 transaction(SET TRANSACTION READ ONLY)에서 SELECT만 한다. 쓰기 도구는 없다.
- 합계·건수·차이 계산은 모두 SQL이 한다. 결과에는 data_source와 근거 행 ID를 넣는다.
- 결과 없음은 빈 목록과 count=0으로 명시한다.
- 수주 비고(remarks)와 업로드 셀 원문(raw_values)은 모델에 보내지 않는다(V0.5 승인).
"""

import json
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy import Engine, and_, func, literal, or_, select, text
from sqlalchemy.orm import Session

from app.company import fill_terms
from app.config import Settings
from app.models import Customer, Item, OrderImportBatch, OrderImportRow, SalesOrder, User
from app.permissions import has_permission

SALES_ORDER_ROW_LIMIT = 50
SUMMARY_GROUP_LIMIT = 50
BATCH_LIMIT = 20
BATCH_ERROR_ROW_LIMIT = 30
MASTER_LIMIT = 30
# 이력에 남기는 근거 ID 수
EVIDENCE_ID_LIMIT = 20
CODE_MAX_LENGTH = 50
TIME_ZONE = "Asia/Seoul"

DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"

FORBIDDEN_OUTPUT = {"error": "forbidden", "message": "권한 없음"}
UNKNOWN_TOOL_OUTPUT = {"error": "unknown_tool", "message": "사용할 수 없는 도구입니다."}
TOOL_ERROR_OUTPUT = {"error": "tool_error", "message": "조회 중 오류가 발생했습니다."}

# ---------------------------------------------------------------- JSON 스키마(strict)

_NULLABLE_DATE = {"type": ["string", "null"], "pattern": DATE_PATTERN}
_ORDER_FILTER_PROPERTIES: dict[str, Any] = {
    "order_date_from": {**_NULLABLE_DATE, "description": "수주일자 시작(포함), YYYY-MM-DD"},
    "order_date_to": {**_NULLABLE_DATE, "description": "수주일자 끝(포함), YYYY-MM-DD"},
    "customer_code": {"type": ["string", "null"], "description": "거래처코드(정확히 일치)"},
    "item_code": {"type": ["string", "null"], "description": "품목코드(정확히 일치)"},
    "batch_id": {"type": ["integer", "null"], "description": "수주 업로드 배치 ID"},
}


def _function(name: str, description: str, properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "function",
        "name": name,
        "description": description,
        "strict": True,
        "parameters": {
            "type": "object",
            "additionalProperties": False,
            "required": list(properties),
            "properties": properties,
        },
    }


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    _function(
        "search_sales_orders",
        "확정된 수주 라인을 조회한다. 수주일자 오름차순 최대 50행. "
        "더 많으면 total_count와 앞 50행만 주고 truncated=true.",
        _ORDER_FILTER_PROPERTIES,
    ),
    _function(
        "summarize_sales_orders",
        "확정된 수주를 집계한다. 그룹별 라인 수와 단위별 수량 합계, 전체 합계를 서버가 계산한다. "
        "group_by=month이면 직전 월 대비 단위별 수량 차이도 준다. 최대 50그룹. "
        "전월(지난달·직전 월) 대비 질문에는 group_by=month, include_previous_month=true를 쓴다.",
        {
            **_ORDER_FILTER_PROPERTIES,
            "group_by": {"type": "string", "enum": ["customer", "item", "month", "none"]},
            "include_previous_month": {
                "type": "boolean",
                "description": "group_by=month일 때 조회 기간 첫 달의 바로 앞 달"
                "(달력 기준 한 달 전체) 값을 previous_month로 주고, "
                "첫 달의 전월 대비 차이도 계산한다. "
                "전월 대비 질문에는 true, 그 밖에는 false",
            },
        },
    ),
    _function(
        "list_import_batches",
        "수주 엑셀 업로드 배치 목록. 업로드 시각 최근순 최대 20건. "
        "배치 ID, 파일명, 업로더, 상태, 총·정상·오류 행 수.",
        {
            "uploaded_date_from": {**_NULLABLE_DATE, "description": "업로드일 시작(포함)"},
            "uploaded_date_to": {**_NULLABLE_DATE, "description": "업로드일 끝(포함)"},
            "status": {
                "type": ["string", "null"],
                "enum": ["preview", "confirmed", "cancelled", None],
                "description": "preview=미리보기, confirmed=확정, cancelled=취소",
            },
        },
    ),
    _function(
        "get_import_batch_errors",
        "수주 업로드 배치 하나의 검증 오류 요약. "
        "오류 항목별 건수와 오류 행 최대 30개(행 번호, 오류 내용).",
        {"batch_id": {"type": "integer", "minimum": 1, "description": "업로드 배치 ID"}},
    ),
    _function(
        "lookup_master",
        "품목 또는 거래처 기준정보를 코드 또는 이름의 일부로 찾는다. 최대 30건.",
        {
            "kind": {"type": "string", "enum": ["item", "customer"]},
            "query": {"type": "string", "description": "코드 또는 이름의 일부(1~50자)"},
        },
    ),
]

# 도구 → 데이터 메뉴(읽기 권한 필요). AGT 읽기는 모든 도구에 공통으로 필요하다.
TOOL_MENUS: dict[str, tuple[str, ...]] = {
    "search_sales_orders": ("HUB",),
    "summarize_sales_orders": ("HUB",),
    "list_import_batches": ("HUB",),
    "get_import_batch_errors": ("HUB",),
    "lookup_master": ("MST",),
}

# ---------------------------------------------------------------- 인자 검증(서버)


def _clean_code(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) > CODE_MAX_LENGTH:
        raise ValueError("too long")
    return stripped


def _parse_date(value: str | None) -> str | None:
    if value is None:
        return None
    return date.fromisoformat(value).isoformat()


class _Args(BaseModel):
    # 모든 필드 필수(strict 스키마와 같음), 모르는 필드 거부, 타입 자동 변환 없음
    model_config = ConfigDict(extra="forbid", strict=True)


class _DateRange(_Args):
    @staticmethod
    def _range_ok(start: str | None, end: str | None) -> None:
        if start is not None and end is not None and start > end:
            raise ValueError("date range")


DateText = Annotated[str | None, Field(pattern=DATE_PATTERN), AfterValidator(_parse_date)]
CodeText = Annotated[str | None, AfterValidator(_clean_code)]


class OrderFilterArgs(_DateRange):
    order_date_from: DateText
    order_date_to: DateText
    customer_code: CodeText
    item_code: CodeText
    batch_id: Annotated[int | None, Field(ge=1)]

    @model_validator(mode="after")
    def _check_range(self) -> "OrderFilterArgs":
        self._range_ok(self.order_date_from, self.order_date_to)
        return self


class SummaryArgs(OrderFilterArgs):
    group_by: Literal["customer", "item", "month", "none"]
    # group_by=month일 때만 효과가 있다(다른 묶음 기준에서는 무시하고 previous_month=null).
    include_previous_month: bool


class BatchListArgs(_DateRange):
    uploaded_date_from: DateText
    uploaded_date_to: DateText
    status: Literal["preview", "confirmed", "cancelled"] | None

    @model_validator(mode="after")
    def _check_range(self) -> "BatchListArgs":
        self._range_ok(self.uploaded_date_from, self.uploaded_date_to)
        return self


class BatchErrorArgs(_Args):
    batch_id: Annotated[int, Field(ge=1)]


class MasterArgs(_Args):
    kind: Literal["item", "customer"]
    query: str

    @field_validator("query")
    @classmethod
    def _query(cls, value: str) -> str:
        stripped = value.strip()
        if not 1 <= len(stripped) <= CODE_MAX_LENGTH:
            raise ValueError("length")
        return stripped


ARG_MODELS: dict[str, type[_Args]] = {
    "search_sales_orders": OrderFilterArgs,
    "summarize_sales_orders": SummaryArgs,
    "list_import_batches": BatchListArgs,
    "get_import_batch_errors": BatchErrorArgs,
    "lookup_master": MasterArgs,
}


class InvalidArguments(Exception):
    def __init__(self, fields: list[str]) -> None:
        super().__init__("invalid arguments")
        self.fields = fields


def validate_arguments(tool_name: str, raw_arguments: str) -> _Args:
    """모델이 보낸 arguments(JSON 문자열)를 검증한다. 실패하면 문제 필드 이름만 담아 예외."""
    try:
        data = json.loads(raw_arguments)
    except (ValueError, TypeError):
        raise InvalidArguments(["(arguments)"]) from None
    if not isinstance(data, dict):
        raise InvalidArguments(["(arguments)"])
    try:
        return ARG_MODELS[tool_name].model_validate(data)
    except ValidationError as exc:
        fields = sorted({str(e["loc"][0]) if e["loc"] else "(range)" for e in exc.errors()})
        raise InvalidArguments(fields) from None


# ---------------------------------------------------------------- 실행 결과


@dataclass
class ToolOutcome:
    status: str  # ok / unknown_tool / invalid_arguments / forbidden / error
    # 모델에 보내는 결과(function_call_output.output에 JSON 문자열로 들어간다)
    output: dict[str, Any]
    arguments: dict[str, Any] | None = None
    error_fields: list[str] = field(default_factory=list)
    result_count: int | None = None
    total_count: int | None = None
    truncated: bool = False
    evidence: dict[str, Any] | None = None
    duration_ms: int = 0

    def output_json(self) -> str:
        return dump_json(self.output)


def dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))


@dataclass(frozen=True)
class ToolContext:
    engine: Engine
    user_id: int
    data_environment: str
    max_result_chars: int
    # 남은 시간(밀리초). 조회 statement_timeout으로 쓴다.
    remaining_ms: int
    # 회사 프로필·설정값(납기 임박 일수 등)을 쓰는 도구용. None이면 get_settings()
    settings: Settings | None = None
    # 문서 검색용 임베딩 클라이언트(app.rag.EmbeddingClient). None이면 문서 검색을 쓸 수 없다.
    embedder: Any = None


@contextmanager
def read_only_session(engine: Engine, timeout_ms: int) -> Iterator[Session]:
    """읽기 전용 transaction. 쓰기 SQL은 DB가 거부한다(prompt injection 방어의 마지막 선)."""
    with Session(engine) as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        session.execute(text(f"SET LOCAL statement_timeout = {max(int(timeout_ms), 1)}"))
        try:
            yield session
        finally:
            session.rollback()


def fit_rows(payload: dict[str, Any], rows_key: str, max_chars: int) -> bool:
    """결과 JSON이 max_chars(문자 수)를 넘으면 뒤에서부터 행을 줄인다. 줄였으면 True."""
    rows: list[Any] = payload[rows_key]
    cut = False
    while rows and len(dump_json(payload)) > max_chars:
        rows.pop()
        cut = True
    if cut:
        payload["returned_count"] = len(rows)
        payload["truncated"] = True
    return cut


def _user_can_use(db: Session, user_id: int, menus: tuple[str, ...]) -> bool:
    """AGT 읽기 + 도구가 요구하는 메뉴 모두의 읽기 권한."""
    row = db.execute(select(User.role, User.is_active).where(User.id == user_id)).one_or_none()
    if row is None or not row.is_active:
        return False
    return has_permission(row.role, "AGT", "read") and all(
        has_permission(row.role, menu, "read") for menu in menus
    )


def run_tool(name: str, raw_arguments: str, ctx: ToolContext) -> ToolOutcome:
    started = time.monotonic()
    outcome = _run_tool(name, raw_arguments, ctx)
    outcome.duration_ms = int((time.monotonic() - started) * 1000)
    return outcome


def _run_tool(name: str, raw_arguments: str, ctx: ToolContext) -> ToolOutcome:
    if name not in TOOL_NAMES:
        return ToolOutcome(status="unknown_tool", output=dict(UNKNOWN_TOOL_OUTPUT))
    try:
        args = validate_arguments(name, raw_arguments)
    except InvalidArguments as exc:
        return ToolOutcome(
            status="invalid_arguments",
            output={
                "error": "invalid_arguments",
                "fields": exc.fields,
                "message": "인자가 올바르지 않습니다. 날짜는 YYYY-MM-DD, 코드는 50자 이하입니다.",
            },
            error_fields=exc.fields,
        )
    validated = args.model_dump(mode="json")
    with read_only_session(ctx.engine, ctx.remaining_ms) as db:
        if not _user_can_use(db, ctx.user_id, TOOL_MENUS[name]):
            return ToolOutcome(
                status="forbidden", output=dict(FORBIDDEN_OUTPUT), arguments=validated
            )
        outcome = EXECUTORS[name](db, args, ctx)
    outcome.arguments = validated
    return outcome


# ---------------------------------------------------------------- 수주 조회·집계 (HUB 읽기)


def _order_conditions(args: OrderFilterArgs, data_environment: str) -> list[Any]:
    conditions: list[Any] = [SalesOrder.data_source == data_environment]
    if args.order_date_from is not None:
        conditions.append(SalesOrder.order_date >= date.fromisoformat(args.order_date_from))
    if args.order_date_to is not None:
        conditions.append(SalesOrder.order_date <= date.fromisoformat(args.order_date_to))
    if args.customer_code is not None:
        conditions.append(Customer.customer_code == args.customer_code)
    if args.item_code is not None:
        conditions.append(Item.item_code == args.item_code)
    if args.batch_id is not None:
        conditions.append(SalesOrder.batch_id == args.batch_id)
    return conditions


def _order_join(stmt: Any) -> Any:
    return stmt.join(Customer, Customer.id == SalesOrder.customer_id).join(
        Item, Item.id == SalesOrder.item_id
    )


ORDER_SORT = (SalesOrder.order_date, SalesOrder.order_no, SalesOrder.line_no)


def _search_sales_orders(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    assert isinstance(args, OrderFilterArgs)
    conditions = _order_conditions(args, ctx.data_environment)
    total = db.scalar(_order_join(select(func.count()).select_from(SalesOrder)).where(*conditions))
    total = total or 0
    rows = db.execute(
        _order_join(
            select(
                SalesOrder.id,
                SalesOrder.order_no,
                SalesOrder.line_no,
                SalesOrder.order_date,
                Customer.customer_code,
                Customer.customer_name,
                Item.item_code,
                Item.item_name,
                SalesOrder.quantity,
                SalesOrder.unit,
                SalesOrder.due_date,
                SalesOrder.batch_id,
            ).select_from(SalesOrder)
        )
        .where(*conditions)
        .order_by(*ORDER_SORT)
        .limit(SALES_ORDER_ROW_LIMIT)
    ).all()
    items = [
        {
            "sales_order_id": r.id,
            "order_no": r.order_no,
            "line_no": r.line_no,
            "order_date": r.order_date.isoformat(),
            "customer_code": r.customer_code,
            "customer_name": r.customer_name,
            "item_code": r.item_code,
            "item_name": r.item_name,
            "quantity": str(r.quantity),
            "unit": r.unit,
            "due_date": None if r.due_date is None else r.due_date.isoformat(),
            "batch_id": r.batch_id,
        }
        for r in rows
    ]
    payload: dict[str, Any] = {
        "tool": "search_sales_orders",
        "data_source": ctx.data_environment,
        "filters": args.model_dump(mode="json"),
        "count": total,
        "total_count": total,
        "returned_count": len(items),
        "truncated": total > len(items),
        "rows": items,
    }
    fit_rows(payload, "rows", ctx.max_result_chars)
    ids = [r["sales_order_id"] for r in payload["rows"]]
    return ToolOutcome(
        status="ok",
        output=payload,
        result_count=len(ids),
        total_count=total,
        truncated=bool(payload["truncated"]),
        evidence={"kind": "sales_order", "ids": ids[:EVIDENCE_ID_LIMIT]},
    )


def _group_columns(group_by: str) -> tuple[Any, Any]:
    if group_by == "customer":
        return Customer.customer_code, Customer.customer_name
    if group_by == "item":
        return Item.item_code, Item.item_name
    if group_by == "month":
        month = func.to_char(SalesOrder.order_date, "YYYY-MM")
        return month, month
    return literal("all"), literal("전체")


def _summarize_sales_orders(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    assert isinstance(args, SummaryArgs)
    conditions = _order_conditions(args, ctx.data_environment)
    key_col, label_col = _group_columns(args.group_by)

    # 직전 월 포함(E08 대응): 조회 기간 첫 달의 바로 앞 달(달력 기준 한 달 전체)까지 하한을 넓혀
    # 같은 SQL 창 함수(LAG)로 첫 달의 전월 대비 차이를 계산한다. 앞 달은 previous_month로 따로 주고
    # 그룹 목록·합계·건수에는 넣지 않는다.
    previous_key: str | None = None
    first_key: str | None = None
    query_conditions = conditions
    if args.group_by == "month" and args.include_previous_month:
        if args.order_date_from is not None:
            first_month: date | None = date.fromisoformat(args.order_date_from).replace(day=1)
        else:
            first = db.scalar(
                _order_join(
                    select(func.min(func.date_trunc("month", SalesOrder.order_date))).select_from(
                        SalesOrder
                    )
                ).where(*conditions)
            )
            first_month = None if first is None else first.date()
        if first_month is not None:
            previous_month = (first_month - timedelta(days=1)).replace(day=1)
            first_key = first_month.strftime("%Y-%m")
            previous_key = previous_month.strftime("%Y-%m")
            # 원래 조회 기간 OR 직전 달 한 달 전체(조회 시작일이 월 중간이어도 첫 달에 섞이지 않게)
            previous_only = args.model_copy(
                update={
                    "order_date_from": previous_month.isoformat(),
                    "order_date_to": (first_month - timedelta(days=1)).isoformat(),
                }
            )
            query_conditions = [
                or_(
                    and_(*conditions),
                    and_(*_order_conditions(previous_only, ctx.data_environment)),
                )
            ]

    # 그룹 × 단위별 라인 수와 수량 합계(SQL). 월 집계는 직전 월 대비 차이도 SQL 창 함수로 계산한다.
    grouped = (
        _order_join(
            select(
                key_col.label("group_key"),
                label_col.label("group_label"),
                SalesOrder.unit.label("unit"),
                func.count().label("line_count"),
                func.sum(SalesOrder.quantity).label("quantity"),
            ).select_from(SalesOrder)
        )
        .where(*query_conditions)
        .group_by(key_col, label_col, SalesOrder.unit)
        .subquery()
    )
    # 합계·건수는 조회 기간(첫 달 이후)만 센다. 직전 월 포함이 아니면 조건 없음.
    in_range: list[Any] = [] if first_key is None else [grouped.c.group_key >= first_key]
    previous = func.lag(grouped.c.quantity).over(
        partition_by=grouped.c.unit, order_by=grouped.c.group_key
    )
    lag_key = func.lag(grouped.c.group_key).over(
        partition_by=grouped.c.unit, order_by=grouped.c.group_key
    )
    unit_rows = db.execute(
        select(
            grouped.c.group_key,
            grouped.c.group_label,
            grouped.c.unit,
            grouped.c.line_count,
            grouped.c.quantity,
            (grouped.c.quantity - previous).label("change"),
            lag_key.label("compared_to"),
        ).order_by(grouped.c.group_key, grouped.c.unit)
    ).all()

    groups: dict[str, dict[str, Any]] = {}
    previous_units: list[dict[str, Any]] = []
    for r in unit_rows:
        if previous_key is not None and str(r.group_key) == previous_key:
            previous_units.append(
                {"unit": r.unit, "order_line_count": r.line_count, "quantity": str(r.quantity)}
            )
            continue
        group = groups.setdefault(
            str(r.group_key),
            {"key": str(r.group_key), "label": str(r.group_label), "quantity_by_unit": []},
        )
        group["quantity_by_unit"].append(
            {"unit": r.unit, "order_line_count": r.line_count, "quantity": str(r.quantity)}
        )
        if args.group_by == "month":
            group.setdefault("change_from_previous", [])
            if r.change is not None:
                group["change_from_previous"].append(
                    {"unit": r.unit, "compared_to": r.compared_to, "quantity": str(r.change)}
                )

    # 그룹별 라인 수(단위 합산)와 전체 합계도 SQL로 계산한다.
    group_counts: dict[str, Any] = dict(
        db.execute(
            select(grouped.c.group_key, func.sum(grouped.c.line_count))
            .where(*in_range)
            .group_by(grouped.c.group_key)
        ).all()
    )
    for key, group in groups.items():
        group["order_line_count"] = int(group_counts[key])
    totals = db.execute(
        select(grouped.c.unit, func.sum(grouped.c.line_count), func.sum(grouped.c.quantity))
        .where(*in_range)
        .group_by(grouped.c.unit)
        .order_by(grouped.c.unit)
    ).all()
    total_lines = int(
        db.scalar(select(func.coalesce(func.sum(grouped.c.line_count), 0)).where(*in_range)) or 0
    )
    previous_lines = (
        int(
            db.scalar(
                select(func.coalesce(func.sum(grouped.c.line_count), 0)).where(
                    grouped.c.group_key == previous_key
                )
            )
            or 0
        )
        if previous_key is not None
        else 0
    )
    evidence_ids = list(
        db.scalars(
            _order_join(select(SalesOrder.id).select_from(SalesOrder))
            .where(*conditions)
            .order_by(*ORDER_SORT)
            .limit(EVIDENCE_ID_LIMIT)
        ).all()
    )

    group_list = list(groups.values())
    shown = group_list[:SUMMARY_GROUP_LIMIT]
    payload: dict[str, Any] = {
        "tool": "summarize_sales_orders",
        "data_source": ctx.data_environment,
        "filters": args.model_dump(mode="json"),
        "group_by": args.group_by,
        "count": total_lines,
        "group_count": len(group_list),
        "returned_count": len(shown),
        "truncated": len(group_list) > len(shown),
        "totals": {
            "order_line_count": total_lines,
            "quantity_by_unit": [
                {"unit": unit, "order_line_count": int(lines), "quantity": str(qty)}
                for unit, lines, qty in totals
            ],
        },
        "groups": shown,
        # 직전 월 포함일 때만 값이 있다(조회 기간 첫 달의 바로 앞 달, 합계·건수에는 넣지 않음)
        "previous_month": None
        if previous_key is None
        else {
            "key": previous_key,
            "order_line_count": previous_lines,
            "quantity_by_unit": previous_units,
        },
        "evidence_sales_order_ids": evidence_ids,
    }
    fit_rows(payload, "groups", ctx.max_result_chars)
    return ToolOutcome(
        status="ok",
        output=payload,
        result_count=len(payload["groups"]),
        total_count=len(group_list),
        truncated=bool(payload["truncated"]),
        evidence={"kind": "sales_order", "ids": evidence_ids, "line_count": total_lines},
    )


# ---------------------------------------------------------------- 업로드 배치 (HUB 읽기)


def _local_date(column: Any) -> Any:
    return func.date(func.timezone(TIME_ZONE, column))


def _list_import_batches(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    assert isinstance(args, BatchListArgs)
    conditions: list[Any] = [OrderImportBatch.data_source == ctx.data_environment]
    if args.uploaded_date_from is not None:
        conditions.append(
            _local_date(OrderImportBatch.uploaded_at) >= date.fromisoformat(args.uploaded_date_from)
        )
    if args.uploaded_date_to is not None:
        conditions.append(
            _local_date(OrderImportBatch.uploaded_at) <= date.fromisoformat(args.uploaded_date_to)
        )
    if args.status is not None:
        conditions.append(OrderImportBatch.status == args.status)
    total = db.scalar(select(func.count()).select_from(OrderImportBatch).where(*conditions)) or 0
    rows = db.execute(
        select(
            OrderImportBatch.id,
            OrderImportBatch.file_name,
            User.display_name,
            func.to_char(
                func.timezone(TIME_ZONE, OrderImportBatch.uploaded_at), "YYYY-MM-DD HH24:MI"
            ).label("uploaded_at"),
            OrderImportBatch.status,
            OrderImportBatch.total_rows,
            OrderImportBatch.valid_rows,
            OrderImportBatch.error_rows,
        )
        .join(User, User.id == OrderImportBatch.uploaded_by)
        .where(*conditions)
        .order_by(OrderImportBatch.uploaded_at.desc(), OrderImportBatch.id.desc())
        .limit(BATCH_LIMIT)
    ).all()
    items = [
        {
            "batch_id": r.id,
            "file_name": r.file_name,
            "uploaded_by": r.display_name,
            "uploaded_at": r.uploaded_at,
            "status": r.status,
            "total_rows": r.total_rows,
            "valid_rows": r.valid_rows,
            "error_rows": r.error_rows,
        }
        for r in rows
    ]
    payload: dict[str, Any] = {
        "tool": "list_import_batches",
        "data_source": ctx.data_environment,
        "filters": args.model_dump(mode="json"),
        "time_zone": TIME_ZONE,
        "count": total,
        "total_count": total,
        "returned_count": len(items),
        "truncated": total > len(items),
        "rows": items,
    }
    fit_rows(payload, "rows", ctx.max_result_chars)
    ids = [r["batch_id"] for r in payload["rows"]]
    return ToolOutcome(
        status="ok",
        output=payload,
        result_count=len(ids),
        total_count=total,
        truncated=bool(payload["truncated"]),
        evidence={"kind": "import_batch", "ids": ids[:EVIDENCE_ID_LIMIT]},
    )


ERROR_FIELD_SQL = text(
    "SELECT coalesce(e->>'field', '(행 전체)') AS field, count(*) AS count "
    "FROM order_import_rows r CROSS JOIN LATERAL jsonb_array_elements(r.errors) AS e "
    "WHERE r.batch_id = :batch_id GROUP BY 1 ORDER BY 2 DESC, 1"
)


def _get_import_batch_errors(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    assert isinstance(args, BatchErrorArgs)
    batch = db.execute(
        select(
            OrderImportBatch.id,
            OrderImportBatch.file_name,
            OrderImportBatch.status,
            OrderImportBatch.total_rows,
            OrderImportBatch.error_rows,
        ).where(
            OrderImportBatch.id == args.batch_id,
            OrderImportBatch.data_source == ctx.data_environment,
        )
    ).one_or_none()
    if batch is None:
        payload: dict[str, Any] = {
            "tool": "get_import_batch_errors",
            "data_source": ctx.data_environment,
            "filters": args.model_dump(mode="json"),
            "found": False,
            "count": 0,
            "by_field": [],
            "rows": [],
            "truncated": False,
        }
        return ToolOutcome(
            status="ok",
            output=payload,
            result_count=0,
            total_count=0,
            evidence={"kind": "import_batch", "ids": []},
        )
    error_row_count = (
        db.scalar(
            select(func.count())
            .select_from(OrderImportRow)
            .where(OrderImportRow.batch_id == batch.id, OrderImportRow.is_valid.is_(False))
        )
        or 0
    )
    by_field = [
        {"field": r.field, "count": r.count}
        for r in db.execute(ERROR_FIELD_SQL, {"batch_id": batch.id})
    ]
    rows = db.execute(
        select(OrderImportRow.row_number, OrderImportRow.errors)
        .where(OrderImportRow.batch_id == batch.id, OrderImportRow.is_valid.is_(False))
        .order_by(OrderImportRow.row_number)
        .limit(BATCH_ERROR_ROW_LIMIT)
    ).all()
    # 셀 원문(raw_values)은 보내지 않는다. 오류 문구는 데이터로만 다룬다(시스템 지시에 명시).
    items = [
        {
            "row_number": r.row_number,
            "errors": [{"field": e.get("field"), "message": e.get("message")} for e in r.errors],
        }
        for r in rows
    ]
    payload = {
        "tool": "get_import_batch_errors",
        "data_source": ctx.data_environment,
        "filters": args.model_dump(mode="json"),
        "found": True,
        "batch": {
            "batch_id": batch.id,
            "file_name": batch.file_name,
            "status": batch.status,
            "total_rows": batch.total_rows,
            "error_rows": batch.error_rows,
        },
        "count": error_row_count,
        "error_row_count": error_row_count,
        "by_field": by_field,
        "returned_count": len(items),
        "truncated": error_row_count > len(items),
        "rows": items,
    }
    fit_rows(payload, "rows", ctx.max_result_chars)
    row_numbers = [r["row_number"] for r in payload["rows"]]
    return ToolOutcome(
        status="ok",
        output=payload,
        result_count=len(row_numbers),
        total_count=error_row_count,
        truncated=bool(payload["truncated"]),
        evidence={
            "kind": "import_row",
            "batch_id": batch.id,
            "ids": row_numbers[:EVIDENCE_ID_LIMIT],
        },
    )


# ---------------------------------------------------------------- 기준정보 (MST 읽기)


def _like_pattern(query: str) -> str:
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _lookup_master(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    assert isinstance(args, MasterArgs)
    pattern = _like_pattern(args.query)
    if args.kind == "item":
        table: Any = Item
        code_col, name_col, source_col = Item.item_code, Item.item_name, Item.data_source
        columns: tuple[Any, ...] = (
            Item.id,
            Item.item_code,
            Item.item_name,
            Item.default_unit,
            Item.is_active,
        )
    else:
        table = Customer
        code_col, name_col, source_col = (
            Customer.customer_code,
            Customer.customer_name,
            Customer.data_source,
        )
        columns = (Customer.id, Customer.customer_code, Customer.customer_name, Customer.is_active)
    conditions = [
        source_col == ctx.data_environment,
        code_col.ilike(pattern, escape="\\") | name_col.ilike(pattern, escape="\\"),
    ]
    total = db.scalar(select(func.count()).select_from(table).where(*conditions)) or 0
    rows = db.execute(select(*columns).where(*conditions).order_by(code_col).limit(MASTER_LIMIT))
    items: list[dict[str, Any]] = []
    for r in rows:
        if args.kind == "item":
            items.append(
                {"id": r[0], "code": r[1], "name": r[2], "default_unit": r[3], "is_active": r[4]}
            )
        else:
            items.append({"id": r[0], "code": r[1], "name": r[2], "is_active": r[3]})
    payload: dict[str, Any] = {
        "tool": "lookup_master",
        "data_source": ctx.data_environment,
        "filters": args.model_dump(mode="json"),
        "count": total,
        "total_count": total,
        "returned_count": len(items),
        "truncated": total > len(items),
        "rows": items,
    }
    fit_rows(payload, "rows", ctx.max_result_chars)
    ids = [r["id"] for r in payload["rows"]]
    return ToolOutcome(
        status="ok",
        output=payload,
        result_count=len(ids),
        total_count=total,
        truncated=bool(payload["truncated"]),
        evidence={"kind": args.kind, "ids": ids[:EVIDENCE_ID_LIMIT]},
    )


EXECUTORS: dict[str, Callable[[Session, Any, ToolContext], ToolOutcome]] = {
    "search_sales_orders": _search_sales_orders,
    "summarize_sales_orders": _summarize_sales_orders,
    "list_import_batches": _list_import_batches,
    "get_import_batch_errors": _get_import_batch_errors,
    "lookup_master": _lookup_master,
}

# 2차 도구(클레임·LOT 추적·리드타임·견적 설명·납기 위험)를 목록에 더한다.
# agent_tools_trace가 이 모듈의 이름들을 쓰므로 맨 아래에서 가져온다.
# 다른 곳에서는 agent_tools_trace를 직접 import하지 않고 이 모듈을 통해서만 쓴다.
from app import agent_tools_trace as _trace  # noqa: E402

TOOL_DEFINITIONS.extend(_trace.DEFINITIONS)
TOOL_MENUS.update(_trace.MENUS)
ARG_MODELS.update(_trace.ARGS)
EXECUTORS.update(_trace.RUNNERS)

# 3차 도구(문서 검색)도 같은 방식으로 더한다.
from app import agent_tools_docs as _docs  # noqa: E402

TOOL_DEFINITIONS.extend(_docs.DEFINITIONS)
TOOL_MENUS.update(_docs.MENUS)
ARG_MODELS.update(_docs.ARGS)
EXECUTORS.update(_docs.RUNNERS)

# 4차 도구(생산·품질·설비·출하 현황, 견적 목록)
from app import agent_tools_status as _status  # noqa: E402

TOOL_DEFINITIONS.extend(_status.DEFINITIONS)
TOOL_MENUS.update(_status.MENUS)
ARG_MODELS.update(_status.ARGS)
EXECUTORS.update(_status.RUNNERS)
TOOL_NAMES = frozenset(d["name"] for d in TOOL_DEFINITIONS)


def tool_definitions(words: Mapping[str, str]) -> list[dict[str, Any]]:
    """모델과 화면에 주는 도구 정의. 설명의 {production_order} 같은 자리를 회사별 말로 채운다.

    words = app.company.terms(프로필). TOOL_DEFINITIONS는 자리가 채워지지 않은 원본이다.
    """
    return [
        {**definition, "description": fill_terms(definition["description"], words)}
        for definition in TOOL_DEFINITIONS
    ]
