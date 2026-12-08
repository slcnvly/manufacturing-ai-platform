"""두 회사 분리 테스트 (ADM-04, AGT-01 — decisions.md 2026-11-21 "두 회사의 완전 분리").

회사마다 DB가 따로다. 이 테스트는 테스트 서버에 두 번째 DB(이름이 `_test`로 끝남)를 만들어
"회사 A 설정 + 회사 A DB", "회사 B 설정 + 회사 B DB"가 서로의 데이터를 볼 수 없음을 확인한다.
데이터는 모두 synthetic(가상)이다.

회사 A·B는 이 실행 환경에 들어 있는 회사 가운데 둘이다(회사 이름은 적지 않는다). 회사가 하나만
있는 브랜치에서는 그 회사와 테스트 전용 회사로 돈다.
"""

import json
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.orm import Session

from app.company import CompanyConfigError, installed_companies, load_profile
from app.config import Settings, get_settings
from app.data_environment import DataEnvironmentMismatch, check_or_claim, precheck
from app.models import Customer, Item
from tests.conftest import TEST_BASE_URL
from tests.helpers import create_user, execute, login_ok
from tests.order_helpers import override_settings

A, B = installed_companies()[:2]
# 테스트 전용 회사 폴더(따로 띄운 프로세스에서도 회사 목록에 붙인다)
COMPANY_FIXTURES = str(Path(__file__).resolve().parent / "company_fixtures")
SECOND_DB_SUFFIX = "_company_b_test"


# ---------------------------------------------------------------- 두 번째 테스트 DB


@pytest.fixture(scope="module")
def second_engine(test_database_url: str) -> Iterator[Engine]:
    """회사 B용 테스트 DB. 이름은 `<기존 이름>_company_b_test`(안전장치 규칙: `_test`로 끝남)."""
    from alembic import command
    from alembic.config import Config

    from app.db import create_db_engine
    from tests.conftest import BACKEND_DIR

    url = make_url(test_database_url)
    assert url.database is not None and url.database.endswith("_test")
    name = url.database.removesuffix("_test") + SECOND_DB_SUFFIX
    assert name.endswith("_test") and name != url.database
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    second_url = url.set(database=name).render_as_string(hide_password=False)
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.attributes["database_url"] = second_url
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")
    engine = create_db_engine(second_url)
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
        admin.dispose()


def _seed(engine: Engine, prefix: str) -> None:
    """회사마다 다른 표시가 붙은 가상 기준정보."""
    with Session(engine) as db:
        db.add(
            Item(
                item_code=f"{prefix}-ITEM",
                item_name=f"{prefix} 품목",
                default_unit="EA",
                data_source="synthetic",
            )
        )
        db.add(
            Customer(
                customer_code=f"{prefix}-CUST",
                customer_name=f"{prefix} 거래처",
                data_source="synthetic",
            )
        )
        db.commit()


def _client_for(engine: Engine) -> TestClient:
    from app.db import get_engine
    from app.main import app

    app.dependency_overrides[get_engine] = lambda: engine
    return TestClient(app, base_url=TEST_BASE_URL)


@pytest.fixture
def two_companies(test_engine: Engine, second_engine: Engine) -> Iterator[dict[str, Engine]]:
    from app.main import app

    execute(second_engine, "TRUNCATE items, customers, sessions, users, audit_logs CASCADE")
    execute(second_engine, "TRUNCATE system_environment")
    check_or_claim(test_engine, A, "synthetic")
    check_or_claim(second_engine, B, "synthetic")
    _seed(test_engine, "AAA")
    _seed(second_engine, "BBB")
    yield {A: test_engine, B: second_engine}
    app.dependency_overrides.clear()


# ---------------------------------------------------------------- 기동 거부


def test_crossed_company_and_database_is_refused_before_migration(
    two_companies: dict[str, Engine],
) -> None:
    """ADM-04: 회사 설정과 DB가 엇갈리면 사전 검사·기동 검사 모두 거부, 맞으면 통과."""
    for company, engine in two_companies.items():
        assert "통과" in precheck(engine, company, "synthetic")
        assert "확인" in check_or_claim(engine, company, "synthetic")
    for company, other in ((A, B), (B, A)):
        with pytest.raises(DataEnvironmentMismatch, match="설정된 회사"):
            precheck(two_companies[other], company, "synthetic")
        with pytest.raises(DataEnvironmentMismatch, match="설정된 회사"):
            check_or_claim(two_companies[other], company, "synthetic")


# ---------------------------------------------------------------- 상대 회사 데이터 조회 불가


def test_each_company_sees_only_its_own_data(two_companies: dict[str, Engine]) -> None:
    """ADM-04: 회사 설정을 바꿔 가며 조회해도 상대 회사 DB의 데이터와 회사 이름이 나오지 않는다."""
    seen: dict[str, str] = {}
    for company, own, other in ((A, "AAA", "BBB"), (B, "BBB", "AAA")):
        engine = two_companies[company]
        create_user(engine, f"admin-{own.lower()}", role="admin")
        other_name = load_profile(B if company == A else A).display_name
        with override_settings(company=company), _client_for(engine) as client:
            login_ok(client, f"admin-{own.lower()}")
            texts = [
                client.get("/auth/me").text,
                client.get("/mst/items").text,
                client.get("/mst/customers").text,
                client.get("/hub/dashboard").text,
                client.get("/admin/users").text,
            ]
            joined = "\n".join(texts)
            assert f"{own}-ITEM" in joined and f"{own}-CUST" in joined
            assert other not in joined
            assert other_name not in joined
            assert load_profile(company).display_name in texts[0]
            seen[company] = joined
    assert "AAA-ITEM" not in seen[B] and "BBB-ITEM" not in seen[A]


def test_session_of_one_company_is_not_valid_in_the_other(
    two_companies: dict[str, Engine],
) -> None:
    """ADM-04: 로그인 계정·세션은 회사 DB 안에 있다. 한 회사의 세션 쿠키는 다른 회사에서 401."""
    create_user(two_companies[A], "admin-a", role="admin")
    with override_settings(company=A), _client_for(two_companies[A]) as client_a:
        login_ok(client_a, "admin-a")
        assert client_a.get("/auth/me").status_code == 200
        cookies = dict(client_a.cookies)
    assert cookies
    with override_settings(company=B), _client_for(two_companies[B]) as client_b:
        for name, value in cookies.items():
            client_b.cookies.set(name, value)
        assert client_b.get("/auth/me").status_code == 401
        assert client_b.get("/mst/items").status_code == 401
        # 같은 아이디·비밀번호로도 로그인되지 않는다(계정이 그 DB에 없다)
        from tests.helpers import login

        assert login(client_b, "admin-a").status_code == 401


def test_agent_tools_return_only_own_company_rows(two_companies: dict[str, Engine]) -> None:
    """AGT-01: Agent 도구는 접속한 회사 DB만 읽는다. 상대 회사의 기준정보는 0건."""
    from app.agent_tools import ToolContext, run_tool

    found: dict[str, dict[str, list[str]]] = {}
    for company, own in ((A, "AAA"), (B, "BBB")):
        engine = two_companies[company]
        user_id = create_user(engine, f"agent-{own.lower()}", role="admin")
        ctx = ToolContext(
            engine=engine,
            user_id=user_id,
            data_environment="synthetic",
            max_result_chars=12_000,
            remaining_ms=10_000,
        )
        found[company] = {}
        for query in ("AAA", "BBB"):
            codes: list[str] = []
            for kind in ("item", "customer"):
                arguments = json.dumps({"kind": kind, "query": query})
                outcome = run_tool("lookup_master", arguments, ctx)
                assert outcome.status == "ok"
                codes += [row["code"] for row in outcome.output["rows"]]
            found[company][query] = sorted(codes)
    # 자기 회사 것은 찾고, 상대 회사 것은 0건
    assert found[A] == {"AAA": ["AAA-CUST", "AAA-ITEM"], "BBB": []}
    assert found[B] == {"AAA": [], "BBB": ["BBB-CUST", "BBB-ITEM"]}


# ---------------------------------------------------------------- 실행 환경에 다른 회사 설정이 없다


def test_only_configured_company_profile_is_imported() -> None:
    """ADM-04: 설정된 회사의 프로필 모듈만 import한다(다른 회사 모듈은 읽지 않는다)."""
    import subprocess

    code = (
        "import os, sys\n"
        "os.environ.update(COMPANY=sys.argv[1], DATA_KIND='synthetic', "
        "DATABASE_URL='postgresql+psycopg://u:p@localhost/x_test', ALLOWED_ORIGINS='https://x')\n"
        "import app.companies\n"
        "app.companies.__path__.append(sys.argv[2])\n"
        "from app.config import get_settings\n"
        "from app.company import profile_for\n"
        "import app.qte_bom, app.auth, app.data_environment\n"
        "profile_for(get_settings())\n"
        "print(sorted(m for m in sys.modules if m.startswith('app.companies.')))\n"
    )
    for company, other in ((A, B), (B, A)):
        out = subprocess.run(  # noqa: S603
            [sys.executable, "-c", code, company, COMPANY_FIXTURES],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        assert f"app.companies.{company}.profile" in out
        assert f"app.companies.{other}" not in out


def test_unknown_company_is_rejected_at_settings() -> None:
    """ADM-04 실패 경로: 설치되지 않은 회사 코드면 설정 단계에서 실패한다(기동 불가)."""
    from pydantic import ValidationError

    base = get_settings().model_dump()
    for bad in ("nocompany", f"../{A}", A.upper(), ""):
        with pytest.raises(ValidationError):
            Settings(**(base | {"company": bad}))
    with pytest.raises(CompanyConfigError):
        load_profile("nocompany")
    assert set(installed_companies()) >= {A, B}


COMMON_SOURCES = ("app", "simulator", "data_requests")


def test_common_code_has_no_company_names() -> None:
    """ADM-04: 공통 코드(회사 폴더 밖)에는 회사 표시 이름이 없다. 회사 이름은 프로필에만 있다."""
    from tests.conftest import BACKEND_DIR

    names = [load_profile(code).display_name for code in installed_companies()]
    short_names = {name[:2] for name in names} | set(names)
    offenders: list[str] = []
    for folder in COMMON_SOURCES:
        for path in sorted((BACKEND_DIR / folder).rglob("*.py")):
            relative = path.relative_to(BACKEND_DIR).as_posix()
            if relative.startswith("app/companies/"):
                continue
            content = path.read_text(encoding="utf-8")
            offenders += [f"{relative}: {name}" for name in short_names if name in content]
    assert offenders == []
