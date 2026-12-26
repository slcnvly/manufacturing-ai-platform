"""LOT추적관리 API 테스트 (SHP-02): 제품 LOT에서 원자재 LOT까지 거꾸로. 데이터는 모두 synthetic."""

from collections import Counter
from collections.abc import Callable
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import load_profile
from tests.helpers import execute
from tests.order_helpers import admin_client, override_settings, role_client
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import make_order, seed_generated

MakeClient = Callable[[], TestClient]


def test_shp02_product_lot_traces_back_to_material_lots(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """제품 LOT → 출하 → 제작 건 → 공정·검사 → 원자재 LOT → 클레임이 이어진다 (SHP-02)."""
    data = seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    profile = load_profile(scenario_company())
    usage = Counter(no for o in data.orders for no in o.lot_nos)
    source = next(o for o in data.orders if o.claim_no)
    with override_settings(company=scenario_company()):
        response = client.get("/shp/lot-trace", params={"q": f" {source.product_lot_no} "})
        assert response.status_code == 200, response.text
        body = response.json()
        by_shipment = client.get("/shp/lot-trace", params={"q": source.shipment_no}).json()
        by_order = client.get("/shp/lot-trace", params={"q": source.order_no}).json()
    assert body["data_kind"] == "synthetic" and body["matched_by"] == "product_lot"
    assert (by_shipment["matched_by"], by_order["matched_by"]) == ("shipment", "order")
    assert by_shipment["order"] == by_order["order"] == body["order"]
    assert body["order"]["order_no"] == source.order_no
    assert body["order"]["drawing_no"] == source.drawing_no
    assert body["order"]["data_source"] == "synthetic"
    assert body["shipment"]["product_lot_no"] == source.product_lot_no
    assert [p["process_code"] for p in body["processes"]] == [
        p.code for p in profile.standard_processes
    ]
    outsourced = [p for p in body["processes"] if p["is_outsourced"]]
    assert outsourced and all(p["vendor_name"] for p in outsourced)
    required = {t.name for t in profile.inspection_types if t.required_for_shipment}
    assert required <= {i["inspection_name"] for i in body["inspections"] if i["result"] == "pass"}
    assert [m["lot_no"] for m in body["materials"]] == sorted(source.lot_nos)
    for material in body["materials"]:
        assert material["latest_inspection"] == "pass"
        assert material["other_order_count"] == usage[material["lot_no"]] - 1
    assert [c["claim_no"] for c in body["claims"]] == [source.claim_no]
    assert body["claims"][0]["claim_type_name"] == profile.claim_types[source.claim_type or ""]
    assert "unit_price" not in response.text and "price" not in response.text


def test_shp02_links_the_estimate_and_hides_its_amount(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """SHP-02·QTE-03: 견적 작성 화면의 견적이 이어지고, 금액은 권한이 있는 역할에만 간다."""
    client = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, "VSO-T-0001")
    before = client.get("/shp/lot-trace", params={"q": "VSO-T-0001"}).json()["order"]
    assert (before["estimate_id"], before["estimate_total_amount"], before["site_id"]) == (
        None,
        None,
        None,
    )
    execute(
        test_engine,
        "INSERT INTO estimates (estimate_no, source_type, title, customer_name, quote_date,"
        " total_amount, data_source, created_by)"
        " SELECT 'ES-T-1', 'manual', '시험', '가상 고객사 T1', current_date, 1984900,"
        " 'synthetic', min(id) FROM users",
    )
    execute(
        test_engine,
        "UPDATE production_orders SET estimate_id = (SELECT max(id) FROM estimates) WHERE id = :id",
        id=order_id,
    )
    seen = client.get("/shp/lot-trace", params={"q": "VSO-T-0001"}).json()["order"]
    assert seen["estimate_id"] and Decimal(seen["estimate_total_amount"]) == 1984900
    viewer = role_client(make_client, test_engine, "view1", "viewer")
    hidden = viewer.get("/shp/lot-trace", params={"q": "VSO-T-0001"})
    assert hidden.json()["order"]["estimate_total_amount"] is None
    assert "1984900" not in hidden.text


def test_shp02_order_without_shipment_and_unknown_key(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """출하 전 제작 건은 출하 없이 나오고, 없는 번호는 404, 빈 값은 422 (SHP-02)."""
    client = admin_client(make_client, test_engine)
    make_order(test_engine, "VSO-T-0001")
    body = client.get("/shp/lot-trace", params={"q": "VSO-T-0001"}).json()
    assert body["shipment"] is None and body["matched_by"] == "order"
    assert body["processes"] == [] and body["materials"] == [] and body["claims"] == []
    assert client.get("/shp/lot-trace", params={"q": "NO-SUCH"}).status_code == 404
    assert client.get("/shp/lot-trace", params={"q": "VSO-T"}).status_code == 404  # 일부만은 안 됨
    assert client.get("/shp/lot-trace", params={"q": ""}).status_code == 422
    assert client.get("/shp/lot-trace").status_code == 422
    assert client.get("/shp/lot-trace", params={"q": "X" * 51}).status_code == 422


def test_shp02_requires_login_and_is_read_only(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """로그인 필요, 읽기 권한이면 조회, 쓰기 경로는 없다 (SHP-02)."""
    make_order(test_engine, "VSO-T-0001")
    assert make_client().get("/shp/lot-trace", params={"q": "VSO-T-0001"}).status_code == 401
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.get("/shp/lot-trace", params={"q": "VSO-T-0001"}).status_code == 200
    assert (
        viewer.post(
            "/shp/lot-trace", params={"q": "VSO-T-0001"}, headers={"X-CSRF-Protection": "1"}
        ).status_code
        == 405
    )
