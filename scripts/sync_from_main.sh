#!/usr/bin/env bash
# main의 공통 변경을 회사 브랜치 쪽으로 내려받는다(docs/branching.md "공통 변경을 내려보내는 순서").
#
#   git switch <회사 브랜치> && git pull
#   git switch -c feat/<작업ID>-sync-main
#   scripts/sync_from_main.sh [가져올 곳]     가져올 곳을 비우면 origin/main
#   (검사: 백엔드 전체, 그 회사 e2e)  →  push  →  <회사 브랜치>로 가는 PR
#
# 하는 일
#   1) 가져올 곳을 병합한다(커밋하지 않고 멈춘다).
#   2) 회사 브랜치에서 일부러 지운 파일(main에만 두는 내부 문서)을 main이 고쳐서 생긴 충돌은
#      "지운 채로" 정리한다. 그 밖의 충돌은 손대지 않고 목록만 보여 준다(사람이 푼다).
#   3) 브랜치 범위 검사(scripts/check_branch_scope.py)를 돌린다. 다른 회사의 폴더·이름이 따라
#      들어왔으면 여기서 실패한다. 통과해야 커밋한다.
# 하지 않는 일: push, 강제 병합, 브랜치 이동. main이나 회사 브랜치 자체에서는 돌지 않는다.
set -euo pipefail
cd "$(dirname "$0")/.."

source_ref="${1:-origin/main}"
branch="$(git branch --show-current)"
company="$(sed -n 's/^COMPANY=//p' .env.example)"

[ -f "backend/app/companies/${company}/profile.py" ] || {
  echo "회사 브랜치에서 딴 작업 브랜치가 아닙니다(.env.example의 COMPANY=${company}, 회사 폴더 없음)." >&2
  exit 2
}
case "$branch" in
  main | "$company" | "") echo "작업 브랜치(feat/…)에서 실행하세요. 지금: ${branch:-분리된 HEAD}" >&2; exit 2 ;;
esac
[ -z "$(git status --porcelain)" ] || { echo "커밋하지 않은 변경이 있습니다. 먼저 정리하세요." >&2; exit 2; }

case "$source_ref" in origin/*) git fetch -q origin "${source_ref#origin/}" ;; esac
echo "병합: ${source_ref} → ${branch} (회사 ${company})"
git merge --no-ff --no-commit "$source_ref" >/dev/null 2>&1 || true
if ! git rev-parse -q --verify MERGE_HEAD >/dev/null; then
  echo "가져올 변경이 없습니다."
  exit 0
fi

# 우리가 지웠고 저쪽이 고친 파일(상태 DU) = main에만 두는 문서. 지운 채로 둔다.
deleted_by_us="$(git diff --name-only --diff-filter=U | while read -r path; do
  if [ "$(git status --porcelain -- "$path" | cut -c1-2)" = "DU" ]; then echo "$path"; fi
done)"
if [ -n "$deleted_by_us" ]; then
  echo "$deleted_by_us" | while read -r path; do git rm -q -- "$path"; done
  echo "이 브랜치에서 지운 채로 둔 파일(main에만 두는 것): $(echo "$deleted_by_us" | wc -l)개"
  echo "$deleted_by_us" | sed 's/^/  /'
fi

remaining="$(git diff --name-only --diff-filter=U)"
if [ -n "$remaining" ]; then
  echo "직접 풀어야 하는 충돌이 있습니다:" >&2
  echo "$remaining" | sed 's/^/  /' >&2
  echo "풀고 git add 한 뒤: python3 scripts/check_branch_scope.py && git commit" >&2
  echo "그만두려면: git merge --abort" >&2
  exit 1
fi

# 브랜치 범위 검사(표준 라이브러리만 쓴다). 호스트에 python3가 없으면 컨테이너로 돈다.
run_scope_check() {
  if command -v python3 >/dev/null 2>&1; then
    python3 scripts/check_branch_scope.py
  else
    docker run --rm --user "$(id -u):$(id -g)" -e PYTHONDONTWRITEBYTECODE=1 \
      -v "$PWD":/repo:ro -w /repo python:3.12-slim python scripts/check_branch_scope.py
  fi
}
if ! run_scope_check; then
  echo "다른 회사의 폴더·이름이 따라 들어왔습니다. 위 목록을 정리하고 git add 한 뒤 다시 검사하세요." >&2
  echo "그만두려면: git merge --abort" >&2
  exit 1
fi
git commit -q -m "Merge ${source_ref} into ${branch}: 공통 변경 내려받기"
echo "병합 커밋을 만들었습니다. 검사(백엔드 전체, 이 회사 e2e)를 돌린 뒤 push하고 ${company}로 가는 PR을 만드세요."
