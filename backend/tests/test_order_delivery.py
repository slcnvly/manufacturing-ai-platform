"""납기·출하일 엑셀 올리기 → 미리보기 → 확정 테스트 (HUB-01, HUB-02, DSH-04, KPI-01).

양식과 값은 모두 지어낸 것이다(테스트 전용 회사의 머리글).
"""

from collections.abc import Callable, Iterator
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import Engine

from app.order_delivery import DATE_CHECK_NOTICE, ORDER_DAY_MESSAGE
from tests.order_helpers import (
    admin_client,
    confirm,
    count,
    error_messages,
    override_settings,
    role_client,
    rows,
    upload,
    upload_ok,
)
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import make_order, scalar

HEADER = ["시험번호", "받는 곳", "보낼 곳", "약속한 날", "나간 날", "차이", "무게(kg)"]


@pytest.fixture
def today(test_engine: Engine) -> date:
    day: date = scalar(test_engine, "SELECT (now() AT TIME ZONE 'Asia/Seoul')::date")
    return day


@pytest.fixture
def admin(make_client: Callable[[], TestClient], test_engine: Engine) -> Iterator[TestClient]:
    client = admin_client(make_client, test_engine)
    with override_settings(company=scenario_company()):
        yield client


def number(day: date, seq: int) -> str:
    return f"{day:%Y%m%d}-{seq:04d}"


def book(data: list[list[Any]], header: list[str] | None = None, sheet: str = "시험 납기표") -> bytes:
    workbook = Workbook()
    page = workbook.create_sheet(sheet, 0)
    page.append(["2026년 납기와 출하"])
    page.append(["설명 줄"])
    page.append([])
    page.append(HEADER if header is None else header)
    for line in data:
        page.append(line)
    out = BytesIO()
    workbook.save(out)
    return out.getvalue()


def good(today: date) -> list[list[Any]]:
    ordered = today - timedelta(days=20)
    return [
        [number(ordered, 1), "가나상사", "첫째 현장", today - timedelta(days=5), today - timedelta(days=5), 0, 1000],
        [number(ordered, 2), "가나상사", "둘째 현장", today - timedelta(days=9), today - timedelta(days=2), 7, 250.5],
        # 수주일이 납기와 출하일보다 늦다: 고치지 않고 알리기만 한다
        [number(today, 3), "다라산업", "셋째 현장", today - timedelta(days=4), today - timedelta(days=3), 1, 49.5],
    ]  # fmt: skip


def test_hub01_delivery_form_preview_and_confirm_fill_all_screens(
    admin: TestClient, test_engine: Engine, today: date
) -> None:
    batch = upload_ok(admin, book(good(today)))
    assert (batch["total_rows"], batch["error_rows"]) == (3, 0)
    page = admin.get(f"/hub/order-imports/{batch['id']}/rows").json()
    # 계산해서 만든 칸(차이)은 읽지 않는다
    assert page["columns"] == [h for h in HEADER if h != "차이"]
    assert Decimal(page["total_weight_kg"]) == Decimal("1300") and page["date_check_count"] == 1
    assert [r["notices"] for r in page["items"]] == [[], [], [DATE_CHECK_NOTICE]]
    assert [r["row_number"] for r in page["items"]] == [5, 6, 7]
    assert count(test_engine, "production_orders") == 0

    assert confirm(admin, batch["id"]).status_code == 200
    assert count(test_engine, "customers") == 2 and count(test_engine, "items") == 1
    orders = admin.get("/hub/sales-orders").json()["items"]
    assert {o["remarks"]: o["date_check_needed"] for o in orders} == {
        "첫째 현장": False,
        "둘째 현장": False,
        "셋째 현장": True,
    }
    assert {o["shipped_on"] for o in orders} == {
        (today - timedelta(days=n)).isoformat() for n in (5, 2, 3)
    }

    charts = admin.get("/dsh/shipping-charts").json()
    assert charts["shipped_count"] == 3 and Decimal(charts["weight_kg"]) == Decimal("1300")
    assert (charts["on_time_count"], charts["judged_count"]) == (1, 3)
    # (0 + 7 + 1) / 3 = 2.7, 가운데 값 1
    assert Decimal(charts["average_delay_days"]) == Decimal("2.7")
    assert Decimal(charts["median_delay_days"]) == 1
    assert charts["date_check_count"] == 1
    assert sum(b["count"] for b in charts["delays"]) == 3
    assert [c["customer_name"] for c in charts["customers"]] == ["가나상사", "다라산업"]

    # 날짜 순서가 맞지 않는 건은 걸린 날 계산에서 빠진다: (15 + 18) / 2일
    kpis = admin.get("/kpi/lead-times").json()
    lead = next(k for k in kpis["lead_times"] if k["code"] == "order_to_ship")
    assert (lead["count"], lead["excluded_invalid"]) == (2, 1)
    assert Decimal(lead["average_hours"]) == Decimal("16.5") * 24
    assert kpis["delivery"]["on_time_count"] == 1


def test_hub01_delivery_form_due_before_order_is_excluded_even_if_shipped_later(
    admin: TestClient, today: date
) -> None:
    """수주일이 납기보다만 늦어도 날짜 확인 대상이고 리드타임에서 빠진다 (KPI-01)."""
    ordered = today - timedelta(days=10)
    due = ordered - timedelta(days=30)
    line: list[Any] = [number(ordered, 1), "가나상사", "현장", due, today, 40, 10]
    batch = upload_ok(admin, book([line]))
    assert confirm(admin, batch["id"]).status_code == 200
    lead = next(
        k
        for k in admin.get("/kpi/lead-times").json()["lead_times"]
        if k["code"] == "order_to_ship"
    )
    assert (lead["count"], lead["excluded_invalid"], lead["average_hours"]) == (0, 1, None)


def test_hub01_delivery_form_row_errors_block_confirm(
    admin: TestClient, test_engine: Engine, today: date
) -> None:
    make_order(test_engine, number(today, 9))
    lines = [
        ["2026-1", "가나상사", "현장", today, today, 0, 10],
        [number(today, 2), None, "현장", today, today, 0, 10],
        [number(today, 3), "가나상사", "현장", "언젠가", today, 0, 10],
        [number(today, 4), "가나상사", "현장", today, today, 0, 0],
        [number(today, 9), "가나상사", "현장", today, today, 0, 10],
        [number(today, 5), "가나상사", "현장", today, today, 0, 10],
        [number(today, 5), "가나상사", "현장", today, today, 0, 10],
    ]
    batch = upload_ok(admin, book(lines))
    messages = error_messages(admin, batch["id"])
    assert set(messages) == {5, 6, 7, 8, 9, 10, 11}
    assert messages[5] == [("시험번호", ORDER_DAY_MESSAGE)]
    assert messages[6][0][0] == "받는 곳" and messages[7][0][0] == "약속한 날"
    assert messages[8][0][0] == "무게(kg)" and messages[9][0][0] == "시험번호"
    assert confirm(admin, batch["id"]).status_code == 409
    assert count(test_engine, "sales_orders") == 0 and count(test_engine, "shipments") == 0


def test_hub01_delivery_form_revalidates_on_confirm(
    admin: TestClient, test_engine: Engine, today: date
) -> None:
    """미리보기 뒤에 같은 번호의 제작 건이 생기면 하나도 저장하지 않는다."""
    batch = upload_ok(admin, book(good(today)))
    make_order(test_engine, good(today)[0][0])
    response = confirm(admin, batch["id"])
    assert response.status_code == 409 and response.json()["code"] == "revalidation_failed"
    assert count(test_engine, "sales_orders") == 0 and count(test_engine, "shipments") == 0


def test_hub01_delivery_form_rejects_wrong_headers(admin: TestClient, today: date) -> None:
    missing = upload(admin, book(good(today), ["번호", *HEADER[1:]]))
    assert missing.status_code == 400 and "시험번호" in missing.json()["detail"]
    unknown = upload(admin, book(good(today), [*HEADER, "모르는 칸"]))
    assert unknown.status_code == 400 and "모르는 칸" in unknown.json()["detail"]
    assert upload(admin, book([])).status_code == 400
    # 다른 이름의 시트는 공통 템플릿으로 읽는다(그 머리글이 없으므로 거부한다)
    assert upload(admin, book(good(today), sheet="다른 표")).status_code == 400


def test_hub01_delivery_form_is_only_for_companies_that_have_it(
    make_client: Callable[[], TestClient], test_engine: Engine, today: date
) -> None:
    client = admin_client(make_client, test_engine)
    with override_settings(company="testco"):
        assert upload(client, book(good(today))).status_code == 400


def test_hub02_unit_price_only_for_price_roles(
    make_client: Callable[[], TestClient], test_engine: Engine
) -> None:
    """단가는 금액 권한이 있는 역할에게만 간다: 수주 조회와 올리기 미리보기 (HUB-01, HUB-02)."""
    from simulator.orders import case_normal
    from tests.order_helpers import seed_master

    seed_master(test_engine)
    client = admin_client(make_client, test_engine)
    batch = upload_ok(client, case_normal())
    assert confirm(client, batch["id"]).status_code == 200
    assert "단가" in rows(client, batch["id"])[0]["raw_values"]
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    page = viewer.get("/hub/sales-orders").json()
    assert page["prices_visible"] is False
    assert page["items"] and all(i["unit_price"] is None for i in page["items"])
    assert all("단가" not in r["raw_values"] for r in rows(viewer, batch["id"]))
