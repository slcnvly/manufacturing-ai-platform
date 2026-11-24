"""산출물 초안 만들기(계획서 41~43쪽의 산출물 가운데 문서·코드·테스트 결과에서 자동으로 뽑을 수 있는 것).

  scripts/dev.sh deliverables            (권장: 테스트를 돌려 결과 파일을 만든 뒤 이 스크립트를 부른다)
  python scripts/build_deliverables.py --company <회사> [--junit <pytest 결과 XML>] [--e2e <결과 폴더> ...]

만드는 것(docs/<회사>/deliverables/):
  요구사항추적표.md   기능 ID → 요구사항 → 화면 → API → 테스트 → 상태 (SF-PM6 초안)
  기능대비표.md       기능 ID → 계획서 구분(신규·수정·기존 활용) → 현재 상태·범위·없는 것 (SF-AD3 초안)
  테스트결과서.md     단위·통합 테스트(pytest)와 브라우저 자동 테스트의 수·통과·실패, 캡처 위치 (SF-CD1·SF-TI1 초안)
  산출물_초안.xlsx    위 세 가지를 시트로(openpyxl이 있을 때만)

어디서 읽나(손으로 적지 않는다):
  기능·요구사항  docs/<회사>/requirements.md 의 "기능 45개" 표와 상태 표(| ID | 상태 | 범위 |)
  화면           frontend/src/features.json(경로), frontend/src/App.tsx(화면 파일)
  API            그 화면 파일이 부르는 주소(apiFetch의 경로)
  테스트         backend/tests/test_*.py 의 테스트 이름·설명에 적힌 기능 ID(없으면 파일 설명의 ID),
                 frontend/e2e/screens.spec.ts 의 테스트가 여는 화면 경로
  결과           pytest의 JUnit XML, 브라우저 자동 테스트 결과 폴더의 results.json

초안이다: 정해진 양식(SF-…)으로 옮기는 일과, 자동으로 알 수 없는 칸(설계서 번호, 사용자 테스트)은 사람이 채운다.
"""

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET  # noqa: S405 (우리가 만든 결과 파일만 읽는다)
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[1]
ID = re.compile(r"\b([A-Z]{3})-?(\d{2})\b")
FEATURE_ROW = re.compile(r"^\|\s*([A-Z]{3}-\d{2})\s*\|(.+)\|\s*$")
STATUSES = ("미착수", "진행 중", "V0.5 시연 가능", "V1 완료")
MISSING = "(없음)"


@dataclass
class Feature:
    id: str
    menu: str
    name: str
    path: str
    summary: str = ""
    process: str = ""
    kind: str = ""
    page: str = ""
    status: str = "상태 표에 줄 없음"
    scope: str = ""
    lacking: str = ""
    screen_file: str = ""
    apis: list[str] = field(default_factory=list)
    unit_tests: list[str] = field(default_factory=list)
    e2e_tests: list[str] = field(default_factory=list)


def cells(row: str) -> list[str]:
    return [c.strip() for c in row.strip().strip("|").split("|")]


def load_features(company: str) -> dict[str, Feature]:
    features = {
        f["id"]: Feature(f["id"], f["menu"], f["name"], f["path"])
        for f in json.loads((REPO / "frontend/src/features.json").read_text("utf-8"))
    }
    text = (REPO / "docs" / company / "requirements.md").read_text("utf-8")
    header: list[str] = []
    for line in text.splitlines():
        if line.startswith("|") and "---" not in line:
            parts = cells(line)
            if parts and parts[0] == "ID":
                header = parts
                continue
            match = FEATURE_ROW.match(line)
            if not match or match[1] not in features or not header:
                continue
            feature = features[match[1]]
            row = dict(zip(header, parts, strict=False))
            if "상세 요약" in row:  # 기능 45개 표
                feature.summary = row.get("상세 요약", "")
                feature.process = row.get("단위프로세스", "")
                feature.kind = row.get("구분", "")
                feature.page = row.get("쪽", "")
            elif "상태" in row and "범위" in row:  # 상태 표(같은 ID가 여러 줄이면 이어 붙인다)
                status = row["상태"]
                feature.status = status if feature.status.startswith("상태 표") else feature.status
                scope, _, lacking = row["범위"].partition("**없는 것**:")
                feature.scope = (feature.scope + " " + scope).strip()
                feature.lacking = (feature.lacking + " " + lacking).strip()
        elif not line.startswith("|"):
            header = []
    return features


def load_screens(features: dict[str, Feature]) -> None:
    app = (REPO / "frontend/src/App.tsx").read_text("utf-8")
    imports: dict[str, str] = {}
    for names, module in re.findall(r"import \{([^}]+)\} from '\./pages/([^']+)'", app):
        for name in names.split(","):
            imports[name.strip()] = f"frontend/src/pages/{module}.tsx"
    for feature_id, component in re.findall(r"'([A-Z]{3}-\d{2})':\s*(\w+)", app):
        if feature_id in features and component in imports:
            features[feature_id].screen_file = imports[component]
    api = re.compile(r"apiFetch(?:Blob)?(?:<[^()]*?>)?\(\s*[`'\"]([^`'\"]+)[`'\"]")
    for feature in features.values():
        if not feature.screen_file:
            continue
        seen: list[str] = []
        todo = [REPO / feature.screen_file]
        visited: set[Path] = set()
        while todo:  # 화면 파일과, 그 파일이 가져다 쓰는 화면·부품 파일
            path = todo.pop()
            if path in visited or not path.exists():
                continue
            visited.add(path)
            source = path.read_text("utf-8")
            for found in api.findall(source):
                cleaned = re.sub(r"\$\{[^}]*\}", "{…}", found).split("?")[0]
                if cleaned not in seen:
                    seen.append(cleaned)
            for relative in re.findall(r"from '(\.{1,2}/(?:components|pages)?/?[\w/]+)'", source):
                target = (path.parent / relative).with_suffix(".tsx")
                if "src/pages" in str(target) or "src/components" in str(target):
                    todo.append(target)
        feature.apis = sorted(seen)


def ids_in(text: str, known: set[str]) -> list[str]:
    found = []
    for prefix, number in ID.findall(text):
        feature_id = f"{prefix}-{number}"
        if feature_id in known and feature_id not in found:
            found.append(feature_id)
    return found


def load_unit_tests(features: dict[str, Feature]) -> dict[str, list[str]]:
    """테스트 → 기능 ID. 돌려주는 값: "파일::테스트 이름" → ID 목록."""
    known = set(features)
    mapping: dict[str, list[str]] = {}
    for path in sorted((REPO / "backend/tests").glob("test_*.py")):
        source = path.read_text("utf-8")
        module_doc = re.match(r'\s*"""(.*?)"""', source, re.S)
        module_ids = ids_in(module_doc[1], known) if module_doc else []
        for match in re.finditer(
            r'^def (test_\w+)\([^)]*\)[^:]*:\s*\n(?:\s+"""(.*?)""")?', source, re.S | re.M
        ):
            name, doc = match[1], match[2] or ""
            ids = ids_in(name.upper().replace("_", " "), known) or ids_in(doc, known)
            if not ids:  # 이름에 inb05처럼 붙여 쓴 경우
                ids = [
                    i for i in known if re.search(rf"_{i.replace('-', '').lower()}(_|$)", name)
                ]
            ids = ids or module_ids
            key = f"{path.name}::{name}"
            mapping[key] = sorted(ids)
            for feature_id in ids:
                features[feature_id].unit_tests.append(key)
    return mapping


def load_e2e_tests(features: dict[str, Feature]) -> None:
    by_path = {f.path: f for f in features.values()}
    spec = (REPO / "frontend/e2e/screens.spec.ts").read_text("utf-8")
    blocks = re.split(r"\n\s*test\('", spec)[1:]
    for block in blocks:
        title = block.split("'", 1)[0]
        for path in dict.fromkeys(re.findall(r"['`](/[a-z]{3}-\d{2})\b", block)):
            if path in by_path and title not in by_path[path].e2e_tests:
                by_path[path].e2e_tests.append(title)


def load_junit(path: Path | None) -> dict[str, str]:
    """"파일::테스트 이름" → 결과(통과/실패/오류/건너뜀). 매개변수 테스트는 하나라도 실패면 실패."""
    results: dict[str, str] = {}
    if path is None or not path.exists():
        return results
    rank = {"통과": 0, "건너뜀": 1, "실패": 2, "오류": 3}
    for case in ET.parse(path).getroot().iter("testcase"):  # noqa: S314
        file_name = case.get("classname", "").split(".")[-1] + ".py"
        name = re.sub(r"\[.*$", "", case.get("name", ""))
        status = "통과"
        if case.find("failure") is not None:
            status = "실패"
        elif case.find("error") is not None:
            status = "오류"
        elif case.find("skipped") is not None:
            status = "건너뜀"
        key = f"{file_name}::{name}"
        if rank[status] >= rank.get(results.get(key, "통과"), 0):
            results[key] = status
    return results


def junit_totals(path: Path | None) -> dict[str, str]:
    if path is None or not path.exists():
        return {}
    suite = ET.parse(path).getroot()  # noqa: S314
    suite = suite if suite.tag == "testsuite" else suite.find("testsuite")
    assert suite is not None
    tests, failures, errors, skipped = (
        int(suite.get(k, "0")) for k in ("tests", "failures", "errors", "skipped")
    )
    return {
        "실행 시각": suite.get("timestamp", ""),
        "전체": str(tests),
        "통과": str(tests - failures - errors - skipped),
        "실패": str(failures),
        "오류": str(errors),
        "건너뜀": str(skipped),
        "걸린 시간(초)": suite.get("time", ""),
    }


def md_table(headers: list[str], rows: list[list[str]]) -> str:
    def clean(value: str) -> str:
        return str(value).replace("|", "\\|").replace("\n", " ")

    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(clean(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def short(items: list[str], limit: int) -> str:
    if not items:
        return MISSING
    shown = ", ".join(items[:limit])
    return shown if len(items) <= limit else f"{shown} 외 {len(items) - limit}개"


def build(company: str, junit: Path | None, e2e_dirs: list[Path]) -> dict[str, tuple[list[str], list[list[str]]]]:
    features = load_features(company)
    load_screens(features)
    load_unit_tests(features)
    load_e2e_tests(features)
    results = load_junit(junit)
    totals = junit_totals(junit)
    ordered = list(features.values())
    now = datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M")
    out_dir = REPO / "docs" / company / "deliverables"
    out_dir.mkdir(parents=True, exist_ok=True)
    sheets: dict[str, tuple[list[str], list[list[str]]]] = {}

    def unit_result(feature: Feature) -> str:
        if not feature.unit_tests:
            return MISSING
        if not results:
            return f"{len(feature.unit_tests)}개(결과 파일 없음)"
        states = Counter(results.get(t, "결과 없음") for t in feature.unit_tests)
        return ", ".join(f"{k} {v}" for k, v in states.items())

    # ---- 요구사항 추적표
    headers = ["기능 ID", "메뉴", "기능", "요구사항(계획서 요약)", "쪽", "화면 주소", "화면 파일",
               "API(화면이 부르는 주소)", "단위·통합 테스트", "단위·통합 결과", "브라우저 자동 테스트", "상태"]
    rows = [
        [f.id, f.menu, f.name, f.summary, f.page, f.path, f.screen_file or MISSING,
         short(f.apis, 6), f"{len(f.unit_tests)}개" if f.unit_tests else MISSING, unit_result(f),
         short(f.e2e_tests, 3), f.status]
        for f in ordered
    ]
    sheets["요구사항추적표"] = (headers, rows)
    no_unit = [f.id for f in ordered if not f.unit_tests]
    no_e2e = [f.id for f in ordered if not f.e2e_tests]
    no_status = [f.id for f in ordered if f.status.startswith("상태 표")]
    (out_dir / "요구사항추적표.md").write_text(
        f"# 요구사항 추적표 (초안, SF-PM6)\n\n만든 시각: {now} · 만드는 명령: `scripts/dev.sh deliverables` · 손으로 고치지 않는다(다시 만들면 덮어쓴다).\n\n"
        f"기능 {len(ordered)}개. 화면 파일이 있는 기능 {sum(1 for f in ordered if f.screen_file)}개, "
        f"단위·통합 테스트가 이어진 기능 {len(ordered) - len(no_unit)}개, 브라우저 자동 테스트가 여는 기능 {len(ordered) - len(no_e2e)}개.\n\n"
        "읽는 법: API는 그 화면 파일(과 그 화면이 쓰는 부품)이 부르는 주소다"
        "(한 파일에 화면이 여럿 들어 있으면 그 파일의 주소가 모두 나온다). 단위·통합 테스트는 테스트 이름·설명에 그 기능 ID가 적힌 것이다"
        "(ID가 없으면 테스트 파일 설명의 ID). 브라우저 자동 테스트는 그 화면 주소를 여는 테스트다. "
        "읽기 전용 화면 점검(45개 화면을 열어만 보는 묶음)은 모든 기능을 한 번씩 연다(테스트 결과서 참고).\n\n"
        + md_table(headers, rows)
        + "\n\n## 자동으로 찾지 못한 연결\n\n"
        + f"- 단위·통합 테스트에 ID가 적히지 않은 기능: {', '.join(no_unit) or '없음'}\n"
        + f"- 브라우저 자동 테스트(쓰기 포함 묶음)가 열지 않는 기능: {', '.join(no_e2e) or '없음'}\n"
        + f"- 요구사항 문서의 상태 표에 줄이 없는 기능: {', '.join(no_status) or '없음'}\n"
        + "\n## 사람이 채울 칸\n\n화면설계서·프로그램설계서의 문서 번호, 사용자(인수) 테스트 결과는 자동으로 알 수 없다. 양식(SF-PM6)으로 옮길 때 채운다.\n",
        "utf-8",
    )

    # ---- 기능대비표
    headers = ["기능 ID", "메뉴", "기능", "단위프로세스(계획서)", "구분(계획서)", "현재 상태", "구현한 범위", "없는 것"]
    rows = [[f.id, f.menu, f.name, f.process, f.kind, f.status, f.scope or MISSING, f.lacking or "-"] for f in ordered]
    sheets["기능대비표"] = (headers, rows)
    by_kind = Counter(f.kind or "(구분 없음)" for f in ordered)
    by_status = Counter(f.status for f in ordered)
    (out_dir / "기능대비표.md").write_text(
        f"# 기능대비표 (초안, SF-AD3)\n\n만든 시각: {now} · 만드는 명령: `scripts/dev.sh deliverables` · 손으로 고치지 않는다.\n\n"
        f"계획서 구분: {', '.join(f'{k} {v}개' for k, v in sorted(by_kind.items()))}. "
        f"현재 상태: {', '.join(f'{k} {v}개' for k, v in sorted(by_status.items()))}.\n\n"
        "\"구분\"은 계획서 37~40쪽의 값(신규 / 수정 / 기존 활용)이다. 기존 시스템의 기능 목록을 받은 적이 없어 "
        "\"기존 기능과 무엇이 달라지는지\"는 채우지 못했다(사람이 채울 칸). \"구현한 범위\"와 \"없는 것\"은 요구사항 문서의 상태 표에서 옮긴 것이다.\n\n"
        + md_table(headers, rows) + "\n",
        "utf-8",
    )

    # ---- 테스트 결과서
    by_file: dict[str, Counter[str]] = defaultdict(Counter)
    for key, status in results.items():
        by_file[key.split("::")[0]][status] += 1
    file_headers = ["테스트 파일", "테스트 수", "통과", "실패", "오류", "건너뜀"]
    file_rows = [
        [name, str(sum(c.values())), str(c["통과"]), str(c["실패"]), str(c["오류"]), str(c["건너뜀"])]
        for name, c in sorted(by_file.items())
    ]
    feature_headers = ["기능 ID", "기능", "단위·통합 테스트 수", "결과", "브라우저 자동 테스트"]
    feature_rows = [[f.id, f.name, str(len(f.unit_tests)), unit_result(f), short(f.e2e_tests, 4)] for f in ordered]
    e2e_headers = ["묶음(결과 폴더)", "번호", "화면·내용", "결과", "시간(초)", "캡처 파일"]
    e2e_rows: list[list[str]] = []
    e2e_summary: list[str] = []
    for directory in e2e_dirs:
        result_file = directory / "results.json"
        if not result_file.exists():
            e2e_summary.append(f"- `{directory}`: results.json 없음")
            continue
        data = json.loads(result_file.read_text("utf-8"))
        real = directory.name.startswith("readonly-real")
        e2e_summary.append(
            f"- `{directory}`: 전체 {len(data['rows'])}개, 통과 {data['passed']}, 실패 {data['failed']}. "
            f"결과표 `{directory}/index.html`, 캡처는 같은 폴더의 `<번호>.png`"
            + (
                " — **실제 데이터 환경**에서 화면을 열어만 본 점검이다(자료를 만들거나 고치지 않는다). "
                "캡처에 실제 자료가 보이므로 보고 자료와 저장소에 넣지 않는다"
                if real
                else ""
            )
        )
        for row in data["rows"]:
            e2e_rows.append([directory.name, row["number"], row["name"], row["status"], row["seconds"],
                             f"{row['number']}.png"])
    sheets["단위통합_파일별"] = (file_headers, file_rows)
    sheets["단위통합_기능별"] = (feature_headers, feature_rows)
    sheets["브라우저테스트"] = (e2e_headers, e2e_rows)
    total_line = ", ".join(f"{k} {v}" for k, v in totals.items()) if totals else "결과 파일(JUnit XML)이 없다 — `scripts/dev.sh deliverables`로 만든다"
    (out_dir / "테스트결과서.md").write_text(
        f"# 단위·통합 테스트 결과서 (초안, SF-CD1·SF-TI1)\n\n만든 시각: {now} · 만드는 명령: `scripts/dev.sh deliverables` · 손으로 고치지 않는다.\n\n"
        "가상(synthetic) 데이터와 테스트 전용 DB에서 돌린 결과다. 실제 회사 데이터로 돌린 것은 2절의 "
        "`readonly-real` 묶음(화면을 열어만 보는 점검) 하나뿐이다.\n\n"
        "## 1. 단위·통합 테스트 (pytest, 백엔드)\n\n"
        "API를 실제 PostgreSQL(테스트 전용 DB)에 붙여 부르는 테스트가 대부분이라 단위와 통합을 나누지 않고 한 묶음으로 센다.\n\n"
        f"합계: {total_line}\n\n### 테스트 파일별\n\n" + (md_table(file_headers, file_rows) if file_rows else MISSING)
        + "\n\n### 기능별\n\n" + md_table(feature_headers, feature_rows)
        + "\n\n## 2. 브라우저 자동 테스트 (Playwright)\n\n"
        "캡처와 결과표는 저장소 밖 폴더에 있다(커밋하지 않는다). 묶음: 이름에 `readonly`가 있으면 45개 화면을 열어만 보는 점검"
        "(`readonly-synthetic`은 가상 환경, `readonly-real`은 실제 데이터 환경), "
        "`prod`가 있으면 배포용 이미지로 띄운 스택에서 돌린 것, 그 밖은 테스트 전용 스택에서 돌린 것이다.\n\n"
        + ("\n".join(e2e_summary) if e2e_summary else "결과 폴더를 주지 않았다.")
        + "\n\n" + (md_table(e2e_headers, e2e_rows) if e2e_rows else "")
        + "\n\n## 3. 이 문서에 없는 것\n\n- 사용자(인수) 테스트 결과: 사람이 한다.\n- 실제 데이터 환경에서 자료를 등록·수정하는 테스트(실제 환경에서는 화면을 열어만 본다).\n- 성능·부하 시험.\n",
        "utf-8",
    )
    (out_dir / "README.md").write_text(
        "# 산출물 초안 (자동 생성)\n\n"
        f"만든 시각: {now}. 만드는 명령 하나: `scripts/dev.sh deliverables` "
        "(백엔드 테스트를 돌려 결과 파일을 만들고, 가장 최근의 브라우저 자동 테스트 결과 폴더를 찾아 표를 만든다).\n\n"
        + md_table(
            ["파일", "계획서의 산출물(양식)", "내용"],
            [
                ["요구사항추적표.md", "요구사항추적표 (SF-PM6)", "기능 ID → 요구사항 → 화면 → API → 테스트 → 상태"],
                ["기능대비표.md", "기능대비표 (SF-AD3)", "계획서의 구분(신규·수정·기존 활용)과 현재 구현 범위"],
                ["테스트결과서.md", "단위테스트결과서 (SF-CD1), 통합테스트결과서 (SF-TI1)", "테스트 수·통과·실패, 브라우저 테스트 캡처 위치"],
                ["산출물_초안.xlsx", "위 세 가지", "같은 표를 시트로"],
            ],
        )
        + "\n\n이 폴더의 파일은 손으로 고치지 않는다(다시 만들면 덮어쓴다). 정해진 양식으로 옮기는 일, 설계서 번호, 기존 시스템과의 차이, "
        "사용자 테스트처럼 자동으로 알 수 없는 칸은 사람이 채운다.\n\n"
        "아직 자동으로 만들지 않는 산출물: 현행업무분석서, 요구사항정의서, 개선업무설계서, 아키텍처설계서, 화면설계서, 프로그램설계서, "
        "데이터베이스설계서, 시스템전환결과서, 매뉴얼, 운영현황보고서, 월간보고서, 회의록.\n",
        "utf-8",
    )
    return sheets


def write_xlsx(path: Path, sheets: dict[str, tuple[list[str], list[list[str]]]]) -> bool:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font
    except ImportError:
        return False
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, (headers, rows) in sheets.items():
        sheet = workbook.create_sheet(title[:31])
        sheet.append(headers)
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for row in rows:
            sheet.append(row)
        sheet.freeze_panes = "A2"
        for index, header in enumerate(headers, start=1):
            longest = max([len(header)] + [len(str(r[index - 1])) for r in rows[:200]])
            sheet.column_dimensions[sheet.cell(1, index).column_letter].width = min(60, max(10, longest + 2))
        for line in sheet.iter_rows(min_row=2):
            for cell in line:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
    workbook.save(path)
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--company", required=True)
    parser.add_argument("--junit", type=Path)
    parser.add_argument("--e2e", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not (REPO / "docs" / args.company / "requirements.md").exists():
        print(f"요구사항 문서가 없습니다: docs/{args.company}/requirements.md", file=sys.stderr)
        return 2
    sheets = build(args.company, args.junit, args.e2e)
    out_dir = REPO / "docs" / args.company / "deliverables"
    made = write_xlsx(out_dir / "산출물_초안.xlsx", sheets)
    print(f"산출물 초안: {out_dir} (엑셀 {'만듦' if made else '건너뜀: openpyxl 없음'})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
