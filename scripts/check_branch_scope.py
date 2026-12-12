"""브랜치에 들어 있어도 되는 회사만 들어 있는지 검사한다(표준 라이브러리만 사용).

브랜치 구성(docs/branching.md):
  - main        공통 코드만. 회사 폴더가 하나도 없다.
  - <회사 코드>  main + 그 회사 전용 파일. 다른 회사의 폴더·이름이 한 군데도 없다.

이 브랜치가 어느 쪽인지는 `.env.example`의 `COMPANY` 값으로 정한다.
  - 회사 목록(scripts/company_names.txt)에 있는 코드면 그 회사의 브랜치다.
  - 테스트 전용 회사(backend/tests/company_fixtures/ 아래 폴더)면 공통 브랜치(main)다.

검사하는 것(하나라도 어기면 종료 코드 1):
  1) 경로: 다른 회사의 코드가 폴더·파일 이름에 들어 있지 않다.
  2) 내용: 다른 회사의 코드·이름이 파일 내용에 없다.
  3) 회사 브랜치: 그 회사의 폴더(backend/app/companies/<회사>/profile.py)가 있다.
"다른 회사"는 회사 브랜치에서는 그 회사를 뺀 나머지, 공통 브랜치에서는 모든 회사다.

예외(더 늘리지 않는다):
  - LEGACY_MIGRATIONS: 이미 적용된 옛 migration. 2026-11-21 이전의 데이터 출처 등급 이름으로
    회사 코드 문자열이 남아 있고, 이력이라 고치지 않는다.
  - 줄 끝에 `branch-scope: 옛 값` 표시가 있는 줄: 위 migration이 다루는 옛 값을 시험하는 테스트.
  - 공통 브랜치에서만: 두 회사를 함께 다루는 내부 문서(MAIN_INTERNAL_DOCS). 회사 브랜치에는 이
    문서들을 두지 않는다(두면 2번에 걸린다).

실행: python scripts/check_branch_scope.py   (저장소 루트에서)
"""

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
NAMES_PATH = REPO_ROOT / "scripts" / "company_names.txt"
TEST_COMPANIES_DIR = "backend/tests/company_fixtures"
COMPANY_PROFILE = "backend/app/companies/{code}/profile.py"

LEGACY_MIGRATIONS: frozenset[str] = frozenset(
    f"backend/alembic/versions/{name}.py"
    for name in (
        "0003_v05_orders",
        "0004_agent_questions",
        "0005_baseline_form",
        "0006_cad_files",
        "0007_generated_bom_quote",
        "0010_quote_documents",
        "0011_company_data_kind",
    )
)
LINE_PRAGMA = "branch-scope: 옛 값"
# 공통 브랜치에만 두는 내부 문서(폴더는 "/"로 끝난다)
MAIN_INTERNAL_DOCS: tuple[str, ...] = (
    "docs/agent-design.md",
    "docs/branching.md",
    "docs/decisions.md",
    "docs/roadmap.md",
    "docs/two-track-gap-analysis.md",
    "docs/demo/",
    "docs/spikes/",
    "docs/tasks/",
)
# git이 없을 때(읽기 전용으로 붙인 컨테이너) 훑지 않는 폴더와 숨김 이름의 예외
SKIP_DIR_NAMES = {"node_modules", "__pycache__", "dist", "venv"}
KEEP_HIDDEN = {".github", ".claude", ".env.example", ".gitignore", ".gitattributes"}
MAX_BYTES = 2_000_000


@dataclass(frozen=True)
class Scope:
    """이 브랜치의 회사(공통 브랜치면 None)와 들어 있으면 안 되는 회사들의 이름."""

    company: str | None
    forbidden: dict[str, tuple[str, ...]]


def read_registry(text: str) -> dict[str, tuple[str, ...]]:
    """회사 코드 → 그 회사를 가리키는 이름들(코드 포함). 파일에는 뒤집어 적혀 있다."""
    registry: dict[str, tuple[str, ...]] = {}
    for line in text.splitlines():
        words = [word[::-1] for word in line.split()]
        if not words or line.lstrip().startswith("#"):
            continue
        registry[words[0]] = tuple(words)
    return registry


def env_company(env_example: str) -> str:
    for line in env_example.splitlines():
        if line.startswith("COMPANY="):
            return line.split("=", 1)[1].strip()
    raise SystemExit(".env.example에 COMPANY 값이 없습니다.")


def branch_scope(root: Path, registry: dict[str, tuple[str, ...]]) -> Scope:
    company = env_company((root / ".env.example").read_text(encoding="utf-8"))
    if company in registry:
        others = {code: names for code, names in registry.items() if code != company}
        return Scope(company, others)
    if (root / TEST_COMPANIES_DIR / company).is_dir():
        return Scope(None, dict(registry))
    raise SystemExit(
        f".env.example의 COMPANY 값 '{company}'은 회사 목록에도 테스트 전용 회사에도 없습니다."
    )


def tracked_files(root: Path) -> list[str]:
    """저장소에 든 파일(저장소 기준 경로). git이 없으면 폴더를 훑는다(숨김·생성물 제외)."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True
        ).stdout.decode("utf-8")
        return sorted(path for path in out.split("\0") if path and (root / path).is_file())
    except (OSError, subprocess.CalledProcessError):
        pass
    files: list[str] = []
    for path in sorted(root.rglob("*")):
        parts = path.relative_to(root).parts
        if any(part in SKIP_DIR_NAMES for part in parts):
            continue
        if any(part.startswith(".") and part not in KEEP_HIDDEN for part in parts):
            continue
        if path.is_file():
            files.append("/".join(parts))
    return files


def _is_internal_doc(path: str) -> bool:
    return any(
        path.startswith(entry) if entry.endswith("/") else path == entry
        for entry in MAIN_INTERNAL_DOCS
    )


def find_problems(root: Path, scope: Scope, files: list[str]) -> list[str]:
    problems: list[str] = []
    if scope.company is not None:
        profile = COMPANY_PROFILE.format(code=scope.company)
        if profile not in files:
            problems.append(f"이 브랜치의 회사 폴더가 없습니다: {profile}")
    codes = {code: code.lower() for code in scope.forbidden}
    names = sorted({name.lower() for group in scope.forbidden.values() for name in group})
    for path in files:
        lowered_path = path.lower()
        internal = scope.company is None and _is_internal_doc(path)
        components = lowered_path.split("/")
        for code, lowered in codes.items():
            # 공통 브랜치의 내부 문서는 파일 이름에 회사 코드가 있어도 된다(폴더 이름은 안 된다)
            in_dirs = lowered in components[:-1]
            if in_dirs or (not internal and lowered in lowered_path):
                problems.append(f"{path}: 경로에 다른 회사의 코드가 있습니다({code[0]}…).")
                break
        if internal or path in LEGACY_MIGRATIONS:
            continue
        file = root / path
        if file.stat().st_size > MAX_BYTES:
            continue
        try:
            text = file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if LINE_PRAGMA in line:
                continue
            lowered_line = line.lower()
            if any(name in lowered_line for name in names):
                problems.append(f"{path}:{number}: 다른 회사의 코드·이름이 있습니다.")
    return problems


def main() -> int:
    registry = read_registry(NAMES_PATH.read_text(encoding="utf-8"))
    scope = branch_scope(REPO_ROOT, registry)
    files = tracked_files(REPO_ROOT)
    problems = find_problems(REPO_ROOT, scope, files)
    label = f"회사 브랜치({scope.company})" if scope.company else "공통 브랜치(회사 없음)"
    if problems:
        print(f"브랜치 범위 검사 실패 — {label}: {len(problems)}곳", file=sys.stderr)
        for problem in problems[:60]:
            print(f"  - {problem}", file=sys.stderr)
        if len(problems) > 60:
            print(f"  … 그 밖에 {len(problems) - 60}곳", file=sys.stderr)
        return 1
    # 끝의 숫자는 "걸린 곳"이 아니라 이름을 견준 회사의 수다(걸린 곳이 있으면 위에서 실패한다).
    print(
        f"브랜치 범위 검사 통과 — {label}: 파일 {len(files)}개, "
        f"이름을 견준 다른 회사 {len(scope.forbidden)}개, 걸린 곳 0곳"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
