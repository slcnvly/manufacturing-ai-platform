"""목록 화면 위의 요약 (PRC-01, SHP-01, SHP-02, SHP-03, SHP-04, INB-01, INB-02, HUB-02, QTE-03).

요약의 숫자와 그 숫자를 눌렀을 때 표의 건수가 같은지, 회사 프로필에 적힌 화면에만 있는지 본다.
데이터는 모두 synthetic이다.
"""

from collections.abc import Callable
from datetime import timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.company import load_profile
from app.list_summary import FOCUSES, SCREENS
from app.models import Customer, Inspection, MaterialLot, ProcessResult, Shipment
from app.trace import TIME_ZONE
from tests.order_helpers import admin_client, override_settings, role_client
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import NOW, add_inspection, make_order, seed_generated

MakeClient = Callable[[], TestClient]

# 요약의 "오늘"은 업무 시간대의 날짜다. UTC 날짜로 잡으면 한국 시간 자정~오전 9시에 하루 어긋난다
TODAY = NOW.astimezone(ZoneInfo(TIME_ZONE)).date()

# 요약 이름 → 그 요약이 거르는 목록 API
LISTS = {
    "orders": "/prc/orders",
    "shipments": "/shp/shipments",
    "lot_trace": "/shp/shipments",
    "lots": "/inb/material-lots",
    "lot_history": "/inb/material-lots",
    "inspections": "/shp/inspections",
    "claims": "/shp/claims",
    "sales_orders": "/hub/sales-orders",
    "estimates": "/qte/estimates",
}


def _summary(client: TestClient, screen: str) -> dict[str, int]:
    response = client.get(f"/flow/list-summary/{screen}")
    assert response.status_code == 200, (screen, response.text)
    return {tile["key"]: tile["count"] for tile in response.json()["tiles"]}


def _listed(client: TestClient, screen: str, focus: str) -> int:
    response = client.get(LISTS[screen], params={"focus": focus})
    assert response.status_code == 200, (screen, focus, response.text)
    body = response.json()
    return int(body["total"]) if "total" in body else len(body["items"])


def test_summary_numbers_match_filtered_lists(make_client: MakeClient, test_engine: Engine) -> None:
    """요약의 모든 칸: 숫자 = 그 조건으로 거른 목록의 건수.

    요구사항 PRC-01, SHP-01~04, INB-01~02, HUB-02, QTE-03.
    """
    client = admin_client(make_client, test_engine)
    seed_generated(test_engine)
    profile = load_profile(scenario_company())
    assert set(SCREENS) == set(LISTS) == set(profile.list_summaries)
    seen = 0
    with override_settings(company=scenario_company()):
        for screen in SCREENS:
            if screen == "estimates" and not profile.estimate_module:
                continue  # 견적 작성 화면이 없는 회사는 목록 주소가 404다
            tiles = _summary(client, screen)
            assert list(tiles) == list(SCREENS[screen].tiles)
            for key, count in tiles.items():
                assert _listed(client, screen, key) == count, (screen, key)
                seen += count
    # 생성기 자료에서 적어도 몇 칸은 0이 아니어야 비교가 뜻이 있다
    assert seen > 0


def test_prc01_orders_summary_counts_due_and_stage(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """공정실적: 납기 지남·임박은 끝나지 않은 건만 세고, 급한 순서는 납기가 이른 순서다 (PRC-01)."""
    client = admin_client(make_client, test_engine)
    today = TODAY
    final = load_profile(scenario_company()).packing_process_code
    late = make_order(test_engine, "VSO-T-0001", due_date=today - timedelta(days=40))
    make_order(test_engine, "VSO-T-0002", due_date=today + timedelta(days=2))
    make_order(test_engine, "VSO-T-0003", due_date=today + timedelta(days=200))
    done = make_order(test_engine, "VSO-T-0004", due_date=today - timedelta(days=50))
    # 마지막 공정의 시각을 적지 않고 나간 건: 첫 화면처럼 끝난 건이다("납기 지남"으로 세지 않는다)
    gone = make_order(test_engine, "VSO-T-0005", due_date=today - timedelta(days=60))
    with Session(test_engine) as db, db.begin():
        db.add(ProcessResult(production_order_id=gone, process_code="001", started_at=NOW))
        db.add(
            Shipment(
                shipment_no="SH-T-5",
                product_lot_no="PL-T-5",
                production_order_id=gone,
                shipped_at=NOW,
            )
        )
        db.add(ProcessResult(production_order_id=late, process_code="001", started_at=NOW))
        db.add(
            ProcessResult(
                production_order_id=done, process_code=final, started_at=NOW, ended_at=NOW
            )
        )
    with override_settings(company=scenario_company()):
        body = client.get("/flow/list-summary/orders").json()
        counts = {tile["key"]: tile["count"] for tile in body["tiles"]}
        # 끝난 건(0004)은 납기가 지났어도 "납기 지남"에 넣지 않는다
        assert counts == {
            "overdue": 1,
            "due_soon": 1,
            "not_started": 2,
            "in_progress": 1,
            "completed": 2,
        }
        home = {s["key"]: s for s in client.get("/flow/home").json()["sections"]}
        assert home["overdue"]["total"] == 1 and home["overdue"]["note"]
        status = client.get("/dsh/production").json()
        assert (status["overdue_open_count"], status["completed_count"]) == (1, 2)
        shipped = client.get("/prc/orders", params={"q": "0005"}).json()["items"]
        assert [row["state"] for row in shipped] == ["completed"]
        tones = {tile["key"]: tile["tone"] for tile in body["tiles"]}
        assert tones["overdue"] == "danger" and tones["due_soon"] == "warn"
        assert [tile["label"] for tile in body["tiles"]][1] == f"납기 {body['soon_days']}일 이내"
        urgent = body["urgent"]
        assert [row["q"] for row in urgent] == ["VSO-T-0001", "VSO-T-0002", "VSO-T-0003"]
        assert urgent[0]["late"] is True and "40일 지남" in urgent[0]["detail"]
        assert urgent[1]["late"] is False and "2일 남음" in urgent[1]["detail"]
        assert body["urgent_action"] == "공정 보기"
        overdue = client.get("/prc/orders", params={"focus": "overdue"}).json()
        assert [row["order_no"] for row in overdue["items"]] == ["VSO-T-0001"]
        # 찾는 말과 함께 쓰면 둘 다 만족하는 줄만 나온다
        both = client.get("/prc/orders", params={"focus": "not_started", "q": "0003"}).json()
        assert [row["order_no"] for row in both["items"]] == ["VSO-T-0003"]


def test_shp01_inb01_summary_counts_today_and_inspection(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """출하: 오늘 나갈 것은 지난 예정도 넣는다. 입고: 검사 전·불합격은 가장 최근 검사로 본다."""
    client = admin_client(make_client, test_engine)
    today = TODAY
    order_id = make_order(test_engine, "VSO-T-0001", due_date=today - timedelta(days=3))
    other_id = make_order(test_engine, "VSO-T-0002", due_date=today + timedelta(days=90))
    with Session(test_engine) as db, db.begin():
        supplier = db.query(Customer).filter_by(customer_code="VC-T1").one()
        db.add_all(
            [
                Shipment(
                    shipment_no="SH-T-1",
                    product_lot_no="FG-T-1",
                    production_order_id=order_id,
                    planned_ship_date=today - timedelta(days=1),
                ),
                Shipment(
                    shipment_no="SH-T-2",
                    product_lot_no="FG-T-2",
                    production_order_id=other_id,
                    planned_ship_date=today + timedelta(days=60),
                ),
                Shipment(
                    shipment_no="SH-T-3",
                    product_lot_no="FG-T-3",
                    production_order_id=other_id,
                    shipped_at=NOW,
                ),
            ]
        )
        lots = [
            MaterialLot(
                lot_no=f"VL-T-{n}",
                received_on=today - timedelta(days=days),
                supplier_id=supplier.id,
                material_grade="STS304",
                spec="6T",
                weight_kg=100,
                data_source="synthetic",
            )
            for n, days in ((1, 0), (2, 0), (3, 400))
        ]
        db.add_all(lots)
        db.flush()
        lot_ids = [lot.id for lot in lots]
    incoming = next(
        t.code
        for t in load_profile(scenario_company()).inspection_types
        if t.target == "material_lot"
    )
    # LOT 2: 불합격 뒤 합격(가장 최근이 합격) / LOT 3: 합격 뒤 불합격(가장 최근이 불합격)
    for lot_id, results in ((lot_ids[1], ("fail", "pass")), (lot_ids[2], ("pass", "fail"))):
        for step, result in enumerate(results):
            _lot_inspection(test_engine, lot_id, incoming, result, step)
    with override_settings(company=scenario_company()):
        shipments = _summary(client, "shipments")
        assert shipments["ship_today"] == 1 and shipments["overdue"] == 1
        assert shipments["planned"] == 2 and shipments["shipped_today"] == 1
        urgent = client.get("/flow/list-summary/shipments").json()["urgent"]
        assert [row["q"] for row in urgent] == ["SH-T-1", "SH-T-2"] and urgent[0]["late"] is True
        lots_summary = _summary(client, "lots")
        assert lots_summary == {
            "received_today": 2,
            "received_week": 2,
            "no_inspection": 1,
            "inspection_fail": 1,
        }
        failed = client.get("/inb/material-lots", params={"focus": "inspection_fail"}).json()
        assert [lot["lot_no"] for lot in failed["items"]] == ["VL-T-3"]
        # LOT 화면의 요약은 같은 목록의 다른 칸 묶음이다
        assert list(_summary(client, "lot_history")) == list(SCREENS["lot_history"].tiles)


def _lot_inspection(engine: Engine, lot_id: int, code: str, result: str, step: int) -> None:
    with Session(engine) as db, db.begin():
        db.add(
            Inspection(
                inspection_type=code,
                material_lot_id=lot_id,
                result=result,
                inspected_at=NOW - timedelta(hours=10 - step),
            )
        )


def test_summary_only_where_profile_lists_it(make_client: MakeClient, test_engine: Engine) -> None:
    """실패 경로: 프로필에 없는 회사·없는 화면은 404, 메뉴 권한이 없으면 403, 모르는 조건은 422."""
    client = admin_client(make_client, test_engine)
    order_id = make_order(test_engine)
    add_inspection(test_engine, order_id, "final")
    # 요약을 켜지 않은 회사: 요약 주소는 없고 로그인 정보에도 없다. 목록의 focus는 그대로 받는다
    with override_settings(company="testco"):
        assert load_profile("testco").list_summaries == frozenset()
        for screen in SCREENS:
            response = client.get(f"/flow/list-summary/{screen}")
            assert response.status_code == 404, screen
        assert client.get("/auth/me").json()["list_summaries"] == []
        assert client.get("/prc/orders", params={"focus": "overdue"}).status_code == 200
    with override_settings(company=scenario_company()):
        assert client.get("/auth/me").json()["list_summaries"] == sorted(SCREENS)
        assert client.get("/flow/list-summary/nothing").status_code == 404
        for path in set(LISTS.values()) - {"/qte/estimates"}:
            bad = client.get(path, params={"focus": "no_such_focus"})
            assert bad.status_code == 422, path
        # 입고·출하 담당은 견적 메뉴 권한이 없다
        logistics = role_client(make_client, test_engine, "log1", "logistics")
        assert logistics.get("/flow/list-summary/estimates").status_code == 403
        assert logistics.get("/flow/list-summary/shipments").status_code == 200
    # 로그인하지 않으면 401
    assert make_client().get("/flow/list-summary/orders").status_code == 401


def test_focus_names_are_known_to_screens() -> None:
    """요약의 칸은 모두 그 목록의 조건에 있다(없는 이름을 화면에 내보내지 않는다)."""
    for name, screen in SCREENS.items():
        assert set(screen.tiles) <= set(FOCUSES[screen.base]), name
        assert (screen.urgent is None) == (screen.urgent_title == ""), name
