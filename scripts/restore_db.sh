#!/usr/bin/env bash
# DB 백업 파일(pg_dump -Fc)을 새 DB로 복원한다. 있는 DB를 덮어쓰지 않는다.
#
#   scripts/restore_db.sh <백업 파일> <PostgreSQL 컨테이너 이름> <새 DB 이름>
#     예) scripts/restore_db.sh /var/backups/mes/app_kd_real_20261201_030000.dump kd-real-db-1 app_kd_real_restore
#
# - 새 DB 이름이 이미 있으면 멈춘다(자료를 지우거나 덮어쓰지 않는다). 복원한 DB를 쓰려면
#   확인한 뒤 배포 값의 POSTGRES_DB를 그 이름으로 바꿔 다시 띄운다(docs/…/deploy-aws.md "복원").
# - DB 사용자·비밀번호는 컨테이너의 환경변수(POSTGRES_USER)를 쓴다. 출력하지 않는다.
# - 끝나면 표 수, migration 버전, 회사 표식을 보여 준다.
set -euo pipefail

dump="${1:?백업 파일이 필요합니다}"
container="${2:?PostgreSQL 컨테이너 이름이 필요합니다}"
target="${3:?새 DB 이름이 필요합니다}"
[ -f "$dump" ] || { echo "백업 파일이 없습니다: $dump" >&2; exit 2; }
case "$target" in
  *[!a-zA-Z0-9_]* | "") echo "DB 이름은 영문·숫자·밑줄만 씁니다." >&2; exit 2 ;;
esac

psql_in() { docker exec -i "$container" sh -c 'psql -U "$POSTGRES_USER" -v ON_ERROR_STOP=1 -At "$@"' sh "$@"; }

exists="$(psql_in -d postgres -c "SELECT count(*) FROM pg_database WHERE datname = '${target}'")"
if [ "$exists" != "0" ]; then
  echo "이미 있는 DB입니다: ${target}. 덮어쓰지 않습니다(다른 이름을 주세요)." >&2
  exit 1
fi
tables_in_dump="$(docker exec -i "$container" pg_restore -l <"$dump" | grep -c 'TABLE DATA' || true)"
[ "${tables_in_dump:-0}" -gt 0 ] || { echo "백업 파일에 표 데이터가 없습니다." >&2; exit 1; }

psql_in -d postgres -c "CREATE DATABASE \"${target}\"" >/dev/null
# 소유자는 복원하는 사용자로 둔다(백업한 서버와 사용자 이름이 달라도 된다)
docker exec -i "$container" sh -c 'pg_restore -U "$POSTGRES_USER" --no-owner --exit-on-error -d "$1"' sh "$target" <"$dump"

tables="$(psql_in -d "$target" -c "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")"
version="$(psql_in -d "$target" -c "SELECT version_num FROM alembic_version")"
marker="$(psql_in -d "$target" -c "SELECT company || ' / ' || data_kind FROM system_environment" || true)"
echo "복원 완료: DB ${target} (표 ${tables}개, migration ${version}, 표식 ${marker:-없음}, 백업의 표 데이터 ${tables_in_dump}개)"
