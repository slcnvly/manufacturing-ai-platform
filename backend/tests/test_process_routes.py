"""제품에 따라 다른 공정 순서 테스트 (PRC-01). 데이터는 synthetic, 회사는 테스트 전용이다."""

from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.company import ProcessRoute
from app.process_routes import NOT_IN_ROUTE, processes_of
from simulator.eto import generate
from tests.company_fixtures.testplant.eto_scenario import SCENARIO
from tests.company_fixtures.testplant.profile import PROFILE
from tests.helpers import CSRF, execute
from tests.order_helpers import admin_client, override_settings
from tests.test_field_screens import ok, open_job, use_profile
from tests.trace_helpers import NOW, make_order, scalar

MakeClient = Callable[[], TestClient]

ALL = tuple(p.code for p in PROFILE.standard_processes)
# "가"는 접합(005)을 거치지 않고, "나"는 모두 거친다. 다른 이름은 정한 것이 없다
WITHOUT_JOIN = tuple(code for code in ALL if code != "005")
ROUTES = (
    ProcessRoute(WITHOUT_JOIN, shapes=("c_channel",), words=("제품 가",)),
    ProcessRoute(ALL, shapes=("square_tube",), words=("제품 나",)),
)


def add_spec(engine: Engine, code: str, shape: str) -> int:
    execute(
        engine,
        "INSERT INTO member_specs (spec_code, shape, height, width, thickness,"
        " unit_weight_kg_per_m, data_source, created_by)"
        " SELECT :code, :shape, 50, 50, 2, 3, 'synthetic', min(id) FROM users",
        code=code,
        shape=shape,
    )
    value: int = scalar(engine, "SELECT id FROM member_specs WHERE spec_code = :c", c=code)
    return value


def test_prc01_route_is_chosen_by_shape_then_by_name() -> None:
    """규격의 모양을 알면 모양이 이름보다 먼저다. 맞는 것이 없으면 모두 거친다."""
    profile = replace(PROFILE, process_routes=ROUTES)

    def codes(name: str, shape: str | None = None) -> tuple[str, ...]:
        return tuple(p.code for p in processes_of(profile, name, shape))

    assert codes("시험 제품 가") == WITHOUT_JOIN
    assert codes("시험 제품 나") == ALL and codes("시험 제품 다") == ALL
    assert codes("시험 제품 가", "square_tube") == ALL
    assert codes("이름 없음", "c_channel") == WITHOUT_JOIN
    assert tuple(p.code for p in processes_of(PROFILE, "시험 제품 가")) == ALL


def test_prc01_skipped_process_is_hidden_and_refused(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """거치지 않는 공정은 목록과 현장 대기에 없고, 적거나 시작하려 하면 이유와 함께 막는다."""
    use_profile(monkeypatch, process_routes=ROUTES)
    client = admin_client(make_client, test_engine)
    by_name = make_order(test_engine, "VSO-1", work_order_no="WO-1", product_name="시험 제품 가")
    full = make_order(test_engine, "VSO-2", work_order_no="WO-2", product_name="시험 제품 나")
    by_shape = make_order(
        test_engine,
        "VSO-3",
        work_order_no="WO-3",
        product_name="시험 제품 나",
        spec_id=add_spec(test_engine, "VC-1", "c_channel"),
    )
    plain = make_order(test_engine, "VSO-4", work_order_no="WO-4", product_name="다른 이름")
    start = {"started_at": (NOW - timedelta(days=3)).isoformat()}

    def waiting(code: str) -> set[str]:
        today = ok(client.get("/field/today", params={"process_code": code}))
        return {c["work_order_no"] for c in today["waiting"]}

    with override_settings(company="testplant"):
        assert waiting("005") == {"WO-2", "WO-4"}
        assert waiting("004") == {"WO-1", "WO-2", "WO-3", "WO-4"}
        for order_id in (by_name, by_shape):
            detail: dict[str, Any] = client.get(f"/prc/orders/{order_id}").json()
            assert [p["process_code"] for p in detail["processes"]] == list(WITHOUT_JOIN)
            assert detail["order"]["process_count"] == len(ALL) - 1
            refused = client.put(f"/prc/orders/{order_id}/processes/005", json=start, headers=CSRF)
            assert refused.status_code == 422 and refused.json()["detail"] == NOT_IN_ROUTE
            assert ok(open_job(client, order_id, "004"))["process_codes"] == list(WITHOUT_JOIN)
            picked = open_job(client, order_id, "005")
            assert picked.status_code == 409 and picked.json()["detail"] == NOT_IN_ROUTE
        for order_id in (full, plain):
            ok(client.put(f"/prc/orders/{order_id}/processes/005", json=start, headers=CSRF))
        counts = {i["id"]: i["process_count"] for i in client.get("/prc/orders").json()["items"]}
        assert counts == {
            by_name: len(ALL) - 1,
            full: len(ALL),
            by_shape: len(ALL) - 1,
            plain: len(ALL),
        }


def test_prc01_recorded_result_outside_route_stays_visible(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """순서를 나누기 전에 적힌 실적은 숨기지 않고, 고칠 수도 있다."""
    client = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, product_name="시험 제품 가")
    url = f"/prc/orders/{order_id}/processes/005"
    start = {"started_at": (NOW - timedelta(days=3)).isoformat()}
    with override_settings(company="testplant"):
        ok(client.put(url, json=start, headers=CSRF))
        use_profile(monkeypatch, process_routes=ROUTES)
        listed = client.get(f"/prc/orders/{order_id}").json()["processes"]
        assert [p["process_code"] for p in listed] == [*WITHOUT_JOIN, "005"]
        ended = {**start, "ended_at": (NOW - timedelta(days=2)).isoformat()}
        ok(client.put(url, json=ended, headers=CSRF))


def test_generator_leaves_out_skipped_stages() -> None:
    """생성기도 거치지 않는 공정의 실적을 만들지 않는다."""
    scenario = replace(SCENARIO, skipped_stages=frozenset({("TP-A", "005")}))
    orders = generate(
        scenario,
        outsourced=frozenset(),
        claim_types=("quality",),
        anchor=date(2026, 9, 1),
        count=60,
    ).orders
    made = {
        code: {p.process_code for o in orders if o.model_code == code for p in o.processes}
        for code in ("TP-A", "TP-B")
    }
    assert "005" not in made["TP-A"] and "010" in made["TP-A"]
    assert "005" in made["TP-B"]
