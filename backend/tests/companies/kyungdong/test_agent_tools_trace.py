"""Agent 2차 도구 테스트 (AGT-01, AGT-02, INB-05, SHP-05). 데이터는 synthetic(가상), 모델 호출 없음.

도구 결과는 화면 API(같은 조회 함수)와 테스트가 직접 쓴 SQL에 맞춰 본다.
금액 열람 권한이 없는 역할에게는 금액·단가·원가 비중이 나가지 않아야 한다.
"""

import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app import permissions
from app.agent_numbers import Evidence, unverified_numbers
from app.agent_tools import FORBIDDEN_OUTPUT, TOOL_DEFINITIONS, ToolContext, run_tool
from app.config import get_settings
from tests.companies.kyungdong.scenario import scenario_company, seed_generated
from tests.companies.kyungdong.test_quote_flow import NOW, generate
from tests.helpers import create_user, execute, holds_number
from tests.order_helpers import admin_client, override_settings
from tests.trace_helpers import scalar

MakeClient = Callable[[], TestClient]
NEW_TOOLS = {
    "search_claims",
    "summarize_claims",
    "trace_lot",
    "trace_material_lot",
    "get_lead_time_kpis",
    "get_quote_breakdown",
    "list_delivery_risks",
}
ALL_CLAIMS = {
    "received_date_from": None,
    "received_date_to": None,
    "customer_code": None,
    "status": None,
}
ALL_PERIOD = {"date_from": None, "date_to": None}
PRICE_KEYS = (
    "amount",
    "unit_price_amount",
    "total_amount",
    "quote_total_amount",
    "priced_line_total_amount",
    "share_percent",
    "by_kind",
    "largest_line",
    "most_expensive_process",
)


def _run(engine: Engine, user_id: int, name: str, args: dict[str, Any], **changes: Any) -> Any:
    values: dict[str, Any] = {
        "engine": engine,
        "user_id": user_id,
        "data_environment": "synthetic",
        "max_result_chars": 12_000,
        "remaining_ms": 10_000,
        "settings": get_settings().model_copy(update={"company": scenario_company()}),
    }
    values |= changes
    return run_tool(name, json.dumps(args), ToolContext(**values))


def _user(engine: Engine, login_id: str, role: str) -> int:
    return create_user(engine, login_id, role=role)


def _admin_id(engine: Engine) -> int:
    return int(scalar(engine, "SELECT id FROM users WHERE login_id = 'admin1'"))


def _keys(value: Any) -> set[str]:
    """결과 JSON에 나오는 모든 키 이름."""
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in _keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in _keys(v)}
    return set()


def test_agt02_new_tool_schemas_are_strict() -> None:
    """2차 도구 7개가 등록되고 strict 스키마 규칙을 지킨다 (AGT-02)."""
    by_name = {t["name"]: t for t in TOOL_DEFINITIONS}
    assert set(by_name) >= NEW_TOOLS and len(by_name) == len(TOOL_DEFINITIONS) == 13
    for name in NEW_TOOLS:
        params = by_name[name]["parameters"]
        assert by_name[name]["strict"] is True
        assert params["additionalProperties"] is False
        assert set(params["required"]) == set(params["properties"])


# ---------------------------------------------------------------- 클레임


def test_shp05_claim_tools_match_screen(make_client: MakeClient, test_engine: Engine) -> None:
    """클레임 목록·집계 도구가 클레임분석 화면과 같은 숫자를 낸다 (SHP-05, AGT-02)."""
    seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    admin = _admin_id(test_engine)
    with override_settings(company=scenario_company()):
        screen = client.get("/shp/claim-analysis").json()
    total = scalar(test_engine, "SELECT count(*) FROM claims")
    assert total > 0 and screen["claim_count"] == total

    found = _run(test_engine, admin, "search_claims", ALL_CLAIMS)
    assert found.status == "ok" and found.total_count == total
    rows = found.output["rows"]
    assert len(rows) == min(total, 30) and found.output["truncated"] == (total > 30)
    # 접수일 최근 먼저
    assert [r["received_on"] for r in rows] == sorted(
        (r["received_on"] for r in rows), reverse=True
    )
    newest = scalar(
        test_engine,
        "SELECT c.customer_name FROM claims k JOIN shipments s ON s.id = k.shipment_id"
        " JOIN production_orders o ON o.id = s.production_order_id"
        " JOIN customers c ON c.id = o.customer_id ORDER BY k.received_on DESC, k.id DESC LIMIT 1",
    )
    assert rows[0]["customer_name"] == newest

    open_count = scalar(test_engine, "SELECT count(*) FROM claims WHERE status = 'open'")
    only_open = _run(test_engine, admin, "search_claims", {**ALL_CLAIMS, "status": "open"})
    assert only_open.total_count == open_count
    # 처리 중·종결 건수는 서버가 전체에서 센다(모델이 목록을 세지 않게)
    assert found.output["open_count"] == open_count
    assert found.output["closed_count"] == total - open_count

    for group_by, key in (
        ("customer", "by_customer"),
        ("type", "by_type"),
        ("cause_process", "by_cause_process"),
        ("month", "monthly"),
    ):
        summary = _run(
            test_engine,
            admin,
            "summarize_claims",
            {"received_date_from": None, "received_date_to": None, "group_by": group_by},
        ).output
        assert summary["claim_count"] == screen["claim_count"]
        assert summary["open_claim_count"] == screen["open_count"]
        assert summary["shipped_count"] == screen["shipped_count"]
        assert summary["claim_rate_percent"] == screen["claim_rate"]
        assert [(g["name"], g["claim_count"]) for g in summary["groups"]] == [
            (b["name"], b["count"]) for b in screen[key]
        ]


def test_shp05_claim_tools_period_and_no_shipment_rate(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """기간을 주면 그 기간만 센다. 출하 완료가 0건이면 클레임률은 null이다(0이 아니다)."""
    seed_generated(test_engine)
    admin_client(make_client, test_engine)
    admin = _admin_id(test_engine)
    day = scalar(test_engine, "SELECT max(received_on)::text FROM claims")
    expected = scalar(test_engine, "SELECT count(*) FROM claims WHERE received_on = :d", d=day)
    one_day = _run(
        test_engine,
        admin,
        "search_claims",
        {**ALL_CLAIMS, "received_date_from": day, "received_date_to": day},
    )
    assert one_day.total_count == expected > 0

    empty = _run(
        test_engine,
        admin,
        "summarize_claims",
        {"received_date_from": "1999-01-01", "received_date_to": "1999-01-31", "group_by": "type"},
    )
    assert empty.status == "ok" and empty.output["count"] == 0
    assert empty.output["shipped_count"] == 0 and empty.output["claim_rate_percent"] is None
    assert empty.output["groups"] == []


# ---------------------------------------------------------------- LOT 추적


def test_agt02_trace_lot_matches_screen_and_hides_amount(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """LOT 추적 도구는 화면과 같은 내용을 주고, 견적 금액은 금액 권한 역할에게만 준다 (AGT-02)."""
    client = admin_client(make_client, test_engine)
    generate(client, test_engine)
    admin = _admin_id(test_engine)
    order_no = f"VQO-{NOW:%y}-0001"
    with override_settings(company=scenario_company()):
        screen = client.get("/shp/lot-trace", params={"q": order_no}).json()

    by_order = _run(test_engine, admin, "trace_lot", {"number": order_no})
    assert by_order.status == "ok" and by_order.result_count == 1
    out = by_order.output
    assert out["matched_by"] == "order" and out["order"]["order_no"] == order_no
    assert out["order"]["quote_no"] == screen["order"]["quote_no"]
    assert out["order"]["drawing_no"] == screen["order"]["drawing_no"]
    assert Decimal(out["order"]["quote_total_amount"]) == Decimal(
        screen["order"]["quote_total_amount"]
    )
    assert out["process_count"] == len(screen["processes"]) > 0
    assert [p["process_name"] for p in out["processes"]] == [
        p["process_name"] for p in screen["processes"]
    ]
    assert out["claim_count"] == len(screen["claims"]) == 1
    assert out["claims"][0]["claim_no"] == screen["claims"][0]["claim_no"]
    assert len(out["inspections"]) == len(screen["inspections"])
    # 시각은 숫자 대조가 날짜로 알아보는 형식
    assert len(out["shipment"]["shipped_at"]) == len("2026-01-01 09:00")

    lot_no = screen["shipment"]["product_lot_no"]
    by_lot = _run(test_engine, admin, "trace_lot", {"number": f"  {lot_no} "})
    assert by_lot.output["matched_by"] == "product_lot"
    assert by_lot.output["order"]["order_no"] == order_no

    # 조회 역할(viewer): SHP 읽기는 있지만 금액 권한은 없다
    viewer = _user(test_engine, "viewer1", "viewer")
    hidden = _run(test_engine, viewer, "trace_lot", {"number": order_no})
    assert hidden.status == "ok" and hidden.output["order"]["prices_hidden"] is True
    assert not _keys(hidden.output) & set(PRICE_KEYS)
    assert not holds_number(hidden.output, out["order"]["quote_total_amount"])

    missing = _run(test_engine, admin, "trace_lot", {"number": "NO-SUCH-NUMBER"})
    assert missing.status == "ok" and missing.output["count"] == 0
    assert missing.total_count == 0 and "order" not in missing.output


def test_inb05_trace_material_lot_impact_matches_sql(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """원자재 LOT 도구의 영향 범위(쓴 제작 건·출하·클레임 수)가 SQL과 같다 (INB-05)."""
    seed_generated(test_engine)
    admin_client(make_client, test_engine)
    admin = _admin_id(test_engine)
    lot_no = scalar(
        test_engine,
        "SELECT l.lot_no FROM material_lots l JOIN material_usages u ON u.material_lot_id = l.id"
        " GROUP BY l.lot_no ORDER BY count(DISTINCT u.production_order_id) DESC, l.lot_no LIMIT 1",
    )
    used = scalar(
        test_engine,
        "SELECT count(DISTINCT u.production_order_id) FROM material_usages u"
        " JOIN material_lots l ON l.id = u.material_lot_id WHERE l.lot_no = :n",
        n=lot_no,
    )
    claims = scalar(
        test_engine,
        "SELECT count(*) FROM claims k JOIN shipments s ON s.id = k.shipment_id"
        " WHERE s.production_order_id IN (SELECT u.production_order_id FROM material_usages u"
        " JOIN material_lots l ON l.id = u.material_lot_id WHERE l.lot_no = :n)",
        n=lot_no,
    )
    result = _run(test_engine, admin, "trace_material_lot", {"number": lot_no})
    assert result.status == "ok" and result.output["lot"]["lot_no"] == lot_no
    assert result.output["impact"]["used_order_count"] == used > 0
    assert result.output["impact"]["claim_count"] == claims
    # 원자재 단가는 주지 않는다
    assert not {k for k in _keys(result.output) if "price" in k or "amount" in k}

    none = _run(test_engine, admin, "trace_material_lot", {"number": "NO-SUCH-LOT"})
    assert none.status == "ok" and none.output["count"] == 0 and "lot" not in none.output


# ---------------------------------------------------------------- 리드타임


def test_agt02_lead_time_tool_matches_screen(make_client: MakeClient, test_engine: Engine) -> None:
    """리드타임 도구가 KPI 화면과 같은 평균·건수·납기 준수율을 낸다 (AGT-02, KPI-01)."""
    seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    with override_settings(company=scenario_company()):
        screen = client.get("/kpi/lead-times").json()
    result = _run(test_engine, _admin_id(test_engine), "get_lead_time_kpis", ALL_PERIOD)
    assert result.status == "ok"
    assert len(result.output["lead_times"]) == len(screen["lead_times"]) > 0
    for mine, theirs in zip(result.output["lead_times"], screen["lead_times"], strict=True):
        assert mine["name"] == theirs["name"]
        assert mine["average_hours"] == theirs["average_hours"]
        assert mine["measured_order_count"] == theirs["count"]
        assert mine["excluded_missing_time_count"] == theirs["excluded_missing"]
        assert mine["target_hours"] == theirs["target_hours"]
    assert result.output["delivery"]["on_time_rate_percent"] == screen["delivery"]["on_time_rate"]
    assert result.output["delivery"]["shipped_count"] == screen["delivery"]["shipped_count"]

    # 대상이 없는 기간: 평균은 null(0시간이 아니다)
    empty = _run(
        test_engine,
        _admin_id(test_engine),
        "get_lead_time_kpis",
        {"date_from": "1999-01-01", "date_to": "1999-01-31"},
    )
    assert all(k["average_hours"] is None for k in empty.output["lead_times"])
    assert all(k["measured_order_count"] == 0 for k in empty.output["lead_times"])
    assert empty.output["delivery"]["on_time_rate_percent"] is None


# ---------------------------------------------------------------- 견적 설명


def test_agt02_quote_breakdown_matches_quote_lines(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """견적 설명 도구: 줄 금액·합·가장 비싼 공정이 견적 원가 줄(SQL)과 같다 (AGT-02, QTE-03)."""
    client = admin_client(make_client, test_engine)
    generate(client, test_engine, 1)
    admin = _admin_id(test_engine)
    drawing_no = f"VQD-{NOW:%y}-0001"
    quote_no = scalar(test_engine, "SELECT quote_no FROM quote_documents")
    by_quote = _run(test_engine, admin, "get_quote_breakdown", {"number": quote_no})
    by_drawing = _run(test_engine, admin, "get_quote_breakdown", {"number": drawing_no})
    assert by_quote.status == "ok" and by_quote.output == {**by_drawing.output, "number": quote_no}
    out = by_quote.output
    assert out["quote_no"] == quote_no and out["drawing_no"] == drawing_no
    assert "prices_hidden" not in out

    line_sum = scalar(
        test_engine,
        "SELECT sum(l.amount) FROM rule_quote_lines l JOIN quote_documents d"
        " ON d.rule_quote_id = l.quote_id WHERE d.quote_no = :q AND l.in_total",
        q=quote_no,
    )
    assert Decimal(out["priced_line_total_amount"]) == line_sum > 0
    counted = [line for line in out["lines"] if line["amount"] and line["in_total"]]
    assert sum(Decimal(line["amount"]) for line in counted) == line_sum
    # 합계 밖 줄(추가 옵션)은 목록에는 있지만 비중이 없다
    assert all(line["share_percent"] is None for line in out["lines"] if not line["in_total"])
    assert Decimal(out["total_amount"]) == scalar(
        test_engine, "SELECT total_amount FROM quote_documents WHERE quote_no = :q", q=quote_no
    )
    top_process = scalar(
        test_engine,
        "SELECT l.description FROM rule_quote_lines l JOIN quote_documents d"
        " ON d.rule_quote_id = l.quote_id WHERE d.quote_no = :q AND l.amount IS NOT NULL"
        " AND l.kind IN ('labor', 'outsource', 'fabrication')"
        " ORDER BY l.amount DESC, l.line_no LIMIT 1",
        q=quote_no,
    )
    assert out["most_expensive_process"]["description"] == top_process
    largest = max(Decimal(line["amount"]) for line in counted)
    assert Decimal(out["largest_line"]["amount"]) == largest
    # 비중은 서버가 계산한 값(소수 첫째 자리)이고 종류별 비중의 합은 100에 가깝다
    shares = [Decimal(k["share_percent"]) for k in out["by_kind"]]
    assert abs(sum(shares, Decimal(0)) - 100) <= Decimal("0.3")
    assert Decimal(out["largest_line"]["share_percent"]) == (largest * 100 / line_sum).quantize(
        Decimal("0.1")
    )

    # 답변이 견적번호·도면번호·줄 이름을 그대로 써도 근거 없는 숫자로 잡히지 않는다
    evidence = Evidence()
    evidence.add_tool_output(out)
    answer = (
        f"견적 {quote_no}(도면 {drawing_no})에서 가장 비싼 공정은 {top_process}이고 "
        f"금액은 {out['most_expensive_process']['amount']}입니다."
    )
    assert unverified_numbers(answer, evidence) == []
    assert unverified_numbers("총액은 987654321원입니다.", evidence) == ["987654321"]

    none = _run(test_engine, admin, "get_quote_breakdown", {"number": "NO-SUCH-QUOTE"})
    assert none.status == "ok" and none.output["count"] == 0 and "lines" not in none.output


def test_agt02_quote_breakdown_hides_amounts_and_shares_without_price_permission(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """금액 권한이 없는 역할: 금액·단가·원가 비중·순위가 나가지 않는다. QTE 읽기도 없으면 거부."""
    client = admin_client(make_client, test_engine)
    generate(client, test_engine, 1)
    quote_no = scalar(test_engine, "SELECT quote_no FROM quote_documents")
    full = _run(test_engine, _admin_id(test_engine), "get_quote_breakdown", {"number": quote_no})

    viewer = _user(test_engine, "viewer1", "viewer")  # QTE 읽기는 있고 금액 권한은 없다
    hidden = _run(test_engine, viewer, "get_quote_breakdown", {"number": quote_no})
    assert hidden.status == "ok" and hidden.output["prices_hidden"] is True
    assert not _keys(hidden.output) & set(PRICE_KEYS)
    # 금액·비중 값이 다른 이름의 칸으로도 나가지 않는다
    sent = {str(v) for v in _values(hidden.output)}
    for line in full.output["lines"]:
        if line["amount"] and Decimal(line["amount"]) > 0:
            assert line["amount"] not in sent
            assert line["share_percent"] not in sent
    assert not holds_number(hidden.output, full.output["total_amount"])
    # 어떤 줄이 있는지는 알려 준다(이름만)
    assert [x["description"] for x in hidden.output["lines"]] == [
        x["description"] for x in full.output["lines"]
    ]

    logistics = _user(test_engine, "logi1", "logistics")  # QTE 읽기 없음
    denied = _run(test_engine, logistics, "get_quote_breakdown", {"number": quote_no})
    assert denied.status == "forbidden" and denied.output == FORBIDDEN_OUTPUT
    assert denied.result_count is None

    # 권한은 실행 직전마다 다시 읽는다: 금액 권한 역할에서 내려오면 바로 가려진다
    estimator = _user(test_engine, "est1", "estimator")
    assert (
        "total_amount"
        in _run(test_engine, estimator, "get_quote_breakdown", {"number": quote_no}).output
    )
    execute(test_engine, "UPDATE users SET role = 'viewer' WHERE id = :i", i=estimator)
    assert (
        "total_amount"
        not in _run(test_engine, estimator, "get_quote_breakdown", {"number": quote_no}).output
    )


def _values(value: Any) -> list[Any]:
    if isinstance(value, dict):
        return [x for v in value.values() for x in _values(v)]
    if isinstance(value, list):
        return [x for v in value for x in _values(v)]
    return [value]


# ---------------------------------------------------------------- 납기 위험


def test_agt02_delivery_risks_match_shipping_screen(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """납기 위험 = 납기 지난 미출하 + 납기 임박인데 마지막 공정 미완료. 화면과 같다 (AGT-02)."""
    seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    admin = _admin_id(test_engine)
    with override_settings(company=scenario_company()):
        screen = client.get("/dsh/shipping").json()
    result = _run(test_engine, admin, "list_delivery_risks", {"soon_days": None})
    assert result.status == "ok"
    out = result.output
    assert out["soon_days"] == screen["soon_days"] and out["today"] == screen["today"]
    assert out["period_end"] == scalar(
        test_engine,
        "SELECT ((now() AT TIME ZONE 'Asia/Seoul')::date + :d)::text",
        d=out["soon_days"],
    )
    assert out["overdue_count"] == screen["overdue_count"]
    assert out["no_due_date_count"] == screen["no_due_date_unshipped_count"]
    # 납기 임박 건 가운데 포장까지 끝난 건은 위험에서 뺀다
    assert out["due_soon_unfinished_count"] <= screen["due_soon_count"]
    assert out["count"] == out["overdue_count"] + out["due_soon_unfinished_count"]
    overdue_sql = scalar(
        test_engine,
        "SELECT count(*) FROM production_orders o WHERE o.due_date <"
        " (now() AT TIME ZONE 'Asia/Seoul')::date AND NOT EXISTS (SELECT 1 FROM shipments s"
        " WHERE s.production_order_id = o.id AND s.shipped_at IS NOT NULL)",
    )
    assert out["overdue_count"] == overdue_sql
    for row in out["rows"]:
        assert (row["reason"] == "overdue") == (row["days_to_due"] < 0)
        if row["reason"] == "due_soon_unfinished":
            assert row["packed"] is False and 0 <= row["days_to_due"] <= out["soon_days"]
    assert [r["days_to_due"] for r in out["rows"]] == sorted(r["days_to_due"] for r in out["rows"])

    # 기간을 0일로 좁히면 임박 건은 오늘 납기인 건만 남는다
    narrow = _run(test_engine, admin, "list_delivery_risks", {"soon_days": 0}).output
    assert narrow["soon_days"] == 0 and narrow["overdue_count"] == out["overdue_count"]
    assert all(r["days_to_due"] <= 0 for r in narrow["rows"])


# ---------------------------------------------------------------- 권한·인자


@pytest.fixture
def narrow_roles(monkeypatch: pytest.MonkeyPatch) -> None:
    """AGT 읽기만 있는 역할, AGT+PRC만 있는 역할(현재 권한표에는 없는 가정 역할)."""
    monkeypatch.setitem(permissions.PERMISSIONS, "agt_only", {"AGT": "read"})
    monkeypatch.setitem(permissions.PERMISSIONS, "agt_prc", {"AGT": "read", "PRC": "read"})


def test_agt02_new_tools_blocked_without_menu_permission(
    make_client: MakeClient, test_engine: Engine, narrow_roles: None
) -> None:
    """데이터 메뉴 읽기 권한이 없으면 도구 7개 모두 '권한 없음'만 돌려준다 (AGT-02)."""
    seed_generated(test_engine, 10)
    user = _user(test_engine, "agtonly", "agt_only")
    cases: list[tuple[str, dict[str, Any]]] = [
        ("search_claims", ALL_CLAIMS),
        (
            "summarize_claims",
            {"received_date_from": None, "received_date_to": None, "group_by": "customer"},
        ),
        ("trace_lot", {"number": "X"}),
        ("trace_material_lot", {"number": "X"}),
        ("get_lead_time_kpis", ALL_PERIOD),
        ("get_quote_breakdown", {"number": "X"}),
        ("list_delivery_risks", {"soon_days": None}),
    ]
    assert {name for name, _args in cases} == NEW_TOOLS
    for name, args in cases:
        outcome = _run(test_engine, user, name, args)
        assert outcome.status == "forbidden", name
        assert outcome.output == FORBIDDEN_OUTPUT and outcome.result_count is None

    # 납기 위험은 PRC와 SHP 읽기가 모두 있어야 한다
    prc_only = _user(test_engine, "agtprc", "agt_prc")
    assert (
        _run(test_engine, prc_only, "list_delivery_risks", {"soon_days": None}).status
        == "forbidden"
    )


@pytest.mark.parametrize(
    ("name", "args", "fields"),
    [
        (
            "search_claims",
            {**ALL_CLAIMS, "received_date_from": "2026-13-45"},
            ["received_date_from"],
        ),
        ("search_claims", {**ALL_CLAIMS, "status": "done"}, ["status"]),
        (
            "summarize_claims",
            {"received_date_from": None, "received_date_to": None, "group_by": "week"},
            ["group_by"],
        ),
        ("trace_lot", {"number": ""}, ["number"]),
        ("trace_lot", {"number": "X" * 51}, ["number"]),
        ("trace_lot", {"number": "X", "extra": 1}, ["extra"]),
        ("get_quote_breakdown", {}, ["number"]),
        ("list_delivery_risks", {"soon_days": -1}, ["soon_days"]),
        ("list_delivery_risks", {"soon_days": "7"}, ["soon_days"]),
    ],
)
def test_agt02_new_tools_reject_invalid_arguments(
    test_engine: Engine, name: str, args: dict[str, Any], fields: list[str]
) -> None:
    """잘못된 인자는 조회 전에 거부한다 (AGT-02)."""
    outcome = _run(test_engine, 0, name, args)
    assert outcome.status == "invalid_arguments" and outcome.error_fields == fields
