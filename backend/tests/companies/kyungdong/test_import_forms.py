"""이 회사의 양식 가져오기·전용 API 경로가 이 회사에만 열려 있는지 (HUB-01, QTE-03).

데이터는 모두 synthetic(가상)이다.
"""

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import load_profile
from tests.conftest import TEST_COMPANY
from tests.helpers import CSRF
from tests.order_helpers import admin_client, override_settings

MakeClient = Callable[[], TestClient]
COMPANY = "kyungdong"

FORM_PATHS = {
    "baseline": "/hub/baseline-imports",
    "request_table": "/hub/request-imports",
}
# 이 회사 폴더에 있는 API의 목록 경로(회사 프로필의 api_modules)
COMPANY_API_PATHS = ("/hub/request-imports", "/qte/option-prices", "/qte/work-standards")


@pytest.mark.parametrize("form", sorted(FORM_PATHS))
def test_import_form_api_is_open_for_this_company(
    make_client: MakeClient, test_engine: Engine, real_import_form_guard: None, form: str
) -> None:
    """HUB-01: 이 회사 프로필에 있는 양식은 목록이 열린다."""
    assert form in load_profile(COMPANY).import_forms
    client = admin_client(make_client, test_engine)
    with override_settings(company=COMPANY):
        response = client.get(FORM_PATHS[form])
    assert response.status_code == 200


def test_import_form_api_needs_login(make_client: MakeClient, real_import_form_guard: None) -> None:
    """HUB-01 실패 경로: 양식이 있는 회사라도 로그인하지 않으면 401이다."""
    with override_settings(company=COMPANY):
        assert make_client().get(FORM_PATHS["baseline"]).status_code == 401


@pytest.mark.parametrize("path", COMPANY_API_PATHS)
def test_company_api_is_open_for_this_company(
    make_client: MakeClient, test_engine: Engine, real_import_form_guard: None, path: str
) -> None:
    """QTE-03, HUB-01: 이 회사의 실행 환경에서는 회사 폴더의 API가 열린다."""
    client = admin_client(make_client, test_engine)
    with override_settings(company=COMPANY):
        assert client.get(path).status_code == 200


@pytest.mark.parametrize("path", COMPANY_API_PATHS)
def test_company_api_is_404_for_another_company(
    make_client: MakeClient, test_engine: Engine, real_import_form_guard: None, path: str
) -> None:
    """QTE-03, HUB-01 실패 경로: 다른 회사의 실행 환경에서는 조회·등록·수정이 모두 404다."""
    assert not load_profile(TEST_COMPANY).api_modules
    client = admin_client(make_client, test_engine)
    with override_settings(company=TEST_COMPANY):
        assert client.get(path).status_code == 404
        assert client.post(path, headers=CSRF, json={}).status_code == 404
        assert client.put(f"{path}/1", headers=CSRF, json={}).status_code in (404, 405)
        # 로그인하지 않아도 있는지조차 알려 주지 않는다
        assert make_client().get(path).status_code == 404


def test_real_app_has_only_the_configured_company_api() -> None:
    """QTE-03: 실제 앱은 설정된 회사 프로필에 적힌 API만 붙인다(다른 회사에는 그 주소가 없다)."""
    from app.config import get_settings
    from app.main import create_app

    def paths(company: str) -> set[str]:
        settings = get_settings().model_copy(update={"company": company})
        return set(create_app(settings).openapi()["paths"])

    assert set(COMPANY_API_PATHS) <= paths(COMPANY)
    assert not set(COMPANY_API_PATHS) & paths(TEST_COMPANY)
