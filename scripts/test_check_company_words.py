"""check_company_words.py 테스트 (표준 라이브러리 unittest).

실행: python -m unittest discover -s scripts -p 'test_*.py'
"""

import json
import tempfile
import unittest
from pathlib import Path

from check_company_words import (
    BASELINE_PATH,
    COMPANIES_DIR,
    EXEMPT_DIRS,
    common_files,
    company_words,
    compare,
    exempt_dirs,
    scan,
)


class CompareTest(unittest.TestCase):
    def test_same_as_baseline_passes(self) -> None:
        found = {"a.py": {"말": 2}}
        self.assertEqual(compare(found, {"a.py": {"말": 2}}), [])

    def test_new_word_in_common_code_fails(self) -> None:
        problems = compare({"a.py": {"말": 1}}, {})
        self.assertEqual(len(problems), 1)
        self.assertIn("회사 프로필이나 회사별 폴더로", problems[0])

    def test_more_than_baseline_fails(self) -> None:
        self.assertEqual(len(compare({"a.py": {"말": 3}}, {"a.py": {"말": 2}})), 1)

    def test_baseline_must_shrink_when_cleaned(self) -> None:
        problems = compare({}, {"a.py": {"말": 2}})
        self.assertEqual(len(problems), 1)
        self.assertIn("줄이세요", problems[0])


class ScanTest(unittest.TestCase):
    def test_scan_counts_words_and_company_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            file = root / "common.py"
            file.write_text("x = '가나'  # 가나, alpha\n", encoding="utf-8")
            clean = root / "clean.py"
            clean.write_text("y = 1\n", encoding="utf-8")
            found = scan({"alpha": ("가나",)}, [file, clean], root)
        self.assertEqual(found, {"common.py": {"가나": 2, "alpha": 1}})

    def test_company_words_reads_vocabulary_without_importing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            company = Path(tmp) / "alpha"
            company.mkdir()
            (company / "vocabulary.py").write_text(
                'COMPANY_ONLY_WORDS: tuple[str, ...] = ("가나", "다라")\n', encoding="utf-8"
            )
            self.assertEqual(company_words(Path(tmp)), {"alpha": ("가나", "다라")})


class RepositoryTest(unittest.TestCase):
    """저장소 실제 상태: 공통 코드의 회사 고유 말이 목록보다 늘지 않았다."""

    def test_every_company_has_words(self) -> None:
        # 이 브랜치에 들어 있는 회사(회사 브랜치는 하나, 공통만 있는 main은 없음)마다 말 목록이 있다
        words = company_words()
        installed = {path.parent.name for path in COMPANIES_DIR.glob("*/profile.py")}
        self.assertEqual(set(words), installed)
        for company, group in words.items():
            self.assertTrue(group, company)

    def test_company_folders_are_the_only_exemption(self) -> None:
        files = {f.as_posix() for f in common_files()}
        # 회사마다의 생성기 폴더 포함
        self.assertEqual(len(exempt_dirs()), len(EXEMPT_DIRS) + len(company_words()))
        for exempt in exempt_dirs():
            self.assertFalse([f for f in files if f"/{exempt}/" in f], exempt)

    def test_common_code_matches_baseline(self) -> None:
        baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        problems = compare(scan(company_words(), common_files()), baseline)
        self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
