"""요구사항 동기화 검사.

요구사항 문서(docs/<회사>/requirements.md 가운데 "기능 목록" 표가 있는 것)와
frontend/src/features.json이 다음을 만족하는지 검사한다.
  - 기능 ID 집합이 정확히 같다(45개, 중복 없음)
  - 같은 ID의 상위 메뉴와 기능명이 같다
  - features.json의 경로가 비어 있지 않고 중복되지 않는다

실행: python scripts/check_features_sync.py   (저장소 루트에서, 표준 라이브러리만 사용)
"""

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FEATURES_PATH = REPO_ROOT / "frontend" / "src" / "features.json"

EXPECTED_COUNT = 45
SECTION_HEADING = "## 기능 목록"


def requirements_path(docs_dir: Path = REPO_ROOT / "docs") -> Path:
    """기능 목록 표가 있는 요구사항 문서(docs/<회사>/requirements.md 가운데 하나뿐이어야 한다)."""
    found = [
        path
        for path in sorted(docs_dir.glob("*/requirements.md"))
        if any(
            line.startswith(SECTION_HEADING)
            for line in path.read_text(encoding="utf-8").splitlines()
        )
    ]
    if len(found) != 1:
        raise SystemExit(f"기능 목록 표가 있는 요구사항 문서가 {len(found)}개입니다(1개여야 합니다).")
    return found[0]


REQUIREMENTS_PATH = requirements_path()
ROW_PATTERN = re.compile(r"^\|\s*([A-Z]{3}-\d{2})\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|")


@dataclass(frozen=True)
class Feature:
    id: str
    menu: str
    name: str


def parse_requirements(markdown: str) -> list[Feature]:
    """'## 기능 목록' 절의 표 행만 읽는다(다음 '## ' 제목 전까지)."""
    features = []
    in_section = False
    for line in markdown.splitlines():
        if line.startswith("## "):
            in_section = line.startswith(SECTION_HEADING)
            continue
        if in_section and (match := ROW_PATTERN.match(line)):
            features.append(Feature(match[1], match[2], match[3]))
    return features


def parse_features_json(text: str) -> tuple[list[Feature], list[str]]:
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("features.json 최상위는 배열이어야 합니다.")
    features = [Feature(str(d["id"]), str(d["menu"]), str(d["name"])) for d in data]
    paths = [str(d.get("path", "")) for d in data]
    return features, paths


def _duplicates(values: list[str]) -> list[str]:
    return sorted({v for v in values if values.count(v) > 1})


def check(requirements: list[Feature], features: list[Feature], paths: list[str]) -> list[str]:
    errors: list[str] = []
    for label, items in (("requirements.md", requirements), ("features.json", features)):
        if len(items) != EXPECTED_COUNT:
            errors.append(f"{label}: 기능 {len(items)}개 (기대값 {EXPECTED_COUNT}개)")
        if dups := _duplicates([f.id for f in items]):
            errors.append(f"{label}: 중복 ID {', '.join(dups)}")

    req_by_id = {f.id: f for f in requirements}
    feat_by_id = {f.id: f for f in features}
    if missing := sorted(req_by_id.keys() - feat_by_id.keys()):
        errors.append(f"features.json에 없는 ID: {', '.join(missing)}")
    if extra := sorted(feat_by_id.keys() - req_by_id.keys()):
        errors.append(f"requirements.md에 없는 ID: {', '.join(extra)}")
    for fid in sorted(req_by_id.keys() & feat_by_id.keys()):
        req, feat = req_by_id[fid], feat_by_id[fid]
        if req.menu != feat.menu:
            errors.append(f"{fid}: 상위 메뉴 불일치 ({req.menu!r} != {feat.menu!r})")
        if req.name != feat.name:
            errors.append(f"{fid}: 기능명 불일치 ({req.name!r} != {feat.name!r})")

    if any(not p.startswith("/") for p in paths):
        errors.append("features.json: '/'로 시작하지 않는 경로가 있습니다.")
    if dups := _duplicates(paths):
        errors.append(f"features.json: 중복 경로 {', '.join(dups)}")
    return errors


def main() -> int:
    requirements = parse_requirements(REQUIREMENTS_PATH.read_text(encoding="utf-8"))
    features, paths = parse_features_json(FEATURES_PATH.read_text(encoding="utf-8"))
    errors = check(requirements, features, paths)
    if errors:
        print("요구사항 동기화 검사 실패:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    print(f"요구사항 동기화 검사 통과: 기능 {len(features)}개 (ID·상위 메뉴·기능명 일치)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
