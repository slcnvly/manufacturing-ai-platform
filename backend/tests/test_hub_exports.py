"""데이터 다운로드 API 테스트 (HUB-04): 엑셀 내려받기, 금액 열 권한. 데이터는 모두 synthetic."""

import io
from collections.abc import Callable
from decimal import Decimal

import openpyxl
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app import hub_exports
from simulator.orders import case_normal
from tests.helpers import audit_holds_number, audit_rows
from tests.order_helpers import (
    admin_client,
    confirm,
    count,
    override_settings,
    role_client,
    seed_master,
    upload_ok,
)
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import seed_generated

MakeClient = Callable[[], TestClient]


def sheets(content: bytes) -> tuple[list[list[object]], dict[str, object]]:
    book = openpyxl.load_workbook(io.BytesIO(content))
    data: list[list[object]] = [list(row) for row in book["데이터"].iter_rows(values_only=True)]
    note: dict[str, object] = {
        str(row[0]): row[1] for row in book["안내"].iter_rows(values_only=True)
    }
    return data, note


def test_hub04_download_matches_screen_data(make_client: MakeClient, test_engine: Engine) -> None:
    """자료마다 엑셀이 나오고 행 수가 DB와 같다. 가상 데이터 표시가 파일에 들어간다 (HUB-04)."""
    data = seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    with override_settings(company=scenario_company()):
        listed = client.get("/hub/exports").json()
        assert listed["data_kind"] == "synthetic"
        by_key = {i["key"]: i for i in listed["items"]}
        assert by_key["material_lots"]["row_count"] == len(data.lots)
        assert by_key["material_lots"]["price_included"] is True
        assert by_key["shipments"]["has_price_columns"] is False
        assert all(i["allowed"] for i in listed["items"])
        for key, table in (
            ("material_lots", "material_lots"),
            ("shipments", "shipments"),
            ("process_results", "process_results"),
            ("inspections", "inspections"),
            ("claims", "claims"),
            ("lead_times", "production_orders"),
        ):
            response = client.get(f"/hub/exports/{key}")
            assert response.status_code == 200, (key, response.text)
            assert response.headers["content-type"].startswith(hub_exports.XLSX_MIME)
            assert f'filename="data_{key}.xlsx"' in response.headers["content-disposition"]
            rows, note = sheets(response.content)
            assert len(rows) - 1 == count(test_engine, table), key
            assert note["행 수"] == len(rows) - 1
            # 2026-12-23 PM 결정: 파일 이름·안내 시트·열에 데이터 종류를 표시하지 않는다
            assert "데이터 종류" not in note and "출처" not in rows[0]
            shown = " ".join(str(v) for row in [*rows, *note.items()] for v in row)
            assert "가상" not in shown and "synthetic" not in shown.lower(), key
        lots, note = sheets(client.get("/hub/exports/material_lots").content)
    header = lots[0]
    assert "단가(원/kg)" in header and note["금액 열"] == "포함"
    first = next(lot for lot in data.lots if lot.lot_no == lots[1][header.index("원자재 LOT번호")])
    assert Decimal(str(lots[1][header.index("단가(원/kg)")])) == first.unit_price
    assert Decimal(str(lots[1][header.index("중량(kg)")])) == first.weight_kg
    logs = audit_rows(test_engine, "data.exported")
    assert len(logs) == 7 and logs[0]["after"]["dataset"] == "material_lots"
    assert logs[0]["after"]["price_included"] is True
    # 로그의 내용 칸에 금액 값은 없다(전체 글자에서 찾으면 id·시각의 숫자와 우연히 겹친다)
    assert not audit_holds_number(test_engine, first.unit_price)
    assert all(set(log["after"]) == set(logs[0]["after"]) for log in logs)
    assert not {"unit_price", "price", "amount"} & set(logs[0]["after"])


def test_hub04_price_columns_only_for_price_roles(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """금액 열은 열람 권한이 있는 역할의 파일에만 있다. 없으면 열 자체가 없다 (HUB-04)."""
    seed_generated(test_engine)
    admin = admin_client(make_client, test_engine)
    seed_master(test_engine)
    batch = upload_ok(admin, case_normal())
    assert confirm(admin, batch["id"]).status_code == 200
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    logistics = role_client(make_client, test_engine, "logi1", "logistics")
    for client in (viewer, logistics):
        info = {i["key"]: i for i in client.get("/hub/exports").json()["items"]}
        assert info["material_lots"]["has_price_columns"] is True
        assert info["material_lots"]["price_included"] is False
        for key, hidden in (("material_lots", ["단가(원/kg)"]), ("sales_orders", ["단가", "금액"])):
            rows, note = sheets(client.get(f"/hub/exports/{key}").content)
            assert len(rows) > 1 and note["금액 열"] == "없음"
            assert not any(str(h).startswith(tuple(hidden)) for h in rows[0])
    full, note = sheets(admin.get("/hub/exports/sales_orders").content)
    assert "단가" in full[0] and "금액(수량 × 단가)" in full[0] and note["금액 열"] == "포함"
    assert len(full[0]) == len(sheets(viewer.get("/hub/exports/sales_orders").content)[0][0]) + 2
    logs = audit_rows(test_engine, "data.exported")
    assert [log["after"]["price_included"] for log in logs] == [False] * 4 + [True, False]


def test_hub04_requires_menu_permission_and_rejects_unknown(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """로그인 필요, 그 자료의 메뉴 권한이 없으면 403, 없는 자료는 404 (HUB-04)."""
    anonymous = make_client()
    assert anonymous.get("/hub/exports").status_code == 401
    assert anonymous.get("/hub/exports/shipments").status_code == 401
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.get("/hub/exports/nope").status_code == 404
    assert (
        viewer.post("/hub/exports/shipments", headers={"X-CSRF-Protection": "1"}).status_code == 405
    )
    empty, note = sheets(viewer.get("/hub/exports/shipments").content)
    assert len(empty) == 1 and note["행 수"] == 0  # 자료가 없으면 머리글만
    # 메뉴 권한이 없는 자료: 데이터허브 읽기 권한이 있어도 내려받지 못한다
    original = hub_exports.BY_KEY["shipments"]
    try:
        hub_exports.BY_KEY["shipments"] = hub_exports.Dataset(
            original.key, original.name, "ADM", original.source_table, original.build
        )
        assert viewer.get("/hub/exports/shipments").status_code == 403
    finally:
        hub_exports.BY_KEY["shipments"] = original
    assert len(audit_rows(test_engine, "data.exported")) == 1


def test_hub04_refuses_to_truncate(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """행이 상한을 넘으면 잘라 주지 않고 거부한다 (HUB-04)."""
    seed_generated(test_engine, count=40)
    client = admin_client(make_client, test_engine)
    monkeypatch.setattr(hub_exports, "MAX_ROWS", 10)
    response = client.get("/hub/exports/process_results")
    assert response.status_code == 409 and "너무 많아" in response.json()["detail"]
    assert audit_rows(test_engine, "data.exported") == []
