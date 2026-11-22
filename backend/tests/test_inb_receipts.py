"""입고관리 API 테스트 (INB-01): 등록·수정·조회, LOT 부여, 단가 권한. 데이터는 모두 synthetic."""

from collections.abc import Callable
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, count, role_client

MakeClient = Callable[[], TestClient]


def supplier(engine: Engine, code: str = "VS-01", active: bool = True) -> int:
    execute(
        engine,
        "INSERT INTO customers (customer_code, customer_name, partner_type, is_active, data_source)"
        " VALUES (:code, :name, '공급처', :active, 'synthetic')",
        code=code,
        name=f"가상 공급처 {code}",
        active=active,
    )
    with engine.connect() as connection:
        value: int = connection.execute(
            text("SELECT id FROM customers WHERE customer_code = :code"), {"code": code}
        ).scalar_one()
    return value


def body(supplier_id: int, **changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "received_on": "2026-11-02",
        "supplier_id": supplier_id,
        "material_grade": "STS304",
        "spec": "PLATE 6T x 1524 x 3048",
        "weight_kg": "850.5",
        "unit_price": "4200",
        "mill_cert_no": "VMC-10001",
    }
    base.update(changes)
    return {k: v for k, v in base.items() if v is not ...}


def test_inb01_create_assigns_lot_number_and_lists(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """LOT 번호를 비우면 서버가 입고일 기준 순번으로 부여하고 최근 입고일부터 나온다 (INB-01)."""
    client = admin_client(make_client, test_engine)
    sid = supplier(test_engine)
    first = client.post("/inb/material-lots", json=body(sid), headers=CSRF)
    assert first.status_code == 201, first.text
    assert first.json()["lot_no"] == "RM-261102-001"
    second = client.post("/inb/material-lots", json=body(sid), headers=CSRF)
    assert second.json()["lot_no"] == "RM-261102-002"
    manual = client.post(
        "/inb/material-lots",
        json=body(sid, lot_no="  HAND-0001 ", received_on="2026-11-05"),
        headers=CSRF,
    )
    assert manual.status_code == 201 and manual.json()["lot_no"] == "HAND-0001"

    page = client.get("/inb/material-lots").json()
    assert page["total"] == 3 and page["price_visible"] is True and page["data_kind"] == "synthetic"
    assert [r["lot_no"] for r in page["items"]] == ["HAND-0001", "RM-261102-002", "RM-261102-001"]
    row = page["items"][2]
    assert Decimal(row["weight_kg"]) == Decimal("850.5")
    assert Decimal(row["unit_price"]) == Decimal("4200")
    assert row["supplier_name"] == "가상 공급처 VS-01"
    assert row["latest_inspection"] is None and row["used_order_count"] == 0
    assert row["data_source"] == "synthetic"
    assert client.get("/inb/material-lots", params={"q": "hand"}).json()["total"] == 1
    assert client.get("/inb/material-lots", params={"q": "없는값"}).json()["total"] == 0
    assert [s["code"] for s in client.get("/inb/suppliers").json()] == ["VS-01"]

    created = audit_rows(test_engine, "material_lot.created")
    assert len(created) == 3 and created[0]["after"]["lot_no"] == "RM-261102-001"


def test_inb01_update_changes_only_sent_fields_and_audits(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """수정은 보낸 항목만 바꾸고 감사 로그에 전·후를 남긴다. LOT 번호는 바꿀 수 없다 (INB-01)."""
    client = admin_client(make_client, test_engine)
    sid = supplier(test_engine)
    lot = client.post("/inb/material-lots", json=body(sid), headers=CSRF).json()
    url = f"/inb/material-lots/{lot['id']}"
    changed = client.patch(url, json={"weight_kg": "900", "remarks": "재계량"}, headers=CSRF)
    assert changed.status_code == 200, changed.text
    assert Decimal(changed.json()["weight_kg"]) == Decimal("900")
    assert changed.json()["remarks"] == "재계량" and changed.json()["spec"] == lot["spec"]
    logs = audit_rows(test_engine, "material_lot.updated")
    assert len(logs) == 1
    assert logs[0]["before"]["weight_kg"] == "850.5" and logs[0]["after"]["weight_kg"] == "900"
    # 같은 값이면 기록하지 않는다
    assert client.patch(url, json={"weight_kg": "900"}, headers=CSRF).status_code == 200
    assert len(audit_rows(test_engine, "material_lot.updated")) == 1
    # LOT 번호 변경·필수값 비우기·없는 건
    assert client.patch(url, json={"lot_no": "X-1"}, headers=CSRF).status_code == 422
    assert client.patch(url, json={"spec": None}, headers=CSRF).status_code == 422
    assert (
        client.patch("/inb/material-lots/999999", json={"spec": "A"}, headers=CSRF).status_code
        == 404
    )


def test_inb01_rejects_invalid_input_without_saving(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """형식 오류·중복 LOT·없는 공급처는 거부하고 아무것도 저장하지 않는다 (INB-01)."""
    client = admin_client(make_client, test_engine)
    sid = supplier(test_engine)
    stopped = supplier(test_engine, "VS-02", active=False)
    assert (
        client.post("/inb/material-lots", json=body(sid, lot_no="DUP-1"), headers=CSRF).status_code
        == 201
    )
    cases: list[tuple[dict[str, Any], int]] = [
        (body(sid, lot_no="DUP-1"), 409),
        (body(sid, weight_kg="0"), 422),
        (body(sid, weight_kg="-1"), 422),
        (body(sid, unit_price="-1"), 422),
        (body(sid, received_on="2026-13-01"), 422),
        (body(sid, material_grade="   "), 422),
        (body(sid, spec=...), 422),
        (body(sid, lot_no="A B"), 422),
        (body(sid, unknown_field="x"), 422),
        (body(999999), 422),
        (body(stopped), 422),
    ]
    for payload, expected in cases:
        response = client.post("/inb/material-lots", json=payload, headers=CSRF)
        assert response.status_code == expected, (payload, response.text)
    assert count(test_engine, "material_lots") == 1
    # 422 응답에 입력값을 그대로 돌려주지 않는다
    response = client.post("/inb/material-lots", json=body(sid, weight_kg="-1"), headers=CSRF)
    assert "input" not in response.text


def test_inb01_permissions_and_price_visibility(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """읽기 전용 역할은 등록·수정 403, 단가 권한이 없으면 단가를 보지도 넣지도 못한다 (INB-01)."""
    admin = admin_client(make_client, test_engine)
    sid = supplier(test_engine)
    lot = admin.post("/inb/material-lots", json=body(sid), headers=CSRF).json()

    anonymous = make_client()
    assert anonymous.get("/inb/material-lots").status_code == 401
    assert anonymous.post("/inb/material-lots", json=body(sid), headers=CSRF).status_code == 401
    assert admin.post("/inb/material-lots", json=body(sid)).status_code == 403  # CSRF 헤더 없음

    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    page = viewer.get("/inb/material-lots").json()
    assert page["price_visible"] is False and page["items"][0]["unit_price"] is None
    assert "4200" not in viewer.get("/inb/material-lots").text
    assert viewer.post("/inb/material-lots", json=body(sid), headers=CSRF).status_code == 403
    url = f"/inb/material-lots/{lot['id']}"
    assert viewer.patch(url, json={"spec": "X"}, headers=CSRF).status_code == 403

    # 입고·출하 역할: 쓰기는 되지만 단가는 못 보고 못 넣는다
    logistics = role_client(make_client, test_engine, "logi1", "logistics")
    assert logistics.post("/inb/material-lots", json=body(sid), headers=CSRF).status_code == 403
    made = logistics.post("/inb/material-lots", json=body(sid, unit_price=...), headers=CSRF)
    assert made.status_code == 201 and made.json()["unit_price"] is None
    assert logistics.patch(url, json={"unit_price": "1"}, headers=CSRF).status_code == 403
    kept = logistics.patch(url, json={"remarks": "확인"}, headers=CSRF)
    assert kept.status_code == 200 and kept.json()["unit_price"] is None
    # 단가는 그대로 남아 있다(권한 없는 수정이 지우지 않는다)
    assert Decimal(admin.get("/inb/material-lots").json()["items"][-1]["unit_price"]) == Decimal(
        4200
    )
    assert count(test_engine, "material_lots") == 2
