"""주기 실행: 알림 점검, 문서 색인 대기 처리, 설비 상태 정리 (ADM-03, INB-05, SHP-05, REQ-IOT).

  python -m app.scheduler            SCHEDULER_INTERVAL_SECONDS마다 한 바퀴씩 돈다
  python -m app.scheduler --once     한 바퀴만 돌고 끝낸다

- 배포 환경에서만 켠다(SCHEDULER_ENABLED=true). 꺼져 있으면 아무것도 하지 않고 끝난다.
  개발 환경에서는 지금까지처럼 알림 목록을 열 때 점검한다.
- 시작할 때 DB 표식(회사·데이터 종류)을 확인한다(다르면 종료). migration은 backend가 한다.
- 한 가지 일이 실패해도 다른 일과 다음 바퀴는 계속한다. 로그에는 예외 클래스 이름과 건수만 남긴다.
- 문서 색인은 임베딩을 쓸 수 있을 때만 한다(꺼짐·한도 초과면 건너뛴다).
- 설비 상태의 보관 기간 정리는 전용 DB를 쓰는 환경에서 하루에 한 번만 한다
  (app/iot/ext_status/retention.py. 수집이 꺼져 있어도 쌓인 자료는 정리한다).
"""

import argparse
import logging
import signal
import time
from collections.abc import Callable
from types import FrameType

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app import notifications, rag
from app.config import Settings, get_settings
from app.iot.ext_status import retention
from app.models import RagChunk, RagDocument

logger = logging.getLogger(__name__)

EmbedderFactory = Callable[[Settings], rag.EmbeddingClient | None]


def scan_notifications(engine: Engine, settings: Settings) -> int:
    """켜진 알림 규칙을 점검해 새 알림을 만든다. 새로 만든 건수."""
    with Session(engine) as db:
        created = notifications.scan(db, settings)
        db.commit()
    return created


def index_pending_documents(
    engine: Engine, settings: Settings, embedder: rag.EmbeddingClient | None
) -> tuple[int, int]:
    """색인 대기인 부분이 있는 문서를 색인한다. (색인을 끝낸 문서 수, 못 끝낸 문서 수)."""
    if embedder is None or rag.availability(settings) is not None:
        return 0, 0
    done = failed = 0
    with Session(engine) as db:
        document_ids = db.scalars(
            select(RagDocument.id)
            .where(
                RagDocument.data_source == settings.data_kind,
                RagDocument.id.in_(
                    select(RagChunk.document_id).where(RagChunk.embedding.is_(None))
                ),
            )
            .order_by(RagDocument.id)
        ).all()
        for document_id in document_ids:
            document = db.get(RagDocument, document_id)
            assert document is not None
            reason = rag.index_document(db, settings, embedder, document)
            db.commit()  # 실패한 호출 기록도 남긴다
            if reason is None:
                done += 1
            else:
                failed += 1
                if reason == "daily_limit":
                    break  # 오늘은 더 부르지 않는다
    return done, failed


def run_once(
    engine: Engine, settings: Settings, embedder: rag.EmbeddingClient | None
) -> dict[str, int]:
    """한 바퀴. 일마다 따로 실패를 받아 다른 일을 막지 않는다."""
    result = {
        "notifications_created": 0,
        "documents_indexed": 0,
        "documents_failed": 0,
        "ext_status_deleted": 0,
        "errors": 0,
    }
    try:
        result["notifications_created"] = scan_notifications(engine, settings)
    except Exception as exc:  # noqa: BLE001 - 주기 실행은 멈추지 않는다
        result["errors"] += 1
        logger.error("scheduler: notification scan failed: %s", type(exc).__name__)
    try:
        done, failed = index_pending_documents(engine, settings, embedder)
        result["documents_indexed"], result["documents_failed"] = done, failed
    except Exception as exc:  # noqa: BLE001
        result["errors"] += 1
        logger.error("scheduler: document indexing failed: %s", type(exc).__name__)
    try:
        pruned = retention.prune_daily(engine, settings)
        if pruned is not None:
            result["ext_status_deleted"] = pruned.snapshots + pruned.telemetry
    except Exception as exc:  # noqa: BLE001
        result["errors"] += 1
        logger.error("scheduler: ext status pruning failed: %s", type(exc).__name__)
    logger.info("scheduler: %s", result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.scheduler")
    parser.add_argument("--once", action="store_true", help="한 바퀴만 돌고 끝낸다")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    from app.data_environment import check_or_claim
    from app.db import get_engine
    from app.hub_documents import get_embedding_client_factory

    settings = get_settings()
    if not settings.scheduler_enabled:
        print("주기 실행이 꺼져 있습니다(SCHEDULER_ENABLED=false). 아무것도 하지 않고 끝냅니다.")
        return 0
    engine = get_engine()
    check_or_claim(engine, settings.company, settings.data_kind)
    embedder = get_embedding_client_factory()(settings)
    stop = False

    def request_stop(_signum: int, _frame: FrameType | None) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    while True:
        run_once(engine, settings, embedder)
        if args.once or stop:
            return 0
        deadline = time.monotonic() + settings.scheduler_interval_seconds
        while time.monotonic() < deadline:
            if stop:
                return 0
            time.sleep(1)


if __name__ == "__main__":
    raise SystemExit(main())
