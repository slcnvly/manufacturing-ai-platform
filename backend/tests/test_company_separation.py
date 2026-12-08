"""두 회사 분리 테스트 (ADM-04, QTE-03, AGT-01 — decisions.md 2026-11-21 "두 회사의 완전 분리").

회사마다 DB가 따로다. 이 테스트는 테스트 서버에 두 번째 DB(이름이 `_test`로 끝남)를 만들어
"회사 A 설정 + 회사 A DB", "회사 B 설정 + 회사 B DB"가 서로의 데이터를 볼 수 없음을 확인한다.
데이터는 모두 synthetic(가상)이다.
"""

import dataclasses
import json
import sys
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.orm import Session

from app.company import (
    CompanyConfigError,
    installed_companies,
    load_profile,
    process_map,
    resolve_process,
)
from app.config import Settings, get_settings
from app.data_environment import DataEnvironmentMismatch, check_or_claim, precheck
from app.models import Customer, Item
from app.qte_bom import outsourced_process_codes
from tests.companies.kyungdong.test_qte_bom import make_bom, quote, ready_drawing, setup_baseline
from tests.companies.kyungdong.test_qte_cad import MakeClient
from tests.conftest import TEST_BASE_URL, TEST_COMPANY
from tests.helpers import create_user, execute, login_ok
from tests.order_helpers import admin_client, override_settings

A = "onetouch"
B = "kyungdong"
# 공정 대응표는 "공정 공수" 구조의 임률·외주 계산에 쓰인다.
# 공정 대응을 보는 테스트는 그 구조로 고정한다(견적 구조는 tests/test_qte_cost_structure.py).
PROCESS_HOURS: dict[str, Any] = {"qte_cost_structure": "process_hours"}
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
    with _client_for(two_companies[A]) as client_a:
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
        "from app.config import get_settings\n"
        "from app.company import profile_for\n"
        "import app.qte_bom, app.auth, app.data_environment\n"
        "profile_for(get_settings())\n"
        "print(sorted(m for m in sys.modules if m.startswith('app.companies.')))\n"
    )
    for company, other in ((A, B), (B, A)):
        out = subprocess.run(  # noqa: S603
            [sys.executable, "-c", code, company], capture_output=True, text=True, check=True
        ).stdout
        assert f"app.companies.{company}.profile" in out
        assert f"app.companies.{other}" not in out


def test_unknown_company_is_rejected_at_settings() -> None:
    """ADM-04 실패 경로: 설치되지 않은 회사 코드면 설정 단계에서 실패한다(기동 불가)."""
    from pydantic import ValidationError

    base = get_settings().model_dump()
    for bad in ("nocompany", "../kyungdong", "KYUNGDONG", ""):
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


# ---------------------------------------------------------------- 공정 대응표 (결정 7)


def _settings(**changes: Any) -> Settings:
    return get_settings().model_copy(update=changes)


def test_standard_processes_and_form_mapping() -> None:
    """QTE-03: 표준 공정이 있는 회사는 10개 공정·외주 2개, 양식 공정코드는 대응표로 잇는다."""
    profile = load_profile(B)
    assert [p.code for p in profile.standard_processes] == [f"{n:03d}" for n in range(1, 11)]
    assert [p.name for p in profile.standard_processes if p.outsourced] == ["소재 가공", "버핑"]
    settings = _settings(company=B)
    welded = resolve_process(settings, "P40")
    assert welded.status == "mapped" and welded.standard and welded.standard.name == "제관 및 용접"
    forming = resolve_process(settings, "P30")  # 임시 연결 [가정]
    assert forming.status == "mapped" and forming.assumed
    assert forming.standard and forming.standard.code == "004"
    assert not welded.assumed
    assert resolve_process(settings, "P10").status == "unmapped"  # 대응 없음(현업 확인)
    assert resolve_process(settings, "ZZ-UNKNOWN").status == "unmapped"  # 대응표에 없는 코드
    # 표준 공정 목록이 없는 회사는 대응을 하지 않는다(양식 공정코드 그대로)
    # (2026-11-28: A 회사에 표준 공정이 생겨, 공정 목록이 없는 테스트 전용 회사로 확인한다)
    assert resolve_process(_settings(company=TEST_COMPANY), "P30").status == "passthrough"


def test_process_map_setting_overrides_profile_default() -> None:
    """QTE-03: 대응표는 설정값(COMPANY_PROCESS_MAP)으로 덮어쓴다. 형식이 틀리면 고정 문구 오류."""
    settings = _settings(company=B, company_process_map='{"P30": "004", "VP-QC": null}')
    assert process_map(settings)["P30"] == "004"
    assert resolve_process(settings, "P30").status == "mapped"
    # 설정값으로 적은 대응은 확정으로 본다(같은 값이어도 [가정]이 아니다)
    assert not resolve_process(settings, "P30").assumed
    assert resolve_process(settings, "VP-QC").status == "unmapped"
    assert resolve_process(settings, "P40").status == "mapped"  # 나머지는 프로필 기본값
    # 외주 표준 공정(003)에 대응시키면 그 양식 공정은 외주로 계산된다
    outsourced = _settings(company=B, company_process_map='{"VP-CUT": "003"}')
    assert outsourced_process_codes(outsourced) == frozenset({"VP-CUT"})
    assert outsourced_process_codes(settings) == frozenset()
    for bad in ("[1]", "{bad", '{"P30": 4}'):
        with pytest.raises(CompanyConfigError):
            process_map(_settings(company=B, company_process_map=bad))


def test_existing_form_data_works_through_process_mapping(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-04·QTE-03: 양식 공정코드를 쓰는 표준 BOM·임률·원가가 대응표를 거쳐 그대로 계산된다."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    plain = quote(client, make_bom(client, file_id)["id"])  # 대응표 없는 회사(그대로)
    assert plain["status"] == "complete"
    with override_settings(company=B, **PROCESS_HOURS):
        bom = make_bom(client, file_id)
        mapped = quote(client, bom["id"])
    assert mapped["status"] == "complete"
    assert mapped["total_amount"] == plain["total_amount"]
    assert [line["amount"] for line in mapped["lines"]] == [
        line["amount"] for line in plain["lines"]
    ]
    labor = {line["target_code"]: line for line in mapped["lines"] if line["kind"] == "labor"}
    assert labor["VP-CUT"]["description"] == "임률 · 절단·포밍 → 가공(004)"
    assert labor["VP-WELD"]["description"] == "임률 · 용접 → 제관 및 용접(005)"
    assert all(line["missing"] == [] for line in labor.values())
    assert mapped["needs_review"] is False  # 임시 연결이 아닌 대응은 "확인 필요"가 아니다


def test_assumed_process_mapping_is_calculated_with_review_note(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QTE-03: 임시 연결 [가정]로 이은 공정은 계산하되 줄과 합계에 "확인 필요"가 붙는다.

    설정값으로 같은 대응을 적으면 확정이므로 메모가 없다(실패 경로 대신 경계 확인).
    """
    import app.companies.kyungdong.profile as profile_module

    monkeypatch.setattr(
        profile_module,
        "PROFILE",
        dataclasses.replace(profile_module.PROFILE, assumed_process_codes=frozenset({"VP-CUT"})),
    )
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    with override_settings(company=B, **PROCESS_HOURS):
        assumed = quote(client, make_bom(client, file_id)["id"])
    assert assumed["status"] == "complete" and assumed["total_amount"] is not None
    assert assumed["needs_review"] is True
    lines = {line["target_code"]: line for line in assumed["lines"]}
    assert lines["VP-CUT"]["amount"] is not None and lines["VP-CUT"]["missing"] == []
    assert lines["VP-CUT"]["notes"] == [
        "[가정] 절단·포밍(VP-CUT) → 가공(004) 임시 연결로 계산했습니다(확인 필요)."
    ]
    assert assumed["review_notes"] == lines["VP-CUT"]["notes"]
    assert lines["VP-WELD"]["notes"] == []
    with override_settings(company=B, **PROCESS_HOURS, company_process_map='{"VP-CUT": "004"}'):
        confirmed = quote(client, make_bom(client, file_id)["id"])
    assert confirmed["needs_review"] is False


def test_unmapped_process_is_missing_input_not_zero(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 대응이 안 되는 공정은 0원으로 빼지 않고 "빠진 입력값", 합계는 불완전."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    with override_settings(company=B, **PROCESS_HOURS, company_process_map='{"VP-CUT": null}'):
        result = quote(client, make_bom(client, file_id)["id"])
    assert result["status"] == "incomplete"
    assert result["total_amount"] is None and result["subtotal_amount"] is None
    lines = {line["target_code"]: line for line in result["lines"]}
    cut = lines["VP-CUT"]
    assert cut["amount"] is None
    assert cut["description"] == "공정 · 절단·포밍 (표준 공정 대응 없음)"
    assert len(cut["missing"]) == 1
    assert cut["missing"][0].startswith("빠진 입력값: 공정 대응 없음(VP-CUT 절단·포밍)")
    # 대응되는 공정과 자재 줄은 그대로 계산된다
    assert lines["VP-WELD"]["amount"] is not None
    assert lines["일반관리비"]["missing"] == ["소계가 불완전해 계산하지 않았습니다."]


def test_process_mapped_to_outsourced_standard_uses_outsource_rate(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 외주 표준 공정에 대응된 공정은 임률 대신 외주 가공 단가(없으면 빠진 입력값)."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    with override_settings(company=B, **PROCESS_HOURS, company_process_map='{"VP-CUT": "003"}'):
        result = quote(client, make_bom(client, file_id)["id"])
    rows = [line for line in result["lines"] if line["target_code"] == "VP-CUT"]
    assert [r["kind"] for r in rows] == ["outsource"]
    assert rows[0]["description"] == "외주 가공 · 절단·포밍 → 소재 가공(003)"
    assert rows[0]["missing"] == ["빠진 입력값: 외주 가공 단가(17, VP-CUT)"]
    assert result["status"] == "incomplete"
