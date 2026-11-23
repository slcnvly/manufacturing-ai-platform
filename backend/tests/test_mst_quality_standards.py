"""품질기준 관리 API 테스트 (MST-01). 데이터는 모두 synthetic(가상)이다."""

from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import load_profile
from tests.helpers import CSRF, audit_rows
from tests.order_helpers import admin_client, count, override_settings, role_client
from tests.test_eto_simulator import scenario_company

MakeClient = Callable[[], TestClient]
URL = "/mst/quality-standards"


def _types() -> list[str]:
    """회사 프로필의 검사 종류 코드(회사 이름·코드를 테스트에 적지 않는다)."""
    return [t.code for t in load_profile(scenario_company()).inspection_types]


def _body(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "inspection_type": _types()[0],
        "model_code": "VM-T100",
        "item_name": "가상 두께",
        "criterion": "가상 기준: 두께가 허용 범위 안일 것",
        "method": "가상 측정기",
        "lower_limit": "5.8",
        "upper_limit": "6.2",
        "unit": "mm",
    }
    base.update(changes)
    return {k: v for k, v in base.items() if v is not ...}


@pytest.fixture
def admin(make_client: MakeClient, test_engine: Engine) -> Any:
    with override_settings(company=scenario_company()):
        yield admin_client(make_client, test_engine)


def test_mst01_create_list_update_delete_with_audit(admin: TestClient, test_engine: Engine) -> None:
    """등록 → 조회 → 수정 → 삭제가 되고 단계마다 감사 로그가 남는다 (MST-01)."""
    empty = admin.get(URL).json()
    assert empty["items"] == [] and empty["total"] == 0 and empty["data_kind"] == "synthetic"
    assert [t["code"] for t in empty["inspection_types"]] == _types()
    assert all(t["standard_count"] == 0 for t in empty["inspection_types"])

    created = admin.post(URL, json=_body(), headers=CSRF)
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["model_code"] == "VM-T100" and row["data_source"] == "synthetic"
    assert Decimal(row["lower_limit"]) == Decimal("5.8")
    assert Decimal(row["upper_limit"]) == Decimal("6.2")
    assert row["inspection_name"] and row["target"] in ("material_lot", "production_order")
    # 제품 모델을 비우면 공통 기준, 숫자 한계 없이 문구만으로도 등록된다
    common = admin.post(
        URL,
        json=_body(
            model_code=..., item_name="가상 외관", lower_limit=..., upper_limit=..., unit=...
        ),
        headers=CSRF,
    ).json()
    assert common["model_code"] == "" and common["lower_limit"] is None and common["unit"] is None

    listed = admin.get(URL).json()
    assert listed["total"] == 2 and listed["truncated"] is False
    assert listed["inspection_types"][0]["standard_count"] == 2
    # 모델로 거르면 그 모델의 기준과 공통 기준이 함께 나온다. 다른 모델이면 공통 기준만
    assert len(admin.get(URL, params={"model_code": "VM-T100"}).json()["items"]) == 2
    other = admin.get(URL, params={"model_code": "VM-OTHER"}).json()["items"]
    assert [x["item_name"] for x in other] == ["가상 외관"]
    # 검색은 항목 이름과 기준 문구를 본다("두께"는 두 줄의 기준 문구에 모두 있다)
    assert len(admin.get(URL, params={"q": "두께"}).json()["items"]) == 2
    assert [x["id"] for x in admin.get(URL, params={"q": "가상 두께"}).json()["items"]] == [
        row["id"]
    ]
    assert admin.get(URL, params={"inspection_type": "no-such"}).json()["items"] == []

    patched = admin.patch(
        f"{URL}/{row['id']}", json={"upper_limit": "6.5", "method": ""}, headers=CSRF
    )
    assert patched.status_code == 200, patched.text
    assert Decimal(patched.json()["upper_limit"]) == Decimal("6.5")
    assert patched.json()["method"] is None and patched.json()["item_name"] == "가상 두께"
    # 바뀐 것이 없으면 감사 로그를 더 남기지 않는다
    assert admin.patch(f"{URL}/{row['id']}", json={"unit": "mm"}, headers=CSRF).status_code == 200
    updates = audit_rows(test_engine, "quality_standard.updated")
    assert len(updates) == 1
    assert updates[0]["before"]["upper_limit"] == "6.2"
    assert updates[0]["after"]["upper_limit"] == "6.5"
    assert len(audit_rows(test_engine, "quality_standard.created")) == 2

    assert admin.delete(f"{URL}/{row['id']}", headers=CSRF).status_code == 204
    assert count(test_engine, "quality_standards") == 1
    (deleted,) = audit_rows(test_engine, "quality_standard.deleted")
    assert deleted["before"]["item_name"] == "가상 두께" and deleted["after"] is None
    assert admin.delete(f"{URL}/{row['id']}", headers=CSRF).status_code == 404
    assert admin.patch(f"{URL}/{row['id']}", json={"unit": "kg"}, headers=CSRF).status_code == 404


@pytest.mark.parametrize(
    ("changes", "status_code"),
    [
        ({"inspection_type": "no-such-type"}, 422),  # 회사 프로필에 없는 검사 종류
        ({"item_name": "   "}, 422),
        ({"criterion": ""}, 422),
        ({"criterion": "가" * 501}, 422),
        ({"lower_limit": "7", "upper_limit": "6"}, 422),  # 하한 > 상한
        ({"lower_limit": "abc"}, 422),
        ({"unit": "가" * 21}, 422),
        ({"unknown_field": 1}, 422),
        ({"inspection_type": ...}, 422),
    ],
)
def test_mst01_create_rejects_invalid_input(
    admin: TestClient, test_engine: Engine, changes: dict[str, Any], status_code: int
) -> None:
    """잘못된 입력은 거부하고 아무것도 저장하지 않는다 (MST-01)."""
    response = admin.post(URL, json=_body(**changes), headers=CSRF)
    assert response.status_code == status_code, response.text
    assert count(test_engine, "quality_standards") == 0
    assert audit_rows(test_engine, "quality_standard.created") == []


def test_mst01_duplicates_and_update_rules(admin: TestClient, test_engine: Engine) -> None:
    """같은 검사 종류·모델·항목은 하나만. 수정으로도 중복·순서 위반·필수값 비우기를 만들 수 없다."""
    first = admin.post(URL, json=_body(), headers=CSRF).json()
    assert admin.post(URL, json=_body(criterion="다른 문구"), headers=CSRF).status_code == 409
    # 앞뒤 빈칸만 다른 이름도 같은 항목이다
    assert admin.post(URL, json=_body(item_name="  가상 두께  "), headers=CSRF).status_code == 409
    second = admin.post(URL, json=_body(item_name="가상 내경"), headers=CSRF).json()
    # 모델이 다르면 같은 항목 이름을 쓸 수 있다
    assert admin.post(URL, json=_body(model_code="VM-T200"), headers=CSRF).status_code == 201
    assert count(test_engine, "quality_standards") == 3

    def patch(body: dict[str, Any]) -> int:
        return admin.patch(f"{URL}/{second['id']}", json=body, headers=CSRF).status_code

    assert patch({"item_name": "가상 두께"}) == 409
    assert patch({"lower_limit": "9"}) == 422  # 저장된 상한 6.2보다 크다
    assert patch({"item_name": None}) == 422
    assert patch({"inspection_type": "no-such-type"}) == 422
    assert patch({"unknown_field": 1}) == 422
    unchanged = admin.get(URL, params={"q": "내경"}).json()["items"][0]
    assert unchanged["item_name"] == "가상 내경" and Decimal(unchanged["lower_limit"]) == Decimal(
        "5.8"
    )
    assert audit_rows(test_engine, "quality_standard.updated") == []
    # 하한을 비우면(null) 상한만 남는다
    assert patch({"lower_limit": None}) == 200
    assert admin.get(URL, params={"q": "내경"}).json()["items"][0]["lower_limit"] is None
    assert first["id"] != second["id"]


def test_mst01_permissions(make_client: MakeClient, test_engine: Engine) -> None:
    """조회는 기준정보 읽기 역할, 등록·수정·삭제는 쓰기 역할만. 로그인·CSRF 필요 (MST-01)."""
    with override_settings(company=scenario_company()):
        assert make_client().get(URL).status_code == 401
        admin = admin_client(make_client, test_engine)
        created = admin.post(URL, json=_body(), headers=CSRF).json()
        assert admin.post(URL, json=_body(item_name="가상 CSRF")).status_code == 403
        for login, role in (("viewer1", "viewer"), ("prod1", "production"), ("logi1", "logistics")):
            client = role_client(make_client, test_engine, login, role)
            assert client.get(URL).status_code == 200, role
            assert client.post(URL, json=_body(item_name=role), headers=CSRF).status_code == 403
            assert (
                client.patch(f"{URL}/{created['id']}", json={"unit": "x"}, headers=CSRF).status_code
                == 403
            )
            assert client.delete(f"{URL}/{created['id']}", headers=CSRF).status_code == 403
    assert count(test_engine, "quality_standards") == 1
    assert audit_rows(test_engine, "quality_standard.deleted") == []
