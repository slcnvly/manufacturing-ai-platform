"""이 회사의 현장 화면 설정 테스트 (PRC-01, SHP-03, INB-02). 값은 모두 지어낸 것이다.

공통 동작은 tests/test_field_screens.py가 본다. 여기서는 이 회사의 설정만 본다.
"""

from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.companies.kyungdong.request_form import WORK_TYPES
from tests.helpers import CSRF
from tests.order_helpers import admin_client, override_settings
from tests.test_field_screens import act, ok, open_job
from tests.trace_helpers import make_order

MakeClient = Callable[[], TestClient]


def test_prc01_field_setup(make_client: MakeClient, test_engine: Engine) -> None:
    """작업 종류는 자료 요청 표와 같은 코드이고, 공장 안의 일이 아닌 것은 묻지 않는다."""
    admin = admin_client(make_client, test_engine)
    with override_settings(company="kyungdong"):
        setup = ok(admin.get("/field/setup"))
    assert setup["default_process"] == "005" and setup["inspection_process"] == "009"
    assert setup["uses_parts"] and not setup["uses_quantity"] and setup["lot_process"] == ""
    offered = {t["code"] for t in setup["work_types"]}
    assert offered == {code for code, _ in WORK_TYPES} - {"W-DESIGN", "W-INSTALL"}


def test_shp03_pressure_tests_are_decided_per_order(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """수압·기밀·진공은 건마다 적용 여부를 정해야 하고, 기준이 없으면 지어내지 않는다 (SHP-03)."""
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, work_order_no="WO-1")
    with override_settings(company="kyungdong"):
        job = ok(open_job(admin, order_id, "009"))
        states = {i["code"]: i["applicability"] for i in job["inspections"]}
        assert states == {
            "hydro": "undecided",
            "airtight": "undecided",
            "vacuum": "undecided",
            "outgoing": "required",
        }
        assert all(i["standards"] == [] for i in job["inspections"])
        blocked = act(admin, job["id"], "ship")
        assert blocked.status_code == 409 and "기밀 Test 적용 여부" in blocked.json()["detail"]
        url = f"/field/jobs/{job['id']}/requirements/vacuum"
        no_basis = {"is_applicable": False, "basis": ""}
        assert admin.put(url, json=no_basis, headers=CSRF).status_code == 422
        body = {"is_applicable": False, "basis": "승인 검사계획"}
        after = ok(admin.put(url, json=body, headers=CSRF))
        left = [r["label"] for r in after["remaining_ship"]]
        assert "진공 Test 적용 여부" not in left and "수압 Test 적용 여부" in left
