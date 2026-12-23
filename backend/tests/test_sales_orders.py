"""확정 수주 조회 API 테스트 (HUB-02). 데이터는 synthetic(고정 시드)."""

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.order_excel import HEADERS
from simulator.orders import CUSTOMERS, case_normal, normal_rows, workbook_bytes
from tests.order_helpers import admin_client, confirm, role_client, seed_master, upload_ok

EXPECTED = [dict(zip(HEADERS, r, strict=True)) for r in normal_rows()]


@pytest.fixture
def admin(make_client: Callable[[], TestClient], test_engine: Engine) -> TestClient:
    seed_master(test_engine)
    client = admin_client(make_client, test_engine)
    batch = upload_ok(client, case_normal())
    assert confirm(client, batch["id"]).status_code == 200
    return client


def _query(client: TestClient, **params: Any) -> dict[str, Any]:
    response = client.get("/hub/sales-orders", params={"page_size": 200, **params})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def test_hub02_lists_confirmed_orders(admin: TestClient) -> None:
    body = _query(admin)
    assert body["total"] == 30
    first = body["items"][0]
    assert set(first) >= {"order_no", "customer_name", "item_name", "quantity", "data_source"}
    assert first["data_source"] == "synthetic"
    assert first["customer_name"] in {name for _, name in CUSTOMERS}
    # 정렬: 수주일자 내림차순 → 수주번호 → 행번호
    keys = [(i["order_date"], i["order_no"], i["line_no"]) for i in body["items"]]
    assert keys == sorted(keys, key=lambda k: (-date.fromisoformat(k[0]).toordinal(), k[1], k[2]))


def test_hub02_decimal_values_exact_as_strings(admin: TestClient) -> None:
    """수량·단가는 JSON 문자열(Decimal)로 내려와 float 오차가 없다."""
    by_key = {(e["수주번호"], e["행번호"]): e for e in EXPECTED}
    for item in _query(admin)["items"]:
        expected = by_key[(item["order_no"], item["line_no"])]
        assert isinstance(item["quantity"], str)
        assert Decimal(item["quantity"]) == Decimal(str(expected["수량"]))
        assert Decimal(item["unit_price"]) == Decimal(str(expected["단가"]))


def test_hub02_preview_batches_not_listed(
    make_client: Callable[[], TestClient], test_engine: Engine
) -> None:
    seed_master(test_engine)
    client = admin_client(make_client, test_engine)
    upload_ok(client, case_normal())
    assert _query(client)["total"] == 0


def test_hub02_filter_by_period_inclusive(admin: TestClient) -> None:
    dates = sorted({e["수주일자"] for e in EXPECTED})
    start, end = dates[1], dates[-2]
    expected = sum(1 for e in EXPECTED if start <= e["수주일자"] <= end)
    body = _query(admin, order_date_from=start.isoformat(), order_date_to=end.isoformat())
    assert body["total"] == expected
    assert all(start.isoformat() <= i["order_date"] <= end.isoformat() for i in body["items"])
    single = _query(admin, order_date_from=start.isoformat(), order_date_to=start.isoformat())
    assert single["total"] == sum(1 for e in EXPECTED if e["수주일자"] == start)


def test_hub02_filter_by_customer_and_item(admin: TestClient) -> None:
    customer = _query(admin, customer_code="0071")
    assert customer["total"] == sum(1 for e in EXPECTED if e["거래처코드"] == "0071")
    assert customer["total"] > 0
    item = _query(admin, item_code=" ITM-0003 ")
    assert item["total"] == sum(1 for e in EXPECTED if e["품목코드"] == "ITM-0003")
    both = _query(admin, customer_code="0071", item_code="ITM-0003")
    assert both["total"] == sum(
        1 for e in EXPECTED if e["거래처코드"] == "0071" and e["품목코드"] == "ITM-0003"
    )
    assert _query(admin, customer_code="NONE")["total"] == 0


def test_hub02_filter_by_batch(admin: TestClient) -> None:
    other = [list(r) for r in normal_rows(3, order_prefix="SO-2612-")]
    second = upload_ok(admin, workbook_bytes(other))
    assert confirm(admin, second["id"]).status_code == 200
    assert _query(admin)["total"] == 33
    assert _query(admin, batch_id=second["id"])["total"] == 3
    assert _query(admin, batch_id=9999)["total"] == 0


def test_hub02_pagination(admin: TestClient) -> None:
    pages = [_query(admin, page=n, page_size=12) for n in (1, 2, 3)]
    assert [len(p["items"]) for p in pages] == [12, 12, 6]
    assert all(p["total"] == 30 for p in pages)
    ids = [i["id"] for p in pages for i in p["items"]]
    assert len(set(ids)) == 30
    assert _query(admin, page=4, page_size=12)["items"] == []


@pytest.mark.parametrize(
    "params",
    [
        {"page": 0},
        {"page_size": 0},
        {"page_size": 201},
        {"order_date_from": "2026/10/01"},
        {"batch_id": "abc"},
    ],
)
def test_hub02_invalid_query(admin: TestClient, params: dict[str, Any]) -> None:
    assert admin.get("/hub/sales-orders", params=params).status_code == 422


@pytest.mark.parametrize("role", ["viewer", "estimator", "production", "logistics"])
def test_hub02_all_roles_can_read(
    make_client: Callable[[], TestClient], test_engine: Engine, admin: TestClient, role: str
) -> None:
    client = role_client(make_client, test_engine, f"{role}1", role)
    assert _query(client)["total"] == 30


def test_hub02_requires_login(client: TestClient) -> None:
    """부정 테스트: 로그인하지 않으면 401."""
    assert client.get("/hub/sales-orders").status_code == 401


def test_hub02_has_no_write_methods(admin: TestClient) -> None:
    """조회 전용: 수정·삭제 API가 없다."""
    from tests.helpers import CSRF

    assert admin.delete("/hub/sales-orders", headers=CSRF).status_code == 405
    assert admin.post("/hub/sales-orders", headers=CSRF).status_code == 405
