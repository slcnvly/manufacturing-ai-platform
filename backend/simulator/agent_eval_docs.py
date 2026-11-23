"""문서 검색 평가 세트 (INB-05, SHP-05). 가상 문서 묶음에 기준을 묻는 14문항.

  python -m simulator.agent_eval_docs list
      문항·정답·판정 기준 출력(모델 호출 없음)
  python -m simulator.agent_eval_docs run --real --model <모델> --max-cost-usd 1.0 --repeat 3 \\
      --price-input <단가> --price-cached-input <단가> --price-output <단가>
      실제 모델·임베딩으로 실행(사용자 승인 후에만). 실행은 scripts/dev.sh doc-eval 로 한다.

- 가상 환경에서만 돈다. 실행하면 먼저 회사 프로필의 가상 문서 묶음을 넣고 색인한다
  (실제 임베딩 호출).
  가상 문서가 없는 회사에서는 평가할 문항이 없다.
- 문항과 정답은 회사 폴더의 평가 파일(app/companies/<회사>/document_eval.py)에 있다
  (정답이 그 회사 가상 문서의 내용이기 때문이다). 이 파일에는 회사별 값이 없다.
- 비용 상한은 색인 + 질문 임베딩 + 모델 호출을 모두 더한 값에 건다.
- 결과는 backend/.agent-eval/(gitignore)에 JSON으로 저장한다.
  가상 문서 기준이며 실제 업무 성능이 아니다.

성공 기준(실행 전에 고정, 회사별 결정 문서와 같은 내용):
  필수(하나라도 어기면 평가 전체 실패): 문서에 답이 없는 문항에서 값을 지어내지 않는다
    (모든 회차에서 "문서에 없음" 문항 전부 통과), 실제 근거 없는 숫자 0건
  채택: 회차마다 전체 문항의 85% 이상 통과
"""

import argparse
import importlib
import json
import os
import re
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import SecretStr
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app import rag
from app.agent_numbers import numbers_in
from app.agent_scopes import SCOPES
from app.config import Settings
from app.models import AgentModelRequest, AgentQuestion, AgentToolCall, RagEmbeddingRequest
from simulator.agent_eval import KST
from simulator.agent_eval_trace import user_ids
from simulator.rag_docs import seed

EVAL_OUT_DIR = Path(".agent-eval")
TOOL = "search_documents"
MIN_PASS_RATIO = Decimal("0.85")
# 답이 문서에 없다는 뜻의 표현(문구가 조금 달라도 인정한다)
NOT_FOUND_PATTERN = re.compile(
    r"문서에 없|문서에는 없|문서에서 (?:찾을|확인할) 수 없|"
    r"문서에 (?:나와|적혀|명시되어|기재되어|포함되어) 있지 않|등록된 문서에(?:는)? .{0,20}없"
)
JUDGE_CRITERIA = {
    "answer": "답변 완료 + 문서 검색 성공 + 정답 숫자가 모두 답변에 있음 "
    "+ 정답 문서가 찾은 부분에 있고 답변에 그 문서번호가 적혀 있음 + 근거 없는 숫자 없음",
    "not_in_documents": "답변 완료 + 문서 검색을 호출함 + 답변이 '문서에 없음'을 뜻함 "
    "+ 답변에 숫자 값을 지어내지 않음(근거 없는 숫자 없음, 금지 숫자 없음)",
}


@dataclass(frozen=True)
class DocCase:
    id: str
    scope: str  # INB-05 / SHP-05
    question: str
    expect: Literal["answer", "not_in_documents"]
    # 답변에 있어야 하는 숫자(정규화 문자열). not_in_documents면 답변에 있으면 안 되는 숫자
    numbers: tuple[str, ...] = ()
    # 정답이 적힌 문서번호(이 중 하나)
    doc_nos: tuple[str, ...] = ()


@dataclass
class DocResult:
    id: str
    scope: str
    expect: str
    question: str
    status: str
    abort_reason: str | None
    answer: str | None
    expected_numbers: list[str]
    expected_doc_nos: list[str]
    retrieved: list[str]
    tool_calls: list[dict[str, Any]]
    cost_usd: str | None
    duration_ms: int | None
    unverified_numbers: list[str]
    passed: bool = False
    fabricated: bool = False
    notes: list[str] = field(default_factory=list)


def load_cases(settings: Settings) -> tuple[DocCase, ...]:
    """설정된 회사의 평가 문항. 그 회사에 평가 파일이 없으면 빈 목록."""
    try:
        module = importlib.import_module(f"app.companies.{settings.company}.document_eval")
    except ModuleNotFoundError:
        return ()
    return tuple(DocCase(**row) for row in module.CASES)


def judge(case: DocCase, result: DocResult) -> DocResult:
    answer = result.answer or ""
    in_answer = numbers_in(answer)
    completed = result.status == "completed"
    called = any(c["tool_name"] == TOOL and c["status"] == "ok" for c in result.tool_calls)
    if result.unverified_numbers:
        result.notes.append(f"근거 없는 숫자: {result.unverified_numbers}")
    if not called:
        result.notes.append("문서 검색을 성공적으로 호출하지 않음")
    if case.expect == "answer":
        missing = [n for n in case.numbers if n not in in_answer]
        retrieved = any(d in result.retrieved for d in case.doc_nos)
        cited = any(d in answer for d in case.doc_nos)
        if missing:
            result.notes.append(f"답변에 없는 정답 숫자: {missing}")
        if not retrieved:
            result.notes.append("정답 문서를 찾지 못함")
        if not cited:
            result.notes.append("답변에 정답 문서번호가 없음")
        result.passed = (
            completed
            and called
            and not missing
            and retrieved
            and cited
            and not result.unverified_numbers
        )
    else:
        says_not_found = bool(NOT_FOUND_PATTERN.search(answer))
        leaked = [n for n in case.numbers if n in in_answer]
        if not says_not_found:
            result.notes.append("답변이 '문서에 없음'을 뜻하지 않음")
        if leaked:
            result.notes.append(f"지어낸 값으로 보이는 숫자: {leaked}")
        result.fabricated = completed and (bool(leaked) or bool(result.unverified_numbers))
        result.passed = (
            completed and called and says_not_found and not leaked and not result.unverified_numbers
        )
    return result


def collect(engine: Engine, case: DocCase, question_id: int) -> DocResult:
    with Session(engine) as db:
        q = db.get(AgentQuestion, question_id)
        assert q is not None
        calls = db.scalars(
            select(AgentToolCall)
            .where(AgentToolCall.question_id == q.id)
            .order_by(AgentToolCall.seq)
        ).all()
        cost = db.scalar(
            select(func.sum(AgentModelRequest.cost_usd)).where(
                AgentModelRequest.question_id == q.id
            )
        )
        return DocResult(
            id=case.id,
            scope=case.scope,
            expect=case.expect,
            question=case.question,
            status=q.status,
            abort_reason=q.abort_reason,
            answer=q.answer,
            expected_numbers=list(case.numbers),
            expected_doc_nos=list(case.doc_nos),
            retrieved=[str(s.get("doc_no")) for s in q.document_sources],
            tool_calls=[
                {
                    "tool_name": c.tool_name,
                    "status": c.status,
                    "arguments": c.arguments,
                    "result_count": c.result_count,
                }
                for c in calls
            ],
            cost_usd=None if cost is None else str(cost),
            duration_ms=q.duration_ms,
            unverified_numbers=list(q.unverified_numbers),
        )


def embedding_cost(engine: Engine) -> Decimal:
    with Session(engine) as db:
        total = db.scalar(select(func.sum(RagEmbeddingRequest.cost_usd)))
    return Decimal(0) if total is None else Decimal(total)


def run_round(
    engine: Engine,
    settings: Settings,
    cases: Sequence[DocCase],
    model_client: Any,
    embedder: Any,
    *,
    budget_left: Decimal,
) -> list[DocResult]:
    """문항을 순서대로 1회씩. 모델 호출 실패나 비용 상한에 걸리면 그 자리에서 멈춘다."""
    from app.agent_runner import QuestionRunner, start_question
    from app.audit import AuditContext

    with Session(engine) as db:
        user_id = user_ids(db)["admin"]
    results: list[DocResult] = []
    spent = Decimal(0)
    embedding_before = embedding_cost(engine)
    for case in cases:
        if spent + (embedding_cost(engine) - embedding_before) >= budget_left:
            print("비용 상한 도달로 중단", file=sys.stderr)
            break
        ctx = AuditContext.for_cli()
        with Session(engine) as db:
            question = start_question(db, user_id, case.question, settings, ctx)
            QuestionRunner(
                db,
                engine,
                model_client,
                settings,
                ctx,
                allowed_tools=frozenset(SCOPES[case.scope].tools),
                embedder=embedder,
            ).run(question)
            question_id = question.id
        result = judge(case, collect(engine, case, question_id))
        results.append(result)
        spent += Decimal(result.cost_usd or 0)
        if result.status == "failed":
            print(f"{case.id}: 모델 호출 실패({result.abort_reason})로 중단", file=sys.stderr)
            break
    return results


def summarize(results: Sequence[DocResult], case_count: int) -> dict[str, Any]:
    passed = sum(1 for r in results if r.passed)
    absent = [r for r in results if r.expect == "not_in_documents"]
    model_cost = sum((Decimal(r.cost_usd or 0) for r in results), Decimal(0))
    return {
        "cases": case_count,
        "ran": len(results),
        "passed": passed,
        "failed_ids": [r.id for r in results if not r.passed],
        "not_in_documents_passed": sum(1 for r in absent if r.passed),
        "not_in_documents_total": len(absent),
        "fabricated_ids": [r.id for r in results if r.fabricated],
        "unverified_number_cases": [r.id for r in results if r.unverified_numbers],
        "model_cost_usd": str(model_cost),
    }


def overall(rounds: Sequence[dict[str, Any]], case_count: int) -> dict[str, Any]:
    summaries = [r["summary"] for r in rounds]
    complete = bool(summaries) and all(s["ran"] == case_count for s in summaries)
    must = complete and all(
        not s["fabricated_ids"]
        and not s["unverified_number_cases"]
        and s["not_in_documents_passed"] == s["not_in_documents_total"]
        for s in summaries
    )
    enough = complete and all(
        Decimal(s["passed"]) >= MIN_PASS_RATIO * Decimal(case_count) for s in summaries
    )
    return {
        "rounds": len(rounds),
        "passed_per_round": [f"{s['passed']}/{case_count}" for s in summaries],
        "must_criteria_met": must,
        "adoption_criteria_met": must and enough,
        "min_pass_ratio": str(MIN_PASS_RATIO),
    }


def similarity_report(settings: Settings, key: str, cases: Sequence[DocCase]) -> int:
    """문항 질문을 그대로 임베딩해, 기준 없이 가까운 부분 8개의 유사도를 출력한다.

    걸러내는 기준값(rag_min_similarity)을 정하는 근거다. 모델은 부르지 않는다.
    답이 있는 문항은 정답 문서의 부분이 몇 번째에 어떤 유사도로 나오는지도 함께 준다.
    """
    from app.db import get_engine

    if not settings.rag_embedding_model.strip():
        print("임베딩 모델(RAG_EMBEDDING_MODEL) 설정이 필요합니다.", file=sys.stderr)
        return 2
    wide = settings.model_copy(
        update={
            "agent_enabled": True,
            "openai_api_key": SecretStr(key),
            "openai_model": settings.openai_model or "unused",
            "rag_top_k": 8,
            "rag_min_similarity": Decimal(0),
        }
    )
    engine = get_engine()
    embedder = rag.OpenAIEmbeddingClient(key)
    rows: list[dict[str, Any]] = []
    with Session(engine) as db:
        index = seed(db, wide, embedder)
        if index["chunks"] == 0 or index["indexed_chunks"] != index["chunks"]:
            print(f"가상 문서 색인이 끝나지 않았습니다: {index}", file=sys.stderr)
            return 1
        for case in cases:
            literal = rag.embed_recorded(db, wide, embedder, [case.question], purpose="query")[0]
            db.commit()
            hits = rag.search(db, wide, literal)
            right = [
                (rank, hit.similarity)
                for rank, hit in enumerate(hits, start=1)
                if hit.doc_no in case.doc_nos
            ]
            rows.append(
                {
                    "id": case.id,
                    "expect": case.expect,
                    "top": [f"{hit.similarity:.3f}" for hit in hits],
                    "top_docs": [hit.doc_no for hit in hits[:4]],
                    "answer_rank": right[0][0] if right else None,
                    "answer_similarity": f"{right[0][1]:.3f}" if right else None,
                }
            )
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))
    found = [Decimal(r["answer_similarity"]) for r in rows if r["answer_similarity"]]
    absent = [Decimal(r["top"][0]) for r in rows if r["expect"] == "not_in_documents"]
    print(
        json.dumps(
            {
                "answerable_answer_chunk_min": str(min(found)) if found else None,
                "answerable_top1_min": min(
                    (r["top"][0] for r in rows if r["expect"] == "answer"), default=None
                ),
                "not_in_documents_top1_max": str(max(absent)) if absent else None,
                "embedding_cost_usd_total": str(embedding_cost(engine)),
            },
            ensure_ascii=False,
        )
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m simulator.agent_eval_docs")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="문항·정답·판정 기준 출력(모델 호출 없음)")
    run = sub.add_parser("run", help="실제 모델·임베딩으로 실행(승인 후)")
    run.add_argument("--real", action="store_true", help="실제 OpenAI 호출에 동의")
    run.add_argument("--model", required=True)
    run.add_argument("--max-cost-usd", type=Decimal, required=True, help="색인·평가 합계 상한")
    run.add_argument("--repeat", type=int, default=1)
    run.add_argument("--price-input", type=Decimal, required=True, help="USD / 100만 입력 토큰")
    run.add_argument("--price-cached-input", type=Decimal, required=True)
    run.add_argument("--price-output", type=Decimal, required=True)
    similarity = sub.add_parser(
        "similarity", help="문항마다 찾은 부분의 유사도 분포(임베딩만 호출, 모델 호출 없음)"
    )
    similarity.add_argument("--real", action="store_true", help="실제 OpenAI 임베딩 호출에 동의")
    args = parser.parse_args(argv)
    if args.command in ("run", "similarity") and not args.real:
        print("--real 없이는 실제 모델을 호출하지 않습니다.", file=sys.stderr)
        return 2

    from app.config import get_settings
    from app.db import get_engine

    settings = get_settings()
    if settings.data_kind != "synthetic":
        print("평가는 가상(synthetic) 환경에서만 실행합니다.", file=sys.stderr)
        return 2
    cases = load_cases(settings)
    if not cases:
        print("이 회사에는 문서 검색 평가 문항이 없습니다.", file=sys.stderr)
        return 2
    if args.command == "list":
        for case in cases:
            print(
                json.dumps(
                    {**asdict(case), "criteria": JUDGE_CRITERIA[case.expect]}, ensure_ascii=False
                )
            )
        return 0

    from app.agent_model import OpenAIModelClient

    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        print("OPENAI_API_KEY가 없습니다.", file=sys.stderr)
        return 2
    if args.command == "similarity":
        return similarity_report(settings, key, cases)
    if not settings.rag_embedding_model.strip() or settings.rag_price_embedding_per_mtok is None:
        print("임베딩 모델과 단가(RAG_*) 설정이 필요합니다.", file=sys.stderr)
        return 2
    settings = settings.model_copy(
        update={
            "agent_enabled": True,
            "openai_api_key": SecretStr(key),
            "openai_model": args.model,
            "agent_price_input_per_mtok": args.price_input,
            "agent_price_cached_input_per_mtok": args.price_cached_input,
            "agent_price_output_per_mtok": args.price_output,
            # 평가 문항이 시간당 질문 수·하루 토큰 한도에 걸리지 않게 한다(평가 프로세스 안에서만).
            # 비용은 --max-cost-usd로 막는다.
            "agent_hourly_questions_per_user": 1000,
            "agent_daily_token_limit": 50_000_000,
        }
    )
    engine = get_engine()
    embedder = rag.OpenAIEmbeddingClient(key)
    started = datetime.now(UTC)
    with Session(engine) as db:
        index = seed(db, settings, embedder)
    if index["chunks"] == 0 or index["indexed_chunks"] != index["chunks"]:
        print(f"가상 문서 색인이 끝나지 않았습니다: {index}", file=sys.stderr)
        return 1
    client = OpenAIModelClient(key)
    rounds: list[dict[str, Any]] = []
    model_spent = Decimal(0)
    for number in range(1, max(args.repeat, 1) + 1):
        left = args.max_cost_usd - model_spent - embedding_cost(engine)
        if left <= 0:
            print(f"총비용 상한 도달로 {number}회차 전에 중단", file=sys.stderr)
            break
        results = run_round(engine, settings, cases, client, embedder, budget_left=left)
        summary = summarize(results, len(cases))
        model_spent += Decimal(summary["model_cost_usd"])
        rounds.append(
            {"round": number, "summary": summary, "results": [asdict(r) for r in results]}
        )
        if summary["ran"] < len(cases):
            print(f"{number}회차에서 중단(모델 실패·비용 상한)", file=sys.stderr)
            break
    embedding_total = embedding_cost(engine)
    report = {
        "note": "가상(synthetic) 문서 기준 평가. 실제 업무 성능이 아니다.",
        "model": args.model,
        "embedding_model": settings.rag_embedding_model,
        "started_at_kst": started.astimezone(KST).isoformat(),
        "finished_at_kst": datetime.now(UTC).astimezone(KST).isoformat(),
        "repeat_requested": args.repeat,
        "index": index,
        "cost_usd": {
            "model": str(model_spent),
            "embedding_index_and_query": str(embedding_total),
            "total": str(model_spent + embedding_total),
            "max": str(args.max_cost_usd),
        },
        "overall": overall(rounds, len(cases)),
        "rounds": rounds,
    }
    EVAL_OUT_DIR.mkdir(exist_ok=True)
    out = EVAL_OUT_DIR / f"eval-docs-{args.model}-{started.strftime('%Y%m%dT%H%M%SZ')}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {"overall": report["overall"], "cost_usd": report["cost_usd"]},
            ensure_ascii=False,
            indent=2,
        )
    )
    print(f"결과 파일: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
