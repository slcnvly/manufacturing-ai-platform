"""check_features_sync.py 테스트 (표준 라이브러리 unittest).

실행: python -m unittest discover -s scripts -p 'test_*.py'
"""

import json
import tempfile
import unittest
from pathlib import Path

from check_features_sync import (
    EXPECTED_COUNT,
    Feature,
    check,
    check_repository,
    parse_requirements,
)

SAMPLE_MD = """# 요구사항

## 기능 목록 (45개)

| ID | 상위 메뉴 | 기능 | V1 수준 | 비고 | 상태 |
|---|---|---|---|---|---|
| DSH-01 | AI 대시보드 | 생산현황 분석 | B | 실시간은 V2 | 미착수 |
| ADM-01 | 사용자/시스템관리 | 사용자 관리 | A | | 미착수 |

## 메뉴 외 요구사항

| ID | 요구사항 | V1 처리 | 상태 |
|---|---|---|---|
| PERF-01 | 인식률 | 측정 | 미착수 |
| XYZ-99 | 다른 표 | 무시 | 미착수 |
"""


def _features(n: int = EXPECTED_COUNT) -> list[Feature]:
    return [Feature(f"AAA-{i:02d}", "메뉴", f"기능{i}") for i in range(1, n + 1)]


def _paths(features: list[Feature]) -> list[str]:
    return [f"/{f.id.lower()}" for f in features]


class ParseTest(unittest.TestCase):
    def test_reads_only_feature_table(self) -> None:
        self.assertEqual(
            parse_requirements(SAMPLE_MD),
            [
                Feature("DSH-01", "AI 대시보드", "생산현황 분석"),
                Feature("ADM-01", "사용자/시스템관리", "사용자 관리"),
            ],
        )


class CheckTest(unittest.TestCase):
    def test_identical_lists_pass(self) -> None:
        features = _features()
        self.assertEqual(check(features, list(features), _paths(features)), [])

    def test_missing_and_extra_ids_fail(self) -> None:
        req = _features()
        feat = req[:-1] + [Feature("ZZZ-01", "메뉴", "추가")]
        errors = check(req, feat, _paths(feat))
        self.assertIn("features.json에 없는 ID: AAA-45", errors)
        self.assertIn("requirements.md에 없는 ID: ZZZ-01", errors)

    def test_menu_and_name_mismatch_fail(self) -> None:
        req = _features()
        feat = list(req)
        feat[0] = Feature("AAA-01", "다른 메뉴", "다른 기능")
        errors = check(req, feat, _paths(feat))
        self.assertEqual(len(errors), 2)
        self.assertTrue(errors[0].startswith("AAA-01: 상위 메뉴 불일치"))
        self.assertTrue(errors[1].startswith("AAA-01: 기능명 불일치"))

    def test_wrong_count_and_duplicate_id_fail(self) -> None:
        req = _features(44) + [_features(1)[0]]
        errors = check(req, req, _paths(req))
        self.assertTrue(any("중복 ID AAA-01" in e for e in errors))

    def test_duplicate_or_relative_path_fail(self) -> None:
        features = _features()
        paths = _paths(features)
        paths[1] = paths[0]
        paths[2] = "relative"
        errors = check(features, features, paths)
        self.assertTrue(any("중복 경로" in e for e in errors))
        self.assertTrue(any("'/'로 시작하지 않는" in e for e in errors))


class NumberedSectionTest(unittest.TestCase):
    """회사 계획서를 요약한 문서의 기능 표("## 7. 기능 45개")와 메뉴 이름 대응."""

    MD = """## 7. 기능 45개 (37~40쪽)

- 메뉴 이름 대응: 자료관리 → 데이터허브관리 (계획서의 표기 → 화면 메뉴 이름)

| ID | 모듈 | 기능 | 상세 요약 |
|---|---|---|---|
| HUB-01 | 자료관리 | 데이터통합관리 | 요약 |
| DSH-01 | AI 대시보드 | 생산현황 분석 | 요약 |

## 8. 다음 절

| HUB-02 | 자료관리 | 무시 | 요약 |
"""

    def test_reads_numbered_section_and_applies_declared_alias(self) -> None:
        self.assertEqual(
            parse_requirements(self.MD),
            [
                Feature("HUB-01", "데이터허브관리", "데이터통합관리"),
                Feature("DSH-01", "AI 대시보드", "생산현황 분석"),
            ],
        )

    def test_undeclared_menu_difference_stays_a_mismatch(self) -> None:
        without_alias = self.MD.replace("- 메뉴 이름 대응: 자료관리 → 데이터허브관리", "- 설명")
        self.assertEqual(parse_requirements(without_alias)[0].menu, "자료관리")


class RepositoryRuleTest(unittest.TestCase):
    """회사가 있는 브랜치는 그 회사 문서와 견주고, 회사가 없는 브랜치는 features.json만 본다."""

    FEATURES_JSON = json.dumps(
        [
            {"id": f.id, "menu": f.menu, "name": f.name, "path": f"/{f.id.lower()}"}
            for f in _features()
        ],
        ensure_ascii=False,
    )

    def repo(self, tmp: str, companies: dict[str, str | None]) -> Path:
        root = Path(tmp)
        (root / "frontend/src").mkdir(parents=True)
        (root / "frontend/src/features.json").write_text(self.FEATURES_JSON, encoding="utf-8")
        (root / "backend/app/companies").mkdir(parents=True)
        for company, document in companies.items():
            (root / "backend/app/companies" / company).mkdir()
            (root / "backend/app/companies" / company / "profile.py").write_text("")
            if document is not None:
                (root / "docs" / company).mkdir(parents=True)
                (root / "docs" / company / "requirements.md").write_text(document, encoding="utf-8")
        return root

    def table(self, features: list[Feature]) -> str:
        rows = "\n".join(f"| {f.id} | {f.menu} | {f.name} | A |" for f in features)
        return f"## 기능 목록 (45개)\n\n| ID | 상위 메뉴 | 기능 | 수준 |\n|---|---|---|---|\n{rows}\n"

    def test_branch_without_company_checks_features_json_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(check_repository(self.repo(tmp, {})), ([], 0))

    def test_company_branch_compares_its_document(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.repo(tmp, {"acme": self.table(_features())})
            self.assertEqual(check_repository(root), ([], 1))

    def test_company_document_out_of_sync_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.repo(tmp, {"acme": self.table(_features()[:-1])})
            errors, documents = check_repository(root)
        self.assertEqual(documents, 1)
        self.assertTrue(any("features.json" in e or "기능 44개" in e for e in errors))
        self.assertTrue(all(e.startswith("docs/acme/requirements.md — ") for e in errors))

    def test_company_without_document_stops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self.repo(tmp, {"acme": None})
            with self.assertRaises(SystemExit):
                check_repository(root)


class RepositoryTest(unittest.TestCase):
    def test_repository_files_are_in_sync(self) -> None:
        self.assertEqual(check_repository()[0], [])


if __name__ == "__main__":
    unittest.main()
