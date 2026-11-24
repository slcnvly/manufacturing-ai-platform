"""Agent 문서 등록 API (HUB-01 화면의 "Agent 문서" 탭, INB-05·SHP-05의 문서 검색).

- 글 문서(.txt, .md, UTF-8)를 올리면 본문을 나눠 저장하고, 할 수 있으면 바로 색인(임베딩)한다.
  색인을 못 하면(Agent 꺼짐, 키·모델 없음, 한도, 호출 실패) 문서는 저장되고 "색인 대기"로 남는다.
- 같은 문서번호로 새 개정 번호를 올리면 가장 최근에 올린 개정만 검색된다. 지우는 기능은 없다.
- 문서 종류는 회사 프로필의 목록이다. 출처 등급은 현재 데이터 환경을 따른다.
- 권한: 조회 HUB 읽기, 등록·색인 HUB 쓰기. 등록·색인은 감사 로그에 남는다(본문은 남기지 않는다).
- PDF·한글·워드 문서는 받지 않는다 [가정: 글로 옮긴 문서만]. 받을 문서의 형식은 현업 확인 뒤 정한다.
"""

import hashlib
from collections.abc import Callable
from datetime import datetime
from pathlib import PurePosixPath
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import rag
from app.audit import AuditContext, record_audit
from app.auth_deps import CurrentUser
from app.company import profile_for
from app.config import DataKind, Settings, get_settings
from app.db import get_db
from app.models import RagChunk, RagDocument, User
from app.order_excel import safe_file_name
from app.permissions import require_permission

router = APIRouter(prefix="/hub/documents", tags=["hub"])

Reader = Annotated[CurrentUser, Depends(require_permission("HUB", "read"))]
Writer = Annotated[CurrentUser, Depends(require_permission("HUB", "write"))]
Db = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]

ALLOWED_SUFFIXES = (".txt", ".md")
MULTIPART_OVERHEAD_BYTES = 64 * 1024
DOC_NO_MAX, TITLE_MAX, REVISION_MAX = 50, 200, 20
NOT_FOUND_DETAIL = "문서를 찾을 수 없습니다."
SUFFIX_DETAIL = "글 문서(.txt, .md)만 올릴 수 있습니다."
ENCODING_DETAIL = "UTF-8 글 문서가 아닙니다."
EMPTY_DETAIL = "문서에 내용이 없습니다."
TYPE_DETAIL = "없는 문서 종류입니다."
FIELD_DETAIL = "문서번호(50자), 제목(200자), 개정 번호(20자)를 확인해 주세요."
DUPLICATE_DETAIL = "같은 문서번호·개정 번호가 이미 있습니다. 개정 번호를 바꿔 올려 주세요."
INDEX_FAILED_DETAIL = "지금은 색인할 수 없습니다. 잠시 뒤 다시 시도해 주세요."

EmbeddingClientFactory = Callable[[Settings], rag.EmbeddingClient | None]


def _openai_embedder(settings: Settings) -> rag.EmbeddingClient | None:
    if rag.availability(settings) is not None:
        return None
    return rag.OpenAIEmbeddingClient(settings.openai_api_key.get_secret_value())


def get_embedding_client_factory() -> EmbeddingClientFactory:
    """FastAPI dependency. 테스트에서는 가짜 임베딩 클라이언트 팩토리로 교체한다."""
    return _openai_embedder


Embedder = Annotated[EmbeddingClientFactory, Depends(get_embedding_client_factory)]


class DocumentOut(BaseModel):
    id: int
    doc_no: str
    doc_type: str
    doc_type_name: str
    title: str
    revision: str
    is_current: bool
    data_source: DataKind
    file_name: str
    char_count: int
    chunk_count: int
    indexed_chunk_count: int
    uploaded_by_name: str
    created_at: datetime


class ChunkOut(BaseModel):
    seq: int
    section: str
    text: str
    indexed: bool


class DocumentDetailOut(DocumentOut):
    chunks: list[ChunkOut]


class DocTypeOut(BaseModel):
    code: str
    name: str


class EmbeddingOut(BaseModel):
    available: bool
    reason: str | None
    model: str | None


class DocumentListOut(BaseModel):
    items: list[DocumentOut]
    doc_types: list[DocTypeOut]
    embedding: EmbeddingOut
    max_file_bytes: int
    data_kind: DataKind


def _out(db: Session, settings: Settings, document: RagDocument) -> DocumentOut:
    total, indexed = db.execute(
        select(func.count(RagChunk.id), func.count(RagChunk.embedding)).where(
            RagChunk.document_id == document.id
        )
    ).one()
    name = db.scalar(select(User.display_name).where(User.id == document.created_by))
    types = profile_for(settings).document_types
    return DocumentOut(
        id=document.id,
        doc_no=document.doc_no,
        doc_type=document.doc_type,
        doc_type_name=types.get(document.doc_type, document.doc_type),
        title=document.title,
        revision=document.revision,
        is_current=document.is_current,
        data_source=document.data_source,
        file_name=document.file_name,
        char_count=document.char_count,
        chunk_count=total,
        indexed_chunk_count=indexed,
        uploaded_by_name=name or "-",
        created_at=document.created_at,
    )


def _snapshot(document: RagDocument) -> dict[str, object]:
    return {
        "doc_no": document.doc_no,
        "doc_type": document.doc_type,
        "title": document.title,
        "revision": document.revision,
        "file_name": document.file_name,
        "content_sha256": document.content_sha256,
        "char_count": document.char_count,
    }


@router.get("")
def list_documents(_: Reader, db: Db, settings: AppSettings) -> DocumentListOut:
    documents = db.scalars(
        select(RagDocument)
        .where(RagDocument.data_source == settings.data_kind)
        .order_by(RagDocument.doc_no, RagDocument.id.desc())
    ).all()
    reason = rag.availability(settings)
    return DocumentListOut(
        items=[_out(db, settings, d) for d in documents],
        doc_types=[
            DocTypeOut(code=code, name=name)
            for code, name in profile_for(settings).document_types.items()
        ],
        embedding=EmbeddingOut(
            available=reason is None,
            reason=reason,
            model=settings.rag_embedding_model.strip() or None,
        ),
        max_file_bytes=settings.rag_upload_max_bytes,
        data_kind=settings.data_kind,
    )


@router.get("/{document_id}", responses={404: {}})
def get_document(document_id: int, _: Reader, db: Db, settings: AppSettings) -> DocumentDetailOut:
    document = db.get(RagDocument, document_id)
    if document is None or document.data_source != settings.data_kind:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    chunks = db.scalars(
        select(RagChunk).where(RagChunk.document_id == document.id).order_by(RagChunk.seq)
    ).all()
    return DocumentDetailOut(
        **_out(db, settings, document).model_dump(),
        chunks=[
            ChunkOut(seq=c.seq, section=c.section, text=c.content, indexed=c.embedding is not None)
            for c in chunks
        ],
    )


def _clean(value: str, limit: int) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > limit:
        raise HTTPException(status_code=422, detail=FIELD_DETAIL)
    return cleaned


@router.post("", status_code=status.HTTP_201_CREATED, responses={409: {}, 413: {}, 422: {}})
def upload_document(
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
    embedder: Embedder,
    file: Annotated[UploadFile, File()],
    doc_no: Annotated[str, Form()],
    doc_type: Annotated[str, Form()],
    title: Annotated[str, Form()],
    revision: Annotated[str, Form()],
) -> DocumentOut:
    """문서 한 개정을 등록한다. 색인은 할 수 있으면 바로 하고, 못 하면 "색인 대기"로 남긴다."""
    max_bytes = settings.rag_upload_max_bytes
    too_large = HTTPException(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        detail=f"파일 크기가 상한({max_bytes:,} 바이트)을 넘습니다.",
    )
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdecimal():
        if int(declared) > max_bytes + MULTIPART_OVERHEAD_BYTES:
            raise too_large
    doc_no, title = _clean(doc_no, DOC_NO_MAX), _clean(title, TITLE_MAX)
    revision = _clean(revision, REVISION_MAX)
    if doc_type not in profile_for(settings).document_types:
        raise HTTPException(status_code=422, detail=TYPE_DETAIL)
    file_name = safe_file_name(file.filename)
    if PurePosixPath(file_name).suffix.lower() not in ALLOWED_SUFFIXES:
        raise HTTPException(status_code=422, detail=SUFFIX_DETAIL)
    raw = file.file.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise too_large
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=422, detail=ENCODING_DETAIL) from None
    if "\x00" in content:
        raise HTTPException(status_code=422, detail=ENCODING_DETAIL)
    if not content.strip():
        raise HTTPException(status_code=422, detail=EMPTY_DETAIL)

    ctx = AuditContext.from_request(request)
    try:
        document = rag.add_document(
            db,
            settings,
            doc_no=doc_no,
            doc_type=doc_type,
            title=title,
            revision=revision,
            file_name=file_name,
            content=content,
            content_sha256=hashlib.sha256(raw).hexdigest(),
            user_id=current.user.id,
        )
        record_audit(
            db,
            ctx,
            action="hub.document.create",
            target_type="rag_document",
            target_id=document.id,
            actor_user_id=current.user.id,
            after=_snapshot(document),
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=DUPLICATE_DETAIL) from None
    # 색인 실패는 등록 실패가 아니다(문서는 남고 "색인 대기"로 보인다)
    rag.index_document(db, settings, embedder(settings), document)
    db.commit()
    return _out(db, settings, document)


@router.post("/{document_id}/index", responses={404: {}, 503: {}})
def index_document(
    document_id: int,
    request: Request,
    current: Writer,
    db: Db,
    settings: AppSettings,
    embedder: Embedder,
) -> DocumentOut:
    """색인 대기인 부분을 다시 색인한다."""
    document = db.get(RagDocument, document_id)
    if document is None or document.data_source != settings.data_kind:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    reason = rag.index_document(db, settings, embedder(settings), document)
    # 실패한 호출 기록도 남긴다
    db.commit()
    if reason is not None:
        raise HTTPException(status_code=503, detail=INDEX_FAILED_DETAIL)
    record_audit(
        db,
        AuditContext.from_request(request),
        action="hub.document.index",
        target_type="rag_document",
        target_id=document.id,
        actor_user_id=current.user.id,
        after={"doc_no": document.doc_no, "revision": document.revision},
    )
    db.commit()
    return _out(db, settings, document)
