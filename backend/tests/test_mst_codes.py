"""기준정보 코드관리 최소 범위 API 테스트 (MST-03). 데이터는 synthetic."""

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.helpers import CSRF, audit_rows
from tests.order_helpers import admin_client, count, role_client


@pytest.fixture
def admin(make_client: Callable[[], TestClient], test_engine: Engine) -> TestClient:
    return admin_client(make_client, test_engine)


def test_mst03_create_and_list_item(admin: TestClient, test_engine: Engine) -> None:
    response = admin.post(
        "/mst/items",
        json={"item_code": "  ITM-0001 ", "item_name": " 가상 코일 ", "default_unit": "KG"},
        headers=CSRF,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["item_code"], body["item_name"], body["default_unit"]) == (
        "ITM-0001",
        "가상 코일",
        "KG",
    )
    assert body["is_active"] is True
    assert body["data_source"] == "synthetic"

    listed = admin.get("/mst/items").json()
    assert listed["total"] == 1
    assert listed["items"][0]["item_code"] == "ITM-0001"
    logs = audit_rows(test_engine, "item.created")
    assert len(logs) == 1 and logs[0]["after"]["item_code"] == "ITM-0001"


def test_mst03_create_and_list_customer(admin: TestClient, test_engine: Engine) -> None:
    response = admin.post(
        "/mst/customers",
        json={"customer_code": "0071", "customer_name": "가상거래처"},
        headers=CSRF,
    )
    assert response.status_code == 201, response.text
    assert response.json()["customer_code"] == "0071"  # 앞자리 0 보존
    assert admin.get("/mst/customers").json()["total"] == 1
    assert len(audit_rows(test_engine, "customer.created")) == 1


def test_mst03_duplicate_code_rejected(admin: TestClient, test_engine: Engine) -> None:
    body = {"item_code": "ITM-0001", "item_name": "가상", "default_unit": "EA"}
    assert admin.post("/mst/items", json=body, headers=CSRF).status_code == 201
    again = admin.post("/mst/items", json={**body, "item_code": " ITM-0001"}, headers=CSRF)
    assert again.status_code == 409
    assert again.json()["detail"] == "이미 등록된 품목코드입니다."
    customer = {"customer_code": "C-1", "customer_name": "가상"}
    assert admin.post("/mst/customers", json=customer, headers=CSRF).status_code == 201
    assert admin.post("/mst/customers", json=customer, headers=CSRF).status_code == 409
    assert count(test_engine, "items") == 1
    assert count(test_engine, "customers") == 1


@pytest.mark.parametrize(
    "body",
    [
        {"item_code": "   ", "item_name": "가상", "default_unit": "EA"},
        {"item_code": "I" * 51, "item_name": "가상", "default_unit": "EA"},
        {"item_code": "I-1", "item_name": "", "default_unit": "EA"},
        {"item_code": "I-1", "item_name": "가상", "default_unit": "U" * 21},
        {"item_code": "I-1", "item_name": "가상"},
    ],
)
def test_mst03_item_input_validation(
    admin: TestClient, test_engine: Engine, body: dict[str, str]
) -> None:
    assert admin.post("/mst/items", json=body, headers=CSRF).status_code == 422
    assert count(test_engine, "items") == 0


def test_mst03_deactivate_and_activate_item(admin: TestClient, test_engine: Engine) -> None:
    item_id = admin.post(
        "/mst/items",
        json={"item_code": "ITM-1", "item_name": "가상", "default_unit": "EA"},
        headers=CSRF,
    ).json()["id"]
    off = admin.patch(f"/mst/items/{item_id}", json={"is_active": False}, headers=CSRF)
    assert off.status_code == 200 and off.json()["is_active"] is False
    # 같은 값이면 변경·감사 로그 없음
    assert (
        admin.patch(f"/mst/items/{item_id}", json={"is_active": False}, headers=CSRF).json()[
            "is_active"
        ]
        is False
    )
    on = admin.patch(f"/mst/items/{item_id}", json={"is_active": True}, headers=CSRF)
    assert on.json()["is_active"] is True
    assert len(audit_rows(test_engine, "item.deactivated")) == 1
    assert len(audit_rows(test_engine, "item.activated")) == 1
    log = audit_rows(test_engine, "item.deactivated")[0]
    assert log["before"]["is_active"] is True and log["after"]["is_active"] is False


def test_mst03_deactivate_customer(admin: TestClient, test_engine: Engine) -> None:
    customer_id = admin.post(
        "/mst/customers", json={"customer_code": "C-1", "customer_name": "가상"}, headers=CSRF
    ).json()["id"]
    off = admin.patch(f"/mst/customers/{customer_id}", json={"is_active": False}, headers=CSRF)
    assert off.json()["is_active"] is False
    assert len(audit_rows(test_engine, "customer.deactivated")) == 1


def test_mst03_patch_missing_target_404(admin: TestClient) -> None:
    assert admin.patch("/mst/items/999", json={"is_active": False}, headers=CSRF).status_code == 404
    assert (
        admin.patch("/mst/customers/999", json={"is_active": False}, headers=CSRF).status_code
        == 404
    )


@pytest.mark.parametrize("role", ["viewer", "estimator", "production", "logistics"])
def test_mst03_non_admin_cannot_write_but_can_read(
    make_client: Callable[[], TestClient], test_engine: Engine, role: str
) -> None:
    """부정 테스트: V0.5 권한표에서 MST 쓰기는 admin만."""
    client = role_client(make_client, test_engine, f"{role}1", role)
    item = {"item_code": "I-1", "item_name": "가상", "default_unit": "EA"}
    assert client.post("/mst/items", json=item, headers=CSRF).status_code == 403
    customer = {"customer_code": "C-1", "customer_name": "가상"}
    assert client.post("/mst/customers", json=customer, headers=CSRF).status_code == 403
    assert client.patch("/mst/items/1", json={"is_active": False}, headers=CSRF).status_code == 403
    assert client.get("/mst/items").status_code == 200
    assert client.get("/mst/customers").status_code == 200
    assert count(test_engine, "items") == 0


def test_mst03_requires_login_and_csrf(client: TestClient, admin: TestClient) -> None:
    assert client.get("/mst/items").status_code == 401
    item = {"item_code": "I-1", "item_name": "가상", "default_unit": "EA"}
    assert admin.post("/mst/items", json=item).status_code == 403  # CSRF 헤더 없음


def test_mst03_list_pagination(admin: TestClient) -> None:
    for number in range(3):
        admin.post(
            "/mst/items",
            json={"item_code": f"I-{number}", "item_name": "가상", "default_unit": "EA"},
            headers=CSRF,
        )
    page = admin.get("/mst/items", params={"page": 2, "page_size": 2}).json()
    assert page["total"] == 3
    assert [i["item_code"] for i in page["items"]] == ["I-2"]
    assert admin.get("/mst/items", params={"page_size": 201}).status_code == 422
