"""원자재 이력조회 API 테스트 (INB-02). 가상 데이터 생성기 결과를 테스트 DB에 넣고 확인한다."""

from collections import Counter
from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.company import load_profile
from simulator.eto import EtoData, load
from tests.order_helpers import admin_client, override_settings, role_client
from tests.test_eto_simulator import make_data, scenario_company

MakeClient = Callable[[], TestClient]


def seed(engine: Engine) -> EtoData:
    data = make_data()
    with Session(engine) as db, db.begin():
        load(db, data, "synthetic")
    return data


def test_inb02_lot_history_follows_lot_to_orders_shipments_and_claims(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """원자재 LOT에서 사용한 제작 건, 출하(제품 LOT), 클레임 건수까지 이어진다 (INB-02)."""
    data = seed(test_engine)
    client = admin_client(make_client, test_engine)
    usage = Counter(no for o in data.orders for no in o.lot_nos)
    shared = next(no for no, n in usage.items() if n >= 2)
    users = [o for o in data.orders if shared in o.lot_nos]

    with override_settings(company=scenario_company()):
        response = client.get("/inb/lot-history", params={"lot_no": shared})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data_kind"] == "synthetic"
    assert body["lot"]["lot_no"] == shared and body["lot"]["data_source"] == "synthetic"
    assert "unit_price" not in response.text  # 단가는 이 화면에 없다
    assert body["latest_inspection"] == "pass"
    types = load_profile(scenario_company()).inspection_types
    incoming = [t.name for t in types if t.target == "material_lot"]
    assert [i["inspection_name"] for i in body["inspections"]] == incoming
    assert [o["order_no"] for o in body["orders"]] == sorted(o.order_no for o in users)
    for row in body["orders"]:
        source = next(o for o in users if o.order_no == row["order_no"])
        assert row["product_lot_no"] == source.product_lot_no
        assert row["shipment_no"] == source.shipment_no
        assert row["claim_count"] == (1 if source.claim_no else 0)
    impact = body["impact"]
    assert impact["order_count"] == len(users)
    assert impact["shipped_count"] == sum(1 for o in users if o.shipped_at)
    assert impact["not_shipped_count"] == sum(1 for o in users if not o.shipped_at)
    assert impact["customer_count"] == len({o.customer_code for o in users})
    assert impact["claim_count"] == sum(1 for o in users if o.claim_no)


def test_inb02_failed_lot_has_no_orders_and_unknown_lot_is_404(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """불합격 LOT은 쓴 제작 건이 없고(영향 0), 없는 LOT·빈 값은 404·422 (INB-02)."""
    data = seed(test_engine)
    client = admin_client(make_client, test_engine)
    failed = next(lot.lot_no for lot in data.lots if lot.result == "fail")
    body = client.get("/inb/lot-history", params={"lot_no": f"  {failed} "}).json()
    assert body["latest_inspection"] == "fail" and body["orders"] == []
    assert body["impact"] == {
        "order_count": 0,
        "shipped_count": 0,
        "not_shipped_count": 0,
        "customer_count": 0,
        "claim_count": 0,
    }
    assert client.get("/inb/lot-history", params={"lot_no": "NO-SUCH-LOT"}).status_code == 404
    assert client.get("/inb/lot-history", params={"lot_no": ""}).status_code == 422
    assert client.get("/inb/lot-history").status_code == 422
    assert client.get("/inb/lot-history", params={"lot_no": "X" * 51}).status_code == 422


def test_inb02_requires_login_and_read_permission(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """로그인하지 않으면 401, 읽기 권한이 있는 역할은 조회할 수 있다 (INB-02)."""
    data = seed(test_engine)
    lot_no = data.lots[0].lot_no
    assert make_client().get("/inb/lot-history", params={"lot_no": lot_no}).status_code == 401
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.get("/inb/lot-history", params={"lot_no": lot_no}).status_code == 200
    # 쓰는 경로는 없다
    assert viewer.post("/inb/lot-history", params={"lot_no": lot_no}).status_code in {403, 405}
