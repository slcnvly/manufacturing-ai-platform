#!/usr/bin/env bash
# 로컬 개발 환경 켜기·전환·확인 (README "처음 켤 때").
#
#   scripts/dev.sh status                      지금 떠 있는 환경과 .env가 가리키는 환경
#   scripts/dev.sh up <회사> <synthetic|real>   그 환경으로 켜기(전환 포함)
#   scripts/dev.sh admin <아이디> <표시이름>     지금 떠 있는 환경에 관리자 만들기
#   scripts/dev.sh backup <회사> <종류>         그 환경의 DB만 켜서 pg_dump 백업(실제 환경을 켜기 전에)
#   scripts/dev.sh e2e [playwright 인자]        브라우저 자동 테스트(테스트 전용 스택, 결과는 ~/e2e-results/<회사>/날짜/)
#   scripts/dev.sh quote-flow [--count N]      가상 도면 → 견적서 → 수주 → 제작 건 → 출하 건 만들기(가상 환경만)
#   scripts/dev.sh estimate-history            확정한 가상 견적 몇 건 만들기 — 견적 작성 화면의 추천값용(가상 환경만)
#   scripts/dev.sh site-flow                   가상 현장 → 현장 도면 → 부재 목록 만들기 — 견적을 시작할 자료(가상 환경만)
#   scripts/dev.sh agent-eval list|run ...     Agent 2차 도구 평가(테스트 전용 스택, run은 OpenAI 비용 발생)
#   scripts/dev.sh doc-eval list|run ...       문서 검색 평가(테스트 전용 스택, run은 OpenAI 비용 발생)
#   scripts/dev.sh iot up|stop|status          설비 수집(가상 설비 → 수집기 → 브로커 → 수집 서비스, 가상 환경만)
#   scripts/dev.sh e2e-readonly                지금 떠 있는 환경에서 45개 화면을 열어만 보는 점검(실제 환경은 본인 계정)
#   scripts/dev.sh role-shots [폴더 이름]        지금 떠 있는 가상 환경에서 역할 계정마다 첫 화면을 열어 그림 남기기(읽기 전용)
#   scripts/dev.sh e2e-prod [playwright 인자]   배포용 이미지로 전체를 띄워 브라우저 자동 테스트(운영 설정 그대로)
#   scripts/dev.sh restore-check               백업·복원 연습: 가상 DB를 백업해 새 DB로 복원하고 행 수를 견준다
#   scripts/dev.sh deliverables                산출물 초안(추적표·기능대비표·테스트 결과서) 다시 만들기
#   scripts/dev.sh reset-synthetic <회사>       그 회사의 가상 DB를 백업한 뒤 새로 만들어 생성기로 다시 채우기
#
# 브랜치: 회사는 회사 브랜치에만 들어 있다(main은 공통 코드만, docs/branching.md). <회사>에는 지금
# 브랜치에 있는 회사(deploy/ 아래 폴더)만 쓸 수 있고, main에서는 백엔드 테스트·린트만 돌린다
# (docker compose run --rm --no-deps backend pytest — README "테스트, 린트, 타입 검사").
#
# 왜 필요한가: Compose는 ${COMPANY}·${DB_VOLUME} 같은 값을 "명령을 친 터미널의 환경변수 → .env" 순서로
# 읽는다. 다른 터미널에서 deploy/<회사>/<종류>.env를 읽고 켠 컨테이너를, 아무것도 읽지 않은 터미널에서
# `docker compose up -d`로 다시 켜면 .env 값으로 바뀐 것으로 보고 db·backend를 다시 만든다(다른 DB 볼륨이
# 붙는다). 이 스크립트는 항상 deploy 파일을 읽고 켜므로 터미널에 따라 결과가 달라지지 않는다.
set -euo pipefail
cd "$(dirname "$0")/.."

results_dir() {
  # 브라우저 점검 결과 폴더(저장소 밖). 회사마다 따로 둔다: ~/e2e-results/<회사>/<날짜>
  # $1 = 회사. 회사 값이 없으면 멈춘다(다른 회사 폴더에 섞어 넣지 않는다).
  local company="${1:?결과 폴더를 정할 회사 값이 없습니다}"
  echo "$HOME/e2e-results/${company}/$(date +%Y-%m-%d)"
}

branch_companies() {
  # 이 브랜치에 들어 있는 회사(deploy/ 아래 환경 값이 있는 폴더). 회사 브랜치에는 하나, main에는 없다.
  local dir
  for dir in deploy/*/; do
    [ -f "${dir}synthetic.env" ] && basename "$dir"
  done
  true
}

no_such_env() {
  # $1 = 찾은 환경 파일. 브랜치마다 들어 있는 회사가 다르므로 지금 브랜치에서 켤 수 있는 회사를 알려 준다.
  local here
  here="$(branch_companies | tr '\n' ' ')"
  echo "없는 환경입니다: $1" >&2
  if [ -n "$here" ]; then
    echo "  이 브랜치($(git branch --show-current 2>/dev/null))에서 켤 수 있는 회사: ${here}" >&2
  else
    echo "  이 브랜치($(git branch --show-current 2>/dev/null))에는 회사가 없습니다(공통 코드만)." >&2
    echo "  화면·브라우저 테스트는 회사 브랜치로 바꿔서 합니다: git switch <회사 브랜치> (docs/branching.md)" >&2
  fi
  exit 2
}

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
  [ -f "$file" ] || no_such_env "$file"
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
  [ -f "$file" ] || no_such_env "$file"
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
TEST_ACCOUNTS=("e2e_admin:admin:테스트 관리자" "e2e_est:estimator:테스트 견적" "e2e_prod:production:테스트 생산"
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
  # $1 = 비밀번호, $2 = 계정을 만들 서비스(기본 backend, 테스트 스택은 backend-e2e)
  local password="$1" service="${2:-backend}" entry login role name
  for entry in "${TEST_ACCOUNTS[@]}"; do
    IFS=: read -r login role name <<<"$entry"
    docker compose exec -T -e E2E_PASSWORD="$password" "$service" python -m app.cli ensure-test-user \
      --login-id "$login" --display-name "$name" --role "$role" >/dev/null
  done
}

# ---- 테스트 전용 스택(compose profile e2e): db-e2e(tmpfs) + backend-e2e + frontend-e2e.
# 개발용 DB를 건드리지 않는다. 띄울 때마다 DB가 비어 있고 생성기로 새로 채운다(고정 시드).
load_test_env() {
  # 지금 떠 있는 회사의 가상 환경 값(deploy 파일)으로 compose 변수를 맞춘다.
  require_synthetic
  local company
  company="$(running_env | tr ' ' '\n' | sed -n 's/^COMPANY=//p')"
  set -a
  # shellcheck disable=SC1090
  . "deploy/${company}/synthetic.env"
  set +a
}

company_spec() {
  # 이 회사의 브라우저 테스트 묶음(frontend/e2e/companies/<회사>/). 묶음은 회사 폴더에만 있다.
  [ -d "frontend/e2e/companies/${COMPANY}" ] || {
    echo "이 회사의 브라우저 테스트 묶음이 없습니다: frontend/e2e/companies/${COMPANY}/" >&2
    exit 2
  }
  echo "companies/${COMPANY}/*.spec.ts"
}

test_stack_down() {
  docker compose --profile e2e rm -sf e2e frontend-e2e backend-e2e db-e2e >/dev/null 2>&1 || true
}

test_stack_up() {
  # $1 = 테스트 계정 비밀번호. 스택을 새로 띄우고 가상 데이터를 채운다.
  local password="$1" ready=""
  test_stack_down
  echo "테스트 전용 스택을 띄웁니다(DB app_${COMPANY}_e2e, 실행할 때마다 새로 만듭니다)..."
  docker compose --profile e2e up -d --wait db-e2e >/dev/null 2>&1
  docker compose --profile e2e up -d backend-e2e frontend-e2e >/dev/null 2>&1
  for _ in $(seq 1 60); do
    if docker compose exec -T backend-e2e python -c \
      "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/auth/environment', timeout=2)" \
      >/dev/null 2>&1; then
      ready=1
      break
    fi
    sleep 2
  done
  if [ -z "$ready" ]; then
    echo "테스트용 backend가 뜨지 않았습니다. 마지막 로그:" >&2
    docker compose --profile e2e logs --tail 15 backend-e2e >&2
    return 1
  fi
  # 수주 → 입고 → 공정 → 검사 → 출하 → 클레임(가상 80건), 품목·거래처, 테스트 계정, 도면 → 견적 흐름
  docker compose exec -T backend-e2e python -m simulator.eto >/dev/null
  docker compose exec -T backend-e2e python -m simulator.orders seed-master >/dev/null
  ensure_test_accounts "$password" backend-e2e
  # 가상 도면 → 견적 흐름. 이 생성기가 없는 회사(종료 코드 3)는 건너뛴다.
  local flow_out flow_code=0
  flow_out="$(docker compose exec -T -e E2E_PASSWORD="$password" -e FLOW_LOGIN_ID="e2e_admin" backend-e2e \
    python -m simulator.quote_flow 2>/dev/null)" || flow_code=$?
  if [ "$flow_code" -ne 0 ] && [ "$flow_code" -ne 3 ]; then
    echo "가상 견적 흐름을 만들지 못했습니다(종료 코드 ${flow_code})." >&2
    return 1
  fi
  [ -z "$flow_out" ] || printf '%s\n' "$flow_out" | sed 's/^/  [가상 견적 흐름] /'
  # 가상 현장 → 현장 도면 → 부재 목록 초안. 현장 단위 견적 구조가 없는 회사(종료 코드 3)는 건너뛴다.
  local site_code=0
  docker compose exec -T -e E2E_PASSWORD="$password" -e FLOW_LOGIN_ID="e2e_admin" backend-e2e \
    python -m simulator.site_flow >/dev/null 2>&1 || site_code=$?
  if [ "$site_code" -ne 0 ] && [ "$site_code" -ne 3 ]; then
    echo "가상 현장 흐름을 만들지 못했습니다(종료 코드 ${site_code})." >&2
    return 1
  fi
  # 견적 ML분석 화면용 모델(가상 데이터로 학습, 고정 시드. 모델 파일은 커밋하지 않는다).
  # 이 생성기가 없는 회사(종료 코드 3)는 건너뛴다.
  local ml_code=0
  docker compose exec -T backend-e2e python -m simulator.qte_ml train >/dev/null 2>&1 || ml_code=$?
  if [ "$ml_code" -ne 0 ] && [ "$ml_code" -ne 3 ]; then
    echo "견적 ML분석용 모델을 만들지 못했습니다(종료 코드 ${ml_code})." >&2
    return 1
  fi
  for _ in $(seq 1 60); do
    if docker compose exec -T frontend-e2e node -e \
      "fetch('http://127.0.0.1:5173/').then(()=>process.exit(0)).catch(()=>process.exit(1))" \
      >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  echo "테스트용 frontend가 뜨지 않았습니다." >&2
  docker compose --profile e2e logs --tail 15 frontend-e2e >&2
  return 1
}

e2e() {
  # 브라우저 자동 테스트. 테스트 전용 스택에서 돈다(개발용 DB에는 아무것도 넣지 않는다).
  # 추가 인자는 playwright에 그대로 넘긴다(예: scripts/dev.sh e2e -g "출하관리").
  # KEEP_TEST_STACK=1 이면 끝난 뒤 스택을 내리지 않는다(실패 원인을 볼 때).
  load_test_env
  local run_id out fixtures password code=0 spec
  spec="$(company_spec)"
  run_id="$(date +%m%d%H%M%S)"
  out="$(results_dir "$COMPANY")/${run_id}"
  fixtures="backend/.synthetic/e2e/${run_id}"
  mkdir -p "$out"
  password="$(new_test_password)"
  # 브라우저 자동 테스트는 OpenAI를 부르지 않는다: 테스트 스택은 임베딩 모델이 비어 있어
  # (compose의 E2E_RAG_EMBEDDING_MODEL) 문서 등록 화면이 "색인 대기"로 남는 경로를 확인한다.
  if [ -z "${KEEP_TEST_STACK:-}" ]; then trap test_stack_down EXIT; fi
  test_stack_up "$password"
  docker compose exec -T backend-e2e python -m simulator.orders write-files \
    --out ".synthetic/e2e/${run_id}/a" --key-prefix "EA${run_id}-" >/dev/null
  docker compose exec -T backend-e2e python -m simulator.orders write-files \
    --out ".synthetic/e2e/${run_id}/b" --key-prefix "EB${run_id}-" >/dev/null
  # 가상 도면 파일(DXF·PDF): PDF 업로드 화면 확인에 쓴다. 이 생성기가 없는 회사(종료 코드 3)는 건너뛴다.
  local cad_code=0
  docker compose exec -T backend-e2e python -m simulator.cad write \
    --out ".synthetic/e2e/${run_id}/cad" >/dev/null 2>&1 || cad_code=$?
  if [ "$cad_code" -ne 0 ] && [ "$cad_code" -ne 3 ]; then
    echo "가상 도면 파일을 만들지 못했습니다(종료 코드 ${cad_code})." >&2
    return 1
  fi
  # 가상 현장 도면(현장 도면 올리기 화면 확인용). 이 생성기가 없는 회사(종료 코드 3)는 건너뛴다.
  local site_cad_code=0
  docker compose exec -T backend-e2e python -m simulator.site_cad write \
    --out ".synthetic/e2e/${run_id}/site" >/dev/null 2>&1 || site_cad_code=$?
  if [ "$site_cad_code" -ne 0 ] && [ "$site_cad_code" -ne 3 ]; then
    echo "가상 현장 도면을 만들지 못했습니다(종료 코드 ${site_cad_code})." >&2
    return 1
  fi
  # 가상 자료 요청 표(보낸 것·채운 것). 견적 1·2번의 도면으로 가상 견적 흐름의 첫 도면 이름을 적는다.
  # 이 생성기가 없는 회사(종료 코드 3)는 건너뛴다.
  local request_code=0
  docker compose exec -T backend-e2e python -m simulator.request_table \
    --out ".synthetic/e2e/${run_id}/request" \
    --drawing "VQD-$(TZ=Asia/Seoul date +%y)-0001_vessel.dxf" >/dev/null 2>&1 || request_code=$?
  if [ "$request_code" -ne 0 ] && [ "$request_code" -ne 3 ]; then
    echo "가상 자료 요청 표를 만들지 못했습니다(종료 코드 ${request_code})." >&2
    return 1
  fi
  E2E_PASSWORD="$password" E2E_RUN_ID="$run_id" E2E_OUT_DIR="$out" E2E_FIXTURES_DIR="./${fixtures}" \
    E2E_SPEC="$spec" \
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
  # 생성기가 화면과 같은 API를 부르려면 관리자 로그인이 필요하다. 그 계정 하나만 잠깐 켰다가 끈다.
  trap 'docker compose exec -T backend python -m app.cli deactivate-user --login-id e2e_admin >/dev/null 2>&1 || echo "e2e_admin 계정을 끄지 못했습니다(직접 꺼 주세요)." >&2' EXIT
  docker compose exec -T -e E2E_PASSWORD="$password" backend python -m app.cli ensure-test-user \
    --login-id e2e_admin --display-name "가상 데이터 생성용" --role admin >/dev/null
  docker compose exec -T -e E2E_PASSWORD="$password" -e FLOW_LOGIN_ID="e2e_admin" backend \
    python -m simulator.quote_flow "$@"
}

estimate_history() {
  # 확정한 가상 견적을 몇 건 만들어 견적 작성 화면의 추천값이 나오게 한다(가상 환경만, 화면과 같은 API로).
  # 견적을 시작할 자료(가상 도면 흐름)가 먼저 있어야 한다. 확정한 견적이 이미 있으면 아무것도 하지 않는다.
  require_synthetic
  local password
  password="$(new_test_password)"
  trap 'docker compose exec -T backend python -m app.cli deactivate-user --login-id e2e_admin >/dev/null 2>&1 || echo "e2e_admin 계정을 끄지 못했습니다(직접 꺼 주세요)." >&2' EXIT
  docker compose exec -T -e E2E_PASSWORD="$password" backend python -m app.cli ensure-test-user \
    --login-id e2e_admin --display-name "가상 데이터 생성용" --role admin >/dev/null
  docker compose exec -T -e E2E_PASSWORD="$password" -e FLOW_LOGIN_ID="e2e_admin" backend \
    python -m simulator.estimate_history
}

site_flow() {
  # 가상 현장 → 현장 도면 → 부재 목록(가상 환경만, 화면과 같은 API로). 견적 작성 화면에서 견적을 시작할
  # 자료가 된다. 현장 단위 견적 구조가 없는 회사에서는 아무것도 하지 않는다(종료 코드 3).
  # 같은 이름의 가상 현장이 이미 있으면 다시 만들지 않는다.
  require_synthetic
  local password code=0
  password="$(new_test_password)"
  trap 'docker compose exec -T backend python -m app.cli deactivate-user --login-id e2e_admin >/dev/null 2>&1 || echo "e2e_admin 계정을 끄지 못했습니다(직접 꺼 주세요)." >&2' EXIT
  docker compose exec -T backend python -m simulator.orders seed-master >/dev/null
  docker compose exec -T -e E2E_PASSWORD="$password" backend python -m app.cli ensure-test-user \
    --login-id e2e_admin --display-name "가상 데이터 생성용" --role admin >/dev/null
  docker compose exec -T -e E2E_PASSWORD="$password" -e FLOW_LOGIN_ID="e2e_admin" backend \
    python -m simulator.site_flow || code=$?
  if [ "$code" -eq 3 ]; then
    echo "이 회사에는 현장 단위 견적 구조가 없습니다. 아무것도 하지 않았습니다."
    return 0
  fi
  return "$code"
}

agent_eval() {
  # Agent 2차 도구 평가. 테스트 전용 스택에서 돈다(개발용 DB에 질문 기록을 남기지 않는다).
  # 인자는 simulator.agent_eval_trace에 그대로 넘긴다.
  #   scripts/dev.sh agent-eval list                 문항·정답·판정 기준 출력(모델 호출 없음)
  #   scripts/dev.sh agent-eval run --real ...       실제 모델 호출(비용 발생, 상한 필수)
  load_test_env
  if [ -z "${KEEP_TEST_STACK:-}" ]; then trap test_stack_down EXIT; fi
  test_stack_up "$(new_test_password)"
  docker compose exec -T backend-e2e python -m simulator.agent_eval_trace "$@"
}

e2e_readonly() {
  # 읽기 전용 화면 점검: 지금 떠 있는 환경(가상·실제 모두)에서 45개 화면을 열어만 본다.
  # 자료를 만들지 않고, 조회가 아닌 요청은 브라우저에서 막는다(보내려 하면 실패로 센다).
  #   가상 환경: 테스트 관리자 계정(e2e_admin)을 잠깐 켰다가 끈다.
  #   실제 환경: 테스트 계정을 만들지 않는다. 본인의 계정 아이디와 비밀번호를 물어본다
  #             (비밀번호는 화면에 보이지 않고, 파일·로그에 남기지 않는다).
  local env_now kind company run_id out login password code=0 started_iot=0
  env_now="$(running_env)"
  kind="$(echo "$env_now" | tr ' ' '\n' | sed -n 's/^DATA_KIND=//p')"
  [ -n "$kind" ] || { echo "떠 있는 backend가 없습니다. scripts/dev.sh up <회사> <종류> 먼저." >&2; exit 2; }
  company="$(echo "$env_now" | tr ' ' '\n' | sed -n 's/^COMPANY=//p')"
  run_id="$(date +%m%d%H%M%S)"
  out="$(results_dir "$company")/readonly-${kind}-${run_id}"
  mkdir -p "$out"
  if [ "$kind" = "synthetic" ]; then
    login="e2e_admin"
    password="$(new_test_password)"
    # 이 회사의 가상 환경 값에 E2E_READONLY_NEEDS_IOT=1 이 있으면 설비 수집을 스스로 켠다(가상 환경에서만).
    # 이미 켜져 있으면 건드리지 않고, 여기서 켠 것만 끝날 때 멈춘다.
    if grep -qx 'E2E_READONLY_NEEDS_IOT=1' "deploy/${company}/synthetic.env" 2>/dev/null; then
      if ! docker compose --profile iot ps --status running --services 2>/dev/null | grep -qx 'iot-ingest'; then
        echo "설비 수집을 켭니다(점검이 끝나면 멈춥니다)."
        (iot up) >/dev/null 2>&1 || { echo "설비 수집을 켜지 못했습니다." >&2; exit 2; }
        started_iot=1
        # 수집이 쌓이기 시작할 때까지 잠깐 기다린다(화면의 "수신 끊김" 판단이 풀리는 시간)
        sleep 20
      fi
    fi
    # shellcheck disable=SC2064
    trap "docker compose exec -T backend python -m app.cli deactivate-user --login-id e2e_admin >/dev/null 2>&1 || echo 'e2e_admin 계정을 끄지 못했습니다(직접 꺼 주세요).' >&2; [ $started_iot -eq 1 ] && (iot stop) >/dev/null 2>&1; true" EXIT
    docker compose exec -T -e E2E_PASSWORD="$password" backend python -m app.cli ensure-test-user \
      --login-id e2e_admin --display-name "읽기 전용 점검용" --role admin >/dev/null
  else
    echo "실제 데이터 환경입니다. 화면을 열어만 봅니다(조회가 아닌 요청은 막습니다)."
    read -r -p "로그인 아이디: " login
    read -r -s -p "비밀번호: " password
    echo
  fi
  E2E_LOGIN_ID="$login" E2E_PASSWORD="$password" E2E_EXPECT_KIND="$kind" E2E_OUT_DIR="$out" \
    docker compose --profile e2e-readonly run --rm --no-deps -T e2e-readonly \
    ./node_modules/.bin/playwright test -c playwright.readonly.config.ts "$@" || code=$?
  echo "결과표: ${out}/index.html (캡처는 같은 폴더)"
  return "$code"
}

deactivate_test_accounts() {
  local entry login
  for entry in "${TEST_ACCOUNTS[@]}"; do
    login="${entry%%:*}"
    docker compose exec -T backend python -m app.cli deactivate-user --login-id "$login" >/dev/null 2>&1 ||
      echo "${login} 계정을 끄지 못했습니다(직접 꺼 주세요)." >&2
  done
}

role_shots() {
  # 역할별 첫 화면 점검(읽기 전용): 지금 떠 있는 가상 환경에서 역할 계정마다 첫 화면을 열어 그림을 남긴다.
  # 자료를 만들지 않는다. 테스트 계정(역할마다 하나)을 잠깐 켰다가 끈다(계정은 CLI로 만들어 감사 로그에 남는다).
  #   $1 = 결과 폴더 이름(기본 role-home-<실행 번호>). 결과는 ~/e2e-results/<회사>/<폴더 이름>/home-<역할>.png
  require_synthetic
  local company run_id out password accounts="" entry login role name code=0
  company="$(running_env | tr ' ' '\n' | sed -n 's/^COMPANY=//p')"
  run_id="$(date +%m%d%H%M%S)"
  out="$HOME/e2e-results/${company:?회사 값이 없습니다}/${1:-role-home-${run_id}}"
  mkdir -p "$out"
  password="$(new_test_password)"
  trap deactivate_test_accounts EXIT
  ensure_test_accounts "$password"
  for entry in "${TEST_ACCOUNTS[@]}"; do
    IFS=: read -r login role name <<<"$entry"
    accounts="${accounts}${accounts:+,}${login}:${role}"
  done
  E2E_LOGIN_ID="e2e_admin" E2E_PASSWORD="$password" E2E_EXPECT_KIND="synthetic" E2E_OUT_DIR="$out" \
    E2E_ROLE_ACCOUNTS="$accounts" \
    docker compose --profile e2e-readonly run --rm --no-deps -T e2e-readonly \
    ./node_modules/.bin/playwright test -c playwright.readonly.config.ts roles.spec.ts || code=$?
  echo "역할별 첫 화면 그림: ${out}/home-<역할>.png"
  return "$code"
}

prod_compose() {
  docker compose -p mes-prod-e2e -f docker-compose.prod.yml -f docker-compose.prod-e2e.yml "$@"
}

e2e_prod() {
  # 배포용 이미지(정적 파일 + nginx, 개발 의존성 없는 backend, 이 회사의 몫만)로 전체를 띄워
  # 브라우저 자동 테스트를 돌린다. 운영 설정(HTTPS 쿠키, https 허용 출처, API 문서 꺼짐)은 실제 배포와 같다.
  # DB는 메모리에 두고 가상 데이터를 새로 채운다. 개발용 DB·개발용 스택은 건드리지 않는다.
  # 추가 인자는 playwright에 그대로 넘긴다. KEEP_TEST_STACK=1 이면 끝난 뒤 내리지 않는다.
  load_test_env
  local run_id out fixtures password code=0 tag ready="" spec
  spec="$(company_spec)"
  run_id="$(date +%m%d%H%M%S)"
  out="$(results_dir "$COMPANY")/prod-${run_id}"
  fixtures="$(mktemp -d)"
  mkdir -p "$out"
  password="$(new_test_password)"
  echo "배포용 이미지를 만듭니다(가상 데이터 생성기 포함)..."
  tag="$(scripts/build_prod_images.sh "$COMPANY" mes-e2e --with-simulator | sed -n 's/^IMAGE_TAG=//p')"
  [ -n "$tag" ] || { echo "배포용 이미지를 만들지 못했습니다(검사 실패 포함)." >&2; return 1; }
  # 배포 값(이 실행에서만 쓴다). DB 비밀번호는 매번 새로 만든다. 임베딩 모델은 비워 OpenAI를 부르지 않는다
  export COMPOSE_PROJECT=mes-prod-e2e IMAGE_PREFIX=mes-e2e IMAGE_TAG="$tag" DATA_KIND=synthetic
  export POSTGRES_USER=app POSTGRES_DB="app_${COMPANY}_prod_e2e"
  POSTGRES_PASSWORD="$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)"
  export POSTGRES_PASSWORD
  export SITE_ADDRESS=mes.test TLS_MODE=internal ALLOWED_ORIGINS=https://mes.test TRUSTED_PROXY_HOPS=2
  export HTTP_PORT=127.0.0.1:18080 HTTPS_PORT=127.0.0.1:18443 RAG_EMBEDDING_MODEL="" CAD_VISION_ENABLED=false
  if [ -z "${KEEP_TEST_STACK:-}" ]; then
    trap 'prod_compose --profile e2e down --remove-orphans >/dev/null 2>&1 || true' EXIT
  fi
  prod_compose --profile e2e down --remove-orphans >/dev/null 2>&1 || true
  echo "배포용 이미지로 스택을 띄웁니다(운영 설정 검사 → migration → 서버)..."
  prod_compose up -d --wait db backend >/dev/null 2>&1 || {
    echo "backend가 뜨지 않았습니다. 마지막 로그:" >&2
    prod_compose logs --tail 20 backend >&2
    return 1
  }
  prod_compose up -d cad-worker scheduler frontend proxy >/dev/null 2>&1
  prod_compose exec -T backend python -m simulator.eto >/dev/null
  prod_compose exec -T backend python -m simulator.orders seed-master >/dev/null
  local entry login role name
  for entry in "${TEST_ACCOUNTS[@]}"; do
    IFS=: read -r login role name <<<"$entry"
    prod_compose exec -T -e E2E_PASSWORD="$password" backend python -m app.cli ensure-test-user \
      --login-id "$login" --display-name "$name" --role "$role" >/dev/null
  done
  # 가상 도면 → 견적 흐름은 화면과 같은 API를 부른다. 세션 쿠키가 HTTPS 전용이므로 앞단을 거친다
  for _ in $(seq 1 60); do
    if prod_compose exec -T proxy wget -q --no-check-certificate -O /dev/null https://mes.test/ 2>/dev/null; then
      ready=1
      break
    fi
    sleep 2
  done
  [ -n "$ready" ] || { echo "앞단 프록시가 뜨지 않았습니다." >&2; prod_compose logs --tail 15 proxy frontend >&2; return 1; }
  E2E_PASSWORD="$password" prod_compose --profile seed run --rm --no-deps -T seed \
    python -m simulator.quote_flow | sed 's/^/  [가상 견적 흐름] /'
  prod_compose exec -T backend python -m simulator.qte_ml train >/dev/null
  # 업로드 화면에 쓸 가상 파일(수주 엑셀, 도면)을 이미지 안에서 만들어 꺼낸다
  prod_compose exec -T backend python -m simulator.orders write-files \
    --out "/tmp/fixtures/a" --key-prefix "EA${run_id}-" >/dev/null
  prod_compose exec -T backend python -m simulator.orders write-files \
    --out "/tmp/fixtures/b" --key-prefix "EB${run_id}-" >/dev/null
  prod_compose exec -T backend python -m simulator.cad write --out "/tmp/fixtures/cad" >/dev/null
  prod_compose exec -T backend python -m simulator.request_table --out "/tmp/fixtures/request" \
    --drawing "VQD-$(TZ=Asia/Seoul date +%y)-0001_vessel.dxf" >/dev/null
  prod_compose cp backend:/tmp/fixtures/. "$fixtures" >/dev/null
  E2E_PASSWORD="$password" E2E_RUN_ID="$run_id" E2E_OUT_DIR="$out" E2E_FIXTURES_DIR="$fixtures" \
    E2E_SPEC="$spec" \
    prod_compose --profile e2e run --rm --no-deps -T e2e ./node_modules/.bin/playwright test "$@" || code=$?
  rm -rf "$fixtures"
  echo "결과표: ${out}/index.html (캡처는 같은 폴더, 배포용 이미지 꼬리표 ${tag})"
  return "$code"
}

restore_check() {
  # 백업·복원 연습(가상 환경만): 배포용 백업 스크립트(deploy/prod/backup.sh)로 지금 가상 DB를 백업하고,
  # 그 파일을 테스트용 DB 서버(메모리, db-test)의 새 DB로 복원해 표마다 행 수를 원본과 견준다.
  # 개발용 DB는 읽기만 한다. 연습용 DB는 끝나면 지운다(메모리 위의 연습용 DB뿐이다).
  require_synthetic
  load_test_env
  local work dump scratch source_counts restored_counts
  work="$(mktemp -d)"
  chmod 777 "$work"
  scratch="restore_check_$(date +%H%M%S)"
  docker compose up -d --wait db-test >/dev/null 2>&1
  # 접속 값은 db 서비스의 환경변수(POSTGRES_*)를 그대로 쓴다(셸이나 출력에 드러내지 않는다)
  docker compose run --rm --no-deps -T --user 0 --entrypoint sh \
    -v "$PWD/deploy/prod/backup.sh:/backup.sh:ro" -v "$work:/backups" db -c \
    'PGHOST=db PGUSER="$POSTGRES_USER" PGPASSWORD="$POSTGRES_PASSWORD" PGDATABASE="$POSTGRES_DB" sh /backup.sh once
     chown -R '"$(id -u):$(id -g)"' /backups'
  dump="$(find "$work" -name '*.dump' | head -1)"
  [ -n "$dump" ] || { echo "백업 파일이 만들어지지 않았습니다." >&2; return 1; }
  scripts/restore_db.sh "$dump" manufacturing-ai-platform-db-test-1 "$scratch"
  local count_sql="SELECT string_agg(t || '=' || n, ' ' ORDER BY t) FROM (SELECT table_name t, (xpath('/row/c/text()', query_to_xml('SELECT count(*) c FROM public.' || quote_ident(table_name), false, true, '')))[1]::text n FROM information_schema.tables WHERE table_schema = 'public') s"
  source_counts="$(docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -c "$1"' sh "$count_sql")"
  restored_counts="$(docker compose exec -T db-test sh -c 'psql -U "$POSTGRES_USER" -d "$1" -At -c "$2"' sh "$scratch" "$count_sql")"
  docker compose exec -T db-test sh -c 'psql -U "$POSTGRES_USER" -d postgres -q -c "DROP DATABASE \"$1\""' sh "$scratch"
  rm -rf "$work"
  if [ "$source_counts" = "$restored_counts" ] && [ -n "$source_counts" ]; then
    echo "복원 연습 통과: 표 $(echo "$source_counts" | wc -w)개의 행 수가 원본과 모두 같습니다(합계 $(echo "$source_counts" | tr ' ' '\n' | cut -d= -f2 | paste -sd+ | bc)행)."
  else
    echo "복원 연습 실패: 행 수가 다릅니다." >&2
    diff <(echo "$source_counts" | tr ' ' '\n') <(echo "$restored_counts" | tr ' ' '\n') | head -10 >&2
    return 1
  fi
}

deliverables() {
  # 산출물 초안(요구사항 추적표, 기능대비표, 테스트 결과서)을 다시 만든다(docs/<회사>/deliverables/).
  # 1) 백엔드 테스트를 돌려 결과 파일(JUnit XML)을 만든다. 2) 가장 최근의 브라우저 자동 테스트 결과
  # 폴더(쓰기 포함 묶음, 읽기 전용 점검, 배포용 이미지 묶음, 실제 환경 읽기 전용 점검)를 찾는다. 3) 표를 만든다.
  # 브라우저 자동 테스트는 여기서 돌리지 않는다(먼저 scripts/dev.sh e2e 등을 돌려 둔다).
  require_synthetic
  local company latest args=() dir
  company="$(running_env | tr ' ' '\n' | sed -n 's/^COMPANY=//p')"
  docker compose exec -T backend sh -c \
    'mkdir -p .test-results && pytest -q --junitxml=.test-results/pytest.xml 2>&1 | tail -1'
  # readonly-real-*: 실제 환경에서 사용자가 돌린 읽기 전용 점검. 결과표의 화면 이름·결과만 옮긴다(캡처는 옮기지 않는다)
  for pattern in '[0-9]*' 'readonly-synthetic-*' 'prod-*' 'readonly-real-*'; do
    latest="$(find "$HOME/e2e-results/${company}" -mindepth 2 -maxdepth 2 -type d -name "$pattern" 2>/dev/null | sort | tail -1)"
    if [ -n "$latest" ] && [ -f "$latest/results.json" ]; then args+=(--e2e "$latest"); fi
  done
  # 결과 폴더는 저장소 밖에 있어 읽기 전용으로 붙인다. 문서는 호스트 사용자 소유로 쓴다
  local mounts=()
  for dir in "${args[@]}"; do
    case "$dir" in /*) mounts+=(-v "$dir:$dir:ro") ;; esac
  done
  docker compose run --rm --no-deps -T --user "$(id -u):$(id -g)" \
    -v "$PWD:/repo" "${mounts[@]}" backend \
    python /repo/scripts/build_deliverables.py --company "$company" \
    --junit /repo/backend/.test-results/pytest.xml "${args[@]}"
}

iot() {
  # 설비 수집(compose profile iot): 지금 떠 있는 가상 환경의 회사 값으로 가상 설비 → 수집기 → 브로커 →
  # 수집 서비스를 켜거나 멈춘다. 브로커 계정·주제 권한·보관함은 회사 × 데이터 종류별 볼륨에 따로 생긴다.
  #   scripts/dev.sh iot up | stop | status
  load_test_env
  case "${1:-}" in
    up) docker compose --profile iot up -d iot-init mqtt plc-sim edge-collector iot-ingest ;;
    stop) docker compose --profile iot stop plc-sim edge-collector iot-ingest mqtt ;;
    status) docker compose --profile iot ps --format '{{.Service}} {{.Status}}' ;;
    *) echo "사용법: scripts/dev.sh iot up|stop|status" >&2; exit 2 ;;
  esac
}

doc_eval() {
  # 문서 검색 평가. 테스트 전용 스택에서 돈다. 인자는 simulator.agent_eval_docs에 그대로 넘긴다.
  #   scripts/dev.sh doc-eval list                   문항·정답·판정 기준 출력(모델 호출 없음)
  #   scripts/dev.sh doc-eval run --real ...         가상 문서 색인 + 실제 모델 호출(비용 발생, 상한 필수)
  load_test_env
  # 테스트 스택은 기본으로 임베딩 모델이 비어 있다. 이 평가에서만 켠다.
  export E2E_RAG_EMBEDDING_MODEL="${RAG_EMBEDDING_MODEL:-text-embedding-3-small}"
  if [ -z "${KEEP_TEST_STACK:-}" ]; then trap test_stack_down EXIT; fi
  test_stack_up "$(new_test_password)"
  docker compose exec -T backend-e2e python -m simulator.agent_eval_docs "$@"
}

reset_synthetic() {
  # 가상 DB를 새로 만든다: 백업 → DB 지우고 다시 만들기 → 기동(migration·표식) → 생성기로 채우기.
  # 가상 환경에만 쓴다(실제 데이터 DB는 대상이 아니다). 볼륨은 지우지 않는다(down -v를 쓰지 않는다).
  # 사용자 계정도 함께 사라지므로 끝난 뒤 scripts/dev.sh admin 으로 관리자를 다시 만든다.
  local company="${1:?회사 이름이 필요합니다(deploy/ 아래 폴더 이름)}"
  [ -f "deploy/${company}/synthetic.env" ] || no_such_env "deploy/${company}/synthetic.env"
  echo "${company}의 가상 DB를 백업한 뒤 지우고 새로 만듭니다(사용자 계정 포함, 가상 데이터만 다시 채웁니다)."
  read -r -p "계속하려면 yes 를 입력: " answer
  [ "$answer" = "yes" ] || { echo "중단했습니다."; exit 1; }
  backup "$company" synthetic
  # backup이 deploy 값을 읽어 두었다(POSTGRES_DB = 이 회사의 가상 DB). backend는 내려가 있다.
  case "$POSTGRES_DB" in
    *synthetic*) ;;
    *) echo "가상 DB가 아닙니다: $POSTGRES_DB" >&2; exit 2 ;;
  esac
  docker compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d postgres -v ON_ERROR_STOP=1 -q \
    -c "DROP DATABASE \"$POSTGRES_DB\" WITH (FORCE)" \
    -c "CREATE DATABASE \"$POSTGRES_DB\" OWNER \"$POSTGRES_USER\""'
  up "$company" synthetic
  echo "가상 데이터를 채웁니다..."
  docker compose exec -T backend python -m simulator.eto
  docker compose exec -T backend python -m simulator.orders seed-master >/dev/null
  quote_flow
  echo "끝났습니다. 관리자 계정을 만드세요: scripts/dev.sh admin <아이디> <표시이름>"
}

case "${1:-status}" in
  status) status ;;
  reset-synthetic) shift; reset_synthetic "$@" ;;
  e2e) shift; e2e "$@" ;;
  quote-flow) shift; quote_flow "$@" ;;
  estimate-history) estimate_history ;;
  site-flow) site_flow ;;
  agent-eval) shift; agent_eval "$@" ;;
  doc-eval) shift; doc_eval "$@" ;;
  iot) shift; iot "$@" ;;
  e2e-readonly) shift; e2e_readonly "$@" ;;
  role-shots) shift; role_shots "$@" ;;
  e2e-prod) shift; e2e_prod "$@" ;;
  restore-check) restore_check ;;
  deliverables) deliverables ;;
  backup) shift; backup "$@" ;;
  up) shift; up "$@" ;;
  admin)
    echo "[계정을 만들 환경] $(running_env)"
    docker compose exec backend python -m app.cli create-admin \
      --login-id "${2:?아이디가 필요합니다}" --display-name "${3:?표시 이름이 필요합니다}"
    ;;
  *) sed -n '2,16p' "$0"; exit 2 ;;
esac
