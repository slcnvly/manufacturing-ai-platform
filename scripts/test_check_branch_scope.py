"""check_branch_scope.py 테스트 (표준 라이브러리 unittest).

회사 이름은 지어낸 것(alpha, beta)을 쓴다. 실행: python -m unittest discover -s scripts -p 'test_*.py'
"""

import tempfile
import unittest
from pathlib import Path

from check_branch_scope import (
    LINE_PRAGMA,
    NAMES_PATH,
    Scope,
    branch_scope,
    find_problems,
    read_registry,
    tracked_files,
)

REGISTRY = {"alpha": ("alpha", "알파사"), "beta": ("beta", "베타사")}
LEGACY = "backend/alembic/versions/0011_company_data_kind.py"


def make_repo(root: Path, company: str, files: dict[str, str]) -> list[str]:
    files = {".env.example": f"POSTGRES_USER=app\nCOMPANY={company}\n", **files}
    for path, text in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return sorted(files)


class RegistryTest(unittest.TestCase):
    def test_names_are_stored_reversed(self) -> None:
        registry = read_registry("# 설명\nahpla 사파알\n\nateb 사타베\n")
        self.assertEqual(registry, REGISTRY)

    def test_real_registry_has_code_first_and_no_duplicates(self) -> None:
        registry = read_registry(NAMES_PATH.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(registry), 2)
        for code, names in registry.items():
            self.assertEqual(names[0], code)
            self.assertRegex(code, r"^[a-z][a-z0-9_]{1,15}$")


class ScopeTest(unittest.TestCase):
    def test_company_branch_forbids_only_other_companies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            make_repo(Path(tmp), "alpha", {})
            scope = branch_scope(Path(tmp), REGISTRY)
        self.assertEqual(scope.company, "alpha")
        self.assertEqual(set(scope.forbidden), {"beta"})

    def test_common_branch_forbids_every_company(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            make_repo(Path(tmp), "testco", {"backend/tests/company_fixtures/testco/profile.py": ""})
            scope = branch_scope(Path(tmp), REGISTRY)
        self.assertIsNone(scope.company)
        self.assertEqual(set(scope.forbidden), {"alpha", "beta"})

    def test_unknown_company_value_stops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            make_repo(Path(tmp), "gamma", {})
            with self.assertRaises(SystemExit):
                branch_scope(Path(tmp), REGISTRY)


class FindProblemsTest(unittest.TestCase):
    def check(self, company: str | None, files: dict[str, str]) -> list[str]:
        forbidden = {code: names for code, names in REGISTRY.items() if code != company}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            listed = make_repo(root, company or "testco", files)
            return find_problems(root, Scope(company, forbidden), listed)

    def test_company_branch_with_only_its_own_files_passes(self) -> None:
        problems = self.check(
            "alpha",
            {
                "backend/app/companies/alpha/profile.py": 'display_name="알파사"\n',
                "docs/alpha/requirements.md": "알파사 요구사항\n",
            },
        )
        self.assertEqual(problems, [])

    def test_other_company_folder_fails(self) -> None:
        problems = self.check(
            "alpha",
            {
                "backend/app/companies/alpha/profile.py": "",
                "backend/app/companies/beta/profile.py": "",
            },
        )
        self.assertEqual(len(problems), 1)
        self.assertIn("경로에 다른 회사의 코드", problems[0])

    def test_other_company_name_in_content_fails_with_line_number(self) -> None:
        problems = self.check(
            "alpha",
            {"backend/app/companies/alpha/profile.py": "", "README.md": "첫 줄\n베타사 안내\nBETA\n"},
        )
        self.assertEqual(
            problems,
            [
                "README.md:2: 다른 회사의 코드·이름이 있습니다.",
                "README.md:3: 다른 회사의 코드·이름이 있습니다.",
            ],
        )

    def test_company_branch_without_its_folder_fails(self) -> None:
        problems = self.check("alpha", {"README.md": "안내\n"})
        self.assertEqual(len(problems), 1)
        self.assertIn("회사 폴더가 없습니다", problems[0])

    def test_common_branch_fails_on_any_company(self) -> None:
        problems = self.check(None, {"backend/app/x.py": "# 알파사\n", "deploy/beta/a.env": "A=1\n"})
        self.assertEqual(len(problems), 2)

    def test_internal_docs_are_allowed_only_on_common_branch(self) -> None:
        docs = {"docs/decisions.md": "알파사와 베타사\n", "docs/tasks/07-beta-baseline.md": "베타사\n"}
        self.assertEqual(self.check(None, docs), [])
        company = self.check("alpha", {"backend/app/companies/alpha/profile.py": "", **docs})
        self.assertEqual(len(company), 3)  # 내용 2곳 + 파일 이름 1곳

    def test_company_folder_is_not_allowed_even_under_internal_docs(self) -> None:
        problems = self.check(None, {"docs/demo/beta/script.md": "시연\n"})
        self.assertEqual(len(problems), 1)

    def test_legacy_migration_and_marked_lines_are_exceptions(self) -> None:
        problems = self.check(
            "alpha",
            {
                "backend/app/companies/alpha/profile.py": "",
                LEGACY: "old = ('synthetic', 'beta')\n",
                "backend/tests/test_migration.py": f'OLD = ["beta"]  # {LINE_PRAGMA}\n',
                "backend/alembic/versions/0099_new.py": "# beta\n",
            },
        )
        self.assertEqual(
            problems, ["backend/alembic/versions/0099_new.py:1: 다른 회사의 코드·이름이 있습니다."]
        )


class TrackedFilesTest(unittest.TestCase):
    def test_without_git_skips_hidden_and_generated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_repo(
                root,
                "alpha",
                {
                    ".env": "COMPANY=beta\n",
                    "frontend/node_modules/x/index.js": "",
                    "backend/.synthetic/a.txt": "",
                    ".github/workflows/ci.yml": "",
                    "backend/app/main.py": "",
                },
            )
            files = tracked_files(root)
        self.assertEqual(files, [".env.example", ".github/workflows/ci.yml", "backend/app/main.py"])


if __name__ == "__main__":
    unittest.main()
