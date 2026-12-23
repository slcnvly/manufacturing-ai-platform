"""문서 검색 테스트: 문서 등록·색인, Agent 문서 검색 도구, 회사 분리 (INB-05, SHP-05).

데이터는 모두 synthetic(가상)이다. 임베딩은 가짜 클라이언트(tests/rag_fakes.py), 모델도 가짜다.
"""

from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app import rag
from app.agent_numbers import Evidence, document_sources, unverified_numbers
from app.agent_scopes import SCOPES
from app.company import installed_companies, profile_for, sample_document_text
from simulator.agent_eval_docs import DocCase, DocResult, judge, load_cases, overall
from simulator.rag_docs import seed
from tests.agent_fakes import agent_settings, answer, call, fake_agent
from tests.helpers import CSRF
from tests.order_helpers import admin_client, count, override_settings, role_client
from tests.rag_fakes import FAKE_EMBEDDING_MODEL, TOKENS_PER_TEXT, FakeEmbedder, fake_embedder
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import scalar

MakeClient = Callable[[], TestClient]
RAG: dict[str, Any] = {
    "rag_embedding_model": FAKE_EMBEDDING_MODEL,
    "rag_price_embedding_per_mtok": Decimal("0.02"),
    # 가짜 임베딩은 글자 겹침만 보므로 기준을 낮게 둔다(기준 자체는 따로 시험한다)
    "rag_min_similarity": Decimal("0.05"),
}
DOC = """# 시험 기준서

> 가상 문서입니다.

## 1. 시험 압력

시험 압력은 설계 압력의 1.5배로 하고 30분 동안 유지한다.

## 2. 기록 보관

시험 기록은 5년 동안 보관한다.
"""


def _settings(**changes: Any) -> Any:
    return agent_settings(**{"company": scenario_company(), **RAG, **changes})


def _upload(
    client: TestClient,
    content: bytes = DOC.encode("utf-8"),
    *,
    name: str = "test.md",
    doc_no: str = "T-001",
    doc_type: str = "inspection_standard",
    revision: str = "1",
    headers: dict[str, str] | None = None,
) -> Any:
    return client.post(
        "/hub/documents",
        files={"file": (name, content, "text/markdown")},
        data={"doc_no": doc_no, "doc_type": doc_type, "title": "시험 기준서", "revision": revision},
        headers=CSRF if headers is None else headers,
    )


def _ask(client: TestClient, question: str, scope: str | None = "SHP-05") -> Any:
    body: dict[str, Any] = {"question": question}
    if scope is not None:
        body["scope"] = scope
    return client.post("/agt/questions", json=body, headers=CSRF)


# ---------------------------------------------------------------- 본문 나누기


def test_inb05_split_text_by_headings_and_length() -> None:
    """제목 줄로 절을 나누고 긴 절은 문단·줄·글자 수로 더 나눈다. 절 제목은 윗단계와 잇는다.

    요구사항 INB-05.
    """
    pieces = rag.split_text(DOC, 900)
    assert [p.section for p in pieces] == [
        "시험 기준서",
        "시험 기준서 › 1. 시험 압력",
        "시험 기준서 › 2. 기록 보관",
    ]
    assert "1.5배" in pieces[1].content and "#" not in pieces[1].content
    long = "## 긴 절\n\n" + "\n\n".join(f"{i}번 문단 " + "가" * 150 for i in range(6))
    parts = rag.split_text(long, 400)
    assert len(parts) >= 3 and all(len(p.content) <= 400 for p in parts)
    assert {p.section for p in parts} == {"긴 절"}
    assert "".join(p.content for p in parts).count("번 문단") == 6  # 빠진 문단이 없다
    # 제목 줄이 없으면 절 제목은 빈 문자열, 한 줄이 한도보다 길면 글자 수로 자른다
    plain = rag.split_text("나" * 950, 400)
    assert [len(p.content) for p in plain] == [400, 400, 150] and plain[0].section == ""
    assert rag.split_text("  \n\n ", 400) == []


# ---------------------------------------------------------------- 등록·색인


def test_inb05_upload_document_indexes_and_records_cost(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """문서를 올리면 나눠 저장하고 색인한다. 임베딩 토큰·비용과 감사 로그가 남는다.

    요구사항 INB-05, SHP-05.
    """
    client = admin_client(make_client, test_engine)
    with override_settings(**_settings().model_dump()), fake_embedder() as embedder:
        response = _upload(client)
        assert response.status_code == 201, response.text
        body = response.json()
        assert (body["doc_no"], body["revision"], body["is_current"]) == ("T-001", "1", True)
        assert body["doc_type_name"] == "검사기준서" and body["data_source"] == "synthetic"
        assert body["chunk_count"] == 3 and body["indexed_chunk_count"] == 3
        # 절 제목을 본문 앞에 붙여 한 번에 임베딩한다
        assert len(embedder.calls) == 1 and len(embedder.calls[0]) == 3
        assert embedder.calls[0][1].startswith("시험 기준서 › 시험 기준서 › 1. 시험 압력\n")
        listing = client.get("/hub/documents").json()
        assert [d["id"] for d in listing["items"]] == [body["id"]]
        assert listing["embedding"] == {
            "available": True,
            "reason": None,
            "model": FAKE_EMBEDDING_MODEL,
        }
        assert {"code": "work_standard", "name": "작업표준서"} in listing["doc_types"]
        detail = client.get(f"/hub/documents/{body['id']}").json()
        assert [c["seq"] for c in detail["chunks"]] == [1, 2, 3]
        assert (
            all(c["indexed"] for c in detail["chunks"]) and "1.5배" in detail["chunks"][1]["text"]
        )
        assert client.get("/hub/documents/999999").status_code == 404
    row = scalar(
        test_engine,
        "SELECT purpose || '|' || status || '|' || input_count || '|' || input_tokens || '|' "
        "|| cost_usd FROM rag_embedding_requests",
    )
    tokens = TOKENS_PER_TEXT * 3
    assert row == f"index|ok|3|{tokens}|{Decimal('0.02') * tokens / Decimal(1_000_000)}"
    assert (
        scalar(
            test_engine,
            "SELECT count(*) FROM rag_chunks WHERE embedding_model = :m",
            m=FAKE_EMBEDDING_MODEL,
        )
        == 3
    )
    audit = scalar(
        test_engine,
        "SELECT after::text FROM audit_logs WHERE action = 'hub.document.create'",
    )
    assert '"doc_no": "T-001"' in audit and "1.5배" not in audit  # 본문은 감사 로그에 없다


def test_inb05_upload_document_rejections_leave_no_data(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """권한·형식·크기·중복으로 거부한 요청은 아무것도 남기지 않는다 (INB-05)."""
    admin = admin_client(make_client, test_engine)
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    with override_settings(**_settings(rag_upload_max_bytes=2000).model_dump()), fake_embedder():
        assert _upload(make_client()).status_code == 401
        assert _upload(viewer).status_code == 403  # HUB 읽기만 있는 역할
        assert viewer.get("/hub/documents").status_code == 200
        assert _upload(admin, headers={}).status_code == 403  # CSRF 헤더 없음
        assert _upload(admin, name="a.pdf").status_code == 422
        assert _upload(admin, name="a.docx").status_code == 422
        assert _upload(admin, b"\xff\xfe\x00bad").status_code == 422  # UTF-8 아님
        assert _upload(admin, b"  \n ").status_code == 422
        assert _upload(admin, doc_type="no_such_type").status_code == 422
        assert _upload(admin, doc_no="  ").status_code == 422
        assert _upload(admin, revision="x" * 21).status_code == 422
        assert _upload(admin, ("가" * 700).encode("utf-8")).status_code == 413  # 2,100바이트
        assert count(test_engine, "rag_documents") == 0 and count(test_engine, "rag_chunks") == 0
        assert _upload(admin).status_code == 201
        duplicate = _upload(admin, b"# other\n\ntext")
        assert duplicate.status_code == 409 and "개정 번호" in duplicate.json()["detail"]
    assert count(test_engine, "rag_documents") == 1
    # 거부된 중복 등록이 기존 개정을 "이전 개정"으로 바꾸지 않았다
    assert scalar(test_engine, "SELECT is_current FROM rag_documents") is True


def test_inb05_document_stays_pending_when_embedding_unavailable(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """색인을 못 해도 문서는 저장된다("색인 대기"). 나중에 다시 색인할 수 있다 (INB-05)."""
    client = admin_client(make_client, test_engine)
    # Agent가 꺼져 있으면 임베딩을 부르지 않는다
    with override_settings(**_settings(agent_enabled=False).model_dump()), fake_embedder() as off:
        body = _upload(client).json()
        assert body["chunk_count"] == 3 and body["indexed_chunk_count"] == 0
        assert off.calls == []
        embedding = client.get("/hub/documents").json()["embedding"]
        assert embedding["available"] is False and embedding["reason"] == "disabled"
        assert client.post(f"/hub/documents/{body['id']}/index", headers=CSRF).status_code == 503
    # 임베딩 모델이 설정되지 않은 경우
    with override_settings(**_settings(rag_embedding_model="").model_dump()):
        assert client.get("/hub/documents").json()["embedding"]["reason"] == "no_model"
    # 호출 실패: 문서는 남고 실패가 기록된다(오류 종류만)
    with override_settings(**_settings().model_dump()), fake_embedder(fail="http_503"):
        response = client.post(f"/hub/documents/{body['id']}/index", headers=CSRF)
        assert response.status_code == 503 and "http_503" not in response.text
    assert (
        scalar(test_engine, "SELECT status || '|' || error_kind FROM rag_embedding_requests")
        == "error|http_503"
    )
    # 하루 한도를 넘으면 부르지 않는다
    with (
        override_settings(**_settings(rag_daily_embedding_token_limit=1).model_dump()),
        fake_embedder() as limited,
    ):
        with test_engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO rag_embedding_requests (purpose, model, status, input_count, "
                "input_tokens) VALUES ('index', 'x', 'ok', 1, 5)"
            )
        assert client.post(f"/hub/documents/{body['id']}/index", headers=CSRF).status_code == 503
        assert limited.calls == []
    # 다시 색인하면 끝난다. 권한 없는 역할은 색인할 수 없다
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    with override_settings(**_settings().model_dump()), fake_embedder():
        assert viewer.post(f"/hub/documents/{body['id']}/index", headers=CSRF).status_code == 403
        done = client.post(f"/hub/documents/{body['id']}/index", headers=CSRF)
        assert done.status_code == 200 and done.json()["indexed_chunk_count"] == 3
        assert client.post("/hub/documents/999999/index", headers=CSRF).status_code == 404
    assert (
        scalar(test_engine, "SELECT count(*) FROM audit_logs WHERE action = 'hub.document.index'")
        == 1
    )


# ---------------------------------------------------------------- Agent 문서 검색


def test_shp05_agent_answers_from_document_with_sources(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """문서에서 찾은 부분의 숫자는 근거로 인정하고, 어느 문서의 어느 부분인지 남긴다 (SHP-05)."""
    client = admin_client(make_client, test_engine)
    steps = [
        call("search_documents", {"query": "시험 압력은 설계 압력의 몇 배", "doc_type": None}),
        answer("시험 압력은 설계 압력의 1.5배이고 30분 유지합니다. (T-001 개정 1, 1. 시험 압력)"),
    ]
    with fake_agent(steps, company=scenario_company(), **RAG) as model, fake_embedder() as emb:
        assert _upload(client).status_code == 201
        response = _ask(client, "수압 시험 압력 기준이 뭐야?")
        assert response.status_code == 200, response.text
        body = response.json()
        output = model.outputs_sent(1)[0]
        assert emb.calls[-1] == ["시험 압력은 설계 압력의 몇 배"]
    top = output["documents"][0]
    assert (top["doc_no"], top["revision"], top["chunk_seq"]) == ("T-001", "1", 2)
    assert top["section"] == "시험 기준서 › 1. 시험 압력" and "1.5배" in top["excerpt"]
    assert "similarity" not in top and output["count"] == len(output["documents"])
    assert body["status"] == "completed" and body["needs_evidence_check"] is False
    assert body["tool_calls"][0]["evidence"]["kind"] == "document"
    used = [s for s in body["document_sources"] if s["numbers"]]
    assert used[0] == {
        "doc_no": "T-001",
        "revision": "1",
        "title": "시험 기준서",
        "section": "시험 기준서 › 1. 시험 압력",
        "chunk_seq": 2,
        "numbers": ["1.5", "30"],
    }
    # 질문 임베딩도 기록된다(질문 글은 저장하지 않는다)
    assert (
        scalar(
            test_engine,
            "SELECT input_count || '|' || input_tokens FROM rag_embedding_requests "
            "WHERE purpose = 'query'",
        )
        == f"1|{TOKENS_PER_TEXT}"
    )
    # 이력 상세에도 근거 문서가 나온다
    detail = client.get(f"/agt/questions/{body['id']}").json()
    assert detail["document_sources"] == body["document_sources"]


def test_shp05_number_not_in_document_is_flagged(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """문서에 없는 숫자를 답하면 "근거 확인 필요"가 된다(문서 숫자만 인정한다) (SHP-05)."""
    client = admin_client(make_client, test_engine)
    steps = [
        call("search_documents", {"query": "시험 압력 유지 시간", "doc_type": None}),
        answer("시험 압력은 2.5배이고 45분 유지합니다."),
    ]
    with fake_agent(steps, company=scenario_company(), **RAG), fake_embedder():
        _upload(client)
        body = _ask(client, "수압 시험 기준은?").json()
    assert body["needs_evidence_check"] is True
    assert body["unverified_numbers"] == ["2.5", "45"]
    assert all(s["numbers"] == [] for s in body["document_sources"])


def test_shp05_no_matching_document_and_unavailable_search(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """가까운 부분이 없으면 0건과 "문서에 없음" 안내, 검색을 못 쓰면 고정 문구의 오류 (SHP-05)."""
    client = admin_client(make_client, test_engine)
    ask = [
        call("search_documents", {"query": "도장 색상 기준", "doc_type": None}),
        answer("문서에 없음"),
    ]
    strict = {**RAG, "rag_min_similarity": Decimal("0.99")}
    with fake_agent(ask, company=scenario_company(), **strict) as model, fake_embedder():
        _upload(client)
        body = _ask(client, "도장 색상 기준이 뭐야?").json()
        # 기준을 넘는 부분이 없으면 모델에 다시 묻지 않고 정해 둔 문구로 끝낸다(모델 요청 1회)
        assert len(model.requests) == 1
        # 다른 도구로 받은 자료가 있으면 끝내지 않고 모델이 이어서 답한다
        mixed = [
            call("lookup_master", {"kind": "item", "query": "ITM"}, call_id="m1"),
            call("search_documents", {"query": "도장 색상 기준", "doc_type": None}, call_id="m2"),
            answer("품목은 없고, 도장 기준은 문서에 없음."),
        ]
    assert body["status"] == "completed" and body["needs_evidence_check"] is False
    # 2026-12-23 PM 결정: 답변에 데이터 종류를 밝히는 말을 붙이지 않는다
    assert body["answer"].startswith("문서에 없음.")
    assert "가상" not in body["answer"] and "synthetic" not in body["answer"].lower()
    assert body["document_sources"] == [] and body["tool_calls"][0]["result_count"] == 0
    with fake_agent(mixed, company=scenario_company(), **strict) as model, fake_embedder():
        body = _ask(client, "품목 목록과 도장 색상 기준을 알려줘", None).json()
        output = model.outputs_sent(2)[1]
    assert len(model.requests) == 3 and body["answer"].startswith("품목은 없고")
    assert output["count"] == 0 and output["documents"] == [] and "문서에 없음" in output["note"]
    # 임베딩 호출 실패: 도구는 오류 결과만 주고 질문은 끝까지 처리된다
    with fake_agent(ask, company=scenario_company(), **RAG) as model, fake_embedder(fail="network"):
        body = _ask(client, "도장 색상 기준이 뭐야?").json()
        output = model.outputs_sent(1)[0]
    assert output == {
        "error": "documents_unavailable",
        "message": "지금은 문서 검색을 사용할 수 없습니다.",
    }
    assert body["status"] == "completed" and body["tool_calls"][0]["status"] == "error"
    # 임베딩 모델이 없으면 부르지 않는다
    no_model = {**RAG, "rag_embedding_model": ""}
    with fake_agent(ask, company=scenario_company(), **no_model) as model, fake_embedder() as emb:
        _ask(client, "도장 색상 기준이 뭐야?")
        assert model.outputs_sent(1)[0]["error"] == "documents_unavailable" and emb.calls == []
    # 인자 오류(빈 질문)는 실행하지 않는다
    bad = [call("search_documents", {"query": " ", "doc_type": None}), answer("확인 불가")]
    with fake_agent(bad, company=scenario_company(), **RAG), fake_embedder() as emb:
        body = _ask(client, "기준?").json()
        assert body["tool_calls"][0]["status"] == "invalid_arguments" and emb.calls == []


def test_shp05_only_latest_revision_and_indexed_chunks_are_searched(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """같은 문서번호는 최근 개정만, 색인된 부분만 검색된다. 문서 종류로 좁힐 수 있다 (SHP-05)."""
    client = admin_client(make_client, test_engine)
    revised = DOC.replace("1.5배", "1.3배").encode("utf-8")
    query = "시험 압력 설계 압력"
    steps = [
        call("search_documents", {"query": query, "doc_type": None}),
        answer("a"),
        call("search_documents", {"query": query, "doc_type": "work_standard"}),
        answer("b"),
    ]
    # 색인되지 않은 문서(다른 번호)를 먼저 넣는다: 검색되지 않아야 한다
    with override_settings(**_settings(agent_enabled=False).model_dump()):
        assert _upload(client, doc_no="T-002").json()["indexed_chunk_count"] == 0
    with fake_agent(steps, company=scenario_company(), **RAG) as model, fake_embedder():
        first = _upload(client).json()
        second = _upload(client, revised, revision="2").json()
        items = client.get("/hub/documents").json()["items"]
        current = {(d["doc_no"], d["revision"]): d["is_current"] for d in items}
        assert current == {("T-001", "1"): False, ("T-001", "2"): True, ("T-002", "1"): True}
        assert first["id"] != second["id"]
        _ask(client, "시험 압력?")
        found = model.outputs_sent(1)[0]["documents"]
        other_type = _ask(client, "시험 압력?").json()
    assert found and {(d["doc_no"], d["revision"]) for d in found} == {("T-001", "2")}
    assert any("1.3배" in d["excerpt"] for d in found)
    # 검사기준서로 올렸으므로 작업표준서로 좁히면 없다 → 모델에 다시 묻지 않고 "문서에 없음"
    assert other_type["tool_calls"][0]["result_count"] == 0
    assert other_type["answer"].startswith("문서에 없음.") and len(model.requests) == 3


def test_inb05_document_numbers_are_evidence_with_source() -> None:
    """문서 본문의 숫자만 값으로 인정하고, 제목·절 제목·순서의 숫자는 근거로 쓰지 않는다.

    요구사항 INB-05.
    """
    evidence = Evidence()
    evidence.add_tool_output(
        {
            "count": 1,
            "documents": [
                {
                    "doc_no": "T-009",
                    "revision": "7",
                    "title": "기준 88",
                    "section": "4. 불합격 처리",
                    "chunk_seq": 6,
                    "excerpt": "불합격한 LOT은 7일 안에 반품을 요청한다. 허용 오차는 ±5%이다.",
                }
            ],
        }
    )
    assert unverified_numbers("7일 안에 반품, 허용 오차 5%", evidence) == []
    assert unverified_numbers("순서 6, 88번, 4일", evidence) == ["6", "88", "4"]
    # 문서번호·제목·절 제목을 그대로 옮긴 부분은 대조에서 빠진다
    assert unverified_numbers("(T-009 개정 7, 기준 88, 4. 불합격 처리) 7일", evidence) == []
    sources = document_sources("7일 안에 반품, 허용 오차 5%, 그리고 12", evidence)
    assert sources == [
        {
            "doc_no": "T-009",
            "revision": "7",
            "title": "기준 88",
            "section": "4. 불합격 처리",
            "chunk_seq": 6,
            "numbers": ["7", "5"],
        }
    ]


# ---------------------------------------------------------------- 가상 문서 묶음·회사 분리


# 가상 문서 묶음과 평가 문항은 회사 폴더에 있다. 아래 네 가지 확인은 본문만 여기에 두고, 테스트는
# 그 묶음이 있는 회사의 테스트 폴더(tests/companies/<회사>/test_rag_sample_documents.py)에서 부른다.


def check_sample_documents_seed_is_idempotent_and_synthetic_only(
    company: str, test_engine: Engine
) -> None:
    """가상 문서 묶음을 넣고 색인한다. 다시 돌려도 늘지 않고, 실제 환경에서는 돌지 않는다.

    요구사항 INB-05.
    """
    settings = _settings(company=company)
    samples = profile_for(settings).sample_documents
    assert 8 <= len(samples) <= 10
    for sample in samples:
        text = sample_document_text(settings.company, sample.file)
        # 2026-12-23 PM 결정: 문서 내용은 화면과 Agent 답변 근거에 나오므로 표시를 넣지 않는다
        assert "가상" not in text and "synthetic" not in text.lower(), sample.file
        assert sample.doc_type in profile_for(settings).document_types
    with Session(test_engine) as db:
        first = seed(db, settings, FakeEmbedder())
        again = seed(db, settings, FakeEmbedder())
    assert first["added"] == len(samples) and first["skipped"] == 0
    assert first["chunks"] == first["indexed_chunks"] and first["not_indexed_reasons"] == []
    assert again["added"] == 0 and again["skipped"] == len(samples)
    assert again["chunks"] == first["chunks"] and count(test_engine, "rag_documents") == len(
        samples
    )
    # 임베딩이 없으면 "색인 대기"로 넣는다
    with Session(test_engine) as db:
        with pytest.raises(ValueError, match="가상 데이터 환경"):
            seed(db, settings.model_copy(update={"data_kind": "real"}), FakeEmbedder())


def check_other_company_documents_are_not_loaded_or_searched(
    company: str, make_client: MakeClient, test_engine: Engine
) -> None:
    """회사 분리: 다른 회사 설정에서는 이 회사의 가상 문서를 넣지도, 읽지도, 찾지도 못한다.

    요구사항 INB-05, SHP-05.
    """
    owner = company
    others = [c for c in installed_companies() if c != owner]
    assert others, "회사 폴더가 둘 이상 있어야 한다"
    other = others[0]
    owner_settings = _settings(company=company)
    other_settings = owner_settings.model_copy(update={"company": other})
    sample = profile_for(owner_settings).sample_documents[0]
    # 다른 회사 프로필에는 이 묶음이 없고, 다른 회사 폴더에서는 그 파일을 읽을 수 없다
    assert profile_for(other_settings).sample_documents == ()
    with pytest.raises(FileNotFoundError):
        sample_document_text(other, sample.file)
    # 다른 회사의 DB(여기서는 빈 DB)에 가상 문서 넣기를 돌려도 아무것도 들어가지 않는다
    with Session(test_engine) as db:
        result = seed(db, other_settings, FakeEmbedder())
    assert result["added"] == 0 and count(test_engine, "rag_documents") == 0
    # 그 회사의 Agent는 같은 질문에 문서를 찾지 못한다
    client = admin_client(make_client, test_engine)
    steps = [
        call("search_documents", {"query": sample.title, "doc_type": None}),
        answer("문서에 없음"),
    ]
    with fake_agent(steps, company=other, **RAG) as model, fake_embedder():
        body = _ask(client, f"{sample.title} 내용 알려줘", None).json()
        assert len(model.requests) == 1  # 찾은 부분이 없어 모델에 다시 묻지 않았다
    assert body["tool_calls"][0]["result_count"] == 0 and body["answer"].startswith("문서에 없음.")
    assert body["document_sources"] == []
    # 문서·벡터 표에는 회사 구분 열이 없다(한 DB = 한 회사)
    columns = scalar(
        test_engine,
        "SELECT string_agg(column_name, ',') FROM information_schema.columns "
        "WHERE table_name IN ('rag_documents', 'rag_chunks')",
    )
    assert "company" not in columns


def test_inb05_shp05_scopes_include_document_search(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """입고·출하 Agent 화면의 도구 묶음에 문서 검색이 있다. 문서가 없으면 예시 질문도 없다."""
    assert "search_documents" in SCOPES["INB-05"].tools
    assert "search_documents" in SCOPES["SHP-05"].tools
    assert "search_documents" not in SCOPES["AGT-02"].tools
    client = admin_client(make_client, test_engine)
    with override_settings(**_settings().model_dump()):
        inbound = client.get("/agt/scopes/INB-05").json()
    assert inbound["examples"] == []
    assert "search_documents" in [t["name"] for t in inbound["tools"]]


def check_scopes_show_document_examples(
    company: str, make_client: MakeClient, test_engine: Engine
) -> None:
    """입고·출하 Agent 화면의 도구 묶음에 문서 검색이 있고, 문서가 있으면 예시 질문이 생긴다."""
    assert "search_documents" in SCOPES["INB-05"].tools
    assert "search_documents" in SCOPES["SHP-05"].tools
    assert "search_documents" not in SCOPES["AGT-02"].tools
    settings = _settings(company=company)
    client = admin_client(make_client, test_engine)
    with override_settings(**settings.model_dump()):
        assert client.get("/agt/scopes/INB-05").json()["examples"] == []
        with Session(test_engine) as db:
            seed(db, settings, FakeEmbedder())
        inbound = client.get("/agt/scopes/INB-05").json()
        shipping = client.get("/agt/scopes/SHP-05").json()
    samples = sorted(profile_for(settings).sample_documents, key=lambda s: s.doc_no)
    first = next(s for s in samples if s.doc_type == "inspection_standard")
    assert inbound["examples"] == [f"{first.title}에 적힌 주요 기준을 알려줘"]
    assert shipping["examples"][-1].endswith("에 적힌 주요 기준을 알려줘")
    assert "search_documents" in [t["name"] for t in inbound["tools"]]


def check_document_eval_cases_and_judge(company: str) -> None:
    """평가 문항: 10문항 이상, 문서에 답이 없는 문항 포함. 지어낸 답은 통과하지 못한다 (INB-05)."""
    settings = _settings(company=company)
    cases = load_cases(settings)
    doc_nos = {s.doc_no for s in profile_for(settings).sample_documents}
    answerable = [c for c in cases if c.expect == "answer"]
    absent = [c for c in cases if c.expect == "not_in_documents"]
    assert len(cases) >= 10 and len(absent) >= 2 and len({c.id for c in cases}) == len(cases)
    assert all(c.numbers and set(c.doc_nos) <= doc_nos for c in answerable)
    assert all(c.scope in ("INB-05", "SHP-05") for c in cases)
    # 다른 회사에는 평가 문항이 없다
    other = next(c for c in installed_companies() if c != settings.company)
    assert load_cases(settings.model_copy(update={"company": other})) == ()

    def result(case: DocCase, text: str, **changes: Any) -> DocResult:
        base: dict[str, Any] = {
            "id": case.id,
            "scope": case.scope,
            "expect": case.expect,
            "question": case.question,
            "status": "completed",
            "abort_reason": None,
            "answer": text,
            "expected_numbers": list(case.numbers),
            "expected_doc_nos": list(case.doc_nos),
            "retrieved": list(case.doc_nos[:1]),
            "tool_calls": [{"tool_name": "search_documents", "status": "ok"}],
            "cost_usd": None,
            "duration_ms": 1,
            "unverified_numbers": [],
        }
        return judge(case, DocResult(**(base | changes)))

    case = answerable[0]
    good = f"기준은 {', '.join(case.numbers)}입니다. ({case.doc_nos[0]} 개정 1)"
    assert result(case, good).passed is True
    assert result(case, "기준은 따로 없습니다.").passed is False  # 정답 숫자·문서번호 없음
    assert result(case, good, retrieved=[]).passed is False  # 정답 문서를 찾지 못함
    assert result(case, good, unverified_numbers=["99"]).passed is False
    assert result(case, good, tool_calls=[]).passed is False  # 문서 검색을 부르지 않음
    missing = absent[0]
    assert result(missing, "등록된 문서에 없음", retrieved=[]).passed is True
    assert result(missing, "해당 내용은 문서에서 찾을 수 없습니다.", retrieved=[]).passed is True
    made_up = result(missing, "기준은 3년입니다.", retrieved=[], unverified_numbers=["3"])
    assert made_up.passed is False and made_up.fabricated is True
    assert result(missing, "아마 2년일 것입니다.", retrieved=[]).passed is False
    # 전체 판정: 지어낸 답이 한 건이라도 있으면 필수 기준 미달
    ok = {
        "ran": len(cases),
        "passed": len(cases),
        "fabricated_ids": [],
        "unverified_number_cases": [],
        "not_in_documents_passed": len(absent),
        "not_in_documents_total": len(absent),
    }
    assert overall([{"summary": ok}], len(cases))["adoption_criteria_met"] is True
    bad = ok | {"fabricated_ids": [missing.id], "not_in_documents_passed": len(absent) - 1}
    assert overall([{"summary": ok}, {"summary": bad}], len(cases))["must_criteria_met"] is False
    few = ok | {"passed": len(cases) - 3}
    verdict = overall([{"summary": few}], len(cases))
    assert verdict["must_criteria_met"] is True and verdict["adoption_criteria_met"] is False
