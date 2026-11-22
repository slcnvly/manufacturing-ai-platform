#!/usr/bin/env bash
# 로컬 개발 환경 켜기·전환·확인 (README "처음 켤 때").
#
#   scripts/dev.sh status                      지금 떠 있는 환경과 .env가 가리키는 환경
#   scripts/dev.sh up <회사> <synthetic|real>   그 환경으로 켜기(전환 포함)
#   scripts/dev.sh admin <아이디> <표시이름>     지금 떠 있는 환경에 관리자 만들기
#   scripts/dev.sh backup <회사> <종류>         그 환경의 DB만 켜서 pg_dump 백업(실제 환경을 켜기 전에)
#
# 왜 필요한가: Compose는 ${COMPANY}·${DB_VOLUME} 같은 값을 "명령을 친 터미널의 환경변수 → .env" 순서로
# 읽는다. 다른 터미널에서 deploy/<회사>/<종류>.env를 읽고 켠 컨테이너를, 아무것도 읽지 않은 터미널에서
# `docker compose up -d`로 다시 켜면 .env 값으로 바뀐 것으로 보고 db·backend를 다시 만든다(다른 DB 볼륨이
# 붙는다). 이 스크립트는 항상 deploy 파일을 읽고 켜므로 터미널에 따라 결과가 달라지지 않는다.
set -euo pipefail
cd "$(dirname "$0")/.."

running_env() {
  docker inspect manufacturing-ai-platform-backend-1 \
    --format '{{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null |
    grep -E '^(COMPANY|DATA_KIND)=' | sort | tr '\n' ' ' || true
}

status() {
  echo "[지금 떠 있는 backend] $(running_env)"
  if [ -z "$(running_env)" ]; then echo "  backend 컨테이너가 없습니다."; fi
  docker ps -a --filter name=manufacturing-ai-platform-backend-1 --format '  상태: {{.Status}}'
  docker inspect manufacturing-ai-platform-db-1 \
    --format '  DB 볼륨: {{range .Mounts}}{{.Name}} {{end}}' 2>/dev/null || true
  echo "[.env가 가리키는 환경] $(grep -E '^(COMPANY|DATA_KIND|DB_VOLUME)=' .env | tr '\n' ' ')"
  echo "  deploy 파일을 읽지 않은 터미널에서 docker compose up -d 를 하면 이 .env 환경으로 다시 만들어집니다."
  local port
  port="$(grep -E '^BACKEND_HOST_PORT=' .env | cut -d= -f2)"
  echo "[서버 응답] $(curl -fsS -m 3 "http://127.0.0.1:${port:-8000}/auth/environment" 2>/dev/null ||
    echo '응답 없음(아래 로그 확인: docker compose logs --tail 20 backend)')"
}

up() {
  local company="${1:?회사 이름이 필요합니다(deploy/ 아래 폴더 이름)}"
  local kind="${2:?데이터 종류가 필요합니다(synthetic 또는 real)}"
  local file="deploy/${company}/${kind}.env"
  [ -f "$file" ] || { echo "없는 환경입니다: $file" >&2; exit 2; }
  if [ "$kind" = "real" ]; then
    echo "실제 데이터 환경입니다. backend가 뜨면서 migration이 자동 적용됩니다."
    echo "먼저 pg_dump 백업을 ~/backups/${company}/ 에 만들었는지 확인하세요(README \"데이터 환경 전환\")."
    read -r -p "백업을 만들었으면 yes 를 입력: " answer
    [ "$answer" = "yes" ] || { echo "중단했습니다."; exit 1; }
  fi
  set -a
  # shellcheck disable=SC1090
  . "$file"
  set +a
  docker compose --profile cad up -d --force-recreate db backend cad-worker
  docker compose up -d frontend db-test
  echo "기동 확인 중..."
  for _ in $(seq 1 30); do
    if curl -fsS -m 2 "http://127.0.0.1:${BACKEND_HOST_PORT:-8000}/auth/environment" >/dev/null 2>&1; then
      break
    fi
    sleep 2
  done
  status
  if ! docker ps --filter name=manufacturing-ai-platform-backend-1 --filter status=running -q | grep -q .; then
    echo "backend가 뜨지 않았습니다. 마지막 로그:" >&2
    docker compose logs --tail 15 backend >&2
    exit 1
  fi
}

backup() {
  # 그 환경의 DB만 켜서(backend는 내린다 → migration이 적용되지 않는다) pg_dump 백업을 만든다.
  local company="${1:?회사 이름이 필요합니다(deploy/ 아래 폴더 이름)}"
  local kind="${2:?데이터 종류가 필요합니다(synthetic 또는 real)}"
  local file="deploy/${company}/${kind}.env"
  [ -f "$file" ] || { echo "없는 환경입니다: $file" >&2; exit 2; }
  set -a
  # shellcheck disable=SC1090
  . "$file"
  set +a
  docker compose --profile cad stop backend cad-worker
  docker compose up -d --force-recreate --wait db
  local dir="$HOME/backups/${company}"
  mkdir -p "$dir" && chmod 700 "$HOME/backups" "$dir"
  local out
  out="${dir}/${POSTGRES_DB}_$(date +%Y%m%d_%H%M%S).dump"
  docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' >"$out"
  chmod 600 "$out"
  local tables
  tables="$(docker compose exec -T db pg_restore -l <"$out" | grep -c 'TABLE DATA' || true)"
  echo "백업: $out (표 ${tables}개, $(du -h "$out" | cut -f1))"
  [ "${tables:-0}" -gt 0 ] || { echo "백업에 표 데이터가 없습니다. 확인이 필요합니다." >&2; exit 1; }
  echo "backend는 내려 둔 상태입니다. 이어서: scripts/dev.sh up ${company} ${kind}"
}

case "${1:-status}" in
  status) status ;;
  backup) shift; backup "$@" ;;
  up) shift; up "$@" ;;
  admin)
    echo "[계정을 만들 환경] $(running_env)"
    docker compose exec backend python -m app.cli create-admin \
      --login-id "${2:?아이디가 필요합니다}" --display-name "${3:?표시 이름이 필요합니다}"
    ;;
  *) sed -n '2,7p' "$0"; exit 2 ;;
esac
