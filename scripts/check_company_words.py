"""공통 코드에 회사 고유의 말이 들어 있는지 검사한다(표준 라이브러리만 사용).

원칙: 회사마다 다른 것(공정, 설비, 문구, 도면 항목, 양식, 기본값, 가상 데이터)은 회사 프로필과
회사별 폴더에서만 온다. 공통 코드에 한 회사의 말·값을 직접 쓰지 않는다.

- 회사 고유의 말: backend/app/companies/<회사>/vocabulary.py 의 COMPANY_ONLY_WORDS
- 검사 대상(공통 코드): COMMON_PATHS. 회사별 폴더(EXEMPT_DIRS)만 예외다.
- 아직 치우지 못한 곳은 scripts/company_words_baseline.json 에 "파일 → 말 → 횟수"로 적혀 있다.
  이 목록은 줄어들기만 한다: 목록보다 많이 나오면 실패(새로 섞임), 목록보다 적게 나오면 실패
  (치웠으면 목록에서도 지운다). 목록이 비면 예외는 회사별 폴더뿐이다.

실행: python scripts/check_company_words.py            (검사)
      python scripts/check_company_words.py --report   (지금 나오는 곳을 JSON으로 출력)
"""

import ast
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPANIES_DIR = REPO_ROOT / "backend" / "app" / "companies"
BASELINE_PATH = REPO_ROOT / "scripts" / "company_words_baseline.json"

# 공통 코드: 폴더 또는 파일(저장소 기준 경로)
COMMON_PATHS: tuple[str, ...] = (
    "backend/app",
    "backend/simulator",
    "backend/data_requests",
    "frontend/src",
    "scripts",
    "deploy/prod",
    "docker-compose.yml",
    "docker-compose.prod.yml",
    "docker-compose.prod-e2e.yml",
    ".env.example",
)
# 회사별 폴더(예외). 이 아래는 검사하지 않는다.
EXEMPT_DIRS: tuple[str, ...] = (
    "backend/app/companies",
    "frontend/src/companies",
)
# 가상 데이터 생성기의 회사 폴더: backend/simulator/<회사 코드>/ (exempt_dirs가 회사마다 더한다)
SIMULATOR_DIR = "backend/simulator"
# 이 검사 자체의 파일(목록 파일에는 치우지 못한 곳의 말이 적힌다)
EXEMPT_FILES: tuple[str, ...] = ("scripts/company_words_baseline.json",)
TEXT_SUFFIXES = {".py", ".ts", ".tsx", ".json", ".yml", ".yaml", ".sh", ".md", ".toml", ".example"}
SKIP_DIR_NAMES = {"__pycache__", "node_modules", ".venv", "dist"}

Found = dict[str, dict[str, int]]


def company_words(companies_dir: Path = COMPANIES_DIR) -> dict[str, tuple[str, ...]]:
    """회사 → 그 회사 고유의 말. vocabulary.py를 실행하지 않고 읽기만 한다."""
    words: dict[str, tuple[str, ...]] = {}
    for path in sorted(companies_dir.glob("*/vocabulary.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            target = node.target if isinstance(node, ast.AnnAssign) else None
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target = node.targets[0]
            if isinstance(target, ast.Name) and target.id == "COMPANY_ONLY_WORDS":
                value = ast.literal_eval(node.value)  # type: ignore[union-attr,arg-type]
                words[path.parent.name] = tuple(str(word) for word in value)
        if path.parent.name not in words:
            raise SystemExit(f"COMPANY_ONLY_WORDS가 없습니다: {path}")
    return words


def exempt_dirs(companies_dir: Path = COMPANIES_DIR) -> tuple[str, ...]:
    """회사별 폴더 전체: EXEMPT_DIRS + 회사마다의 가상 데이터 생성기 폴더."""
    codes = sorted(path.parent.name for path in companies_dir.glob("*/vocabulary.py"))
    return EXEMPT_DIRS + tuple(f"{SIMULATOR_DIR}/{code}" for code in codes)


def common_files(root: Path = REPO_ROOT) -> list[Path]:
    exempt_all = exempt_dirs()
    files: list[Path] = []
    for entry in COMMON_PATHS:
        path = root / entry
        if path.is_file():
            files.append(path)
            continue
        for file in sorted(path.rglob("*")):
            relative = file.relative_to(root).as_posix()
            if not file.is_file() or file.suffix not in TEXT_SUFFIXES:
                continue
            if any(part in SKIP_DIR_NAMES for part in file.parts):
                continue
            if any(relative.startswith(exempt + "/") for exempt in exempt_all):
                continue
            if relative in EXEMPT_FILES:
                continue
            files.append(file)
    return files


def scan(words: dict[str, tuple[str, ...]], files: list[Path], root: Path = REPO_ROOT) -> Found:
    """파일 → 말 → 횟수(나온 것만). 회사 코드(폴더 이름)도 그 회사의 말로 본다."""
    all_words = sorted({word for group in words.values() for word in group} | set(words))
    found: Found = {}
    for file in files:
        text = file.read_text(encoding="utf-8", errors="replace")
        counts = {word: text.count(word) for word in all_words if word in text}
        if counts:
            found[file.relative_to(root).as_posix()] = counts
    return found


def compare(found: Found, baseline: Found) -> list[str]:
    """목록(baseline)과 다른 점. 빈 목록이면 통과."""
    problems: list[str] = []
    for file in sorted(set(found) | set(baseline)):
        now, before = found.get(file, {}), baseline.get(file, {})
        for word in sorted(set(now) | set(before)):
            count, allowed = now.get(word, 0), before.get(word, 0)
            if count > allowed:
                problems.append(
                    f"{file}: 회사 고유의 말 '{word}'가 {count}번 나옵니다(목록 {allowed}번). "
                    "회사 프로필이나 회사별 폴더로 옮기세요."
                )
            elif count < allowed:
                problems.append(
                    f"{file}: '{word}'가 {count}번으로 줄었습니다(목록 {allowed}번). "
                    "scripts/company_words_baseline.json에서도 줄이세요."
                )
    return problems


def main(argv: list[str]) -> int:
    found = scan(company_words(), common_files())
    if "--report" in argv:
        print(json.dumps(found, ensure_ascii=False, indent=1, sort_keys=True))
        return 0
    baseline: Found = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    problems = compare(found, baseline)
    for problem in problems:
        print(problem)
    remaining = sum(sum(counts.values()) for counts in baseline.values())
    if problems:
        return 1
    print(f"회사 고유의 말 검사 통과: 아직 치우지 못한 곳 {len(baseline)}개 파일, {remaining}번")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
