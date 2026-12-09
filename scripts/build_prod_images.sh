#!/usr/bin/env bash
# 배포용 이미지 3개(api, worker, frontend)를 만들고 검사한다.
#
#   scripts/build_prod_images.sh <회사> <이미지 이름 접두어> [--with-simulator]
#     예) scripts/build_prod_images.sh <회사 폴더 이름> acme-mes
#         → acme-mes-api:<꼬리표>, acme-mes-worker:<꼬리표>, acme-mes-frontend:<꼬리표>
#
# - 꼬리표는 git 커밋 앞 12자다. 커밋하지 않은 변경이 있으면 -dirty가 붙는다(배포하지 않는다).
# - --with-simulator: 가상 데이터 생성기를 넣는다(가상 데이터로 시연할 배포에만).
# - 만든 뒤 scripts/check_prod_image.sh로 "이 회사의 몫만 들어 있는지"를 검사한다. 실패하면 0이 아닌 코드.
# - 이미지를 밖으로 보내지(push) 않는다. 보내는 것은 배포 순서(docs/…/deploy-aws.md)에서 따로 한다.
set -euo pipefail
cd "$(dirname "$0")/.."

company="${1:?회사 이름이 필요합니다(backend/app/companies 아래 폴더 이름)}"
prefix="${2:?이미지 이름 접두어가 필요합니다(예: kd-mes)}"
simulator=false
if [ "${3:-}" = "--with-simulator" ]; then simulator=true; fi
[ -f "backend/app/companies/${company}/profile.py" ] || { echo "없는 회사입니다: ${company}" >&2; exit 2; }

tag="$(git rev-parse --short=12 HEAD)"
if [ -n "$(git status --porcelain)" ]; then tag="${tag}-dirty"; fi

docker build -q -f backend/Dockerfile.prod --target api \
  --build-arg COMPANY="$company" --build-arg INCLUDE_SIMULATOR="$simulator" \
  -t "${prefix}-api:${tag}" backend >/dev/null
docker build -q -f backend/Dockerfile.prod --target worker \
  --build-arg COMPANY="$company" --build-arg INCLUDE_SIMULATOR="$simulator" \
  --build-arg LIBREDWG_IMAGE="${LIBREDWG_IMAGE:-cad-spike:t1}" \
  -t "${prefix}-worker:${tag}" backend >/dev/null
docker build -q -f frontend/Dockerfile.prod -t "${prefix}-frontend:${tag}" frontend >/dev/null

scripts/check_prod_image.sh "$company" "${prefix}-api:${tag}" "${prefix}-worker:${tag}" "${prefix}-frontend:${tag}"
echo "이미지: ${prefix}-{api,worker,frontend}:${tag} (가상 데이터 생성기 포함: ${simulator})"
echo "IMAGE_TAG=${tag}"
