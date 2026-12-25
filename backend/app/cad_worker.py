"""도면 처리 worker (QTE-01). cad-worker 컨테이너에서 실행한다.

  python -m app.cad_worker

- 대기 작업을 `FOR UPDATE SKIP LOCKED`로 하나씩 가져와 처리한다(worker 여러 개도 겹치지 않음).
- heartbeat는 작업을 가져갈 때 기록한다.
  멈춤 판단 상한(cad_job_stale_seconds)은 변환+추출 시간 상한보다 길게 둔다.
- 실행 중인데 heartbeat가 오래된 작업(worker가 죽은 경우)은 시도 상한 안이면 다시 대기, 넘으면 실패.
- SIGTERM/SIGINT를 받으면 지금 작업을 끝내고 멈춘다.
"""

import logging
import signal
import socket
import sys
import time
from datetime import timedelta
from types import FrameType

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app import cad_autodesk
from app.cad_processing import process_job
from app.company import with_cad_limits
from app.config import Settings, get_settings
from app.data_environment import DataEnvironmentMismatch, check_or_claim
from app.db import get_engine
from app.models import CadJob

logger = logging.getLogger(__name__)

STALE_MESSAGE = "처리가 멈춰 중단했습니다(worker 종료 또는 시간 초과)."


def claim_next_job(engine: Engine, worker_id: str) -> int | None:
    with Session(engine) as db:
        job = db.scalars(
            select(CadJob)
            .where(CadJob.status == "queued")
            .order_by(CadJob.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).one_or_none()
        if job is None:
            return None
        job.status = "running"
        job.attempts += 1
        job.worker_id = worker_id[:64]
        job.started_at = func.now()
        job.heartbeat_at = func.now()
        job.finished_at = None
        job.error_code = None
        job.error_message = None
        db.commit()
        return job.id


def recover_stale_jobs(engine: Engine, settings: Settings) -> int:
    """멈춘 작업 정리. 정리한 작업 수를 돌려준다."""
    stale_seconds = with_cad_limits(settings).cad_job_stale_seconds
    stale_before = func.now() - timedelta(seconds=stale_seconds)
    with Session(engine) as db:
        stale = list(
            db.scalars(
                select(CadJob)
                .where(CadJob.status == "running", CadJob.heartbeat_at < stale_before)
                .with_for_update(skip_locked=True)
            )
        )
        for job in stale:
            if job.attempts < settings.cad_job_max_attempts:
                job.status = "queued"
            else:
                job.status = "failed"
                job.error_code = "stale"
                job.error_message = STALE_MESSAGE
                job.finished_at = func.now()
        db.commit()
        return len(stale)


def run_once(engine: Engine, settings: Settings, worker_id: str) -> bool:
    """작업 하나를 처리했으면 True."""
    recover_stale_jobs(engine, settings)
    job_id = claim_next_job(engine, worker_id)
    if job_id is None:
        # 도면 처리가 비어 있을 때만 Autodesk 비교를 하나 돌린다(꺼져 있으면 아무것도 안 한다)
        return cad_autodesk.run_next(engine, settings)
    logger.info("cad job %s started", job_id)
    process_job(engine, settings, job_id)
    logger.info("cad job %s finished", job_id)
    return True


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    engine = get_engine()
    try:
        logger.info(check_or_claim(engine, settings.company, settings.data_kind))
    except DataEnvironmentMismatch as exc:
        logger.error("%s", exc)
        return 1
    stopping = False

    def stop(signum: int, frame: FrameType | None) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    worker_id = f"{socket.gethostname()}-{int(time.time())}"
    logger.info("cad worker started")
    while not stopping:
        try:
            if not run_once(engine, settings, worker_id):
                time.sleep(settings.cad_worker_poll_seconds)
        except Exception as exc:
            # DB 일시 장애 등. 원문(접속 정보 포함 가능)은 남기지 않는다.
            logger.error("cad worker loop error: %s", type(exc).__name__)
            time.sleep(settings.cad_worker_poll_seconds)
    logger.info("cad worker stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
