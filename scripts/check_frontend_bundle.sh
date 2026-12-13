#!/usr/bin/env bash
# 프런트 정적 파일(빌드 결과)에 다른 회사의 코드·이름이 없는지 본다.
#
#   scripts/check_frontend_bundle.sh <정적 파일 폴더>      예) scripts/check_frontend_bundle.sh frontend/dist
#
# - 이 브랜치의 회사는 .env.example의 COMPANY에서 읽는다(scripts/company_scope.sh). 그 회사의 코드는
#   들어 있어도 된다(회사 전용 화면 폴더 frontend/src/companies/<회사>/ 의 경로가 묶음 파일에 남는다).
# - 다른 회사의 코드나 이름이 한 번이라도 나오면 실패다(종료 코드 1). 공통 브랜치(main)에서는 모든 회사가
#   "다른 회사"다.
# - 회사 설정을 읽지 못하거나 폴더가 비어 있으면 통과로 치지 않는다(종료 코드 2).
# 부르는 곳: CI의 frontend 작업(빌드 뒤), scripts/check_prod_image.sh(이미지에서 꺼낸 정적 파일).
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=scripts/company_scope.sh
. "${root}/scripts/company_scope.sh"

dir="${1:?정적 파일 폴더가 필요합니다(예: frontend/dist)}"
if [ ! -d "$dir" ]; then
  echo "정적 파일 폴더가 없습니다: ${dir}" >&2
  exit 2
fi
if ! find "$dir" -type f -name '*.js' | grep -q .; then
  echo "정적 파일 폴더에 묶음 파일(.js)이 없습니다: ${dir} (빌드가 됐는지 확인)" >&2
  exit 2
fi

load_company_scope "$root" || exit 2

pattern="$(printf '%s\n' "${other_codes[@]}" "${other_names[@]}" | paste -sd'|')"
if [ -z "$pattern" ]; then
  echo "견줄 이름이 없습니다." >&2
  exit 2
fi

if [ "$branch_kind" = "company" ]; then label="회사 브랜치 ${branch_company}"; else label="공통 브랜치"; fi
status=0
hits="$(grep -rIlE "$pattern" "$dir")" || status=$?
if [ "$status" -gt 1 ]; then
  echo "정적 파일을 읽다가 오류가 났습니다(grep 종료 코드 ${status})." >&2
  exit 2
fi
if [ -n "$hits" ]; then
  echo "  [실패] 정적 파일에 다른 회사의 코드·이름이 있다 — ${label}" >&2
  while IFS= read -r file; do
    words="$(grep -oIE "$pattern" "$file" | sort | uniq -c | awk '{printf "%s(%s번) ", $2, $1}')"
    echo "    ${file#"$dir"/}: ${words}" >&2
  done <<<"$hits"
  exit 1
fi
echo "  [통과] 정적 파일에 다른 회사의 코드·이름 없음 — ${label}: 견준 다른 회사 ${#other_codes[@]}개"
