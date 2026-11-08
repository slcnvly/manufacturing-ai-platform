"""분석 항목 1: 파일 목록, 매직 바이트 형식, DWG 버전, 내용 해시 중복."""

from __future__ import annotations

from common import (
    BACKUP_EXTS,
    DATA,
    EXCLUDED_EXTS,
    INVENTORY_CSV,
    log,
    sha256,
    sniff,
    write_csv,
)

FIELDS = [
    "relpath", "ext", "size", "format", "dwg_version", "sha256",
    "category", "dup_of_sha", "is_first_of_hash", "convert_target",
]


def category(ext: str, name: str, fmt: str) -> str:
    if name.lower() == "thumbs.db":
        return "excluded"
    if ext in EXCLUDED_EXTS:
        return "excluded"
    if ext in BACKUP_EXTS:
        return "backup"
    if ext == "zip":
        return "zip"  # 풀지 않고 개수만
    if fmt == "dwg":
        return "dwg"
    return "other"


def main() -> None:
    rows = []
    for p in sorted(DATA.rglob("*")):
        if not p.is_file():
            continue
        ext = p.suffix.lower().lstrip(".")
        fmt, ver = sniff(p)
        rows.append({
            "relpath": str(p.relative_to(DATA)),
            "ext": ext or "(none)",
            "size": p.stat().st_size,
            "format": fmt,
            "dwg_version": ver,
            "sha256": sha256(p),
            "category": category(ext, p.name, fmt),
        })

    seen: dict[str, str] = {}
    for r in rows:
        first = r["sha256"] not in seen
        seen.setdefault(r["sha256"], r["relpath"])
        r["is_first_of_hash"] = int(first)
        r["dup_of_sha"] = "" if first else r["sha256"]

    # 변환 대상: 실제 형식이 DWG인 본 파일(.bak 제외) 중 내용 해시 기준 첫 파일
    first_dwg: set[str] = set()
    for r in rows:
        target = 0
        if r["category"] == "dwg" and r["sha256"] not in first_dwg:
            first_dwg.add(r["sha256"])
            target = 1
        r["convert_target"] = target

    write_csv(INVENTORY_CSV, rows, FIELDS)
    log(f"inventory: {len(rows)} files, convert targets {len(first_dwg)}")


if __name__ == "__main__":
    main()
