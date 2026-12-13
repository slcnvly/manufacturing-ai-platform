# 이 브랜치의 회사와 "들어 있으면 안 되는 회사"의 코드·이름을 읽는다(다른 스크립트가 source로 읽는다).
#
#   source scripts/company_scope.sh
#   load_company_scope <저장소 루트> || exit 2
#
# 읽는 곳(scripts/check_branch_scope.py와 같은 규칙):
#   - 이 브랜치의 회사: <루트>/.env.example의 COMPANY 값. 이 파일에 회사 이름을 적지 않는다.
#   - 회사 목록: <루트>/scripts/company_names.txt(글자를 뒤집어 적혀 있다. 첫 칸이 회사 코드, 나머지가 이름).
# 정하는 값:
#   - branch_company : .env.example의 COMPANY 값
#   - branch_kind    : company(회사 목록에 있는 코드) / common(테스트 전용 회사 = 공통 브랜치)
#   - other_codes[]  : 들어 있으면 안 되는 회사 코드. 회사 브랜치는 자기 회사를 뺀 나머지, 공통 브랜치는 전부
#   - other_names[]  : 그 회사들을 가리키는 이름
# 읽지 못하면(파일 없음, COMPANY 없음·빈 값, 어느 쪽에도 없는 회사, 견줄 회사 없음) 까닭을 적고 2를 돌려준다.
# 그때는 통과로 치면 안 된다(부르는 쪽이 실패로 끝낸다).

load_company_scope() {
  local root="$1" names_file line code known=0 word
  local all_codes=() all_names=()
  branch_company=""
  branch_kind=""
  other_codes=()
  other_names=()
  names_file="${root}/scripts/company_names.txt"

  if [ ! -f "${root}/.env.example" ]; then
    echo "회사 설정을 읽지 못했습니다: ${root}/.env.example 이 없습니다." >&2
    return 2
  fi
  branch_company="$(sed -n 's/^COMPANY=//p' "${root}/.env.example" | head -n 1 | tr -d '[:space:]')"
  if [ -z "$branch_company" ]; then
    echo "회사 설정을 읽지 못했습니다: .env.example에 COMPANY 값이 없습니다." >&2
    return 2
  fi
  if [ ! -f "$names_file" ]; then
    echo "회사 목록을 읽지 못했습니다: ${names_file} 이 없습니다." >&2
    return 2
  fi

  while read -r line || [ -n "$line" ]; do
    case "$line" in '' | '#'*) continue ;; esac
    # rev는 줄 전체를 뒤집으므로 칸 순서도 뒤집힌다: 마지막 칸이 회사 코드다
    # shellcheck disable=SC2046
    set -- $(echo "$line" | rev)
    [ "$#" -ge 1 ] || continue
    code="${!#}"
    if [ "$code" = "$branch_company" ]; then
      known=1
      continue
    fi
    all_codes+=("$code")
    while [ "$#" -gt 1 ]; do
      all_names+=("$1")
      shift
    done
  done <"$names_file"

  if [ "$known" -eq 1 ]; then
    branch_kind="company"
  elif [ -d "${root}/backend/tests/company_fixtures/${branch_company}" ]; then
    branch_kind="common"
  else
    echo "회사 설정을 읽지 못했습니다: .env.example의 COMPANY 값 '${branch_company}'은 회사 목록에도 테스트 전용 회사에도 없습니다." >&2
    return 2
  fi
  if [ "${#all_codes[@]}" -eq 0 ]; then
    echo "회사 목록에 견줄 다른 회사가 없습니다." >&2
    return 2
  fi
  other_codes=("${all_codes[@]}")
  for word in ${all_names[@]+"${all_names[@]}"}; do other_names+=("$word"); done
  return 0
}
