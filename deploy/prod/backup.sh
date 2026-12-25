#!/bin/sh
# DB 자동 백업(docker-compose.prod.yml의 backup 서비스). 접속 값은 환경변수(PG*)로 받는다.
# - BACKUP_INTERVAL_SECONDS마다 pg_dump(-Fc) 한 번. 파일: /backups/<DB>_<날짜_시각>.dump
# - 쓰다 만 파일이 남지 않게 .partial로 쓴 뒤 이름을 바꾼다. 표가 하나도 없으면 실패로 본다.
# - BACKUP_KEEP_DAYS일이 지난 백업 파일만 지운다(DB 자료는 건드리지 않는다).
# - BACKUP_EXTRA_DATABASES에 적힌 DB(설비 상태 전용 DB)도 있으면 같이 백업한다.
#   그 DB의 백업은 3일(BACKUP_EXTRA_KEEP_DAYS)이 지나면 지운다. 다른 DB의 보관 일수와 따로다.
# - 비밀번호는 출력하지 않는다.
set -eu

interval="${BACKUP_INTERVAL_SECONDS:-86400}"
main_keep_days="${BACKUP_KEEP_DAYS:-14}"
extra_keep_days="${BACKUP_EXTRA_KEEP_DAYS:-3}"
keep_days="$main_keep_days"
umask 077

backup_once() {
  stamp="$(date +%Y%m%d_%H%M%S)"
  target="/backups/${PGDATABASE}_${stamp}.dump"
  if pg_dump -Fc -f "${target}.partial"; then
    tables="$(pg_restore -l "${target}.partial" | grep -c 'TABLE DATA' || true)"
    if [ "${tables:-0}" -gt 0 ]; then
      mv "${target}.partial" "$target"
      echo "$(date -Iseconds) backup ok: $(basename "$target") tables=${tables} size=$(du -h "$target" | cut -f1)"
    else
      rm -f "${target}.partial"
      echo "$(date -Iseconds) backup failed: no table data" >&2
    fi
  else
    rm -f "${target}.partial"
    echo "$(date -Iseconds) backup failed: pg_dump error" >&2
  fi
  find /backups -maxdepth 1 -name "${PGDATABASE}_*.dump" -mtime "+${keep_days}" -print -delete | sed 's/^/pruned: /'
}

# 같은 DB 서버의 다른 DB(BACKUP_EXTRA_DATABASES, 빈칸으로 구분)도 같은 방식으로 백업한다.
# 이름은 소문자·숫자·밑줄만 받고, 아직 없는 DB는 조용히 건너뛴다(그 기능을 쓰지 않는 회사).
backup_all() {
  main_db="$PGDATABASE"
  backup_once
  for extra in ${BACKUP_EXTRA_DATABASES:-}; do
    case "$extra" in
      *[!a-z0-9_]* | "$main_db") continue ;;
    esac
    found="$(PGDATABASE="$main_db" psql -At -c "SELECT 1 FROM pg_database WHERE datname = '${extra}'" || true)"
    if [ "$found" = "1" ]; then
      PGDATABASE="$extra"
      keep_days="$extra_keep_days"
      backup_once
      keep_days="$main_keep_days"
      PGDATABASE="$main_db"
    fi
  done
}

if [ "${1:-}" = "once" ]; then
  backup_all
  exit 0
fi
while true; do
  backup_all
  sleep "$interval"
done
