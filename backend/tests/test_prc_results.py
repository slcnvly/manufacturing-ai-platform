"""공정실적관리 API 테스트 (PRC-01): 공정별 시작·종료 시각 등록·조회, 진행 상태.

데이터는 모두 synthetic(가상)이다. 공정 목록은 회사 프로필에서 받는다.
"""

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import final_process_code, load_profile
from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, count, override_settings, role_client
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import NOW, make_order, scalar, seed_generated

MakeClient = Callable[[], TestClient]


def iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat()


def codes() -> list[str]:
    return [p.code for p in load_profile(scenario_company()).standard_processes]


def test_prc01_save_and_read_process_results(make_client: MakeClient, test_engine: Engine) -> None:
    """공정 실적을 저장하면 공정 순서대로 나오고 진행 상태가 바뀐다 (PRC-01)."""
    client = admin_client(make_client, test_engine)
    order_id = make_order(test_engine)
    profile = load_profile(scenario_company())
    all_codes = codes()
    first, final = all_codes[0], final_process_code(profile)
    outsourced = next(p.code for p in profile.standard_processes if p.outsourced)
    execute(
        test_engine,
        "INSERT INTO customers (customer_code, customer_name, partner_type, data_source)"
        " VALUES ('VO-T1', '가상 외주처 T1', '외주처', 'synthetic')",
    )
    vendor_id = scalar(test_engine, "SELECT id FROM customers WHERE customer_code = 'VO-T1'")
    with override_settings(company=scenario_company()):
        empty = client.get(f"/prc/orders/{order_id}").json()
        assert empty["data_kind"] == "synthetic" and empty["order"]["state"] == "not_started"
        assert [p["process_code"] for p in empty["processes"]] == all_codes
        assert all(not p["recorded"] and p["duration_seconds"] is None for p in empty["processes"])

        url = f"/prc/orders/{order_id}/processes"
        saved = client.put(
            f"{url}/{first}", json={"started_at": iso(10), "ended_at": iso(9)}, headers=CSRF
        )
        assert saved.status_code == 200, saved.text
        row = saved.json()["processes"][0]
        assert row["recorded"] and row["duration_seconds"] == 86400
        running = client.put(
            f"{url}/{outsourced}",
            json={"started_at": iso(8), "vendor_id": vendor_id, "remarks": " 외주 출고 "},
            headers=CSRF,
        ).json()
        out_row = next(p for p in running["processes"] if p["process_code"] == outsourced)
        assert out_row["is_outsourced"] and out_row["vendor_name"] == "가상 외주처 T1"
        assert out_row["remarks"] == "외주 출고" and out_row["duration_seconds"] is None
        order = running["order"]
        assert order["state"] == "in_progress" and order["done_count"] == 1
        assert order["process_count"] == len(all_codes)
        assert order["current_process_name"] == out_row["process_name"]

        done = client.put(
            f"{url}/{final}", json={"started_at": iso(2), "ended_at": iso(1)}, headers=CSRF
        ).json()
        assert done["order"]["state"] == "completed"
        page = client.get("/prc/orders").json()
        assert page["total"] == 1 and page["items"][0]["state"] == "completed"
        assert client.get("/prc/orders", params={"state": "completed"}).json()["total"] == 1
        assert client.get("/prc/orders", params={"state": "in_progress"}).json()["total"] == 0
        assert client.get("/prc/orders", params={"state": "not_started"}).json()["total"] == 0
        assert [v["code"] for v in client.get("/prc/vendors").json()] == ["VC-T1", "VO-T1"]

        # 같은 공정을 다시 저장하면 덮어쓰고 전·후를 남긴다. 같은 값이면 기록하지 않는다
        again = {"started_at": iso(10), "ended_at": iso(8.5)}
        assert client.put(f"{url}/{first}", json=again, headers=CSRF).status_code == 200
        assert client.put(f"{url}/{first}", json=again, headers=CSRF).status_code == 200
    assert count(test_engine, "process_results") == 3
    logs = audit_rows(test_engine, "process_result.saved")
    assert len(logs) == 4
    assert logs[0]["before"] is None and logs[-1]["before"]["process_code"] == first


def test_prc01_rejects_invalid_input_without_saving(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """없는 공정·시각 순서 오류·미래 시각·종료만 입력·없는 제작 건은 거부한다 (PRC-01)."""
    client = admin_client(make_client, test_engine)
    order_id = make_order(test_engine)
    first = codes()[0]
    url = f"/prc/orders/{order_id}/processes"
    cases: list[tuple[str, dict[str, Any], int]] = [
        (f"{url}/NOPE", {"started_at": iso(2)}, 422),
        (f"{url}/{first}", {"ended_at": iso(1)}, 422),
        (f"{url}/{first}", {"started_at": iso(1), "ended_at": iso(2)}, 422),
        (f"{url}/{first}", {"started_at": iso(-1)}, 422),
        (f"{url}/{first}", {"started_at": "2026-11-01T09:00:00"}, 422),
        (f"{url}/{first}", {"started_at": iso(2), "vendor_id": 999999}, 422),
        (f"{url}/{first}", {"started_at": iso(2), "unknown": 1}, 422),
        (f"{url}/{first}", {}, 422),
        (f"/prc/orders/999999/processes/{first}", {"started_at": iso(2)}, 404),
    ]
    with override_settings(company=scenario_company()):
        for path, payload, expected in cases:
            response = client.put(path, json=payload, headers=CSRF)
            assert response.status_code == expected, (path, payload, response.text)
        assert client.get("/prc/orders/999999").status_code == 404
        assert client.get("/prc/orders", params={"state": "nope"}).status_code == 422
    assert count(test_engine, "process_results") == 0
    assert audit_rows(test_engine, "process_result.saved") == []


def test_prc01_permissions(make_client: MakeClient, test_engine: Engine) -> None:
    """로그인·권한·CSRF: 생산·품질 역할만 쓴다. 조회·입고출하 역할은 403 (PRC-01)."""
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine)
    path = f"/prc/orders/{order_id}/processes/{codes()[0]}"
    payload = {"started_at": iso(2)}
    anonymous = make_client()
    assert anonymous.get("/prc/orders").status_code == 401
    assert anonymous.get(f"/prc/orders/{order_id}").status_code == 401
    assert anonymous.get("/prc/vendors").status_code == 401
    assert anonymous.put(path, json=payload, headers=CSRF).status_code == 401
    assert admin.put(path, json=payload).status_code == 403  # CSRF 헤더 없음
    with override_settings(company=scenario_company()):
        for login_id, role in (("viewer1", "viewer"), ("logi1", "logistics")):
            reader = role_client(make_client, test_engine, login_id, role)
            assert reader.get("/prc/orders").status_code == 200
            assert reader.put(path, json=payload, headers=CSRF).status_code == 403
        production = role_client(make_client, test_engine, "prod1", "production")
        assert production.put(path, json=payload, headers=CSRF).status_code == 200
    assert count(test_engine, "process_results") == 1


def test_prc01_generated_orders_show_progress(make_client: MakeClient, test_engine: Engine) -> None:
    """가상 데이터: 시작 전·진행 중·완료가 모두 있고 건수가 생성 결과와 같다 (PRC-01)."""
    data = seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    final = final_process_code(load_profile(scenario_company()))
    expected = {
        "not_started": sum(1 for o in data.orders if not o.processes),
        "completed": sum(
            1
            for o in data.orders
            # 마지막 공정을 마쳤거나 모두 나간 건(app.trace.order_finished)
            if any(p.process_code == final and p.ended_at for p in o.processes)
            or o.shipped_at is not None
        ),
    }
    expected["in_progress"] = len(data.orders) - sum(expected.values())
    assert all(expected.values())
    with override_settings(company=scenario_company()):
        for state, total in expected.items():
            page = client.get("/prc/orders", params={"state": state, "page_size": 200}).json()
            assert page["total"] == total, state
            assert {r["state"] for r in page["items"]} == {state}
        sample = next(o for o in data.orders if o.shipment_no and o.processes[-1].ended_at)
        found = client.get("/prc/orders", params={"q": sample.order_no}).json()["items"][0]
        detail = client.get(f"/prc/orders/{found['id']}").json()
    assert found["done_count"] == found["process_count"] == len(sample.processes)
    assert [p["process_code"] for p in detail["processes"]] == codes()
    assert all(p["duration_seconds"] is not None for p in detail["processes"])
    assert "price" not in str(detail)  # 금액은 이 화면에 없다
