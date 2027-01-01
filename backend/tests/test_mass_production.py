"""양산형 추적 구조: 수주 1건 → 만드는 일(작업지시) 여러 건 → 제품 LOT 여러 개
(PRC-01, SHP-01, SHP-02, SHP-03, DSH-01, KPI-01).

수주 1건 = 1건 = 출하 1건은 그 안의 특수한 경우다(순번 1, LOT 1개). 어느 쪽인지는 회사 프로필이
정한다(work_orders_per_order, lots_per_work_order). 데이터는 모두 synthetic(가상)이다.
"""

import dataclasses
import importlib
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.company import load_profile
from app.models import ProductionOrder, Shipment
from app.trace import completed_shipments
from simulator.eto import Scenario, Stage, generate, load
from tests.conftest import TEST_COMPANY
from tests.helpers import CSRF, audit_rows
from tests.order_helpers import admin_client, count
from tests.test_prc_orders import iso, seed_sales_orders
from tests.trace_helpers import NOW, add_inspection, make_order, scalar

MakeClient = Callable[[], TestClient]


@pytest.fixture
def many() -> Iterator[None]:
    """테스트 전용 회사를 양산형(여러 건·여러 LOT)으로 바꾼다."""
    module: Any = importlib.import_module(f"app.companies.{TEST_COMPANY}.profile")
    original = module.PROFILE
    module.PROFILE = dataclasses.replace(
        original, work_orders_per_order="many", lots_per_work_order="many"
    )
    try:
        yield
    finally:
        module.PROFILE = original


def create_order(client: TestClient, order_no: str, **body: Any) -> Any:
    return client.post(
        "/prc/orders",
        json={"order_no": order_no, "order_confirmed_at": iso(10), **body},
        headers=CSRF,
    )


def pass_required(engine: Engine, order_id: int) -> None:
    """출하에 필요한 검사(테스트 전용 회사 프로필)에 모두 합격시킨다."""
    for kind in load_profile(TEST_COMPANY).inspection_types:
        if kind.required_for_shipment:
            add_inspection(engine, order_id, kind.code, at=NOW - timedelta(days=20))


def ship(client: TestClient, order_id: int, **body: Any) -> Any:
    return client.post(
        "/shp/shipments", json={"production_order_id": order_id, **body}, headers=CSRF
    )


# ---------------------------------------------------------------- 수주 1건 → 여러 건


def test_prc01_several_work_orders_for_one_sales_order(
    make_client: MakeClient, test_engine: Engine, many: None
) -> None:
    """PRC-01: 양산형 회사는 수주 1건에 만드는 일을 여러 건 등록하고 순번·수량이 남는다."""
    client = admin_client(make_client, test_engine)
    order_no = seed_sales_orders(client, test_engine)
    first = create_order(client, order_no, planned_quantity="1200")
    # 이미 있으면 그 번호를 알리고 만들지 않는다. 사람이 하나 더 만들기를 고르면 만든다
    asked = create_order(client, order_no, planned_quantity="800.5")
    assert asked.status_code == 409 and asked.json()["code"] == "already_exists"
    assert asked.json()["existing"]["id"] == first.json()["id"]
    assert count(test_engine, "production_orders") == 1
    second = create_order(client, order_no, planned_quantity="800.5", again=True)
    third = create_order(client, order_no, again=True)
    assert [r.status_code for r in (first, second, third)] == [201, 201, 201]
    assert [r.json()["work_order_seq"] for r in (first, second, third)] == [1, 2, 3]
    assert Decimal(second.json()["planned_quantity"]) == Decimal("800.5")
    assert third.json()["planned_quantity"] is None
    stored = scalar(
        test_engine, "SELECT count(*) FROM production_orders WHERE order_no = :n", n=order_no
    )
    assert stored == 3
    # 이미 만든 수주도 후보에 남는다(더 만들 수 있다)
    assert order_no in [c["order_no"] for c in client.get("/prc/order-candidates").json()]
    # 순번과 수량은 감사 로그에 남는다
    created = audit_rows(test_engine, "production_order.created")
    assert created[1]["after"]["work_order_seq"] == 2
    assert created[1]["after"]["planned_quantity"] == "800.5"
    # 목록에 세 건이 따로 나오고 계획 수량이 보인다
    page = client.get("/prc/orders", params={"q": order_no}).json()
    assert page["total"] == 3
    assert sorted(str(i["planned_quantity"]) for i in page["items"]) == ["1200", "800.5", "None"]


def test_prc01_one_per_order_company_keeps_single_order(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """PRC-01: 수주 1건 = 1건인 회사는 그대로다(순번 1, 두 번째는 409, 기록 모양도 그대로)."""
    client = admin_client(make_client, test_engine)
    order_no = seed_sales_orders(client, test_engine)
    made = create_order(client, order_no)
    assert made.status_code == 201 and made.json()["work_order_seq"] == 1
    again = create_order(client, order_no)
    assert again.status_code == 409 and "이미 있습니다" in again.json()["detail"]
    assert count(test_engine, "production_orders") == 1
    assert order_no not in [c["order_no"] for c in client.get("/prc/order-candidates").json()]
    after = audit_rows(test_engine, "production_order.created")[0]["after"]
    assert "work_order_seq" not in after and "planned_quantity" not in after


def test_prc01_quantity_must_be_positive(
    make_client: MakeClient, test_engine: Engine, many: None
) -> None:
    """PRC-01·SHP-01 실패 경로: 수량이 0 이하이거나 숫자가 아니면 거부하고 저장하지 않는다."""
    client = admin_client(make_client, test_engine)
    order_no = seed_sales_orders(client, test_engine)
    for bad in ("0", "-5", "abc"):
        assert create_order(client, order_no, planned_quantity=bad).status_code == 422, bad
    assert count(test_engine, "production_orders") == 0
    order_id = make_order(test_engine)
    for bad in ("0", "-1"):
        assert ship(client, order_id, quantity=bad).status_code == 422, bad
    assert count(test_engine, "shipments") == 0


# ---------------------------------------------------------------- 한 건 → 제품 LOT 여러 개


def test_shp01_several_lots_for_one_work_order(
    make_client: MakeClient, test_engine: Engine, many: None
) -> None:
    """SHP-01: 양산형 회사는 한 건에 출하(제품 LOT)를 여러 개 등록하고 LOT마다 수량이 남는다."""
    client = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, planned_quantity=Decimal(1000))
    pass_required(test_engine, order_id)
    shipped_at = (NOW - timedelta(days=7)).isoformat()
    first = ship(client, order_id, shipped_at=shipped_at, quantity="600")
    second = ship(client, order_id, quantity="400")  # 출하 예정만
    assert (first.status_code, second.status_code) == (201, 201), second.text
    assert first.json()["product_lot_no"] != second.json()["product_lot_no"]
    assert Decimal(second.json()["quantity"]) == Decimal(400)
    # 출하가 있는 건도 출하 등록 후보에 남는다
    options = client.get("/shp/shippable-orders").json()
    assert order_id in [o["id"] for o in options]
    created = audit_rows(test_engine, "shipment.created")
    assert created[0]["after"]["quantity"] == "600"


def test_shp01_one_lot_company_refuses_second_shipment(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """SHP-01 실패 경로: 한 건에 출하 1건인 회사는 두 번째 출하를 409로 거부한다(그대로)."""
    client = admin_client(make_client, test_engine)
    order_id = make_order(test_engine)
    assert ship(client, order_id).status_code == 201
    assert ship(client, order_id).status_code == 409
    assert count(test_engine, "shipments") == 1
    assert order_id not in [o["id"] for o in client.get("/shp/shippable-orders").json()]
    assert "quantity" not in audit_rows(test_engine, "shipment.created")[0]["after"]


def test_dsh_order_is_shipped_only_when_every_lot_is_shipped(
    make_client: MakeClient, test_engine: Engine, many: None
) -> None:
    """DSH-01·KPI-01: 한 건의 출하 완료 = 등록된 LOT이 모두 출하 완료일 때, 가장 늦은 시각."""
    client = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, due_date=(NOW + timedelta(days=30)).date())
    pass_required(test_engine, order_id)
    early, late = NOW - timedelta(days=9), NOW - timedelta(days=3)
    first = ship(client, order_id, shipped_at=early.isoformat()).json()
    second = ship(client, order_id).json()

    def completed() -> dict[int, Any]:
        with Session(test_engine) as db:
            sub = completed_shipments()
            return {
                row.production_order_id: row.shipped_at for row in db.execute(select(sub)).all()
            }

    assert completed() == {}  # LOT 하나가 아직 출하 전
    status = client.get("/dsh/shipping").json()
    assert status["unshipped_order_count"] == 1 and status["shipped_count"] == 1
    done = client.patch(
        f"/shp/shipments/{second['id']}", json={"shipped_at": late.isoformat()}, headers=CSRF
    )
    assert done.status_code == 200, done.text
    assert completed() == {order_id: late}
    assert completed()[order_id] > early and first["id"] != second["id"]
    assert client.get("/dsh/shipping").json()["unshipped_order_count"] == 0


# ---------------------------------------------------------------- 번호로 찾기


def test_shp02_order_number_with_several_work_orders_needs_narrower_key(
    make_client: MakeClient, test_engine: Engine, many: None
) -> None:
    """SHP-02·SHP-03: 수주번호에 만드는 일이 여러 건이면 한 건을 고르지 않고 좁히라고 알린다."""
    client = admin_client(make_client, test_engine)
    one = make_order(test_engine, "VSO-M-0001", work_order_seq=1, work_order_no="VWO-M-1")
    two = make_order(test_engine, "VSO-M-0001", work_order_seq=2, work_order_no="VWO-M-2")
    assert one != two
    refused = client.get("/shp/lot-trace", params={"q": "VSO-M-0001"})
    assert refused.status_code == 409
    assert "2건" in refused.json()["detail"] and "VWO-M-2" in refused.json()["detail"]
    found = client.get("/shp/lot-trace", params={"q": "VWO-M-2"})
    assert found.status_code == 200, found.text
    assert found.json()["matched_by"] == "work_order"
    assert found.json()["order"]["work_order_no"] == "VWO-M-2"
    # 공정 이력은 수주번호로 두 건을 모두 보여 준다
    history = client.get("/prc/history", params={"q": "VSO-M-0001"})
    assert history.status_code == 200, history.text
    found_numbers = [o["order"]["work_order_no"] for o in history.json()["orders"]]
    assert found_numbers == ["VWO-M-1", "VWO-M-2"]
    # 검사 대상: 수주번호로는 고를 수 없고 작업지시번호로 지정한다
    kinds = client.get("/shp/inspections").json()["types"]
    kind = next(k for k in kinds if k["target"] == "production_order")
    body = {"inspection_type": kind["code"], "result": "pass", "inspected_at": iso(1)}
    ambiguous = client.post(
        "/shp/inspections", json={**body, "target_no": "VSO-M-0001"}, headers=CSRF
    )
    assert ambiguous.status_code == 422 and "작업지시번호" in ambiguous.json()["detail"]
    assert count(test_engine, "inspections") == 0
    exact = client.post("/shp/inspections", json={**body, "target_no": "VWO-M-2"}, headers=CSRF)
    assert exact.status_code == 201, exact.text
    assert scalar(test_engine, "SELECT production_order_id FROM inspections") == two


def test_shp02_single_work_order_is_found_by_order_number(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """SHP-02: 수주 1건 = 1건이면 수주번호로 그대로 찾는다(그대로)."""
    client = admin_client(make_client, test_engine)
    make_order(test_engine, "VSO-S-0001")
    found = client.get("/shp/lot-trace", params={"q": "VSO-S-0001"})
    assert found.status_code == 200 and found.json()["matched_by"] == "order"
    assert client.get("/shp/lot-trace", params={"q": "VSO-S-9999"}).status_code == 404


# ---------------------------------------------------------------- 가상 데이터 생성기

MASS = Scenario(
    order_to_work_order_days=Decimal(1),
    stages=(Stage("A1", Decimal("0.5")), Stage("A2", Decimal("0.5"))),
    due_days=7,
    products=(("VP-1", "가상 제품 1"),),
    materials=(("VG", "가상 규격"),),
    order_spacing_days=Decimal("0.5"),
    work_orders_max=3,
    lots_max=3,
    quantity_range=(500, 5000, 100),
    partial_ship_share=0.3,
)
ANCHOR = date(2026, 11, 20)


def test_generator_makes_several_work_orders_and_lots(test_engine: Engine) -> None:
    """PRC-01·SHP-01: 양산형 시나리오는 수주 1건에 여러 건, 한 건에 여러 LOT을 만든다(고정 시드)."""
    data = generate(MASS, outsourced=frozenset(), claim_types=(), anchor=ANCHOR, count=60)
    assert data == generate(MASS, outsourced=frozenset(), claim_types=(), anchor=ANCHOR, count=60)
    by_order: dict[str, list[int]] = {}
    for order in data.orders:
        by_order.setdefault(order.order_no, []).append(order.work_order_seq)
    assert len(by_order) == 60 and len(data.orders) > 60
    assert all(seqs == list(range(1, len(seqs) + 1)) for seqs in by_order.values())
    assert max(len(seqs) for seqs in by_order.values()) == 3
    numbers = [o.work_order_no for o in data.orders if o.work_order_no]
    assert len(numbers) == len(set(numbers))
    multi = [o for o in data.orders if o.more_shipments]
    assert multi and any(m.shipped_at is None for o in multi for m in o.more_shipments)
    for order in data.orders:
        if order.shipment_no and order.planned_quantity is not None:
            lots = [order.quantity, *(m.quantity for m in order.more_shipments)]
            assert sum(q for q in lots if q is not None) == order.planned_quantity
    with Session(test_engine) as db, db.begin():
        counts = load(db, data, "synthetic")
    assert counts["orders"] == len(data.orders)
    expected_lots = sum(1 + len(o.more_shipments) for o in data.orders if o.shipment_no)
    assert counts["shipments"] == expected_lots == count(test_engine, "shipments")
    with Session(test_engine) as db:
        seqs = db.scalars(select(ProductionOrder.work_order_seq)).all()
        quantities = db.scalars(select(Shipment.quantity)).all()
    assert max(seqs) == 3 and all(q is not None and q > 0 for q in quantities)


def test_generator_default_is_one_to_one() -> None:
    """수주 1건 = 1건 = 출하 1건이 기본이다(양산형 값을 주지 않은 시나리오는 그대로)."""
    plain = dataclasses.replace(
        MASS, work_orders_max=1, lots_max=1, quantity_range=None, partial_ship_share=0.0
    )
    data = generate(plain, outsourced=frozenset(), claim_types=(), anchor=ANCHOR, count=40)
    assert len(data.orders) == 40 and len({o.order_no for o in data.orders}) == 40
    assert all(o.work_order_seq == 1 and not o.more_shipments for o in data.orders)
    assert all(o.planned_quantity is None and o.quantity is None for o in data.orders)
