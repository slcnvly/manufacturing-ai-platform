"""공급처 품질분석 API 테스트 (INB-04). 데이터는 모두 synthetic(가상)이다."""

from collections.abc import Callable
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.helpers import CSRF
from tests.order_helpers import admin_client, role_client
from tests.test_inb_receipts import body as lot_body
from tests.test_inb_receipts import supplier
from tests.trace_helpers import seed_generated

MakeClient = Callable[[], TestClient]


def test_inb04_supplier_quality_matches_generated_data(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """공급처별 LOT 수·불합격률·클레임 연결이 생성 결과와 같다 (INB-04)."""
    data = seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    response = client.get("/inb/supplier-quality")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data_kind"] == "synthetic" and body["lot_count"] == len(data.lots)
    failed = [lot for lot in data.lots if lot.result == "fail"]
    assert body["failed_lot_count"] == len(failed) > 0
    assert body["inspected_lot_count"] == sum(1 for lot in data.lots if lot.result)
    by_code = {s["supplier_code"]: s for s in body["suppliers"]}
    assert set(by_code) == {lot.supplier_code for lot in data.lots}
    for code, row in by_code.items():
        own = [lot for lot in data.lots if lot.supplier_code == code]
        bad = [lot for lot in own if lot.result == "fail"]
        assert row["lot_count"] == len(own) and row["failed_lot_count"] == len(bad)
        assert row["uninspected_lot_count"] == 0
        assert Decimal(row["total_weight_kg"]) == sum(lot.weight_kg for lot in own)
        assert row["first_received_on"] == min(lot.received_on for lot in own).isoformat()
        lot_nos = {lot.lot_no for lot in own}
        users = [o for o in data.orders if lot_nos & set(o.lot_nos)]
        assert row["used_order_count"] == len(users)
        assert row["linked_claim_count"] == sum(1 for o in users if o.claim_no)
    rates = [Decimal(s["fail_rate"]) for s in body["suppliers"]]
    assert rates == sorted(rates, reverse=True)
    assert "unit_price" not in response.text and "price" not in response.text


def test_inb04_uninspected_lots_are_not_counted_as_passed(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """검사 전인 LOT은 분모에 넣지 않는다. 검사받은 LOT이 없으면 불합격률은 null (INB-04)."""
    client = admin_client(make_client, test_engine)
    empty = client.get("/inb/supplier-quality").json()
    assert empty["suppliers"] == [] and empty["fail_rate"] is None and empty["lot_count"] == 0
    sid = supplier(test_engine)
    client.post("/inb/material-lots", json=lot_body(sid), headers=CSRF)
    client.post("/inb/material-lots", json=lot_body(sid, received_on="2026-10-01"), headers=CSRF)
    body = client.get("/inb/supplier-quality").json()
    row = body["suppliers"][0]
    assert (row["lot_count"], row["inspected_lot_count"], row["uninspected_lot_count"]) == (2, 0, 2)
    assert row["fail_rate"] is None and row["used_order_count"] == 0
    october = client.get(
        "/inb/supplier-quality", params={"date_from": "2026-10-01", "date_to": "2026-10-31"}
    ).json()
    assert october["lot_count"] == 1 and october["suppliers"][0]["lot_count"] == 1
    bad = client.get(
        "/inb/supplier-quality", params={"date_from": "2026-12-31", "date_to": "2026-01-01"}
    )
    assert bad.status_code == 422


def test_inb04_requires_login_and_read_permission(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """로그인 필요, 입고재고관리 읽기 권한이 없는 역할은 403, 쓰기 경로 없음 (INB-04)."""
    assert make_client().get("/inb/supplier-quality").status_code == 401
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.get("/inb/supplier-quality").status_code == 200
    assert viewer.post("/inb/supplier-quality", headers=CSRF).status_code == 405
