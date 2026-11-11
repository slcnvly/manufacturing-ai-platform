"""DB 환경 표식과 데이터 환경 표시 테스트 (KD-1, ADM-04 기반)."""

import io
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.cli import main as cli_main
from app.config import get_settings
from app.data_environment import DataEnvironmentMismatch, check_or_claim
from tests.helpers import create_user, execute, login_ok
from tests.order_helpers import override_settings, seed_master


def _marker(engine: Engine) -> list[str]:
    with engine.connect() as connection:
        return list(
            connection.execute(text("SELECT data_environment FROM system_environment")).scalars()
        )


def test_claims_marker_on_first_start_and_accepts_same(test_engine: Engine) -> None:
    """KD-1 정상 경로: 표식이 없으면 만들고, 같은 환경이면 통과."""
    assert "생성" in check_or_claim(test_engine, "synthetic")
    assert _marker(test_engine) == ["synthetic"]
    assert "확인" in check_or_claim(test_engine, "synthetic")
    assert _marker(test_engine) == ["synthetic"]


def test_refuses_other_environment(test_engine: Engine) -> None:
    """KD-1 실패 경로: 표식과 DATA_ENVIRONMENT가 다르면 거부(볼륨 전환 누락)."""
    check_or_claim(test_engine, "synthetic")
    with pytest.raises(DataEnvironmentMismatch, match="synthetic 환경 DB"):
        check_or_claim(test_engine, "reference")


def test_refuses_to_claim_when_other_source_rows_exist(test_engine: Engine) -> None:
    """KD-1 실패 경로: 표식이 없어도 다른 출처 등급 행이 있으면 표식을 만들지 않는다."""
    seed_master(test_engine, data_source="synthetic")
    with pytest.raises(DataEnvironmentMismatch, match="표식을 만들지 않았습니다"):
        check_or_claim(test_engine, "reference")
    assert _marker(test_engine) == []


def test_cli_exit_codes(test_engine: Engine) -> None:
    """KD-1: 기동 명령(check-data-environment)은 불일치면 0이 아닌 코드로 끝난다."""
    out, err = io.StringIO(), io.StringIO()
    settings = get_settings()
    assert cli_main(["check-data-environment"], engine=test_engine, settings=settings, out=out) == 0
    execute(test_engine, "UPDATE system_environment SET data_environment = 'reference'")
    code = cli_main(
        ["check-data-environment"], engine=test_engine, settings=settings, out=out, err=err
    )
    assert code == 1
    assert "DB_VOLUME" in err.getvalue()


def test_me_returns_reference_label(
    make_client: Callable[[], TestClient], test_engine: Engine
) -> None:
    """KD-1: reference 환경이면 /auth/me에 자료 출처 이름(설정값)을 준다. 그 밖에는 빈 값."""
    create_user(test_engine, "viewer1")
    client = make_client()
    login_ok(client, "viewer1")
    assert client.get("/auth/me").json()["data_environment_label"] == ""
    with override_settings(data_environment="reference", reference_data_label=" 참고사 "):
        body = client.get("/auth/me").json()
        assert body["data_environment"] == "reference"
        assert body["data_environment_label"] == "참고사"
    with override_settings(data_environment="synthetic", reference_data_label="참고사"):
        assert client.get("/auth/me").json()["data_environment_label"] == ""
