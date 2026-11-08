"""분석 항목 2: DWG → DXF 변환 (LibreDWG dwg2dxf, subprocess로만 호출).

- 파일당 timeout 60초
- 컨테이너 메모리 상한은 docker run --memory 로 건다(run.sh)
- stderr 원문은 저장소 밖 상세 CSV에만 남긴다
"""

from __future__ import annotations

import re
import subprocess
import time

from common import CONVERT_CSV, DATA, DXF_DIR, INVENTORY_CSV, file_id, load_done, log, read_csv, write_csv

TIMEOUT_S = 60
FIELDS = [
    "sha256", "dwg_version", "size", "status", "returncode", "seconds",
    "dxf_size", "warning_lines", "error_lines", "stderr",
]
STDERR_LIMIT = 20000  # 상세 CSV 한 칸이 너무 커지지 않도록 앞부분만


def classify(rc: int | None, timed_out: bool, has_output: bool, warn: int) -> str:
    if timed_out:
        return "timeout"
    if rc is not None and rc < 0:
        return "crash"  # 신호로 종료(SIGSEGV, OOM kill 등)
    if not has_output:
        return "fail"
    if rc != 0:
        return "partial"  # 오류 코드지만 DXF는 생성됨
    if warn:
        return "success_warn"
    return "success"


def main() -> None:
    DXF_DIR.mkdir(parents=True, exist_ok=True)
    targets = [r for r in read_csv(INVENTORY_CSV) if r["convert_target"] == "1"]
    # 이어서 하기: 결과 CSV에 행이 있는 파일(timeout·실패 포함)은 처리한 것으로 보고 건너뛴다
    rows = load_done(CONVERT_CSV)
    done = {r["sha256"] for r in rows}
    log(f"convert: targets {len(targets)}, already done {len(done & {t['sha256'] for t in targets})}")
    for i, r in enumerate(targets, 1):
        if r["sha256"] in done:
            continue
        src = DATA / r["relpath"]
        out = DXF_DIR / f"{file_id(r['sha256'])}.dxf"
        out.unlink(missing_ok=True)
        t0 = time.monotonic()
        timed_out = False
        rc: int | None = None
        stderr = ""
        try:
            p = subprocess.run(
                ["dwg2dxf", "-y", "-o", str(out), str(src)],
                capture_output=True, timeout=TIMEOUT_S,
            )
            rc = p.returncode
            stderr = (p.stdout + p.stderr).decode("utf-8", "replace")
        except subprocess.TimeoutExpired as e:
            timed_out = True
            stderr = ((e.stdout or b"") + (e.stderr or b"")).decode("utf-8", "replace")
        secs = time.monotonic() - t0
        has_output = out.exists() and out.stat().st_size > 0
        if timed_out and out.exists():
            out.unlink()  # 중간에 끊긴 파일은 분석하지 않는다
            has_output = False
        warn = len(re.findall(r"(?im)^.*warning", stderr))
        err = len(re.findall(r"(?im)^.*error", stderr))
        status = classify(rc, timed_out, has_output, warn)
        rows.append({
            "sha256": r["sha256"],
            "dwg_version": r["dwg_version"],
            "size": r["size"],
            "status": status,
            "returncode": "" if rc is None else rc,
            "seconds": f"{secs:.3f}",
            "dxf_size": out.stat().st_size if has_output else 0,
            "warning_lines": warn,
            "error_lines": err,
            "stderr": stderr[:STDERR_LIMIT],
        })
        log(f"[{i}/{len(targets)}] {r['dwg_version']} {status} rc={rc} {secs:.1f}s")
        write_csv(CONVERT_CSV, rows, FIELDS)  # 중간에 죽어도 결과가 남도록 매번 기록


if __name__ == "__main__":
    main()
