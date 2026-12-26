"""이 회사의 현장 화면 설정 테스트 (PRC-01, SHP-01, INB-02). 값은 모두 지어낸 것이다.

공통 동작은 tests/test_field_screens.py가 본다. 여기서는 이 회사의 설정으로 끝까지 가는지만 본다.
"""

from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.companies.onetouch.eto_scenario import SCENARIO
from app.companies.onetouch.profile import PROFILE
from app.process_routes import processes_of
from tests.helpers import CSRF
from tests.order_helpers import admin_client, override_settings
from tests.test_field_screens import act, add_lot, approve, check, ok, open_job, quantity
from tests.trace_helpers import NOW, make_order

MakeClient = Callable[[], TestClient]


def test_prc01_field_setup_uses_company_processes(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """공정 순서는 이 회사의 표준 공정이고 수량을 적는다. 부위와 공수 항목은 묻지 않는다."""
    admin = admin_client(make_client, test_engine)
    with override_settings(company="onetouch"):
        setup = ok(admin.get("/field/setup"))
    codes = [p["code"] for p in setup["processes"]]
    assert codes == ["P10", "P20", "P30", "P40", "P50", "P60", "P65", "P70", "P80"]
    assert (setup["default_process"], setup["lot_process"]) == ("P60", "P65")
    assert setup["uses_quantity"] and not setup["uses_parts"] and setup["work_types"] == []


def test_inb02_coil_is_needed_before_coil_loading(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """코일 투입은 코일 LOT과 대조 확인이 있어야 시작한다 (INB-02, PRC-01)."""
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, work_order_no="WO-1")
    add_lot(test_engine)
    with override_settings(company="onetouch"):
        job = ok(open_job(admin, order_id, "P10"))
        assert job["needs_material"]
        approve(admin, order_id)
        ok(check(admin, job["id"], "standard"))
        ok(check(admin, job["id"], "coil_match"))
        blocked = act(admin, job["id"], "start")
        assert blocked.status_code == 409
        ok(act(admin, job["id"], "materials", {"lot_no": "RL-1"}))
        assert ok(act(admin, job["id"], "start"))["my_state"] == "work"


def test_prc01_c_channel_has_no_welding(make_client: MakeClient, test_engine: Engine) -> None:
    """C형강은 용접을 거치지 않고 각관은 거친다. 생성기 자료도 같다 (PRC-01, 2026-12-26 회신)."""
    admin = admin_client(make_client, test_engine)
    channel = make_order(test_engine, "VSO-1", work_order_no="WO-1", product_name="C형강")
    tube = make_order(test_engine, "VSO-2", work_order_no="WO-2", product_name="각관")
    with override_settings(company="onetouch"):
        waiting = ok(admin.get("/field/today", params={"process_code": "P50"}))["waiting"]
        assert [c["work_order_no"] for c in waiting] == ["WO-2"]
        assert open_job(admin, channel, "P50").status_code == 409
        assert "P50" in ok(open_job(admin, tube, "P50"))["process_codes"]
    known = {p.code for p in PROFILE.standard_processes}
    assert all(set(r.process_codes) <= known for r in PROFILE.process_routes)
    for code, name in SCENARIO.products:
        skipped = {process for product, process in SCENARIO.skipped_stages if product == code}
        passed = {p.code for p in processes_of(PROFILE, name)}
        assert known - passed == skipped, name


def test_prc01_made_means_bundled_and_packed(make_client: MakeClient, test_engine: Engine) -> None:
    """절단이 끝나도 아직 만드는 중이고, 묶음·포장이 끝나야 생산 완료다 (PRC-01)."""
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, work_order_no="WO-1")
    done = {
        "started_at": (NOW - timedelta(hours=5)).isoformat(),
        "ended_at": (NOW - timedelta(hours=4)).isoformat(),
    }
    states = []
    with override_settings(company="onetouch"):
        for code in ("P60", "P65"):
            url = f"/prc/orders/{order_id}/processes/{code}"
            saved = ok(admin.put(url, json=done, headers=CSRF))
            states.append(saved["order"]["state"])
    assert states == ["in_progress", "completed"]


def test_shp01_packing_close_makes_lot_before_inspections(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """절단은 마킹 확인이 먼저이고, 묶음·포장을 마감하면 출하 전 제품 LOT이 생긴다 (SHP-01)."""
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, work_order_no="WO-1")
    with override_settings(company="onetouch"):
        job_id = ok(open_job(admin, order_id, "P60"))["id"]
        approve(admin, order_id)
        ok(check(admin, job_id, "standard"))
        ok(act(admin, job_id, "start"))
        url = f"/field/jobs/{job_id}/quantity"
        wrong = admin.put(url, json=quantity("100", "95", "2", "1"), headers=CSRF)
        assert wrong.status_code == 422 and "2만큼 모자랍니다" in wrong.json()["detail"]
        ok(admin.put(url, json=quantity("100", "97", "2", "1"), headers=CSRF))
        ok(act(admin, job_id, "stop"))
        assert act(admin, job_id, "close", {"process_done": True}).status_code == 409
        ok(check(admin, job_id, "marking"))
        assert ok(act(admin, job_id, "close", {"process_done": True}))["lot"] is None

        job_id = ok(open_job(admin, order_id, "P65"))["id"]
        ok(check(admin, job_id, "standard"))
        ok(act(admin, job_id, "start"))
        url = f"/field/jobs/{job_id}/quantity"
        ok(admin.put(url, json=quantity("97", "97", "0", "0"), headers=CSRF))
        ok(act(admin, job_id, "stop"))
        closed = ok(act(admin, job_id, "close", {"process_done": True}))
        assert Decimal(closed["lot"]["quantity"]) == 97 and closed["lot"]["shipped_at"] is None
