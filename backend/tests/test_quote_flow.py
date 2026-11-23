"""가상 도면·견적 흐름 생성기와 견적까지의 추적 테스트 (QTE-01~04, PRC-01, PRC-04, SHP-01, SHP-02).

생성기는 화면과 같은 API를 부른다. 테스트에서는 TestClient를 같은 모양(call)으로 감싸서 넘긴다.
데이터는 모두 synthetic(가상)이다.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from simulator.quote_flow import FlowError, run
from tests.helpers import CSRF, audit_rows
from tests.order_helpers import admin_client, count, override_settings, role_client, seed_master
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import make_order, scalar

MakeClient = Callable[[], TestClient]
NOW = datetime.now(UTC)


class ClientCaller:
    """simulator.quote_flow.Caller를 TestClient로 구현한 것."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        files: dict[str, tuple[str, bytes, str]] | None = None,
        fields: dict[str, str] | None = None,
        allow: tuple[int, ...] = (),
    ) -> tuple[int, Any]:
        response = self.client.request(
            method,
            path,
            json=body if files is None else None,
            files=files,
            data=fields,
            headers=CSRF,
        )
        if response.status_code >= 400:
            if response.status_code in allow:
                return response.status_code, None
            raise FlowError(f"{method} {path} 가 {response.status_code}로 실패했습니다.")
        return response.status_code, response.json() if response.content else None


def generate(client: TestClient, engine: Engine, count_: int = 4) -> list[str]:
    # 가상 품목·거래처(실행 때는 simulator.orders.seed_master가 넣는다)는 한 번만 넣는다
    if scalar(engine, "SELECT count(*) FROM items") == 0:
        seed_master(engine)
    with override_settings(company=scenario_company()), Session(engine) as db:
        return run(ClientCaller(client), db, count_, NOW)


def test_qte_flow_generator_links_drawing_quote_order_and_shipment(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """도면 → 견적서 → 수주 → 제작 건 → 출하가 같은 번호로 이어지고 다시 돌리면 건너뛴다."""
    client = admin_client(make_client, test_engine)
    lines = generate(client, test_engine)
    assert lines[0].startswith("가상 표준 BOM")
    assert len(lines) == 5 and "출하 · 클레임" in lines[1] and "공정 중" in lines[4]
    year = f"{NOW:%y}"
    order_no, drawing_no = f"VQO-{year}-0001", f"VQD-{year}-0001"
    order = scalar(
        test_engine,
        "SELECT drawing_no || '|' || quote_no FROM production_orders WHERE order_no = :n",
        n=order_no,
    )
    assert order.startswith(f"{drawing_no}|")
    quote_no = order.split("|")[1]
    # 수주 라인·견적서·도면 Feature가 모두 같은 번호를 갖는다
    assert (
        scalar(test_engine, "SELECT quote_no FROM sales_orders WHERE order_no = :n", n=order_no)
        == quote_no
    )
    assert (
        scalar(test_engine, "SELECT count(*) FROM quote_documents WHERE quote_no = :q", q=quote_no)
        == 1
    )
    assert (
        scalar(
            test_engine,
            "SELECT value_text FROM cad_features f JOIN quote_documents d ON d.file_id = f.file_id"
            " WHERE d.quote_no = :q AND f.name = 'drawing_no'",
            q=quote_no,
        )
        == drawing_no
    )
    assert count(test_engine, "production_orders") == 4 and count(test_engine, "shipments") == 3
    assert count(test_engine, "claims") == 1 and count(test_engine, "cad_files") == 4
    assert audit_rows(
        test_engine, "quote_document.created"
    )  # 화면과 같은 경로라 감사 로그가 남는다

    with override_settings(company=scenario_company()):
        trace = client.get("/shp/lot-trace", params={"q": order_no}).json()
        history = client.get("/prc/history", params={"q": order_no}).json()
    linked = trace["order"]
    assert linked["drawing_no"] == drawing_no and linked["quote_no"] == quote_no
    assert linked["drawing_file_id"] is not None and linked["quote_document_id"] is not None
    assert linked["drawing_file_name"] == f"{drawing_no}_vessel.dxf"
    assert linked["quote_amount_visible"] is True and Decimal(linked["quote_total_amount"]) > 0
    assert len(trace["claims"]) == 1 and trace["shipment"]["shipped_at"] is not None
    item = history["orders"][0]
    assert item["quote_no"] == quote_no and item["quote_document_id"] == linked["quote_document_id"]
    assert item["drawing_file_id"] == linked["drawing_file_id"]
    assert "amount" not in str(history)  # 공정이력에는 금액이 없다

    again = generate(client, test_engine)
    assert all("건너뜀" in line for line in again) and len(again) == 4
    assert count(test_engine, "production_orders") == 4 and count(test_engine, "cad_files") == 4


def test_shp02_quote_amount_only_for_price_roles_and_missing_links(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """견적 금액은 열람 권한 역할에게만. 번호가 맞는 도면·견적서가 없으면 null이다 (SHP-02)."""
    admin = admin_client(make_client, test_engine)
    generate(admin, test_engine, 1)
    order_no = f"VQO-{NOW:%y}-0001"
    make_order(test_engine, "VSO-T-0009", drawing_no="NO-DRAWING", quote_no="NO-QUOTE")
    make_order(test_engine, "VSO-T-0010", drawing_no=f"VQD-{NOW:%y}-0001", quote_no=None)
    with override_settings(company=scenario_company()):
        for login_id, role in (("viewer1", "viewer"), ("logi1", "logistics")):
            reader = role_client(make_client, test_engine, login_id, role)
            response = reader.get("/shp/lot-trace", params={"q": order_no})
            body = response.json()["order"]
            assert body["quote_document_id"] is not None and body["quote_cost_status"]
            assert body["quote_total_amount"] is None and body["quote_amount_visible"] is False
            assert 'total_amount":"' not in response.text
        missing = admin.get("/shp/lot-trace", params={"q": "VSO-T-0009"}).json()["order"]
        by_drawing = admin.get("/shp/lot-trace", params={"q": "VSO-T-0010"}).json()["order"]
    assert missing["drawing_file_id"] is None and missing["quote_document_id"] is None
    assert missing["quote_total_amount"] is None
    # 견적번호가 없어도 도면번호가 같은 도면은 찾는다
    assert by_drawing["drawing_file_id"] is not None and by_drawing["quote_document_id"] is None
