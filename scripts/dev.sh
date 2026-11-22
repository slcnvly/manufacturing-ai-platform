#!/usr/bin/env bash
# 로컬 개발 환경 켜기·전환·확인 (README "처음 켤 때").
#
#   scripts/dev.sh status                      지금 떠 있는 환경과 .env가 가리키는 환경
#   scripts/dev.sh up <회사> <synthetic|real>   그 환경으로 켜기(전환 포함)
#   scripts/dev.sh admin <아이디> <표시이름>     지금 떠 있는 환경에 관리자 만들기
#   scripts/dev.sh backup <회사> <종류>         그 환경의 DB만 켜서 pg_dump 백업(실제 환경을 켜기 전에)
#   scripts/dev.sh e2e [playwright 인자]        브라우저 자동 테스트(가상 환경만, 결과는 ~/kd-e2e/날짜/)
#   scripts/dev.sh quote-flow [--count N]      가상 도면 → 견적서 → 수주 → 제작 건 → 출하 건 만들기(가상 환경만)
#   scripts/dev.sh agent-eval list|run ...     Agent 2차 도구 평가(가상 환경만, run은 OpenAI 비용 발생)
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

# 자동 테스트·가상 데이터 생성·Agent 평가가 쓰는 테스트 계정(가상 환경에서만 만들 수 있다).
# 함수 안의 local 배열로 두면 EXIT trap이 돌 때 이미 사라져 비활성화가 건너뛰어지므로 전역에 둔다.
TEST_ACCOUNTS=("e2e_admin:admin:테스트 관리자" "e2e_prod:production:테스트 생산"
  "e2e_logi:logistics:테스트 물류" "e2e_view:viewer:테스트 조회")

require_synthetic() {
  local env_now
  env_now="$(running_env)"
  case "$env_now" in
    *"DATA_KIND=synthetic"*) ;;
    *) echo "가상 데이터 환경이 아닙니다(지금: ${env_now:-backend 없음}). scripts/dev.sh up <회사> synthetic 먼저." >&2; exit 2 ;;
  esac
}

new_test_password() {
  # 비밀번호는 이 실행에서만 쓰고 파일·로그에 남기지 않는다(환경변수로만 넘긴다)
  echo "E2e-$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)-x9"
}

ensure_test_accounts() {
  local password="$1" entry login role name
  for entry in "${TEST_ACCOUNTS[@]}"; do
    IFS=: read -r login role name <<<"$entry"
    docker compose exec -T -e E2E_PASSWORD="$password" backend python -m app.cli ensure-test-user \
      --login-id "$login" --display-name "$name" --role "$role" >/dev/null
  done
}

deactivate_test_accounts() {
  local failed=0 entry
  for entry in "${TEST_ACCOUNTS[@]}"; do
    docker compose exec -T backend python -m app.cli deactivate-user \
      --login-id "${entry%%:*}" >/dev/null 2>&1 || failed=$((failed + 1))
  done
  if [ "$failed" -eq 0 ]; then
    echo "테스트 계정 ${#TEST_ACCOUNTS[@]}개를 비활성화했습니다."
  else
    echo "테스트 계정 ${failed}개를 비활성화하지 못했습니다. 직접 실행: docker compose exec backend python -m app.cli deactivate-user --login-id <아이디>" >&2
  fi
}

e2e() {
  # 브라우저 자동 테스트. 가상 데이터 환경에서만 돈다. 추가 인자는 playwright에 그대로 넘긴다
  # (예: scripts/dev.sh e2e -g "출하관리").
  require_synthetic
  local run_id out fixtures password
  run_id="$(date +%m%d%H%M%S)"
  out="$HOME/kd-e2e/$(date +%Y-%m-%d)/${run_id}"
  fixtures="backend/.synthetic/e2e/${run_id}"
  mkdir -p "$out"
  password="$(new_test_password)"
  trap deactivate_test_accounts EXIT
  ensure_test_accounts "$password"
  # 도면 → 견적서 → 수주 → 제작 건 → 출하가 이어진 가상 건(이미 있으면 건너뛴다)
  docker compose exec -T -e E2E_PASSWORD="$password" -e FLOW_LOGIN_ID="e2e_admin" backend \
    python -m simulator.quote_flow 2>/dev/null | sed 's/^/  [가상 견적 흐름] /'
  docker compose exec -T backend python -m simulator.orders seed-master >/dev/null
  docker compose exec -T backend python -m simulator.orders write-files \
    --out ".synthetic/e2e/${run_id}/a" --key-prefix "EA${run_id}-" >/dev/null
  docker compose exec -T backend python -m simulator.orders write-files \
    --out ".synthetic/e2e/${run_id}/b" --key-prefix "EB${run_id}-" >/dev/null
  local code=0
  E2E_PASSWORD="$password" E2E_RUN_ID="$run_id" E2E_OUT_DIR="$out" E2E_FIXTURES_DIR="./${fixtures}" \
    docker compose --profile e2e run --rm --no-deps -T e2e ./node_modules/.bin/playwright test "$@" || code=$?
  rm -rf "$fixtures"
  echo "결과표: ${out}/index.html (캡처는 같은 폴더)"
  return "$code"
}

quote_flow() {
  # 가상 도면 → 견적서 → 수주 → 제작 건 → 출하가 같은 번호로 이어진 건을 만든다(가상 환경만, 화면과 같은 API로).
  require_synthetic
  local password
  password="$(new_test_password)"
  trap deactivate_test_accounts EXIT
  ensure_test_accounts "$password"
  docker compose exec -T -e E2E_PASSWORD="$password" -e FLOW_LOGIN_ID="e2e_admin" backend \
    python -m simulator.quote_flow "$@"
}

agent_eval() {
  # Agent 2차 도구 평가(가상 환경만). 인자는 simulator.agent_eval_trace에 그대로 넘긴다.
  #   scripts/dev.sh agent-eval list                 문항·정답·판정 기준 출력(모델 호출 없음)
  #   scripts/dev.sh agent-eval run --real ...       실제 모델 호출(비용 발생, 상한 필수)
  require_synthetic
  trap deactivate_test_accounts EXIT
  ensure_test_accounts "$(new_test_password)"
  docker compose exec -T backend python -m simulator.agent_eval_trace "$@"
}

case "${1:-status}" in
  status) status ;;
  e2e) shift; e2e "$@" ;;
  quote-flow) shift; quote_flow "$@" ;;
  agent-eval) shift; agent_eval "$@" ;;
  backup) shift; backup "$@" ;;
  up) shift; up "$@" ;;
  admin)
    echo "[계정을 만들 환경] $(running_env)"
    docker compose exec backend python -m app.cli create-admin \
      --login-id "${2:?아이디가 필요합니다}" --display-name "${3:?표시 이름이 필요합니다}"
    ;;
  *) sed -n '2,10p' "$0"; exit 2 ;;
esac
