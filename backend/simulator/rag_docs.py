"""가상 문서 묶음을 Agent 문서로 넣고 색인한다 (INB-05, SHP-05).

  docker compose exec backend python -m simulator.rag_docs seed

- **가상 데이터 환경에서만** 돈다. 문서는 설정된 회사의 프로필(sample_documents)과 그 회사 폴더의
  documents/ 에서만 읽는다. 프로필에 가상 문서가 없는 회사에서는 아무것도 넣지 않는다.
- 이미 같은 문서번호·개정이 있으면 건너뛴다(다시 돌려도 늘지 않는다).
  색인 대기인 부분만 다시 색인한다.
- 색인은 실제 임베딩 호출이다(키·모델이 설정돼 있고 Agent가 켜져 있을 때만).
  못 하면 "색인 대기"로 남는다.
- 문서 내용은 지어낸 것이며 실제 회사의 기준이 아니다.
"""

import argparse
import hashlib
import json
import sys
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import rag
from app.company import profile_for, sample_document_text
from app.config import Settings
from app.models import RagChunk, RagDocument, RagEmbeddingRequest


def seed(db: Session, settings: Settings, client: rag.EmbeddingClient | None) -> dict[str, object]:
    """넣은 문서 수, 건너뛴 문서 수, 색인 결과. commit까지 한다."""
    if settings.data_kind != "synthetic":
        raise ValueError("가상 데이터 환경에서만 가상 문서를 넣습니다.")
    added = skipped = 0
    reasons: list[str] = []
    for sample in profile_for(settings).sample_documents:
        document = db.scalar(
            select(RagDocument).where(
                RagDocument.doc_no == sample.doc_no, RagDocument.revision == sample.revision
            )
        )
        if document is None:
            content = sample_document_text(settings.company, sample.file)
            document = rag.add_document(
                db,
                settings,
                doc_no=sample.doc_no,
                doc_type=sample.doc_type,
                title=sample.title,
                revision=sample.revision,
                file_name=sample.file,
                content=content,
                content_sha256=hashlib.sha256(content.encode("utf-8")).hexdigest(),
                user_id=None,
            )
            added += 1
        else:
            skipped += 1
        db.commit()
        reason = rag.index_document(db, settings, client, document)
        db.commit()
        if reason is not None and reason not in reasons:
            reasons.append(reason)
    total, indexed = db.execute(
        select(func.count(RagChunk.id), func.count(RagChunk.embedding))
    ).one()
    tokens, cost = db.execute(
        select(
            func.coalesce(func.sum(RagEmbeddingRequest.input_tokens), 0),
            func.sum(RagEmbeddingRequest.cost_usd),
        ).where(RagEmbeddingRequest.purpose == "index")
    ).one()
    return {
        "added": added,
        "skipped": skipped,
        "chunks": total,
        "indexed_chunks": indexed,
        "not_indexed_reasons": reasons,
        "index_tokens_total": int(tokens or 0),
        "index_cost_usd_total": None if cost is None else str(cost),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m simulator.rag_docs")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("seed", help="가상 문서 묶음을 넣고 색인한다")
    parser.parse_args(argv)

    from app.config import get_settings
    from app.db import get_engine
    from app.hub_documents import get_embedding_client_factory

    settings = get_settings()
    if settings.data_kind != "synthetic":
        print("가상 데이터 환경에서만 가상 문서를 넣습니다.", file=sys.stderr)
        return 2
    client = get_embedding_client_factory()(settings)
    with Session(get_engine()) as db:
        result = seed(db, settings, client)
    print(json.dumps(result, ensure_ascii=False))
    print("가상 문서입니다. 실제 회사의 기준이 아닙니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
