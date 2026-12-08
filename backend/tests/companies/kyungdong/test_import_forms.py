"""이 회사의 양식 가져오기 경로가 열려 있는지 (HUB-01). 데이터는 모두 synthetic(가상)이다."""

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import load_profile
from tests.order_helpers import admin_client, override_settings
from tests.test_company_import_forms import FORM_PATHS

MakeClient = Callable[[], TestClient]
COMPANY = "kyungdong"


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
