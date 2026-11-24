"""Agent 읽기 전용 도구(3차): 문서 검색 (INB-05, SHP-05, AGT-01).

- 질문과 가까운 문서 부분을 찾아 준다(app.rag). 문서와 벡터는 이 회사 DB 안에만 있다.
- 결과의 excerpt(본문)에 적힌 숫자는 숫자 대조의 근거로 인정한다. 어느 문서의 어느 부분에서 온
  숫자인지는 질문 기록(document_sources)에 남는다(app.agent_numbers, app.agent_runner).
- 기준보다 덜 비슷한 부분은 주지 않는다. 0건이면 모델이 "문서에 없음"이라고 답하게 한다.
- 임베딩을 쓸 수 없으면(꺼짐·한도·호출 실패) 고정 문구의 오류 결과를 준다.
  다른 도구는 그대로 동작한다.
- 유사도 값은 모델에 주지 않는다(답에 쓸 값이 아니다).

이 모듈은 app.agent_tools만 import한다(맨 아래에서 도구 목록에 더한다).
"""

from collections.abc import Callable
from typing import Any

from pydantic import field_validator
from sqlalchemy.orm import Session

from app import rag
from app.agent_tools import ToolContext, ToolOutcome, _Args, _function, fit_rows
from app.company import profile_for
from app.config import Settings, get_settings

QUERY_MAX_CHARS = 300
UNAVAILABLE_OUTPUT = {
    "error": "documents_unavailable",
    "message": "지금은 문서 검색을 사용할 수 없습니다.",
}
NOT_FOUND_NOTE = "질문과 관련된 내용이 등록된 문서에 없습니다. '문서에 없음'이라고 답한다."


class DocumentSearchArgs(_Args):
    query: str
    doc_type: str | None

    @field_validator("query")
    @classmethod
    def _query(cls, value: str) -> str:
        stripped = value.strip()
        if not 1 <= len(stripped) <= QUERY_MAX_CHARS:
            raise ValueError("length")
        return stripped


def _settings(ctx: ToolContext) -> Settings:
    return ctx.settings or get_settings()


def _search_documents(db: Session, args: Any, ctx: ToolContext) -> ToolOutcome:
    assert isinstance(args, DocumentSearchArgs)
    settings = _settings(ctx)
    types = profile_for(settings).document_types
    doc_type = args.doc_type if args.doc_type in types else None
    if ctx.embedder is None or rag.availability(settings) is not None:
        return ToolOutcome(status="error", output=dict(UNAVAILABLE_OUTPUT))
    # 호출 기록은 읽기 전용 조회와 다른 transaction에 쓴다(실패 기록도 남긴다)
    with Session(ctx.engine) as writer:
        try:
            literal = rag.embed_recorded(
                writer, settings, ctx.embedder, [args.query], purpose="query"
            )[0]
        except rag.EmbeddingError:
            writer.commit()
            return ToolOutcome(status="error", output=dict(UNAVAILABLE_OUTPUT))
        writer.commit()
    hits = rag.search(db, settings, literal, doc_type)
    items = [
        {
            "doc_no": h.doc_no,
            "doc_type_name": types.get(h.doc_type, h.doc_type),
            "title": h.title,
            "revision": h.revision,
            "section": h.section,
            "chunk_seq": h.seq,
            "excerpt": h.content,
        }
        for h in hits
    ]
    payload: dict[str, Any] = {
        "tool": "search_documents",
        "data_source": ctx.data_environment,
        "count": len(items),
        "returned_count": len(items),
        "documents": items,
    }
    if not items:
        payload["note"] = NOT_FOUND_NOTE
    truncated = fit_rows(payload, "documents", ctx.max_result_chars)
    kept = hits[: len(payload["documents"])]
    return ToolOutcome(
        status="ok",
        output=payload,
        result_count=len(kept),
        total_count=len(hits),
        truncated=truncated,
        evidence={"kind": "document", "ids": [h.chunk_id for h in kept]},
    )


DEFINITIONS: list[dict[str, Any]] = [
    _function(
        "search_documents",
        "등록된 사내 문서(검사기준서, 작업표준서, 출하 기준서, 클레임 대응 절차서 등)에서 질문과 "
        "가까운 부분을 찾는다. 기준·절차·허용값·시험 조건처럼 문서에 적힌 내용을 물으면 쓴다. "
        "결과의 excerpt에 답이 없으면 '문서에 없음'이라고 답한다. "
        "답에는 문서번호·개정·절 제목을 함께 적는다.",
        {
            "query": {
                "type": "string",
                "description": "찾을 내용(사용자 질문의 핵심을 한국어 문장으로)",
            },
            "doc_type": {
                "type": ["string", "null"],
                "description": "문서 종류 코드. 모르면 null(전체)",
            },
        },
    )
]
# 문서 내용은 메뉴에 묶이지 않는다(AGT 읽기만 필요). 화면별 도구 묶음이 범위를 정한다.
MENUS: dict[str, tuple[str, ...]] = {"search_documents": ()}
ARGS: dict[str, type[_Args]] = {"search_documents": DocumentSearchArgs}
RUNNERS: dict[str, Callable[[Session, Any, ToolContext], ToolOutcome]] = {
    "search_documents": _search_documents,
}
