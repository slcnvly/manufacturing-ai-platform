"""도면 처리 작업: DWG→DXF 변환(LibreDWG dwg2dxf) → 추출(app.cad_extract) → DB 저장 (QTE-01).

- 두 단계 모두 별도 자식 프로세스로 실행하고 시간 상한(timeout)과 메모리 상한(RLIMIT_AS)을 건다.
  자식 프로세스의 최대 메모리(RSS)와 소요 시간을 작업 행에 남긴다(상한 조정 근거).
- 자식 프로세스에는 DB 접속 정보·API 키 같은 환경변수를 넘기지 않는다.
- 실패는 고정 코드·문구로만 기록한다(예외 원문·도면 텍스트를 로그에 남기지 않는다).
- 사람이 고치거나 확정한 Feature(edited/confirmed)는 다시 처리해도 바꾸지 않는다.
"""

import json
import logging
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.cad_extract import EXIT_MEMORY, EXIT_READ_FAILED, EXIT_START
from app.cad_features import FEATURES
from app.config import Settings
from app.models import (
    CadExtraction,
    CadFeature,
    CadFile,
    CadFileContent,
    CadJob,
    Drawing,
    DrawingRevision,
    ProductModel,
)

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[1]
HUMAN_STATUSES = frozenset({"edited", "confirmed"})


class JobFailed(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code)
        self.code = code
        self.message = message


@dataclass
class StepResult:
    returncode: int
    timed_out: bool
    elapsed_ms: int
    peak_rss_kb: int


def run_limited(
    args: list[str], *, timeout_seconds: int, max_memory_mb: int, cwd: Path, env: dict[str, str]
) -> StepResult:
    """자식 프로세스를 시간·메모리 상한 안에서 실행하고 종료 코드·최대 RSS를 돌려준다."""
    limit = max_memory_mb * 1024 * 1024

    def limit_memory() -> None:
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))

    started = time.monotonic()
    process = subprocess.Popen(  # noqa: S603 (인자 목록, 셸 사용 안 함)
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=cwd,
        env=env,
        preexec_fn=limit_memory,  # noqa: PLW1509 (worker는 단일 스레드)
    )
    timed_out = False
    while True:
        pid, status, usage = os.wait4(process.pid, os.WNOHANG)
        if pid != 0:
            break
        if time.monotonic() - started > timeout_seconds:
            process.kill()
            pid, status, usage = os.wait4(process.pid, 0)
            timed_out = True
            break
        time.sleep(0.05)
    returncode = os.waitstatus_to_exitcode(status)
    process.returncode = returncode
    return StepResult(
        returncode=returncode,
        timed_out=timed_out,
        elapsed_ms=int((time.monotonic() - started) * 1000),
        # Linux의 ru_maxrss 단위는 KB
        peak_rss_kb=int(usage.ru_maxrss),
    )


def child_env() -> dict[str, str]:
    """자식 프로세스 환경: 실행에 필요한 값만(DB URL·API 키는 넘기지 않는다)."""
    env: dict[str, str] = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": "C.UTF-8",
        "PYTHONPATH": str(BACKEND_DIR),
        "PYTHONDONTWRITEBYTECODE": "1",
        # numpy(OpenBLAS)가 스레드마다 큰 주소 공간을 잡지 않게 한다(RLIMIT_AS는 가상 메모리 기준).
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
    }
    return env


def convert_dwg(settings: Settings, source: Path, target: Path) -> StepResult:
    tool = shutil.which(settings.cad_dwg2dxf_path)
    if tool is None:
        raise JobFailed(
            "converter_missing",
            "변환 도구(dwg2dxf)를 찾을 수 없습니다. DWG는 cad-worker에서 처리합니다.",
        )
    result = run_limited(
        [tool, "-y", "-o", str(target), str(source)],
        timeout_seconds=settings.cad_convert_timeout_seconds,
        max_memory_mb=settings.cad_convert_max_memory_mb,
        cwd=source.parent,
        env=child_env(),
    )
    return result


def _convert_error(settings: Settings, result: StepResult, target: Path) -> JobFailed | None:
    if result.timed_out:
        return JobFailed(
            "convert_timeout",
            f"DWG 변환 시간이 상한({settings.cad_convert_timeout_seconds}초)을 넘었습니다.",
        )
    if result.returncode < 0:
        return JobFailed(
            "convert_crashed",
            "DWG 변환이 비정상 종료했습니다"
            f"(메모리 상한 {settings.cad_convert_max_memory_mb}MB 초과 가능).",
        )
    # dwg2dxf는 경고가 있어도 0이 아닌 코드로 끝날 수 있다. DXF가 만들어졌는지로 판단한다.
    if not target.exists() or target.stat().st_size == 0:
        return JobFailed("convert_failed", "DWG를 DXF로 변환하지 못했습니다.")
    return None


def extract(settings: Settings, dxf: Path, out_dir: Path, file_name: str) -> StepResult:
    labels = out_dir.parent / "table_labels.json"
    labels.write_text(json.dumps(settings.cad_table_labels, ensure_ascii=False), "utf-8")
    return run_limited(
        [
            sys.executable,
            "-m",
            "app.cad_extract",
            str(dxf),
            str(out_dir),
            "--file-name",
            file_name,
            "--svg-max-bytes",
            str(settings.cad_preview_max_bytes),
            "--svg-max-entities",
            str(settings.cad_preview_max_entities),
            "--table-labels",
            str(labels),
        ],
        timeout_seconds=settings.cad_extract_timeout_seconds,
        max_memory_mb=settings.cad_extract_max_memory_mb,
        cwd=BACKEND_DIR,
        env=child_env(),
    )


def _extract_error(settings: Settings, result: StepResult) -> JobFailed | None:
    if result.timed_out:
        return JobFailed(
            "extract_timeout",
            f"추출 시간이 상한({settings.cad_extract_timeout_seconds}초)을 넘었습니다.",
        )
    if result.returncode == EXIT_MEMORY or result.returncode < 0:
        return JobFailed(
            "extract_memory",
            f"추출 중 메모리 상한({settings.cad_extract_max_memory_mb}MB)을 넘었거나 "
            "비정상 종료했습니다.",
        )
    if result.returncode == EXIT_START:
        return JobFailed(
            "extract_start_failed",
            "추출 프로그램을 시작하지 못했습니다"
            f"(메모리 상한 {settings.cad_extract_max_memory_mb}MB가 너무 낮을 수 있습니다).",
        )
    if result.returncode == EXIT_READ_FAILED:
        return JobFailed("read_failed", "DXF를 읽지 못했습니다.")
    if result.returncode != 0:
        return JobFailed("extract_failed", "도면 추출에 실패했습니다.")
    return None


# ---------------------------------------------------------------- 저장


def _value_number(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _map_model(db: Session, data_source: str, drawing_no: str | None) -> str | None:
    """도면번호가 20 도면수주매핑에 있으면 그 도면(최신 Rev 우선)의 모델 코드."""
    if not drawing_no:
        return None
    row = db.execute(
        select(ProductModel.model_code)
        .join(DrawingRevision, DrawingRevision.model_id == ProductModel.id)
        .join(Drawing, Drawing.id == DrawingRevision.drawing_id)
        .where(Drawing.drawing_no == drawing_no, Drawing.data_source == data_source)
        .order_by(DrawingRevision.is_latest.desc(), DrawingRevision.id.desc())
        .limit(1)
    ).first()
    return None if row is None else str(row[0])


def save_result(
    db: Session, cad_file: CadFile, result: dict[str, Any], preview: str | None
) -> None:
    extraction = db.get(CadExtraction, cad_file.id)
    if extraction is None:
        extraction = CadExtraction(file_id=cad_file.id)
        db.add(extraction)
    extraction.dxf_version = result.get("dxf_version")
    extraction.insunits = result.get("insunits")
    extraction.entity_counts = result.get("entity_counts", {})
    extraction.text_count = int(result.get("text_count", 0))
    extraction.dimension_count = int(result.get("dimension_count", 0))
    extraction.layer_count = int(result.get("layer_count", 0))
    extraction.extents = result.get("extents")
    extraction.warnings = result.get("warnings", [])
    extraction.preview_svg = preview
    extraction.preview_bytes = result.get("preview_bytes")
    extraction.preview_note = result.get("preview_note")
    extraction.created_at = func.now()

    extracted: dict[str, dict[str, Any]] = dict(result.get("features", {}))
    drawing_no = extracted.get("drawing_no", {}).get("value_text")
    model_code = _map_model(db, cad_file.data_source, drawing_no)
    if model_code is not None:
        extracted["model_code"] = {
            "value_text": model_code,
            "value_number": None,
            "source": "mapping",
            "confidence": "medium",
            "evidence": [{"text": f"20 도면수주매핑의 도면번호 {drawing_no}"}],
            "candidates": [],
        }
    existing = {
        f.name: f for f in db.scalars(select(CadFeature).where(CadFeature.file_id == cad_file.id))
    }
    for definition in FEATURES:
        data = extracted.get(definition.name) or {}
        feature = existing.get(definition.name)
        if feature is not None and feature.status in HUMAN_STATUSES:
            feature.candidates = data.get("candidates", [])
            continue
        if feature is None:
            feature = CadFeature(file_id=cad_file.id, name=definition.name)
            db.add(feature)
        feature.value_text = data.get("value_text")
        feature.value_number = _value_number(data.get("value_number"))
        feature.source = data.get("source", "text_rule")
        feature.confidence = data.get("confidence", "none")
        feature.evidence = data.get("evidence", [])
        feature.candidates = data.get("candidates", [])
        has_value = feature.value_text is not None or feature.value_number is not None
        feature.status = "suggested" if has_value else "missing"
        feature.updated_by = None
        feature.updated_at = func.now()


def process_job(engine: Engine, settings: Settings, job_id: int) -> None:
    """작업 하나를 처리한다(상태는 running이어야 한다). 결과는 작업 행에 기록한다."""
    with Session(engine) as db:
        job = db.get(CadJob, job_id)
        assert job is not None
        cad_file = db.get(CadFile, job.file_id)
        content = db.get(CadFileContent, job.file_id)
        assert cad_file is not None and content is not None
        file_id, file_name, file_format = cad_file.id, cad_file.file_name, cad_file.file_format
        data = content.content
    metrics: dict[str, int | None] = {}
    try:
        with tempfile.TemporaryDirectory(prefix="cad-") as work:
            work_dir = Path(work)
            source = work_dir / f"input.{file_format}"
            source.write_bytes(data)
            dxf = source
            if file_format == "dwg":
                dxf = work_dir / "converted.dxf"
                step = convert_dwg(settings, source, dxf)
                metrics["convert_ms"] = step.elapsed_ms
                metrics["convert_peak_rss_kb"] = step.peak_rss_kb
                error = _convert_error(settings, step, dxf)
                if error is not None:
                    raise error
                source.unlink()  # 원본 사본은 바로 지운다(변환 DXF도 작업 후 지워진다)
            out_dir = work_dir / "out"
            out_dir.mkdir()
            step = extract(settings, dxf, out_dir, file_name)
            metrics["extract_ms"] = step.elapsed_ms
            metrics["extract_peak_rss_kb"] = step.peak_rss_kb
            error = _extract_error(settings, step)
            if error is not None:
                raise error
            result = json.loads((out_dir / "result.json").read_text("utf-8"))
            preview_path = out_dir / "preview.svg"
            preview = preview_path.read_text("utf-8") if preview_path.exists() else None
        with Session(engine) as db:
            cad_file = db.get(CadFile, file_id)
            assert cad_file is not None
            save_result(db, cad_file, result, preview)
            _finish(db, job_id, "succeeded", None, None, metrics)
            db.commit()
    except JobFailed as failure:
        logger.warning("cad job %s failed: %s", job_id, failure.code)
        _fail(engine, job_id, failure.code, failure.message, metrics)
    except Exception as exc:
        logger.error("cad job %s error: %s", job_id, type(exc).__name__)
        _fail(
            engine,
            job_id,
            "internal",
            f"처리 중 오류가 발생했습니다({type(exc).__name__}).",
            metrics,
        )


def _finish(
    db: Session,
    job_id: int,
    status: str,
    code: str | None,
    message: str | None,
    metrics: dict[str, int | None],
) -> None:
    job = db.get(CadJob, job_id, populate_existing=True)
    assert job is not None
    job.status = status
    job.error_code = code
    job.error_message = message
    job.finished_at = func.now()
    job.convert_ms = metrics.get("convert_ms")
    job.convert_peak_rss_kb = metrics.get("convert_peak_rss_kb")
    job.extract_ms = metrics.get("extract_ms")
    job.extract_peak_rss_kb = metrics.get("extract_peak_rss_kb")


def _fail(
    engine: Engine, job_id: int, code: str, message: str, metrics: dict[str, int | None]
) -> None:
    with Session(engine) as db:
        _finish(db, job_id, "failed", code, message, metrics)
        db.commit()
