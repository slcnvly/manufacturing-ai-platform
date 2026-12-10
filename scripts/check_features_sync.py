"""요구사항 동기화 검사.

이 브랜치에 들어 있는 회사의 요구사항 문서(docs/<회사>/requirements.md의 기능 표)와
frontend/src/features.json이 다음을 만족하는지 검사한다.
  - 기능 ID 집합이 정확히 같다(45개, 중복 없음)
  - 같은 ID의 상위 메뉴와 기능명이 같다
  - features.json의 경로가 비어 있지 않고 중복되지 않는다
회사가 없는 브랜치(공통만 있는 main)에서는 견줄 문서가 없어 features.json 자체만 본다.

실행: python scripts/check_features_sync.py   (저장소 루트에서, 표준 라이브러리만 사용)
"""

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

EXPECTED_COUNT = 45
# 기능 표가 있는 절의 제목: "## 기능 목록 (45개)" 또는 "## 7. 기능 45개 (…)"
SECTION_PATTERN = re.compile(r"^## (\d+\.\s*)?기능 (목록|45개)")
ROW_PATTERN = re.compile(r"^\|\s*([A-Z]{3}-\d{2})\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|")
ALIAS_PATTERN = re.compile(r"^- 메뉴 이름 대응: (\S+) → (\S+)")


def installed_companies(root: Path = REPO_ROOT) -> list[str]:
    """이 브랜치에 들어 있는 회사(backend/app/companies/<회사>/profile.py)."""
    return sorted(p.parent.name for p in (root / "backend/app/companies").glob("*/profile.py"))


def requirements_paths(root: Path = REPO_ROOT) -> list[Path]:
    """견줄 요구사항 문서: 이 브랜치에 들어 있는 회사마다 docs/<회사>/requirements.md.

    회사 브랜치에는 그 회사의 문서 하나가 있고, 공통만 있는 브랜치(main)에는 회사가 없어 견줄 문서도
    없다(features.json 자체의 개수·중복·경로만 본다). 회사는 있는데 문서가 없으면 멈춘다.
    """
    paths = [root / "docs" / company / "requirements.md" for company in installed_companies(root)]
    if missing := [path for path in paths if not path.is_file()]:
        names = ", ".join(str(path.relative_to(root)) for path in missing)
        raise SystemExit(f"회사 폴더는 있는데 요구사항 문서가 없습니다: {names}")
    return paths


@dataclass(frozen=True)
class Feature:
    id: str
    menu: str
    name: str


def parse_requirements(markdown: str) -> list[Feature]:
    """기능 표가 있는 절의 표 행만 읽는다(다음 '## ' 제목 전까지).

    문서가 메뉴 이름을 다른 표기로 적었으면(회사 계획서의 표기 등) 그 절에 적어 둔 대응
    ("- 메뉴 이름 대응: 문서의 표기 → 화면 메뉴 이름")으로 바꿔 읽는다. 적어 두지 않은 차이는 불일치다.
    """
    rows = []
    aliases: dict[str, str] = {}
    in_section = False
    for line in markdown.splitlines():
        if line.startswith("## "):
            in_section = SECTION_PATTERN.match(line) is not None
            continue
        if not in_section:
            continue
        if match := ROW_PATTERN.match(line):
            rows.append(Feature(match[1], match[2], match[3]))
        elif match := ALIAS_PATTERN.match(line):
            aliases[match[1]] = match[2]
    return [Feature(row.id, aliases.get(row.menu, row.menu), row.name) for row in rows]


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


def check_repository(root: Path = REPO_ROOT) -> tuple[list[str], int]:
    """(문제 목록, 견준 요구사항 문서 수). 문서가 없는 브랜치에서는 features.json만 본다."""
    features, paths = parse_features_json(
        (root / "frontend" / "src" / "features.json").read_text(encoding="utf-8")
    )
    documents = requirements_paths(root)
    errors: list[str] = []
    for document in documents:
        requirements = parse_requirements(document.read_text(encoding="utf-8"))
        label = str(document.relative_to(root))
        errors += [f"{label} — {error}" for error in check(requirements, features, paths)]
    if not documents:
        errors += check(features, features, paths)
    return errors, len(documents)


def main() -> int:
    errors, documents = check_repository()
    if errors:
        print("요구사항 동기화 검사 실패:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    if documents:
        print(f"요구사항 동기화 검사 통과: 기능 {EXPECTED_COUNT}개 (ID·상위 메뉴·기능명 일치)")
    else:
        print(
            f"요구사항 동기화 검사 통과: 기능 {EXPECTED_COUNT}개 "
            "(이 브랜치에는 회사가 없어 features.json의 개수·중복·경로만 봤다)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
