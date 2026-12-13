"""check_frontend_bundle.sh 테스트 (표준 라이브러리 unittest, bash 스크립트를 임시 저장소에서 실행).

회사 이름은 지어낸 것(alpha, beta)을 쓴다. 실행: python -m unittest discover -s scripts -p 'test_*.py'
"""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
# 회사 목록 파일은 글자를 뒤집어 적는다: alpha 알파사 / beta 베타사
NAMES = "# 설명\nahpla 사파알\n\nateb 사타베\n"


def make_repo(root: Path, env_example: str | None, names: str | None = NAMES) -> None:
    (root / "scripts").mkdir(parents=True)
    for name in ("check_frontend_bundle.sh", "company_scope.sh"):
        shutil.copy(SCRIPTS / name, root / "scripts" / name)
    if names is not None:
        (root / "scripts" / "company_names.txt").write_text(names, encoding="utf-8")
    if env_example is not None:
        (root / ".env.example").write_text(env_example, encoding="utf-8")
    (root / "backend" / "tests" / "company_fixtures" / "testco").mkdir(parents=True)


def make_bundle(root: Path, js: str | None) -> Path:
    dist = root / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html></html>", encoding="utf-8")
    if js is not None:
        (dist / "assets" / "index-abc.js").write_text(js, encoding="utf-8")
    return dist


def run(root: Path, target: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(root / "scripts" / "check_frontend_bundle.sh"), str(target)],
        capture_output=True,
        text=True,
        check=False,
    )


class CompanyBranchTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_own_company_code_passes(self) -> None:
        """자기 회사의 코드(회사 전용 화면의 경로)는 들어 있어도 통과한다."""
        make_repo(self.root, "POSTGRES_USER=app\nCOMPANY=alpha\n")
        dist = make_bundle(self.root, 'x=Object.assign({"./alpha/screens.tsx":G})')
        result = run(self.root, dist)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[통과]", result.stdout)
        self.assertIn("alpha", result.stdout)

    def test_other_company_code_fails(self) -> None:
        make_repo(self.root, "COMPANY=alpha\n")
        dist = make_bundle(self.root, 'x=Object.assign({"./beta/screens.tsx":G})')
        result = run(self.root, dist)
        self.assertEqual(result.returncode, 1)
        self.assertIn("[실패]", result.stderr)
        self.assertIn("beta(1번)", result.stderr)

    def test_other_company_name_fails_even_once(self) -> None:
        """코드가 아니라 표시 이름이 한 번만 나와도 실패한다(묶음 파일이 아닌 정적 파일에서도)."""
        make_repo(self.root, "COMPANY=alpha\n")
        dist = make_bundle(self.root, 'x="./alpha/screens.tsx"')
        (dist / "index.html").write_text("<title>베타사</title>", encoding="utf-8")
        result = run(self.root, dist)
        self.assertEqual(result.returncode, 1)
        self.assertIn("index.html", result.stderr)

    def test_which_company_is_allowed_follows_the_setting(self) -> None:
        """허용되는 회사는 설정에서 온다: 같은 묶음이 다른 회사 브랜치에서는 실패한다."""
        make_repo(self.root, "COMPANY=beta\n")
        dist = make_bundle(self.root, 'x=Object.assign({"./alpha/screens.tsx":G})')
        self.assertEqual(run(self.root, dist).returncode, 1)


class CommonBranchTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        make_repo(self.root, "COMPANY=testco\n")

    def test_no_company_passes(self) -> None:
        result = run(self.root, make_bundle(self.root, "x=Object.assign({})"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("공통 브랜치", result.stdout)

    def test_any_company_fails(self) -> None:
        for word in ("alpha", "beta", "알파사"):
            with self.subTest(word=word):
                shutil.rmtree(self.root / "dist", ignore_errors=True)
                result = run(self.root, make_bundle(self.root, f'x="{word}"'))
                self.assertEqual(result.returncode, 1)


class CannotReadSettingTest(unittest.TestCase):
    """회사 설정을 읽지 못하면 통과로 치지 않는다(종료 코드 2, 통과 문구 없음)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def assert_refused(self, result: subprocess.CompletedProcess[str]) -> None:
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertNotIn("[통과]", result.stdout)

    def test_no_env_example(self) -> None:
        make_repo(self.root, None)
        self.assert_refused(run(self.root, make_bundle(self.root, "x=1")))

    def test_no_company_line(self) -> None:
        make_repo(self.root, "POSTGRES_USER=app\n# COMPANY=alpha\n")
        self.assert_refused(run(self.root, make_bundle(self.root, "x=1")))

    def test_empty_company_value(self) -> None:
        make_repo(self.root, "COMPANY=\n")
        self.assert_refused(run(self.root, make_bundle(self.root, "x=1")))

    def test_unknown_company(self) -> None:
        make_repo(self.root, "COMPANY=gamma\n")
        self.assert_refused(run(self.root, make_bundle(self.root, "x=1")))

    def test_no_company_list(self) -> None:
        make_repo(self.root, "COMPANY=alpha\n", names=None)
        self.assert_refused(run(self.root, make_bundle(self.root, "x=1")))

    def test_company_list_without_other_company(self) -> None:
        make_repo(self.root, "COMPANY=alpha\n", names="ahpla 사파알\n")
        self.assert_refused(run(self.root, make_bundle(self.root, "x=1")))

    def test_missing_or_empty_bundle(self) -> None:
        make_repo(self.root, "COMPANY=alpha\n")
        self.assert_refused(run(self.root, self.root / "no-such-dir"))
        self.assert_refused(run(self.root, make_bundle(self.root, None)))


if __name__ == "__main__":
    unittest.main()
