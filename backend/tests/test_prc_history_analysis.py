"""공정이력조회(PRC-04)와 공정데이터 분석(PRC-05) 테스트. 데이터는 모두 synthetic(가상)이다."""

from collections import Counter
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import load_profile
from tests.helpers import CSRF
from tests.order_helpers import admin_client, override_settings, role_client
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import NOW, make_order, seed_generated

MakeClient = Callable[[], TestClient]


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat()


def test_prc04_history_by_order_lot_and_material_lot(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """수주번호·작업지시번호·제품 LOT·원자재 LOT으로 공정 이력을 찾는다 (PRC-04)."""
    data = seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    codes = [p.code for p in load_profile(scenario_company()).standard_processes]
    source = next(o for o in data.orders if o.claim_no and o.work_order_no)
    usage = Counter(no for o in data.orders for no in o.lot_nos)
    shared = next(no for no, n in usage.items() if n >= 2)
    with override_settings(company=scenario_company()):
        by_order = client.get("/prc/history", params={"q": f" {source.order_no} "})
        assert by_order.status_code == 200, by_order.text
        body = by_order.json()
        found = {
            key: client.get("/prc/history", params={"q": value}).json()
            for key, value in (
                ("work_order", source.work_order_no),
                ("product_lot", source.product_lot_no),
                ("shipment", source.shipment_no),
            )
        }
        by_lot = client.get("/prc/history", params={"q": shared}).json()
    assert body["data_kind"] == "synthetic" and body["matched_by"] == "order"
    assert len(body["orders"]) == 1 and body["truncated"] is False
    history = body["orders"][0]
    assert history["order"]["order_no"] == source.order_no
    assert history["product_lot_no"] == source.product_lot_no and history["claim_count"] == 1
    assert [p["process_code"] for p in history["processes"]] == codes
    assert history["processes"][0]["wait_seconds"] is None
    # 생성기는 앞 공정이 끝나는 시각에 다음 공정을 시작한다 → 대기 0 이상
    assert all(
        p["wait_seconds"] is not None and p["wait_seconds"] >= 0 for p in history["processes"][1:]
    )
    for key, other in found.items():
        assert (
            other["matched_by"] == key
            and other["orders"][0]["order"]["order_no"] == source.order_no
        )
    users = sorted(o.order_no for o in data.orders if shared in o.lot_nos)
    assert by_lot["matched_by"] == "material_lot"
    assert [o["order"]["order_no"] for o in by_lot["orders"]] == users
    assert "price" not in str(body)


def test_prc04_missing_times_and_unknown_key(make_client: MakeClient, test_engine: Engine) -> None:
    """시각이 없으면 소요·대기는 null, 없는 번호는 404, 빈 값은 422 (PRC-04)."""
    client = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, "VSO-T-0001")
    codes = [p.code for p in load_profile(scenario_company()).standard_processes]
    with override_settings(company=scenario_company()):
        url = f"/prc/orders/{order_id}/processes"
        client.put(f"{url}/{codes[0]}", json={"started_at": iso(5)}, headers=CSRF)
        client.put(
            f"{url}/{codes[1]}", json={"started_at": iso(4), "ended_at": iso(3)}, headers=CSRF
        )
        body = client.get("/prc/history", params={"q": "VSO-T-0001"}).json()
        assert client.get("/prc/history", params={"q": "NO-SUCH"}).status_code == 404
        assert client.get("/prc/history", params={"q": "VSO-T"}).status_code == 404
    rows = body["orders"][0]["processes"]
    assert rows[0]["duration_seconds"] is None and rows[1]["duration_seconds"] == 86400
    assert rows[1]["wait_seconds"] is None  # 앞 공정이 끝나지 않았다
    assert rows[2]["recorded"] is False and rows[2]["wait_seconds"] is None
    assert body["orders"][0]["product_lot_no"] is None and body["orders"][0]["claim_count"] == 0
    assert client.get("/prc/history", params={"q": ""}).status_code == 422
    assert client.get("/prc/history").status_code == 422


def test_prc05_analysis_matches_generated_data(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """공정별 평균 소요 시간·진행 중 건수가 생성 결과와 같고 가장 긴 공정을 알려 준다 (PRC-05)."""
    data = seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    profile = load_profile(scenario_company())
    with override_settings(company=scenario_company()):
        response = client.get("/prc/analysis")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [p["process_code"] for p in body["processes"]] == [
        p.code for p in profile.standard_processes
    ]
    expected: dict[str, list[float]] = {}
    running: Counter[str] = Counter()
    for order in data.orders:
        for process in order.processes:
            if process.started_at and process.ended_at:
                seconds = (process.ended_at - process.started_at).total_seconds()
                expected.setdefault(process.process_code, []).append(seconds)
            elif process.started_at:
                running[process.process_code] += 1
    for row in body["processes"]:
        values = expected[row["process_code"]]
        assert row["measured_count"] == len(values)
        average = Decimal(str(sum(values) / len(values) / 3600))
        assert abs(Decimal(row["average_hours"]) - average) <= Decimal("0.1")
        assert (
            Decimal(row["min_hours"]) <= Decimal(row["average_hours"]) <= Decimal(row["max_hours"])
        )
        assert row["running_count"] == running[row["process_code"]]
        assert row["missing_time_count"] == 0
    longest = max(expected, key=lambda c: sum(expected[c]) / len(expected[c]))
    assert body["longest_process_code"] == longest
    shares = sum((Decimal(p["share"]) for p in body["processes"]), Decimal(0))
    assert abs(shares - 100) <= 1
    assert sum(p["running_count"] for p in body["processes"]) == sum(running.values()) > 0
    assert body["most_running_process_code"] in running
    assert "price" not in response.text


def test_prc05_empty_is_null_and_period_filters(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """실적이 없으면 시간은 null(0이 아니다). 기간은 공정 종료일로 거른다 (PRC-05)."""
    client = admin_client(make_client, test_engine)
    codes = [p.code for p in load_profile(scenario_company()).standard_processes]
    with override_settings(company=scenario_company()):
        empty = client.get("/prc/analysis").json()
        assert all(
            p["average_hours"] is None and p["measured_count"] == 0 for p in empty["processes"]
        )
        assert empty["total_average_hours"] is None and empty["longest_process_code"] is None
        assert empty["most_running_process_code"] is None
        order_id = make_order(test_engine)
        url = f"/prc/orders/{order_id}/processes"
        client.put(
            f"{url}/{codes[0]}", json={"started_at": iso(40), "ended_at": iso(39)}, headers=CSRF
        )
        client.put(
            f"{url}/{codes[1]}", json={"started_at": iso(38), "ended_at": iso(36)}, headers=CSRF
        )
        client.put(f"{url}/{codes[2]}", json={"started_at": iso(2)}, headers=CSRF)
        full = client.get("/prc/analysis").json()
        recent = client.get(
            "/prc/analysis", params={"date_from": (NOW - timedelta(days=10)).date().isoformat()}
        ).json()
        bad = client.get(
            "/prc/analysis", params={"date_from": "2026-12-31", "date_to": "2026-01-01"}
        )
    first, second, third = full["processes"][:3]
    assert Decimal(first["average_hours"]) == Decimal("24.0")
    assert Decimal(second["average_hours"]) == Decimal("48.0")
    assert Decimal(second["average_wait_hours"]) == Decimal("24.0") and second["waited_count"] == 1
    assert third["running_count"] == 1 and third["average_hours"] is None
    assert (
        full["longest_process_code"] == codes[1] and full["most_running_process_code"] == codes[2]
    )
    assert Decimal(full["total_average_hours"]) == Decimal("72.0")
    assert all(p["measured_count"] == 0 for p in recent["processes"])
    assert recent["processes"][2]["running_count"] == 1  # 진행 중은 기간과 무관
    assert bad.status_code == 422


def test_prc04_prc05_permissions(make_client: MakeClient, test_engine: Engine) -> None:
    """로그인 필요, 읽기 전용 (PRC-04, PRC-05)."""
    make_order(test_engine, "VSO-T-0001")
    anonymous = make_client()
    assert anonymous.get("/prc/history", params={"q": "VSO-T-0001"}).status_code == 401
    assert anonymous.get("/prc/analysis").status_code == 401
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.get("/prc/history", params={"q": "VSO-T-0001"}).status_code == 200
    assert viewer.get("/prc/analysis").status_code == 200
    assert viewer.post("/prc/analysis", headers=CSRF).status_code == 405
    assert viewer.post("/prc/history", params={"q": "x"}, headers=CSRF).status_code == 405


def test_prc04_number_candidates_by_part(make_client: MakeClient, test_engine: Engine) -> None:
    """번호의 일부만 넣어도 후보(수주·작업지시·제품 LOT·출하·원자재 LOT)를 준다 (PRC-04, SHP-02)."""
    data = seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    source = next(o for o in data.orders if o.shipment_no and o.work_order_no and o.lot_nos)
    assert source.product_lot_no is not None
    url = "/prc/number-candidates"
    by_order = client.get(url, params={"q": source.order_no[2:]}).json()["items"]
    assert {"kind": "order", "number": source.order_no, "label": source.product_name} in by_order
    kinds = {
        "work_order": source.work_order_no,
        "product_lot": source.product_lot_no,
        "shipment": source.shipment_no,
        "material_lot": source.lot_nos[0],
    }
    for kind, number in kinds.items():
        assert number is not None
        found = client.get(url, params={"q": f" {number[1:]} "}).json()["items"]
        assert (kind, number) in {(c["kind"], c["number"]) for c in found}
    # 종류마다 5개까지만 준다. 원자재 LOT은 빼 달라고 할 수 있다
    wide = client.get(url, params={"q": "RM-"}).json()["items"]
    assert 1 <= len([c for c in wide if c["kind"] == "material_lot"]) <= 5
    narrow = client.get(url, params={"q": "RM-", "material_lots": "false"}).json()["items"]
    assert [c for c in narrow if c["kind"] == "material_lot"] == []


def test_prc04_recent_numbers(make_client: MakeClient, test_engine: Engine) -> None:
    """찾기 전에 보여 줄 최근 건: 최근 것부터, 수주번호마다 한 줄 (PRC-04).

    실패 경로: 로그인하지 않으면 401, 건이 없으면 빈 목록.
    """
    url = "/prc/recent-numbers"
    assert make_client().get(url).status_code == 401
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.get(url).json() == {"items": []}
    make_order(test_engine, "VSO-T-0001")
    make_order(test_engine, "VSO-T-0002")
    items = viewer.get(url).json()["items"]
    assert [(c["kind"], c["number"]) for c in items] == [
        ("order", "VSO-T-0002"),
        ("order", "VSO-T-0001"),
    ]
    assert all(c["label"] for c in items)


def test_prc04_number_candidates_rejects_and_empty(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """실패 경로: 로그인 필요(401), 한 글자는 거부(422), 맞는 번호가 없으면 빈 목록 (PRC-04)."""
    make_order(test_engine, "VSO-T-0001")
    url = "/prc/number-candidates"
    assert make_client().get(url, params={"q": "VSO"}).status_code == 401
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.get(url, params={"q": "V"}).status_code == 422
    assert viewer.get(url, params={"q": "없는번호"}).json() == {"items": []}
    assert [c["number"] for c in viewer.get(url, params={"q": "T-00"}).json()["items"]] == [
        "VSO-T-0001"
    ]
