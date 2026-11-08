#!/usr/bin/env bash
# T1 CAD spike 실행기. 사용법: ./run.sh <inventory|convert|analyze|structure|render|summarize>
# - 호스트 UID/GID로 실행, 자료 폴더는 읽기 전용, 네트워크 차단, 메모리 상한 2g
# - 오래 걸리는 단계(convert, analyze, render)는 세션이 끊겨도 계속 돌도록 분리 실행한다:
#     setsid nohup ./run.sh convert >/dev/null 2>&1 < /dev/null &
#   진행은 ~/reference-data/reports/logs/<step>.log, 끝나면 "== <step> exit=N" 줄이 붙는다.
#   convert·analyze는 결과 CSV에 있는 파일을 건너뛰므로 중단 후 같은 명령으로 이어서 하면 된다.
set -euo pipefail

STEP="${1:?step name required}"
HERE="$(cd "$(dirname "$0")" && pwd)"
DATA_DIR="${CAD_DATA_DIR:-$HOME/reference-data/cad-sample-01}"
REPORT_DIR="${CAD_REPORT_DIR:-$HOME/reference-data/reports}"

LOG_DIR="$REPORT_DIR/logs"
mkdir -p "$REPORT_DIR" "$LOG_DIR"
# 진행 로그는 저장소 밖 $REPORT_DIR/logs/<step>.log 에 남긴다(백그라운드 실행 시 확인용)
LOG="$LOG_DIR/${STEP}.log"
echo "== ${STEP} start $(date -Is)" >> "$LOG"
set +e
docker run --rm \
  --user "$(id -u):$(id -g)" \
  --memory 2g --memory-swap 2g \
  --network none \
  -v "$DATA_DIR":/data:ro \
  -v "$REPORT_DIR":/reports \
  -v "$HERE/spike":/src/spike:ro \
  -w /tmp \
  cad-spike:t1 \
  python "/src/spike/${STEP}.py" >> "$LOG" 2>&1
RC=$?
echo "== ${STEP} exit=${RC} $(date -Is)" >> "$LOG"
exit "$RC"
