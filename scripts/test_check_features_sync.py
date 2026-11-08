"""check_features_sync.py 테스트 (표준 라이브러리 unittest).

실행: python -m unittest discover -s scripts -p 'test_*.py'
"""

import unittest

from check_features_sync import (
    EXPECTED_COUNT,
    FEATURES_PATH,
    REQUIREMENTS_PATH,
    Feature,
    check,
    parse_features_json,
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


class RepositoryTest(unittest.TestCase):
    def test_repository_files_are_in_sync(self) -> None:
        requirements = parse_requirements(REQUIREMENTS_PATH.read_text(encoding="utf-8"))
        features, paths = parse_features_json(FEATURES_PATH.read_text(encoding="utf-8"))
        self.assertEqual(check(requirements, features, paths), [])


if __name__ == "__main__":
    unittest.main()
