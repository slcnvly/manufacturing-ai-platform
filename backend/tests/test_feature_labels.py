"""왼쪽 메뉴의 회사별 이름표 테스트 (ADM-01).

메뉴에 보이는 이름만 회사 프로필이 바꾼다. 기능(요구사항 ID)과 주소, 권한은 그대로다.
"""

import re
from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import installed_companies, load_profile
from app.permissions import MENUS
from tests.order_helpers import admin_client, override_settings
from tests.test_eto_simulator import scenario_company

MakeClient = Callable[[], TestClient]
FEATURE_ID = re.compile(r"^([A-Z]{3})-\d{2}$")


def test_adm01_feature_labels_name_only_known_menus() -> None:
    """설치된 회사의 이름표는 있는 상위 메뉴의 요구사항 ID이고 비어 있지 않다 (ADM-01)."""
    for code in installed_companies():
        profile = load_profile(code)
        for feature_id, label in profile.feature_labels.items():
            matched = FEATURE_ID.match(feature_id)
            assert matched is not None and matched.group(1) in MENUS, (code, feature_id)
            assert label.strip() == label and label, (code, feature_id)
        # 닫아 둔 기능에는 이름표를 달지 않는다(메뉴에 나오지 않는다)
        assert not set(profile.feature_labels) & set(profile.closed_features), code
        # 합친 기능: 같은 상위 메뉴의 열려 있는 기능으로만 합치고, 합쳐진 쪽에는 이름표가 없다
        for merged, kept in profile.merged_features.items():
            assert FEATURE_ID.match(merged) and FEATURE_ID.match(kept), (code, merged)
            assert merged != kept and merged[:3] == kept[:3], (code, merged)
            assert kept not in profile.merged_features, (code, merged)
            assert kept not in profile.closed_features, (code, merged)
            assert merged not in profile.feature_labels, (code, merged)


def test_adm01_me_carries_feature_labels(make_client: MakeClient, test_engine: Engine) -> None:
    """/auth/me가 그 회사의 이름표를 준다. 이름표가 없는 회사는 빈 값이다(기본 이름) (ADM-01)."""
    plain = scenario_company()
    assert load_profile(plain).feature_labels == {}
    with override_settings(company=plain):
        me = admin_client(make_client, test_engine).get("/auth/me").json()
        assert me["feature_labels"] == {} and me["merged_features"] == {}


def test_adm01_feature_labels_need_login(make_client: MakeClient) -> None:
    """실패 경로: 로그인하지 않으면 이름표를 받을 수 없다(401) (ADM-01)."""
    assert make_client().get("/auth/me").status_code == 401
