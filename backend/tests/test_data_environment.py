"""DB 표식(회사·데이터 종류)과 화면 표시 테스트 (KD-1, ADM-04 기반, 두 회사 분리 2026-11-21)."""

import io
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.cli import main as cli_main
from app.company import installed_companies, load_profile
from app.config import get_settings
from app.data_environment import (
    DataEnvironmentMismatch,
    check_or_claim,
    claim_company,
    precheck,
)
from tests.helpers import audit_rows, create_user, execute, login_ok
from tests.order_helpers import override_settings, seed_master

# 이 실행 환경에 들어 있는 회사 가운데 둘(회사 이름은 적지 않는다).
# 회사가 하나만 있는 브랜치에서는 그 회사와 테스트 전용 회사다.
A, B = installed_companies()[:2]


def _legacy_cases() -> list[tuple[str, str, str, bool]]:
    """이전 스키마(회사 열 없음, data_environment 열)의 표식 값과 기대 결과.

    이전 표식 값은 회사 프로필에 있다. 그 값은 그 회사의 실제 데이터 DB에서만 통과한다.
    """
    cases = [
        ("synthetic", A, "synthetic", True),  # 가상 DB는 회사를 알 수 없어 migration 뒤 claim
        ("synthetic", B, "synthetic", True),
        ("synthetic", A, "real", False),
    ]
    for code in installed_companies():
        legacy = load_profile(code).legacy_real_environment
        if not legacy:
            continue
        cases.append((legacy, code, "real", True))
        cases.append((legacy, code, "synthetic", False))  # 종류가 다름
        # 다른 회사의 실제 데이터 DB
        cases += [
            (legacy, other, "real", False) for other in installed_companies() if other != code
        ]
    return cases


def _marker(engine: Engine) -> list[tuple[str | None, str]]:
    with engine.connect() as connection:
        rows = connection.execute(text("SELECT company, data_kind FROM system_environment"))
        return [(r[0], r[1]) for r in rows]


def test_claims_marker_on_first_start_and_accepts_same(test_engine: Engine) -> None:
    """KD-1 정상 경로: 표식이 없으면 회사·종류로 만들고, 같으면 통과."""
    assert "생성" in check_or_claim(test_engine, A, "synthetic")
    assert _marker(test_engine) == [(A, "synthetic")]
    assert "확인" in check_or_claim(test_engine, A, "synthetic")
    assert _marker(test_engine) == [(A, "synthetic")]


def test_refuses_other_kind(test_engine: Engine) -> None:
    """KD-1 실패 경로: 표식과 DATA_KIND가 다르면 거부(볼륨 전환 누락)."""
    check_or_claim(test_engine, A, "synthetic")
    with pytest.raises(DataEnvironmentMismatch, match="synthetic 데이터 DB"):
        check_or_claim(test_engine, A, "real")


def test_refuses_other_company_without_naming_it(test_engine: Engine) -> None:
    """ADM-04 실패 경로: DB의 회사 표식과 COMPANY가 다르면 거부. 문구에 회사 이름을 넣지 않는다."""
    check_or_claim(test_engine, A, "synthetic")
    with pytest.raises(DataEnvironmentMismatch) as caught:
        check_or_claim(test_engine, B, "synthetic")
    message = str(caught.value)
    assert "설정된 회사(COMPANY)의 DB가 아닙니다" in message
    assert A not in message and B not in message
    assert _marker(test_engine) == [(A, "synthetic")]


def test_refuses_to_claim_when_other_kind_rows_exist(test_engine: Engine) -> None:
    """KD-1 실패 경로: 표식이 없어도 다른 종류의 행이 있으면 표식을 만들지 않는다."""
    seed_master(test_engine, data_source="synthetic")
    with pytest.raises(DataEnvironmentMismatch, match="표식을 만들지 않았습니다"):
        check_or_claim(test_engine, A, "real")
    assert _marker(test_engine) == []


def test_marker_without_company_needs_explicit_claim(test_engine: Engine) -> None:
    """ADM-04: 회사 표식이 비어 있는 DB는 자동으로 채우지 않고 claim-company를 요구한다."""
    execute(
        test_engine,
        "INSERT INTO system_environment (id, data_kind, company) VALUES (1, 'synthetic', NULL)",
    )
    with pytest.raises(DataEnvironmentMismatch, match="claim-company"):
        check_or_claim(test_engine, A, "synthetic")
    # 종류가 다르면 회사를 적지 않는다
    with pytest.raises(DataEnvironmentMismatch, match="synthetic 데이터 DB"):
        claim_company(test_engine, A, "real")
    assert _marker(test_engine) == [(None, "synthetic")]

    assert "적었습니다" in claim_company(test_engine, A, "synthetic")
    assert _marker(test_engine) == [(A, "synthetic")]
    assert [r["action"] for r in audit_rows(test_engine, "cli.claim_company")] == [
        "cli.claim_company"
    ]
    assert "확인" in check_or_claim(test_engine, A, "synthetic")
    # 이미 다른 회사 표식이 있으면 바꾸지 않는다
    with pytest.raises(DataEnvironmentMismatch, match="설정된 회사"):
        claim_company(test_engine, B, "synthetic")
    assert "이미" in claim_company(test_engine, A, "synthetic")
    assert _marker(test_engine) == [(A, "synthetic")]


# ---------------------------------------------------------------- migration 전 사전 검사


def test_precheck_passes_for_matching_and_empty_marker(test_engine: Engine) -> None:
    """ADM-04 정상 경로: 표식이 없거나 설정과 같으면 사전 검사 통과(표식을 만들지 않는다)."""
    assert "migration 진행" in precheck(test_engine, A, "synthetic")
    assert _marker(test_engine) == []
    check_or_claim(test_engine, A, "synthetic")
    assert "통과" in precheck(test_engine, A, "synthetic")


def test_precheck_refuses_other_kind_and_other_company(test_engine: Engine) -> None:
    """ADM-04 실패 경로: 사전 검사에서 종류·회사가 다르면 거부한다(migration 전에 멈춤)."""
    check_or_claim(test_engine, A, "synthetic")
    with pytest.raises(DataEnvironmentMismatch, match="synthetic 데이터 DB"):
        precheck(test_engine, A, "real")
    with pytest.raises(DataEnvironmentMismatch, match="설정된 회사"):
        precheck(test_engine, B, "synthetic")


def test_precheck_refuses_when_rows_of_other_kind_exist_without_marker(
    test_engine: Engine,
) -> None:
    """ADM-04 실패 경로: 표식이 없는데 다른 종류의 행이 있으면 사전 검사에서 거부한다."""
    seed_master(test_engine, data_source="real")
    with pytest.raises(DataEnvironmentMismatch, match="표식을 만들지 않았습니다"):
        precheck(test_engine, A, "synthetic")


@pytest.mark.parametrize(
    ("legacy_value", "company", "data_kind", "ok"),
    _legacy_cases(),
)
def test_precheck_reads_marker_of_previous_schema(
    test_engine: Engine, legacy_value: str, company: str, data_kind: str, ok: bool
) -> None:
    """ADM-04: migration 0011 이전 스키마(회사 열 없음)에서도 사전 검사가 동작한다."""
    with test_engine.begin() as connection:
        connection.execute(text("ALTER TABLE system_environment RENAME TO system_environment_new"))
        connection.execute(
            text(
                "CREATE TABLE system_environment "
                "(id integer PRIMARY KEY, data_environment varchar(16) NOT NULL)"
            )
        )
        connection.execute(
            text("INSERT INTO system_environment VALUES (1, :v)"), {"v": legacy_value}
        )
    try:
        if ok:
            assert "통과" in precheck(test_engine, company, data_kind)
        else:
            with pytest.raises(DataEnvironmentMismatch):
                precheck(test_engine, company, data_kind)
    finally:
        with test_engine.begin() as connection:
            connection.execute(text("DROP TABLE system_environment"))
            connection.execute(
                text("ALTER TABLE system_environment_new RENAME TO system_environment")
            )


# ---------------------------------------------------------------- CLI


def test_cli_exit_codes(test_engine: Engine) -> None:
    """KD-1: 기동 명령(check-data-environment)은 불일치면 0이 아닌 코드로 끝난다."""
    out, err = io.StringIO(), io.StringIO()
    settings = get_settings()

    def run(*argv: str) -> int:
        return cli_main(list(argv), engine=test_engine, settings=settings, out=out, err=err)

    assert run("check-data-environment", "--before-migration") == 0
    assert _marker(test_engine) == []  # 사전 검사는 표식을 만들지 않는다
    assert run("check-data-environment") == 0
    execute(test_engine, "UPDATE system_environment SET data_kind = 'real'")
    assert run("check-data-environment", "--before-migration") == 1
    assert run("check-data-environment") == 1
    assert "DB_VOLUME" in err.getvalue()


def test_cli_refuses_other_company_before_migration(test_engine: Engine) -> None:
    """ADM-04 실패 경로: 다른 회사 표식의 DB면 사전 검사 명령이 1로 끝난다."""
    check_or_claim(test_engine, A, "synthetic")
    out, err = io.StringIO(), io.StringIO()
    other = get_settings().model_copy(update={"company": B})
    code = cli_main(
        ["check-data-environment", "--before-migration"],
        engine=test_engine,
        settings=other,
        out=out,
        err=err,
    )
    assert code == 1
    assert "설정된 회사(COMPANY)의 DB가 아닙니다" in err.getvalue()


def test_cli_claim_company(test_engine: Engine) -> None:
    """ADM-04: claim-company 명령은 비어 있는 회사 표식에 설정된 회사를 적는다."""
    execute(
        test_engine,
        "INSERT INTO system_environment (id, data_kind, company) VALUES (1, 'synthetic', NULL)",
    )
    out = io.StringIO()
    settings = get_settings()
    assert cli_main(["claim-company"], engine=test_engine, settings=settings, out=out) == 0
    assert _marker(test_engine) == [(settings.company, "synthetic")]


# ---------------------------------------------------------------- 화면 표시


def test_me_returns_company_name_and_kind(
    make_client: Callable[[], TestClient], test_engine: Engine
) -> None:
    """ADM-04: /auth/me는 설정된 회사의 표시 이름과 데이터 종류를 준다(다른 회사 이름은 없다)."""
    create_user(test_engine, "viewer1")
    client = make_client()
    login_ok(client, "viewer1")
    for company, other in ((A, B), (B, A)):
        with override_settings(company=company, data_kind="real"):
            response = client.get("/auth/me")
            body = response.json()
            assert body["company_name"] == load_profile(company).display_name
            assert body["data_kind"] == "real"
            assert load_profile(other).display_name not in response.text
    assert client.get("/auth/me").json()["data_kind"] == "synthetic"
