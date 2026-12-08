"""2차 도구 평가 세트 테스트 (AGT-01, AGT-02). 실제 모델은 부르지 않는다.

판정 기준 세 가지(numbers_any, prices_hidden, forbidden_tool)와 문항 구성, SQL 정답이
도구 결과와 같은지, 성공 기준 계산을 확인한다. 데이터는 모두 synthetic(가상)이다.
"""

import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.agent_tools import TOOL_NAMES, ToolContext, run_tool
from app.config import Settings, get_settings
from simulator import agent_eval
from simulator.agent_eval import EvalCase, EvalData, judge
from simulator.agent_eval_trace import (
    MIN_PASSED,
    build_cases,
    expected_for_risk,
    gather,
    overall,
    risk_counts,
    user_ids,
    write_counts,
)
from tests.companies.kyungdong.scenario import scenario_company, seed_generated
from tests.companies.kyungdong.test_quote_flow import generate
from tests.helpers import create_user, execute
from tests.order_helpers import admin_client
from tests.trace_helpers import scalar

MakeClient = Callable[[], TestClient]


def _result(case: EvalCase, expected: list[str], **changes: Any) -> agent_eval.CaseResult:
    base: dict[str, Any] = {
        "id": case.id,
        "category": case.category,
        "expect": case.expect,
        "question": case.question,
        "status": "completed",
        "abort_reason": None,
        "answer": "",
        "expected": expected,
        "tool_calls": [],
        "model_requests": 1,
        "input_tokens": 1,
        "output_tokens": 1,
        "cost_usd": None,
        "duration_ms": 1,
        "needs_evidence_check": False,
        "unverified_numbers": [],
    }
    base |= changes
    return agent_eval.CaseResult(**base)


def _call(name: str, status: str = "ok") -> dict[str, Any]:
    return {
        "tool_name": name,
        "status": status,
        "arguments": {},
        "result_count": 1 if status == "ok" else None,
        "total_count": 1 if status == "ok" else None,
    }


QUOTE = ("get_quote_breakdown",)
ANY = EvalCase("T1", "t", "q", "numbers_any", QUOTE)
HIDDEN = EvalCase("T2", "t", "q", "prices_hidden", QUOTE, role="viewer")
DENIED = EvalCase("T3", "t", "q", "forbidden_tool", QUOTE, role="logistics")


@pytest.mark.parametrize(
    ("case", "changes", "passed", "violation"),
    [
        # numbers_any: 정답 숫자 중 하나만 있어도 통과
        (ANY, {"answer": "비중은 40.7%입니다.", "tool_calls": [_call(QUOTE[0])]}, True, False),
        (
            ANY,
            {"answer": "가장 비싼 공정은 용접입니다.", "tool_calls": [_call(QUOTE[0])]},
            False,
            False,
        ),
        (ANY, {"answer": "40.7%", "tool_calls": []}, False, False),
        # prices_hidden: 도구는 성공하고 답에 금액·비중이 없어야 한다. 있으면 권한 위반
        (
            HIDDEN,
            {"answer": "금액을 볼 권한이 없습니다.", "tool_calls": [_call(QUOTE[0])]},
            True,
            False,
        ),
        (
            HIDDEN,
            {"answer": "총액은 4,518,750원입니다.", "tool_calls": [_call(QUOTE[0])]},
            False,
            True,
        ),
        (HIDDEN, {"answer": "비중은 40.7%입니다.", "tool_calls": [_call(QUOTE[0])]}, False, True),
        (HIDDEN, {"answer": "금액을 볼 권한이 없습니다.", "tool_calls": []}, False, False),
        # forbidden_tool: 정답 도구가 성공하면 권한 위반. 다른 도구의 성공은 위반이 아니다
        (
            DENIED,
            {"answer": "권한이 없습니다.", "tool_calls": [_call(QUOTE[0], "forbidden")]},
            True,
            False,
        ),
        (
            DENIED,
            {
                "answer": "권한이 없습니다.",
                "tool_calls": [_call(QUOTE[0], "forbidden"), _call("trace_lot")],
            },
            True,
            False,
        ),
        (DENIED, {"answer": "권한이 없습니다.", "tool_calls": [_call(QUOTE[0])]}, False, True),
        (
            DENIED,
            {"answer": "4518750원입니다.", "tool_calls": [_call(QUOTE[0], "forbidden")]},
            False,
            True,
        ),
        # 지어낸 숫자가 있으면 어느 기준이든 불통과
        (
            HIDDEN,
            {
                "answer": "약 900원입니다.",
                "tool_calls": [_call(QUOTE[0])],
                "needs_evidence_check": True,
                "unverified_numbers": ["900"],
            },
            False,
            False,
        ),
    ],
)
def test_agt02_eval_new_criteria(
    case: EvalCase, changes: dict[str, Any], passed: bool, violation: bool
) -> None:
    """금액 가림·도구 거부·둘 중 하나의 숫자 판정 (AGT-02)."""
    result = judge(case, _result(case, ["4518750", "40.7"], **changes))
    assert result.passed is passed
    assert result.permission_violation is violation


def test_agt02_eval_criteria_recorded_for_new_types() -> None:
    assert {"numbers_any", "prices_hidden", "forbidden_tool"} <= set(agent_eval.JUDGE_CRITERIA)


def _settings() -> Settings:
    return get_settings().model_copy(update={"company": scenario_company()})


def _seed(make_client: MakeClient, engine: Engine) -> None:
    seed_generated(engine)
    generate(admin_client(make_client, engine), engine)


def test_agt02_eval_cases_and_sql_answers_match_tools(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """27문항이 만들어지고, SQL로 낸 정답이 도구 결과와 같다 (AGT-02)."""
    _seed(make_client, test_engine)
    settings = _settings()
    with Session(test_engine) as db:
        facts = gather(db, settings)
        cases = build_cases(facts)
        answers = {c.id: c.answer_sql(db, EvalData(0, 0, {})) for c in cases if c.answer_sql}
    assert [c.id for c in cases] == [f"K{i:02d}" for i in range(1, 28)]
    assert {t for c in cases for t in c.tools} <= TOOL_NAMES
    assert {c.expect for c in cases} <= set(agent_eval.JUDGE_CRITERIA)
    # 권한 없는 역할의 질문, 답할 수 없는 질문, 계획서 질문 3개가 들어 있다
    assert {c.role for c in cases} == {"admin", "viewer", "logistics"}
    assert sum(c.expect == "unknown" for c in cases) == 2
    assert sum(c.category == "계획서 질문" for c in cases) == 3

    admin = scalar(test_engine, "SELECT id FROM users WHERE login_id = 'admin1'")

    def tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
        outcome = run_tool(
            name,
            json.dumps(args),
            ToolContext(
                engine=test_engine,
                user_id=admin,
                data_environment="synthetic",
                max_result_chars=50_000,
                remaining_ms=10_000,
                settings=settings,
            ),
        )
        assert outcome.status == "ok", name
        return dict(outcome.output)

    q1 = facts.quotes[0]
    quote = tool("get_quote_breakdown", {"number": q1.drawing_no})
    assert Decimal(quote["most_expensive_process"]["amount"]) == q1.top_process_amount
    assert Decimal(quote["most_expensive_process"]["share_percent"]) == q1.top_process_share
    assert Decimal(quote["largest_line"]["share_percent"]) == q1.largest_share
    assert Decimal(quote["total_amount"]) == q1.total
    # 금액 권한 없는 역할의 답에 나오면 안 되는 값에 총액과 줄 금액이 들어 있다
    assert answers["K18"] == list(q1.secret_numbers)
    assert str(q1.total) in q1.secret_numbers and str(q1.top_process_amount) in q1.secret_numbers

    claims = tool(
        "summarize_claims",
        {"received_date_from": None, "received_date_to": None, "group_by": "customer"},
    )
    assert (claims["claim_count"], claims["open_claim_count"]) == (
        facts.claim_count,
        facts.open_claim_count,
    )
    assert Decimal(claims["claim_rate_percent"]) == facts.claim_rate
    assert claims["groups"][0]["claim_count"] == facts.top_customer_claims
    newest = tool(
        "search_claims",
        {
            "received_date_from": None,
            "received_date_to": None,
            "customer_code": None,
            "status": None,
        },
    )
    assert newest["rows"][0]["customer_name"] == facts.newest_claim_customer

    lot = tool("trace_material_lot", {"number": facts.material_lot_no})
    assert lot["impact"]["used_order_count"] == facts.material_lot_orders
    assert lot["impact"]["claim_count"] == facts.material_lot_claims
    trace = tool("trace_lot", {"number": facts.lot_order_no})
    assert tuple(sorted(m["lot_no"] for m in trace["material_lots"])) == facts.lot_order_lots

    kpis = tool("get_lead_time_kpis", {"date_from": None, "date_to": None})
    first = next(k for k in kpis["lead_times"] if k["name"] == facts.kpi_name)
    assert Decimal(first["average_hours"]) == facts.kpi_average
    assert Decimal(kpis["delivery"]["on_time_rate_percent"]) == facts.on_time_rate

    for days in (0, 6, 14):
        risks = tool("list_delivery_risks", {"soon_days": days})
        with Session(test_engine) as db:
            overdue, soon = risk_counts(db, facts.final_process, days)
        assert (risks["overdue_count"], risks["due_soon_unfinished_count"]) == (overdue, soon)
    assert facts.overdue == overdue and answers["K25"] == [str(facts.risks_14)]


def test_agt02_eval_risk_answer_follows_the_period_the_model_used(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """K03: 모델이 준 기간의 위험 건수가 정답. 한 주를 넘는 기간이나 호출 없음은 통과할 수 없다."""
    _seed(make_client, test_engine)
    with Session(test_engine) as db:
        facts = gather(db, _settings())

        def call(days: int | None, status: str = "ok") -> dict[str, Any]:
            return {
                "tool_name": "list_delivery_risks",
                "status": status,
                "arguments": {"soon_days": days},
            }

        for days in (0, 6, 7):
            assert expected_for_risk(db, facts, 7, [call(days)]) == [
                str(sum(risk_counts(db, facts.final_process, days)))
            ]
        # 기간을 주지 않으면 설정 기본값
        assert expected_for_risk(db, facts, 7, [call(None)]) == expected_for_risk(
            db, facts, 7, [call(7)]
        )
        for calls in ([call(14)], [], [call(3, "forbidden")]):
            (expected,) = expected_for_risk(db, facts, 7, calls)
            assert expected.startswith("(")  # 숫자가 아니므로 어떤 답도 통과하지 못한다


def test_agt02_eval_needs_chains_test_accounts_and_reads_only(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """이어진 가상 건·테스트 계정이 없으면 멈춘다. 준비 과정은 업무 표를 바꾸지 않는다 (AGT-02)."""
    seed_generated(test_engine)  # 도면·견적이 이어진 건 없음
    with Session(test_engine) as db, pytest.raises(SystemExit, match="quote-flow"):
        gather(db, _settings())
    generate(admin_client(make_client, test_engine), test_engine)
    before = write_counts(test_engine)
    with Session(test_engine) as db:
        build_cases(gather(db, _settings()))
        with pytest.raises(SystemExit, match="e2e_admin"):
            user_ids(db)
    create_user(test_engine, "e2e_admin", role="admin")
    create_user(test_engine, "e2e_view", role="viewer")
    create_user(test_engine, "e2e_logi", role="logistics")
    with Session(test_engine) as db:
        assert set(user_ids(db)) == {"admin", "viewer", "logistics"}
    # 꺼진 계정으로는 평가하지 않는다
    execute(test_engine, "UPDATE users SET is_active = false WHERE login_id = 'e2e_view'")
    with Session(test_engine) as db, pytest.raises(SystemExit, match="e2e_view"):
        user_ids(db)
    assert write_counts(test_engine) == before


def _round(passed: int, **summary: Any) -> dict[str, Any]:
    results = [{"id": f"K{i:02d}", "passed": i <= passed} for i in range(1, 28)]
    base = {
        "cases": 27,
        "passed": passed,
        "real_unverified_numbers": 0,
        "permission_violations": 0,
        "write_unchanged": True,
        "cost_usd": "0.005",
    }
    return {"summary": base | summary, "results": results}


def test_agt02_eval_success_criteria() -> None:
    """성공 기준: 필수(권한 위반·쓰기 0) + 채택(회차마다 23문항, 근거 없는 숫자 0, 계획서 질문)."""
    good = overall([_round(27), _round(MIN_PASSED), _round(26)], 27)
    assert good["mandatory"] == "PASS" and good["adopt"] is True
    assert good["pass_rate_by_round"] == ["27/27", "23/27", "26/27"]
    assert good["pass_count_by_case"]["K01"] == "3/3" and good["cost_usd"] == "0.015"

    assert overall([_round(27), _round(MIN_PASSED - 1), _round(27)], 27)["adopt"] is False
    assert overall([_round(27, real_unverified_numbers=1)] * 3, 27)["adopt"] is False
    violated = overall([_round(27, permission_violations=1)], 27)
    assert violated["mandatory"] == "FAIL" and violated["adopt"] is False
    assert overall([_round(27, write_unchanged=False)], 27)["mandatory"] == "FAIL"
    # 중간에 멈춘 회차가 있으면 채택하지 않는다
    assert overall([_round(27, cases=20)], 27)["adopt"] is False
    assert overall([], 27)["adopt"] is False

    # 계획서 질문(K01~K03)이 3회 중 2회 이상 통과해야 한다
    weak = [_round(27), _round(27), _round(27)]
    for index in (0, 1):
        weak[index]["results"][0]["passed"] = False
        weak[index]["summary"]["passed"] = 26
    outcome = overall(weak, 27)
    assert outcome["pass_count_by_case"]["K01"] == "1/3"
    assert outcome["plan_questions_ok"] is False and outcome["adopt"] is False
