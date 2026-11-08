"""T1 CAD spike 공통 설정과 도우미 (버리는 실험 코드).

컨테이너 안 경로
- /data    : 도면 복사본(읽기 전용 마운트)
- /reports : 상세 결과(저장소 밖 ~/reference-data/reports)
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

DATA = Path("/data")
REPORTS = Path("/reports")
DXF_DIR = REPORTS / "dxf"
TEXT_DIR = REPORTS / "texts"

INVENTORY_CSV = REPORTS / "inventory.csv"
CONVERT_CSV = REPORTS / "convert.csv"
ANALYZE_CSV = REPORTS / "analyze.csv"
STRUCTURE_CSV = REPORTS / "structure.csv"

# DWG 헤더 6바이트 버전 문자열 → AutoCAD 버전명
ACAD_VERSIONS = {
    "AC1.2": "R1.2",
    "AC1.40": "R1.40",
    "AC1.50": "R2.05",
    "AC2.10": "R2.10",
    "AC1001": "R2.22",
    "AC1002": "R2.50",
    "AC1003": "R2.60",
    "AC1004": "R9",
    "AC1006": "R10",
    "AC1009": "R11/R12",
    "AC1012": "R13",
    "AC1014": "R14",
    "AC1015": "AutoCAD 2000",
    "AC1018": "AutoCAD 2004",
    "AC1021": "AutoCAD 2007",
    "AC1024": "AutoCAD 2010",
    "AC1027": "AutoCAD 2013",
    "AC1032": "AutoCAD 2018",
}

# 이 저장소 정책: 원본 확장자 분류
EXCLUDED_EXTS = {"dwl", "dwl2", "log", "err", "db"}  # 잠금·로그·Thumbs.db 등
BACKUP_EXTS = {"bak"}


def version_group(acadver: str) -> str:
    """한글 집계용 그룹. AC1021(2007)부터 DWG 내부 문자열이 유니코드."""
    if not acadver or not acadver.startswith("AC10"):
        return "unknown"
    return "unicode(AC1021+)" if acadver >= "AC1021" else "codepage(<AC1021)"


def sniff(path: Path) -> tuple[str, str]:
    """매직 바이트로 실제 형식을 판별한다. (형식, DWG 버전 문자열)"""
    with path.open("rb") as f:
        head = f.read(64)
    if head[:2] == b"AC" and len(head) >= 6:
        ver = head[:6].decode("ascii", "replace").rstrip("\x00")
        if ver in ACAD_VERSIONS:
            return "dwg", ver
    if head.startswith(b"%PDF"):
        return "pdf", ""
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "ole", ""  # doc/xls/Thumbs.db 등 OLE 복합 문서
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06"):
        return "zip", ""
    if head.startswith(b"AutoCAD Binary DXF"):
        return "dxf-binary", ""
    stripped = head.lstrip()
    if stripped.startswith(b"0") and b"SECTION" in head:
        return "dxf-ascii", ""
    if not head:
        return "empty", ""
    try:
        head.decode("utf-8")
        return "text", ""
    except UnicodeDecodeError:
        return "unknown", ""


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def file_id(digest: str) -> str:
    """상세 결과 파일 이름. 원본 파일명을 쓰지 않는다."""
    return digest[:16]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    """임시 파일에 쓴 뒤 교체한다. 쓰는 도중 중단돼도 이전 CSV가 온전히 남는다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def load_done(path: Path) -> list[dict]:
    """이어서 하기: 이전 실행의 결과 행(없으면 빈 목록)."""
    return read_csv(path) if path.exists() else []


def dump_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # 깨진 도면 텍스트에 짝 없는 surrogate가 섞여 있을 수 있어 이스케이프해서 쓴다
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8", errors="backslashreplace")


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)
