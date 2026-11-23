#!/bin/sh
# DB 자동 백업(docker-compose.prod.yml의 backup 서비스). 접속 값은 환경변수(PG*)로 받는다.
# - BACKUP_INTERVAL_SECONDS마다 pg_dump(-Fc) 한 번. 파일: /backups/<DB>_<날짜_시각>.dump
# - 쓰다 만 파일이 남지 않게 .partial로 쓴 뒤 이름을 바꾼다. 표가 하나도 없으면 실패로 본다.
# - BACKUP_KEEP_DAYS일이 지난 백업 파일만 지운다(DB 자료는 건드리지 않는다).
# - 비밀번호는 출력하지 않는다.
set -eu

interval="${BACKUP_INTERVAL_SECONDS:-86400}"
keep_days="${BACKUP_KEEP_DAYS:-14}"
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

if [ "${1:-}" = "once" ]; then
  backup_once
  exit 0
fi
while true; do
  backup_once
  sleep "$interval"
done
