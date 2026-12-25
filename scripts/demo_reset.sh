#!/usr/bin/env bash
# 시연 자료 다시 넣기: 백업한 뒤 업무 자료를 비우고 오늘 날짜 기준으로 다시 채운다(ADM-04).
#
#   demo_reset.sh <회사>          내 컴퓨터의 개발 환경이나 시연 서버에서 똑같이 쓴다
#
# - 지금 이 컴퓨터에 떠 있는 그 회사의 backend·db 컨테이너를 찾아서 한다. 가상 자료 환경이 아니면
#   거부한다(설정, DB 표식, 행의 출처를 모두 본다).
# - 회사 이름을 한 번 더 직접 입력해야 시작한다.
# - 로그인 계정과 비밀번호, 감사 기록, 기준정보는 그대로 둔다. 설비 상태 전용 DB는 건드리지 않는다.
# - 백업은 ~/backups/<회사>/에 남는다. 채우다가 실패하면 그 백업으로 저절로 되돌린다.
# - 자료를 넣는 동안만 점검용 계정(e2e_admin)을 켜고 끝나면 끈다. 비밀번호는 출력하지 않는다.
set -euo pipefail

company="${1:-}"
if [ -z "$company" ] || [ $# -ne 1 ]; then
  echo "쓰는 법: $0 <회사>" >&2
  exit 2
fi

find_container() {
  # $1 = compose 서비스 이름. backend가 이 회사 것인 compose 묶음에서 찾는다.
  docker ps -q --filter "label=com.docker.compose.project=${project}" \
    --filter "label=com.docker.compose.service=$1" | head -n 1
}
env_of() { docker inspect "$1" --format '{{range .Config.Env}}{{println .}}{{end}}' | sed -n "s/^$2=//p"; }

project="" backend="" found=0
for id in $(docker ps -q --filter "label=com.docker.compose.service=backend"); do
  if [ "$(env_of "$id" COMPANY)" = "$company" ]; then
    backend="$id"
    project="$(docker inspect "$id" --format '{{index .Config.Labels "com.docker.compose.project"}}')"
    found=$((found + 1))
  fi
done
if [ "$found" -ne 1 ]; then
  echo "이 컴퓨터에 떠 있는 '${company}' 환경이 하나가 아닙니다(${found}개). 실행하지 않습니다." >&2
  exit 2
fi
if [ "$(env_of "$backend" DATA_KIND)" != "synthetic" ]; then
  echo "실제 자료 환경입니다. 실행하지 않습니다." >&2
  exit 2
fi
db="$(find_container db)"
[ -n "$db" ] || { echo "DB 컨테이너가 없습니다. 실행하지 않습니다." >&2; exit 2; }

# 도면 처리기가 떠 있으면 도면은 처리기가 읽는다(한글 글꼴이 처리기에만 있다)
CAD_WORKER_RUNNING=0
if [ -n "$(find_container cad-worker)" ]; then CAD_WORKER_RUNNING=1; fi
export CAD_WORKER_RUNNING

reset_py() { docker exec -e E2E_PASSWORD -e FLOW_LOGIN_ID -e CAD_WORKER_RUNNING "$backend" python -m simulator.demo_reset "$@" --company "$company"; }

reset_py preview
echo
read -r -p "계속하려면 회사 이름(${company})을 그대로 입력하세요: " answer || answer=""
[ "$answer" = "$company" ] || { echo "이름이 다릅니다. 아무것도 바꾸지 않았습니다."; exit 1; }

# 1. 백업(이 회사의 업무 DB만)
folder="$HOME/backups/${company}"
mkdir -p "$folder"
chmod 700 "$folder"
backup="${folder}/$(docker exec "$db" sh -c 'printf %s "$POSTGRES_DB"')_$(date +%Y%m%d_%H%M%S)_before-demo.dump"
(umask 077 && docker exec "$db" sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' >"${backup}.partial")
tables="$(docker exec -i "$db" pg_restore -l <"${backup}.partial" | grep -c 'TABLE DATA' || true)"
if [ "${tables:-0}" -eq 0 ]; then
  rm -f "${backup}.partial"
  echo "백업을 만들지 못했습니다. 아무것도 바꾸지 않았습니다." >&2
  exit 1
fi
mv "${backup}.partial" "$backup"
echo "백업: ${backup} (표 ${tables}개)"

# 2. 점검용 계정을 잠깐 켜고 비우고 채운다
before="$(reset_py accounts)"
E2E_PASSWORD="$(head -c 24 /dev/urandom | base64 | tr -d '/+=\n')Aa1!"
FLOW_LOGIN_ID="e2e_admin"
export E2E_PASSWORD FLOW_LOGIN_ID
close_account() {
  docker exec "$backend" python -m app.cli deactivate-user --login-id e2e_admin >/dev/null 2>&1 ||
    echo "점검용 계정을 끄지 못했습니다. 사용자 관리에서 꺼 주세요." >&2
}
trap close_account EXIT
docker exec -e E2E_PASSWORD "$backend" python -m app.cli ensure-test-user \
  --login-id e2e_admin --display-name "자료 준비용" --role admin >/dev/null

echo "자료를 다시 넣습니다(1~3분)..."
code=0
reset_py fill || code=$?
if [ "$code" -ne 0 ]; then
  echo "끝까지 넣지 못했습니다. 백업으로 되돌립니다..." >&2
  if docker exec -i "$db" sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --single-transaction' <"$backup"; then
    # 계정도 시작하기 전 상태로 돌아갔다(점검용 계정을 다시 끌 것이 없다)
    trap - EXIT
    echo "되돌렸습니다. 자료는 시작하기 전과 같습니다." >&2
  else
    echo "되돌리지 못했습니다. 백업 파일로 직접 되돌려야 합니다: ${backup}" >&2
  fi
  exit 1
fi

# 3. 계정이 그대로인지 확인
after="$(reset_py accounts)"
if [ "$before" != "$after" ]; then
  echo "로그인 계정이 바뀌었습니다. 확인하세요(전: ${before}, 후: ${after})." >&2
  exit 1
fi
echo "로그인 계정은 그대로입니다(${after%% *} $(echo "$after" | cut -d' ' -f2))."
echo "끝났습니다."
