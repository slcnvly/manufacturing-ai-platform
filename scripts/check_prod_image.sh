#!/usr/bin/env bash
# 배포용 이미지 검사: 이 회사의 몫만 들어 있는지, 개발용 도구가 빠졌는지 본다.
#
#   scripts/check_prod_image.sh <회사> <api 이미지> <worker 이미지> <frontend 이미지>
#
# 검사하는 것(하나라도 어기면 종료 코드 1):
#   1) 이미지의 모든 층에서 다른 회사의 폴더(app/companies/<다른 회사>)가 없다
#      - 실행 파일 시스템뿐 아니라 층마다 들어 있는 파일 목록을 본다(지운 파일이 아래 층에 남지 않았는지).
#   2) 이미지 안의 파일 내용에 다른 회사의 코드·표시 이름이 없다(/app, 정적 파일)
#      - 예외: 이미 적용된 옛 migration 7개(LEGACY_MIGRATIONS). 옛 데이터 출처 등급 이름으로
#        회사 코드 문자열이 남아 있고 이력이라 고칠 수 없다. 통과로 치지 않고 [알림]으로 따로 적는다.
#   3) tests/, data_requests/ 가 없고 pytest·ruff·mypy가 설치돼 있지 않다
#   4) 이 회사의 프로필은 있고 root가 아닌 사용자로 실행한다
#   5) frontend 이미지에 원본 소스(src/, node_modules/)가 없고 정적 파일이 있다
# 다른 회사의 코드·이름은 회사 목록(scripts/company_names.txt)에서 읽는다.
set -euo pipefail
cd "$(dirname "$0")/.."

company="${1:?회사 이름}"
api="${2:?api 이미지}"
worker="${3:?worker 이미지}"
frontend="${4:?frontend 이미지}"
fail=0
# 회사 코드 문자열이 남아 있는 옛 migration(0003~0007, 0010, 0011). 더 늘리지 않는다.
LEGACY_MIGRATIONS="0003_v05_orders|0004_agent_questions|0005_baseline_form|0006_cad_files|0007_generated_bom_quote|0010_quote_documents|0011_company_data_kind"
bad() { echo "  [실패] $*" >&2; fail=1; }
ok() { echo "  [통과] $*"; }

# 다른 회사의 코드와 이름. 회사 브랜치에는 다른 회사의 폴더가 없으므로 회사 목록에서 읽는다
# (scripts/company_names.txt, 글자를 뒤집어 적혀 있다. 첫 칸이 회사 코드, 나머지가 이름).
others=()
names=()
known=0
while read -r line; do
  case "$line" in '' | '#'*) continue ;; esac
  # shellcheck disable=SC2046
  set -- $(echo "$line" | rev)
  # rev는 줄 전체를 뒤집으므로 칸 순서도 뒤집힌다: 마지막 칸이 회사 코드다
  code="${!#}"
  if [ "$code" = "$company" ]; then known=1; continue; fi
  others+=("$code")
  while [ "$#" -gt 1 ]; do names+=("$1"); shift; done
done <scripts/company_names.txt
[ "$known" -eq 1 ] || { echo "회사 목록(scripts/company_names.txt)에 없는 회사입니다: ${company}" >&2; exit 2; }
[ "${#others[@]}" -gt 0 ] || { echo "회사 목록에 다른 회사가 없어 견줄 것이 없습니다." >&2; exit 2; }

layer_files() {
  # 이미지의 모든 층에 들어 있는 파일 경로(지워진 파일의 원래 층 포함)
  local image="$1" work
  work="$(mktemp -d)"
  docker save "$image" | tar -x -C "$work"
  find "$work" -type f \( -name '*.tar' -o -path '*/blobs/sha256/*' \) -print0 |
    while IFS= read -r -d '' blob; do tar -tf "$blob" 2>/dev/null || true; done
  rm -rf "$work"
}

for image in "$api" "$worker"; do
  echo "== ${image}"
  listing="$(layer_files "$image")"
  for other in "${others[@]}"; do
    if echo "$listing" | grep -q "app/companies/${other}\(/\|$\)"; then
      bad "어느 층엔가 다른 회사 폴더가 있다: app/companies/${other}"
    else
      ok "모든 층에 다른 회사 폴더 없음(${#others[@]}개 회사 확인)"
    fi
    # 가상 데이터 생성기의 회사 폴더(simulator/<회사>/)도 다른 회사 것은 없어야 한다
    if echo "$listing" | grep -q "simulator/${other}\(/\|$\)"; then
      bad "어느 층엔가 다른 회사의 가상 데이터 생성기 폴더가 있다: simulator/${other}"
    else
      ok "모든 층에 다른 회사의 가상 데이터 생성기 폴더 없음"
    fi
  done
  for dir in tests data_requests; do
    if echo "$listing" | grep -q "^app/${dir}/"; then bad "/app/${dir} 가 있다"; else ok "/app/${dir} 없음"; fi
  done
  pattern="$(printf '%s\n' "${others[@]}" "${names[@]}" | paste -sd'|')"
  all_hits="$(docker run --rm --entrypoint sh "$image" -c "grep -rIlE '${pattern}' /app 2>/dev/null" || true)"
  # 알려진 예외: 이미 적용된 옛 migration(고칠 수 없는 이력)에 2026-11-21 이전의 데이터 출처 등급
  # 이름으로 회사 코드 문자열이 남아 있다. 그 파일들만, 이름을 적어 두고 따로 알린다.
  # 이 목록에 없는 파일에서 나오면 실패다(새 migration·앱 코드에는 회사 이름을 넣지 않는다).
  known="$(echo "$all_hits" | grep -E "^/app/alembic/versions/(${LEGACY_MIGRATIONS})\.py$" || true)"
  hits="$(echo "$all_hits" | grep -vE "^/app/alembic/versions/(${LEGACY_MIGRATIONS})\.py$" || true)"
  if [ -n "$hits" ]; then bad "파일 내용에 다른 회사의 코드·이름이 있다: $(echo "$hits" | head -5 | tr '\n' ' ')"; else ok "앱 코드와 새 migration에 다른 회사의 코드·이름 없음"; fi
  if [ -n "$known" ]; then
    echo "  [알림] 옛 migration $(echo "$known" | wc -l)개에 다른 회사의 코드 문자열이 남아 있다(옛 데이터 출처 등급 이름, 고칠 수 없는 이력)"
  fi
  docker run --rm --entrypoint sh "$image" -c "test -f /app/app/companies/${company}/profile.py" \
    && ok "이 회사 프로필 있음" || bad "이 회사 프로필이 없다"
  tools="$(docker run --rm --entrypoint sh "$image" -c 'for m in pytest ruff mypy; do python -c "import $m" 2>/dev/null && echo $m; done; true')"
  if [ -n "$tools" ]; then bad "개발 도구가 설치돼 있다: $(echo "$tools" | tr '\n' ' ')"; else ok "pytest·ruff·mypy 없음"; fi
  user="$(docker run --rm --entrypoint sh "$image" -c 'id -u')"
  if [ "$user" = "0" ]; then bad "root로 실행한다"; else ok "root가 아닌 사용자(uid ${user})"; fi
done

echo "== ${frontend}"
listing="$(layer_files "$frontend")"
if echo "$listing" | grep -qE '(^|/)node_modules/|(^|/)src/.*\.tsx$'; then bad "원본 소스나 node_modules가 있다"; else ok "원본 소스·node_modules 없음"; fi
docker run --rm --entrypoint sh "$frontend" -c 'test -f /usr/share/nginx/html/index.html && ls /usr/share/nginx/html/assets/*.js >/dev/null' \
  && ok "정적 파일 있음" || bad "정적 파일이 없다"
pattern="$(printf '%s\n' "$company" "${others[@]}" "${names[@]}" | paste -sd'|')"
hits="$(docker run --rm --entrypoint sh "$frontend" -c "grep -rIlE '${pattern}' /usr/share/nginx/html 2>/dev/null | head -5" || true)"
if [ -n "$hits" ]; then bad "정적 파일에 회사 코드·이름이 있다: $(echo "$hits" | tr '\n' ' ')"; else ok "정적 파일에 회사 코드·이름 없음(어느 회사 것도)"; fi
user="$(docker run --rm --entrypoint sh "$frontend" -c 'id -u')"
if [ "$user" = "0" ]; then bad "root로 실행한다"; else ok "root가 아닌 사용자(uid ${user})"; fi

if [ "$fail" -ne 0 ]; then echo "배포용 이미지 검사 실패" >&2; exit 1; fi
echo "배포용 이미지 검사 통과"
