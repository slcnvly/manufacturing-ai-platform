"""문서 검색(RAG): 본문 나누기, 임베딩, 색인, 검색 (INB-05, SHP-05).

- 문서와 벡터는 이 회사 DB 안에만 있다(pgvector). 다른 회사 문서는 DB가 달라 검색되지 않는다.
- 임베딩 호출은 EmbeddingClient 하나로 분리한다. 실제 호출은 OpenAIEmbeddingClient,
  테스트는 가짜 클라이언트를 넣는다.
- 모델·단가는 설정값이다(공식 문서 확인 날짜와 값은 회사별 결정 문서에 적는다).
- 색인을 못 하면(Agent 꺼짐, 키 없음, 한도 초과, 호출 실패) 문서는 저장되고 "색인 대기"로 남는다.
- 본문·질문 글은 호출 기록에 남기지 않는다(토큰·비용만). 예외 원문은 쓰지 않고 오류 종류만 남긴다.
- 문서 수가 적어 근사 색인(ivfflat·hnsw)은 만들지 않았다(전부 견준다) [가정].
"""

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

import openai
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from app.agent_model import classify_openai_error
from app.config import Settings
from app.models import EMBEDDING_DIMENSIONS, RagChunk, RagDocument, RagEmbeddingRequest

logger = logging.getLogger(__name__)

TIME_ZONE = "Asia/Seoul"
HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
SECTION_MAX_CHARS = 300
EMBED_TIMEOUT_SECONDS = 30.0
MTOK = Decimal(1_000_000)


# ---------------------------------------------------------------- 본문 나누기


@dataclass(frozen=True)
class Piece:
    section: str
    content: str


def _split_long(body: str, max_chars: int) -> list[str]:
    """문단(빈 줄) 단위로 모아 max_chars를 넘지 않게 나눈다. 긴 문단은 줄, 그래도 길면 글자 수로."""
    units: list[str] = []
    for paragraph in re.split(r"\n\s*\n", body):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) <= max_chars:
            units.append(paragraph)
            continue
        for line in paragraph.splitlines():
            line = line.strip()
            while len(line) > max_chars:
                units.append(line[:max_chars])
                line = line[max_chars:]
            if line:
                units.append(line)
    parts: list[str] = []
    current = ""
    for unit in units:
        joined = f"{current}\n\n{unit}" if current else unit
        if len(joined) <= max_chars:
            current = joined
        else:
            parts.append(current)
            current = unit
    if current:
        parts.append(current)
    return parts


def split_text(content: str, max_chars: int) -> list[Piece]:
    """제목 줄(#)로 절을 나누고 긴 절은 문단 단위로 더 나눈다. 절 제목은 윗단계 제목과 잇는다."""
    pieces: list[Piece] = []
    path: list[tuple[int, str]] = []
    lines: list[str] = []

    def flush() -> None:
        body = "\n".join(lines).strip()
        lines.clear()
        if not body:
            return
        section = " › ".join(title for _, title in path)[:SECTION_MAX_CHARS]
        pieces.extend(Piece(section, part) for part in _split_long(body, max_chars))

    for line in content.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        match = HEADING.match(line)
        if match is None:
            lines.append(line)
            continue
        flush()
        level = len(match.group(1))
        while path and path[-1][0] >= level:
            path.pop()
        path.append((level, match.group(2)))
    flush()
    return pieces


# ---------------------------------------------------------------- 임베딩 호출


class EmbeddingError(Exception):
    """임베딩 호출 실패. kind만 기록·판단에 쓴다(원문 메시지 없음)."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: list[list[float]]
    input_tokens: int


class EmbeddingClient(Protocol):
    def embed(self, model: str, texts: Sequence[str], *, timeout: float) -> EmbeddingResult: ...


class OpenAIEmbeddingClient:
    """OpenAI Embeddings API 어댑터. 키는 생성자에서만 받고 저장·출력하지 않는다."""

    def __init__(self, api_key: str) -> None:
        self._client = openai.OpenAI(api_key=api_key, max_retries=0)

    def embed(self, model: str, texts: Sequence[str], *, timeout: float) -> EmbeddingResult:
        try:
            response = self._client.embeddings.create(
                model=model, input=list(texts), encoding_format="float", timeout=timeout
            )
        except openai.OpenAIError as exc:
            raise EmbeddingError(classify_openai_error(exc).kind) from None
        ordered = sorted(response.data, key=lambda item: item.index)
        return EmbeddingResult(
            vectors=[list(item.embedding) for item in ordered],
            input_tokens=response.usage.prompt_tokens,
        )


def availability(settings: Settings) -> str | None:
    """문서 색인·검색을 할 수 없는 사유 코드. 할 수 있으면 None. Agent와 같은 조건 + 임베딩 모델."""
    from app.agent_runner import availability as agent_availability

    reason = agent_availability(settings)
    if reason is not None and reason != "no_model":
        return reason
    if not settings.rag_embedding_model.strip():
        return "no_model"
    return None


def daily_tokens_used(db: Session) -> int:
    today_start = func.timezone(
        TIME_ZONE, func.date_trunc("day", func.timezone(TIME_ZONE, func.now()))
    )
    used = db.scalar(
        select(func.coalesce(func.sum(RagEmbeddingRequest.input_tokens), 0)).where(
            RagEmbeddingRequest.created_at >= today_start
        )
    )
    return int(used or 0)


def vector_literal(vector: Sequence[float]) -> str:
    if len(vector) != EMBEDDING_DIMENSIONS:
        raise EmbeddingError("dimensions")
    return "[" + ",".join(repr(float(v)) for v in vector) + "]"


def _cost(settings: Settings, tokens: int) -> Decimal | None:
    price = settings.rag_price_embedding_per_mtok
    return None if price is None else price * Decimal(tokens) / MTOK


def embed_recorded(
    db: Session,
    settings: Settings,
    client: EmbeddingClient,
    texts: Sequence[str],
    *,
    purpose: str,
    document_id: int | None = None,
) -> list[str]:
    """임베딩을 받아 벡터 글자 목록으로 돌려주고 호출 기록을 남긴다(flush까지, commit은 호출한 쪽).

    하루 한도를 넘었거나 호출이 실패하면 EmbeddingError. 실패도 기록한다.
    """
    model = settings.rag_embedding_model.strip()
    if daily_tokens_used(db) >= settings.rag_daily_embedding_token_limit:
        raise EmbeddingError("daily_limit")
    record = RagEmbeddingRequest(
        purpose=purpose, model=model, status="ok", input_count=len(texts), document_id=document_id
    )
    try:
        result = client.embed(model, texts, timeout=EMBED_TIMEOUT_SECONDS)
        if len(result.vectors) != len(texts):
            raise EmbeddingError("count_mismatch")
        literals = [vector_literal(v) for v in result.vectors]
    except EmbeddingError as exc:
        record.status, record.error_kind = "error", exc.kind[:64]
        db.add(record)
        db.flush()
        logger.warning("embedding call failed: %s", exc.kind)
        raise
    record.input_tokens = result.input_tokens
    record.cost_usd = _cost(settings, result.input_tokens)
    db.add(record)
    db.flush()
    return literals


# ---------------------------------------------------------------- 색인


def index_document(
    db: Session, settings: Settings, client: EmbeddingClient | None, document: RagDocument
) -> str | None:
    """색인 대기인 부분을 임베딩해 저장한다. 못 했으면 사유 코드, 했으면 None(commit은 호출자)."""
    reason = availability(settings)
    if reason is not None or client is None:
        return reason or "disabled"
    pending = db.scalars(
        select(RagChunk)
        .where(RagChunk.document_id == document.id, RagChunk.embedding.is_(None))
        .order_by(RagChunk.seq)
    ).all()
    if not pending:
        return None
    # 절 제목을 본문 앞에 붙여 임베딩한다(짧은 부분도 무엇에 관한 글인지 알 수 있게)
    texts = [f"{document.title} › {c.section}\n{c.content}" for c in pending]
    try:
        literals = embed_recorded(
            db, settings, client, texts, purpose="index", document_id=document.id
        )
    except EmbeddingError as exc:
        return exc.kind
    model = settings.rag_embedding_model.strip()
    for chunk, literal in zip(pending, literals, strict=True):
        chunk.embedding = literal
        chunk.embedding_model = model
    db.flush()
    return None


def add_document(
    db: Session,
    settings: Settings,
    *,
    doc_no: str,
    doc_type: str,
    title: str,
    revision: str,
    file_name: str,
    content: str,
    content_sha256: str,
    user_id: int | None,
) -> RagDocument:
    """문서 한 개정과 나눈 부분을 저장한다(색인은 따로). 같은 번호의 이전 개정은 검색에서 빠진다."""
    db.execute(update(RagDocument).where(RagDocument.doc_no == doc_no).values(is_current=False))
    document = RagDocument(
        doc_no=doc_no,
        doc_type=doc_type,
        title=title,
        revision=revision,
        is_current=True,
        file_name=file_name,
        content_sha256=content_sha256,
        char_count=len(content),
        data_source=settings.data_kind,
        created_by=user_id,
    )
    db.add(document)
    db.flush()
    for seq, piece in enumerate(split_text(content, settings.rag_chunk_max_chars), start=1):
        db.add(
            RagChunk(document_id=document.id, seq=seq, section=piece.section, content=piece.content)
        )
    db.flush()
    return document


# ---------------------------------------------------------------- 검색


@dataclass(frozen=True)
class Hit:
    chunk_id: int
    doc_no: str
    doc_type: str
    title: str
    revision: str
    section: str
    seq: int
    content: str
    similarity: Decimal


SEARCH_SQL = text(
    "SELECT c.id, d.doc_no, d.doc_type, d.title, d.revision, c.section, c.seq, c.content, "
    "1 - (c.embedding <=> CAST(:query AS vector)) AS similarity "
    "FROM rag_chunks c JOIN rag_documents d ON d.id = c.document_id "
    "WHERE d.is_current AND c.embedding IS NOT NULL AND c.embedding_model = :model "
    "AND d.data_source = :data_source "
    "AND (CAST(:doc_type AS text) IS NULL OR d.doc_type = :doc_type) "
    "ORDER BY c.embedding <=> CAST(:query AS vector), c.id LIMIT :limit"
)


def search(
    db: Session, settings: Settings, query_vector: str, doc_type: str | None = None
) -> list[Hit]:
    """질문 벡터와 가까운 부분(최근 개정, 색인된 것만). 기준보다 덜 비슷한 것은 빼고 준다."""
    rows: Sequence[Any] = db.execute(
        SEARCH_SQL,
        {
            "query": query_vector,
            "model": settings.rag_embedding_model.strip(),
            "data_source": settings.data_kind,
            "doc_type": doc_type,
            "limit": settings.rag_top_k,
        },
    ).all()
    hits = [Hit(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], Decimal(str(r[8]))) for r in rows]
    return [h for h in hits if h.similarity >= settings.rag_min_similarity]
