"""현장 화면 API 테스트 (PRC-01, SHP-03, SHP-01, INB-02). 데이터는 모두 지어낸 값이다.

회사는 테스트 전용 회사(testplant)에 현장 화면 설정을 붙여 쓴다. 확인 항목·사유는 지어낸 것이다.
"""

from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.company import FieldCheckItem, FieldScreens, InspectionType
from app.models import (
    BomTemplate,
    BomTemplateLine,
    Item,
    Location,
    MaterialLot,
    Process,
    ProductModel,
    QualityStandard,
    WorkOrderLine,
)
from tests.company_fixtures.testplant.profile import PROFILE
from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, count, override_settings, role_client
from tests.trace_helpers import NOW, make_order, scalar

MakeClient = Callable[[], TestClient]

SCREENS = FieldScreens(
    checks=(
        FieldCheckItem("standard", "작업표준 확인", "start"),
        FieldCheckItem("license", "작업 자격 확인", "start", allow_not_applicable=True),
        FieldCheckItem("marking", "표시 확인", "close", processes=("007",)),
        FieldCheckItem("report", "성적서 확인", "ship", processes=("009",)),
    ),
    pause_reasons=(("material", "자재 기다림"), ("other", "기타")),
    default_process="005",
    material_processes=("005",),
    inspection_process="009",
    uses_quantity=False,
    uses_parts=True,
    work_types=(("weld", "용접"),),
    completed_scopes=("일부", "모두"),
    size_feature="capacity",
    size_unit="L",
)
TYPES = (
    InspectionType("incoming", "자재 검사", "material_lot"),
    # 기본은 필요하고, 건마다 해당 없음으로 정할 수 있다
    InspectionType(
        "function",
        "기능 시험",
        "production_order",
        required_for_shipment=True,
        applies_by_order=True,
    ),
    # 기본은 묻지 않고, 건마다 적용으로 정하면 필요해진다
    InspectionType("leak", "새는 시험", "production_order", applies_by_order=True),
    InspectionType("final", "마지막 검사", "production_order", required_for_shipment=True),
)


def use_profile(monkeypatch: pytest.MonkeyPatch, **changes: Any) -> None:
    profile = replace(PROFILE, **{"field_screens": SCREENS, "inspection_types": TYPES, **changes})
    monkeypatch.setattr("app.companies.testplant.profile.PROFILE", profile)


@pytest.fixture
def plant(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    use_profile(monkeypatch)
    with override_settings(company="testplant"):
        yield


def add_lot(engine: Engine, lot_no: str = "RL-1", heat_no: str | None = "H-77") -> int:
    with Session(engine) as db, db.begin():
        supplier = scalar(engine, "SELECT id FROM customers LIMIT 1")
        lot = MaterialLot(
            lot_no=lot_no,
            received_on=(NOW - timedelta(days=20)).date(),
            supplier_id=supplier,
            material_grade="SUS304",
            spec="t6 x 1500",
            weight_kg=Decimal(100),
            mill_cert_no="MC-1",
            heat_no=heat_no,
            data_source="synthetic",
        )
        db.add(lot)
        db.flush()
        return lot.id


def ok(response: Any) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def open_job(client: TestClient, order_id: int, process: str = "005", **extra: Any) -> Any:
    return client.post(
        "/field/jobs",
        json={"production_order_id": order_id, "process_code": process, **extra},
        headers=CSRF,
    )


def approve(client: TestClient, order_id: int) -> None:
    ok(
        client.post(
            f"/field/orders/{order_id}/drawing",
            json={"drawing_no": "DW-1", "revision": "B"},
            headers=CSRF,
        )
    )


def check(client: TestClient, job_id: int, code: str, **body: Any) -> Any:
    return client.put(
        f"/field/jobs/{job_id}/checks/{code}", json={"result": "ok", **body}, headers=CSRF
    )


def act(client: TestClient, job_id: int, name: str, body: dict[str, Any] | None = None) -> Any:
    return client.post(f"/field/jobs/{job_id}/{name}", json=body or {}, headers=CSRF)


def ready_job(admin: TestClient, engine: Engine, order_id: int, **extra: Any) -> int:
    """시작 전 확인을 모두 끝낸 작업."""
    job_id: int = ok(open_job(admin, order_id, **extra))["id"]
    approve(admin, order_id)
    if not count(engine, "material_lots"):
        add_lot(engine)
    ok(act(admin, job_id, "materials", {"lot_no": "RL-1"}))
    ok(check(admin, job_id, "standard"))
    ok(check(admin, job_id, "license"))
    return job_id


def shift(engine: Engine, minutes: int) -> None:
    """기록한 시각을 모두 과거로 옮긴다(시간이 흐른 것처럼)."""
    execute(
        engine,
        "UPDATE field_work_segments SET started_at = started_at - make_interval(mins => :m),"
        " ended_at = ended_at - make_interval(mins => :m)",
        m=minutes,
    )


def test_field_closed_for_company_without_setting(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """현장 화면 설정이 없는 회사에서는 404이고 내 정보에도 꺼짐으로 나온다."""
    client = admin_client(make_client, test_engine)
    with override_settings(company="testplant"):
        assert client.get("/field/setup").status_code == 404
        assert client.get("/auth/me").json()["field_screens"] is False


def test_prc01_pick_check_start_record_close(
    make_client: MakeClient, test_engine: Engine, plant: None
) -> None:
    """고르기 → 확인 → 시작 → 기록 → 마감이 이어지고 사무실 공정실적에도 남는다 (PRC-01)."""
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, work_order_no="WO-1", planned_quantity=Decimal(1))
    assert admin.get("/auth/me").json()["field_screens"] is True
    today = ok(admin.get("/field/today", params={"process_code": "005"}))
    assert [c["work_order_no"] for c in today["waiting"]] == ["WO-1"]
    assert today["waiting_total"] == 1 and today["in_progress"] == []
    # 현장 견적에서 만든 것이 아니면 이어진 현장이 없다(화면이 현장을 찾지 않는다)
    assert today["waiting"][0]["site_id"] is None

    job = ok(open_job(admin, order_id, part="동체"))
    job_id = job["id"]
    assert [r["code"] for r in job["remaining_start"]] == [
        "drawing",
        "material",
        "standard",
        "license",
    ]
    # 확인이 남으면 시작할 수 없고 공정실적도 생기지 않는다
    blocked = act(admin, job_id, "start")
    assert blocked.status_code == 409 and "승인 도면" in blocked.json()["detail"]
    assert count(test_engine, "process_results") == 0

    approve(admin, order_id)
    add_lot(test_engine)
    picked = ok(act(admin, job_id, "materials", {"lot_no": "rl-1"}))
    assert picked["materials"][0]["heat_no"] == "H-77"
    ok(check(admin, job_id, "standard"))
    done = ok(check(admin, job_id, "license", result="not_applicable", note="용접이 없는 부위"))
    assert done["remaining_start"] == []

    started = ok(act(admin, job_id, "start"))
    assert started["my_state"] == "work" and started["drawing"]["revision"] == "B"
    # 두 번 눌러도 기록은 하나다
    ok(act(admin, job_id, "start"))
    assert count(test_engine, "field_work_segments") == 1
    office = ok(admin.get(f"/prc/orders/{order_id}"))
    row = next(p for p in office["processes"] if p["process_code"] == "005")
    assert row["started_at"] and row["ended_at"] is None
    assert office["order"]["current_process_name"] == "접합"
    shown = ok(admin.get("/field/today", params={"process_code": "005"}))
    assert [c["job_id"] for c in shown["in_progress"]] == [job_id] and shown["waiting"] == []

    # 마감은 종료 기록이 있어야 한다
    early = act(admin, job_id, "close", {"process_done": True})
    assert early.status_code == 409 and "종료" in early.json()["detail"]
    ok(act(admin, job_id, "stop"))
    changed = ok(
        admin.patch(
            f"/field/jobs/{job_id}",
            json={"work_type": "weld", "completed_scope": "모두", "size_value": "1500"},
            headers=CSRF,
        )
    )
    assert changed["work_type"] == "weld" and changed["size_unit"] == "L"
    closed = ok(act(admin, job_id, "close", {"process_done": True}))
    assert closed["process_done"] and closed["card"]["closed_at"]
    finished = ok(admin.get("/field/today", params={"process_code": "005"}))
    assert [c["job_id"] for c in finished["done"]] == [job_id]
    # 투입 자재는 이력조회가 보는 표에 남는다
    assert count(test_engine, "material_usages") == 1
    # 마감한 작업은 바꿀 수 없고, 다시 하려면 재작업으로 연다
    assert act(admin, job_id, "start").status_code == 409
    assert open_job(admin, order_id, part="동체").status_code == 409
    rework = ok(open_job(admin, order_id, part="동체", rework=True))
    assert rework["card"]["rework_seq"] == 1
    actions = {r["action"] for r in audit_rows(test_engine)}
    assert {
        "field_job.opened",
        "order_drawing.approved",
        "field_material.added",
        "field_check.saved",
        "field_work.started",
        "process_result.saved",
        "field_job.closed",
    } <= actions


def test_prc01_times_per_person(make_client: MakeClient, test_engine: Engine, plant: None) -> None:
    """순작업 = 경과 - 중지, 투입 공수 = 사람별 순작업의 합 (PRC-01)."""
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine)
    job_id = ready_job(admin, test_engine, order_id)
    other = role_client(make_client, test_engine, "prod1", "production")
    ok(act(admin, job_id, "start"))
    ok(act(other, job_id, "start"))
    shift(test_engine, 60)
    ok(act(admin, job_id, "pause", {"reason_code": "material"}))
    paused = act(admin, job_id, "pause", {"reason_code": "other"})
    assert ok(paused)["my_state"] == "pause"  # 두 번 눌러도 처음 사유 그대로다
    shift(test_engine, 30)
    ok(act(admin, job_id, "resume"))
    shift(test_engine, 10)
    detail = ok(act(admin, job_id, "stop"))
    me = next(p for p in detail["people"] if p["is_me"])
    colleague = next(p for p in detail["people"] if not p["is_me"])
    assert me["state"] == "stopped" and colleague["state"] == "work"
    assert abs(me["elapsed_seconds"] - 100 * 60) < 20
    assert abs(me["pause_seconds"] - 30 * 60) < 20
    assert me["net_seconds"] == me["elapsed_seconds"] - me["pause_seconds"]
    assert abs(colleague["net_seconds"] - 100 * 60) < 20
    assert detail["total_net_seconds"] == me["net_seconds"] + colleague["net_seconds"]
    assert detail["standard_hours"] is None
    # 아직 일하는 사람이 있으면 마감하지 못한다
    assert act(admin, job_id, "close", {"process_done": True}).status_code == 409


def test_prc01_same_person_cannot_overlap(
    make_client: MakeClient, test_engine: Engine, plant: None
) -> None:
    """한 사람의 같은 시간이 두 작업에 겹치면 막는다. 중지하면 다른 작업을 할 수 있다 (PRC-01)."""
    admin = admin_client(make_client, test_engine)
    first = ready_job(admin, test_engine, make_order(test_engine, work_order_no="WO-1"))
    second = ready_job(
        admin, test_engine, make_order(test_engine, "VSO-T-0002", work_order_no="WO-2")
    )
    ok(act(admin, first, "start"))
    blocked = act(admin, second, "start")
    assert blocked.status_code == 409 and "WO-1" in blocked.json()["detail"]
    ok(act(admin, first, "pause", {"reason_code": "material"}))
    ok(act(admin, second, "start"))
    again = act(admin, first, "resume")
    assert again.status_code == 409 and "WO-2" in again.json()["detail"]
    assert (
        scalar(
            test_engine,
            "SELECT count(*) FROM field_work_segments WHERE ended_at IS NULL AND kind = 'work'",
        )
        == 1
    )


def test_prc01_standard_hours_only_when_registered(
    make_client: MakeClient, test_engine: Engine, plant: None
) -> None:
    """표준 공수는 등록된 값이 하나로 정해질 때만 나온다 (PRC-01)."""
    admin = admin_client(make_client, test_engine)
    job_id = ok(open_job(admin, make_order(test_engine)))["id"]
    with Session(test_engine) as db, db.begin():
        db.add(
            Process(
                process_code="005",
                process_name="접합",
                sequence=5,
                standard_hours=Decimal("7.5"),
                data_source="synthetic",
            )
        )
    assert Decimal(ok(admin.get(f"/field/jobs/{job_id}"))["standard_hours"]) == Decimal("7.5")


def test_prc01_family_parts_and_checked_size_only(
    make_client: MakeClient, test_engine: Engine, plant: None
) -> None:
    """설비 종류는 제품 모델에서, 부위는 BOM에서 온다. 확인하지 않은 용량은 쓰지 않는다 (PRC-01)."""
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, model_code="M-1", drawing_no="DW-9")
    with Session(test_engine) as db, db.begin():
        model = ProductModel(
            model_code="M-1", model_name="통", product_family="통류", data_source="synthetic"
        )
        item = Item(item_code="I-1", item_name="판재", default_unit="EA", data_source="synthetic")
        process = Process(
            process_code="005", process_name="접합", sequence=5, data_source="synthetic"
        )
        db.add_all([model, item, process])
        db.flush()
        template = BomTemplate(
            template_code="T-1",
            version=1,
            model_id=model.id,
            valid_from=NOW.date(),
            data_source="synthetic",
        )
        db.add(template)
        db.flush()
        for part in ("동체", "경판"):
            db.add(
                BomTemplateLine(
                    template_id=template.id,
                    part=part,
                    item_id=item.id,
                    base_quantity=Decimal(1),
                    unit="EA",
                    main_process_id=process.id,
                    data_source="synthetic",
                )
            )
    execute(
        test_engine,
        "INSERT INTO cad_files (file_name, file_size, file_sha256, file_format, data_source,"
        " uploaded_by) SELECT 'a.dxf', 1, repeat('a', 64), 'dxf', 'synthetic', id"
        " FROM users LIMIT 1",
    )
    execute(
        test_engine,
        "INSERT INTO cad_features (file_id, name, value_text, value_number, source, confidence,"
        " evidence, candidates, status) SELECT id, v.name, v.t, v.n, 'text_rule', 'high',"
        " '[]', '[]', v.s FROM cad_files, (VALUES ('drawing_no', 'DW-9', NULL::numeric,"
        " 'suggested'), ('capacity', NULL, 800, 'suggested')) AS v(name, t, n, s)",
    )
    choices = ok(admin.get(f"/field/orders/{order_id}", params={"process_code": "005"}))
    assert choices["parts"] == ["동체", "경판"]
    first = ok(open_job(admin, order_id, part="동체"))
    assert first["product_family"] == "통류" and first["size_value"] is None
    execute(test_engine, "UPDATE cad_features SET status = 'confirmed' WHERE name = 'capacity'")
    second = ok(open_job(admin, order_id, part="경판"))
    assert Decimal(second["size_value"]) == 800


def test_inb02_material_pick_and_drop(
    make_client: MakeClient, test_engine: Engine, plant: None
) -> None:
    """고른 자재는 투입 기록이 되고, 빼면 이 화면이 만든 기록만 지운다 (INB-02)."""
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine)
    lot_id = add_lot(test_engine)
    job_id = ok(open_job(admin, order_id))["id"]
    assert act(admin, job_id, "materials", {"lot_no": "없는번호"}).status_code == 422
    ok(act(admin, job_id, "materials", {"lot_no": "RL-1"}))
    ok(act(admin, job_id, "materials", {"lot_no": "RL-1"}))
    assert count(test_engine, "material_usages") == 1
    dropped = ok(admin.delete(f"/field/jobs/{job_id}/materials/RL-1", headers=CSRF))
    assert dropped["materials"] == [] and count(test_engine, "material_usages") == 0
    # 사무실에서 먼저 넣은 투입 기록은 지우지 않는다
    execute(
        test_engine,
        "INSERT INTO material_usages (material_lot_id, production_order_id) VALUES (:l, :o)",
        l=lot_id,
        o=order_id,
    )
    ok(act(admin, job_id, "materials", {"lot_no": "RL-1"}))
    ok(admin.delete(f"/field/jobs/{job_id}/materials/RL-1", headers=CSRF))
    assert count(test_engine, "material_usages") == 1
    # 입고검사에 불합격한 자재는 쓰지 못한다
    execute(
        test_engine,
        "INSERT INTO inspections (inspection_type, material_lot_id, result, inspected_at)"
        " VALUES ('incoming', :l, 'fail', now())",
        l=lot_id,
    )
    assert act(admin, job_id, "materials", {"lot_no": "RL-1"}).status_code == 409
    found = ok_list(admin.get("/field/lots", params={"q": "H-77"}))
    assert found[0]["lot_no"] == "RL-1" and found[0]["incoming_result"] == "fail"


def ok_list(response: Any) -> list[dict[str, Any]]:
    assert response.status_code == 200, response.text
    body: list[dict[str, Any]] = response.json()
    return body


def quantity(total: str, good: str, defect: str, pending: str, **extra: Any) -> dict[str, Any]:
    return {
        "total_qty": total,
        "good_qty": good,
        "defect_qty": defect,
        "pending_qty": pending,
        **extra,
    }


def test_shp01_quantity_and_lot_on_close(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """총생산이 맞지 않으면 막고, 마감하면 양품으로 제품 LOT을 만든다 (PRC-01, SHP-01)."""
    screens = replace(
        SCREENS, uses_quantity=True, uses_parts=False, lot_process="007", material_processes=()
    )
    use_profile(monkeypatch, field_screens=screens, lots_per_work_order="many")
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, work_order_no="WO-1")
    other_order = make_order(
        test_engine, "VSO-T-0002", work_order_no="WO-2", planned_quantity=Decimal(5)
    )
    with Session(test_engine) as db, db.begin():
        line = WorkOrderLine(
            production_order_id=order_id,
            line_no=1,
            name="A1",
            length_mm=Decimal(2000),
            quantity=Decimal(98),
        )
        location = Location(location_code="S-1", location_name="1번 자리", data_source="synthetic")
        other = WorkOrderLine(
            production_order_id=other_order,
            line_no=1,
            name="B1",
            length_mm=Decimal(3000),
            quantity=Decimal(5),
        )
        db.add_all([line, location, other])
        db.flush()
        line_id, location_id, other_id = line.id, location.id, other.id
    with override_settings(company="testplant"):
        # 줄을 고르지 않으면 작업지시의 줄 전체가 한 작업이다. 줄마다 여는 방식과 섞을 수 없다
        whole = ok(open_job(admin, other_order, "007"))
        assert whole["line"] is None and Decimal(whole["target_quantity"]) == 5
        assert open_job(admin, other_order, "007", work_order_line_id=other_id).status_code == 409
        assert open_job(admin, order_id, "007", work_order_line_id=9999).status_code == 422
        assert open_job(admin, order_id, "007", part="동체").status_code == 422
        job = ok(open_job(admin, order_id, "007", work_order_line_id=line_id))
        job_id = job["id"]
        assert Decimal(job["target_quantity"]) == 98 and job["line"]["name"] == "A1"
        assert open_job(admin, order_id, "007").status_code == 409
        approve(admin, order_id)
        ok(check(admin, job_id, "standard"))
        ok(check(admin, job_id, "license"))
        ok(act(admin, job_id, "start"))
        url = f"/field/jobs/{job_id}/quantity"
        wrong = admin.put(url, json=quantity("100", "97", "2", "0"), headers=CSRF)
        assert wrong.status_code == 422 and "1만큼 모자랍니다" in wrong.json()["detail"]
        over = admin.put(url, json=quantity("100", "99", "2", "0"), headers=CSRF)
        assert "1만큼 넘칩니다" in over.json()["detail"]
        assert ok(admin.get(f"/field/jobs/{job_id}"))["total_qty"] is None
        saved = ok(
            admin.put(
                url,
                json=quantity(
                    "100",
                    "98",
                    "2",
                    "0",
                    equipment_code="PRESS-01",
                    equipment_collected_at=NOW.isoformat(),
                ),
                headers=CSRF,
            )
        )
        assert saved["quantity_source"] == "equipment_confirmed"
        measured = {"item_name": "길이", "value": "2000.5", "unit": "mm"}
        first = ok(act(admin, job_id, "first-article", measured))
        assert first["first_article"][0]["lower_limit"] is None
        ok(act(admin, job_id, "stop"))
        body = {"process_done": False, "location_id": location_id}
        left = act(admin, job_id, "close", body)
        assert left.status_code == 409 and "표시 확인" in left.json()["detail"]
        ok(check(admin, job_id, "marking"))
        assert act(admin, job_id, "close", {"process_done": False}).status_code == 422
        closed = ok(act(admin, job_id, "close", body))
        assert Decimal(closed["lot"]["quantity"]) == 98
        assert closed["lot"]["location_name"] == "1번 자리" and closed["lot"]["shipped_at"] is None
        assert not closed["process_done"]
        page = ok(admin.get("/shp/shipments"))
        assert page["items"][0]["product_lot_no"] == closed["lot"]["product_lot_no"]
        assert page["items"][0]["line_count"] == 1
        # SHP-01: 다발번호는 작업지시번호를 따르고 작업지시 줄에도 남는다
        number = scalar(
            test_engine, "SELECT work_order_no FROM production_orders WHERE id = :id", id=order_id
        )
        assert scalar(test_engine, "SELECT bundle_no FROM shipment_lines") == f"{number}-01"
        written = "SELECT bundle_no FROM work_order_lines WHERE id = :id"
        assert scalar(test_engine, written, id=line_id) == f"{number}-01"
        # 제품 LOT 번호로 다시 찾을 수 있다
        found = admin.get(
            "/field/lookup", params={"no": closed["lot"]["product_lot_no"], "process_code": "007"}
        ).json()
        assert [f["order_id"] for f in found] == [order_id]
    made = "SELECT is_produced FROM work_order_lines WHERE id = :id"
    assert scalar(test_engine, made, id=line_id) is True
    assert scalar(test_engine, made, id=other_id) is not True


def test_prc01_lookup_returns_opened_job(
    make_client: MakeClient, test_engine: Engine, plant: None
) -> None:
    """번호로 찾으면 이 공정에서 열어 둔 작업을 준다. 다른 공정과 마감한 작업은 아니다 (PRC-01)."""
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, work_order_no="WO-1")

    def found(process: str) -> list[dict[str, Any]]:
        params = {"no": "WO-1", "process_code": process}
        cards = admin.get("/field/lookup", params=params)
        assert cards.status_code == 200, cards.text
        result: list[dict[str, Any]] = cards.json()
        return result

    assert [c["job_id"] for c in found("005")] == [None]
    # 부위로 나누어 연 작업이면 나머지 부위를 고를 수 있게 작업지시도 준다
    part = ok(open_job(admin, order_id, part="동체"))["id"]
    assert [c["job_id"] for c in found("005")] == [part, None]
    # 전체로 연 작업이 있으면 더 고를 것이 없다
    whole = ok(open_job(admin, order_id, "009"))["id"]
    assert [c["job_id"] for c in found("009")] == [whole]
    assert [c["job_id"] for c in found("007")] == [None]


def test_prc01_no_choice_opens_without_asking(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """고를 것이 없을 때만 창 없이 연다: 줄이 여럿이면 묻고, 앞 공정을 전체로 했으면 묻지 않는다."""
    use_profile(monkeypatch, field_screens=replace(SCREENS, uses_parts=False))
    admin = admin_client(make_client, test_engine)
    one = make_order(test_engine, work_order_no="WO-1")
    many = make_order(test_engine, "VSO-T-0002", work_order_no="WO-2")
    with Session(test_engine) as db, db.begin():
        for number in (1, 2):
            db.add(
                WorkOrderLine(
                    production_order_id=many,
                    line_no=number,
                    name=f"부재 {number}",
                    length_mm=Decimal(1000),
                    quantity=Decimal(3),
                )
            )

    def no_choice(order_id: int, process: str) -> bool:
        choices = ok(admin.get(f"/field/orders/{order_id}", params={"process_code": process}))
        return bool(choices["no_choice"])

    with override_settings(company="testplant"):
        assert no_choice(one, "005") is True
        assert no_choice(many, "005") is False
        ok(open_job(admin, many, "005"))
        # 이미 연 공정은 재작업인지 물어야 하고, 다음 공정은 앞 공정처럼 전체로 연다
        assert no_choice(many, "005") is False
        assert no_choice(many, "007") is True


def test_shp01_close_without_registered_locations(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """적재 위치가 하나도 등록되지 않았으면 위치 없이 마감한다. 없는 위치는 거부한다 (SHP-01)."""
    screens = replace(
        SCREENS, uses_quantity=True, uses_parts=False, lot_process="007", material_processes=()
    )
    use_profile(monkeypatch, field_screens=screens, lots_per_work_order="many")
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, work_order_no="WO-1")
    with override_settings(company="testplant"):
        job_id = ok(open_job(admin, order_id, "007"))["id"]
        approve(admin, order_id)
        ok(check(admin, job_id, "standard"))
        ok(check(admin, job_id, "license"))
        ok(act(admin, job_id, "start"))
        body = quantity("10", "10", "0", "0")
        ok(admin.put(f"/field/jobs/{job_id}/quantity", json=body, headers=CSRF))
        ok(act(admin, job_id, "stop"))
        ok(check(admin, job_id, "marking"))
        wrong = act(admin, job_id, "close", {"process_done": True, "location_id": 9999})
        assert wrong.status_code == 422
        closed = ok(act(admin, job_id, "close", {"process_done": True}))
        assert closed["lot"]["location_name"] is None and Decimal(closed["lot"]["quantity"]) == 10


def test_shp03_only_applicable_inspections_block_shipping(
    make_client: MakeClient, test_engine: Engine, plant: None
) -> None:
    """적용하는 검사만 묻고, 끝나지 않으면 출하 확정을 막는다. 기준은 등록된 것만 쓴다 (SHP-03)."""
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine, work_order_no="WO-1")
    with Session(test_engine) as db, db.begin():
        db.add(
            QualityStandard(
                inspection_type="leak",
                model_code="",
                item_name="압력",
                criterion="0.5 이상",
                lower_limit=Decimal("0.5"),
                unit="MPa",
                data_source="synthetic",
            )
        )
    job = ok(open_job(admin, order_id, "009"))
    job_id = job["id"]
    states = {i["code"]: i["applicability"] for i in job["inspections"]}
    assert states == {"function": "undecided", "leak": "undecided", "final": "required"}
    assert job["inspections"][0]["standards"] == []
    blocked = act(admin, job_id, "ship")
    assert blocked.status_code == 409 and "새는 시험 적용 여부" in blocked.json()["detail"]
    result: dict[str, Any] = {"inspection_type": "leak", "result": "pass", "measurements": []}
    assert act(admin, job_id, "inspections", result).status_code == 409  # 적용 여부가 먼저다

    def decide(kind: str, applicable: bool, basis: str = "승인 검사계획") -> Any:
        return admin.put(
            f"/field/jobs/{job_id}/requirements/{kind}",
            json={"is_applicable": applicable, "basis": basis},
            headers=CSRF,
        )

    assert decide("final", False).status_code == 422
    assert decide("leak", False, " ").status_code == 422
    ok(decide("function", False))
    ok(decide("leak", True))
    not_used = {"inspection_type": "function", "result": "pass"}
    assert act(admin, job_id, "inspections", not_used).status_code == 409
    # 사무실의 출하 등록도 같은 판단을 쓴다
    now = NOW.isoformat()
    office = admin.post(
        "/shp/shipments", json={"production_order_id": order_id, "shipped_at": now}, headers=CSRF
    )
    assert office.status_code == 409 and "새는 시험" in office.json()["detail"]
    assert "기능 시험" not in office.json()["detail"]

    missing = act(admin, job_id, "inspections", result)
    assert missing.status_code == 422 and "압력" in missing.json()["detail"]
    result["measurements"] = [{"item_name": "압력", "value": "0.4"}]
    assert act(admin, job_id, "inspections", result).status_code == 422
    failed = ok(act(admin, job_id, "inspections", {**result, "result": "fail"}))
    leak = next(i for i in failed["inspections"] if i["code"] == "leak")
    assert leak["latest"]["result"] == "fail"
    assert leak["latest"]["measurements"][0]["unit"] == "MPa"
    result["measurements"] = [{"item_name": "압력", "value": "0.6"}]
    ok(act(admin, job_id, "inspections", {**result, "instrument": "PG-3"}))
    assert decide("leak", False).status_code == 409  # 결과가 있으면 되돌리지 못한다
    ok(act(admin, job_id, "inspections", {"inspection_type": "final", "result": "pass"}))
    rows = ok(admin.get("/shp/inspections"))["items"]
    assert any(r["instrument"] == "PG-3" and r["measurements"] == ["압력 0.6 MPa"] for r in rows)

    left = act(admin, job_id, "ship")
    assert left.status_code == 409 and left.json()["detail"].endswith("성적서 확인")
    ok(check(admin, job_id, "report"))
    shipped = ok(act(admin, job_id, "ship"))
    assert shipped["lot"]["shipped_at"] and shipped["card"]["closed_at"]
    assert count(test_engine, "shipments") == 1
    assert act(admin, job_id, "ship").status_code == 409


def test_shp03_evidence_files(make_client: MakeClient, test_engine: Engine, plant: None) -> None:
    """근거자료는 검사 결과에 붙고, 형식이 다르면 거절한다 (SHP-03)."""
    admin = admin_client(make_client, test_engine)
    job_id = ok(open_job(admin, make_order(test_engine), "009"))["id"]
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 20

    def send(name: str, content: bytes) -> Any:
        return admin.post(
            f"/field/jobs/{job_id}/evidence",
            files={"file": (name, content, "image/png")},
            data={"inspection_type": "final"},
            headers=CSRF,
        )

    assert send("사진.png", png).status_code == 409  # 검사 결과가 먼저다
    ok(act(admin, job_id, "inspections", {"inspection_type": "final", "result": "pass"}))
    assert send("사진.png", b"not a picture").status_code == 422
    assert send("a.exe", png).status_code == 422
    detail = ok(send("사진.png", png))
    saved = next(i for i in detail["inspections"] if i["code"] == "final")["latest"]["files"]
    assert saved[0]["file_name"] == "사진.png"
    got = admin.get(f"/field/evidence/{saved[0]['id']}")
    assert got.status_code == 200 and got.content == png
    assert admin.get("/field/evidence/9999").status_code == 404


def test_field_roles(make_client: MakeClient, test_engine: Engine, plant: None) -> None:
    """조회 역할은 보기만, 도면 승인·출하 확정은 정한 역할만 한다 (ADM-01)."""
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine)
    job_id = ok(open_job(admin, order_id, "009"))["id"]
    viewer = role_client(make_client, test_engine, "view1", "viewer")
    worker = role_client(make_client, test_engine, "prod1", "production")
    drawing = {"drawing_no": "DW-1", "revision": "A"}
    assert viewer.get(f"/field/jobs/{job_id}").status_code == 200
    assert open_job(viewer, order_id).status_code == 403
    for client in (viewer, worker):
        url = f"/field/orders/{order_id}/drawing"
        assert client.post(url, json=drawing, headers=CSRF).status_code == 403
        assert act(client, job_id, "ship").status_code == 403
    setup = ok(worker.get("/field/setup"))
    assert setup["can_write"] and setup["can_inspect"]
    assert not setup["can_ship"] and not setup["can_approve_drawing"]


def test_prc01_rejects_wrong_targets(
    make_client: MakeClient, test_engine: Engine, plant: None
) -> None:
    """없는 공정·외주 공정·없는 사유·근거 없는 해당 없음은 거절한다 (PRC-01)."""
    admin = admin_client(make_client, test_engine)
    order_id = make_order(test_engine)
    assert open_job(admin, order_id, "999").status_code == 422
    assert open_job(admin, order_id, "003").status_code == 409
    assert open_job(admin, 9999).status_code == 404
    assert open_job(admin, order_id, rework=True).status_code == 409
    job_id = ready_job(admin, test_engine, order_id)
    assert act(admin, job_id, "pause", {"reason_code": "material"}).status_code == 409
    assert act(admin, job_id, "resume").status_code == 409
    ok(act(admin, job_id, "start"))
    assert act(admin, job_id, "pause", {"reason_code": "없음"}).status_code == 422
    assert check(admin, job_id, "없음").status_code == 422
    assert check(admin, job_id, "standard", result="not_applicable", note="x").status_code == 422
    assert check(admin, job_id, "license", result="not_applicable").status_code == 422
    url = f"/field/jobs/{job_id}/quantity"
    assert admin.put(url, json=quantity("1", "1", "0", "0"), headers=CSRF).status_code == 422
    bad = admin.patch(f"/field/jobs/{job_id}", json={"work_type": "없음"}, headers=CSRF)
    assert bad.status_code == 422
    assert admin.get("/field/jobs/9999").status_code == 404
