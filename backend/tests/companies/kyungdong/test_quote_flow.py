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

from tests.companies.kyungdong.company_generators import FlowError, business_now, wait_for_job
from tests.companies.kyungdong.company_generators import run_quote_flow as run
from tests.companies.kyungdong.scenario import scenario_company
from tests.helpers import CSRF, audit_rows
from tests.order_helpers import admin_client, count, override_settings, role_client, seed_master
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


class JobCaller:
    """도면 상세 조회만 흉내 낸다: 적어 둔 처리 상태를 차례로 돌려준다(마지막 값은 계속)."""

    def __init__(self, statuses: list[str]) -> None:
        self.statuses = statuses
        self.calls = 0

    def call(self, method: str, path: str, body: Any = None, **_: Any) -> tuple[int, Any]:
        status = self.statuses[min(self.calls, len(self.statuses) - 1)]
        self.calls += 1
        return 200, {"job_status": status}


def test_flow_waits_while_worker_is_processing_the_drawing() -> None:
    """QTE-01: 도면 처리기가 먼저 가져가 '처리 중'이면 끝날 때까지 기다린다."""
    slept: list[float] = []
    api = JobCaller(["running", "running", "succeeded"])
    detail = wait_for_job(api, 1, poll=1.0, sleep=slept.append)
    assert detail["job_status"] == "succeeded" and api.calls == 3 and slept == [1.0, 1.0]
    # 실패로 끝난 작업은 기다리지 않고 그대로 돌려준다(부르는 쪽이 오류로 멈춘다)
    failed = JobCaller(["failed"])
    assert wait_for_job(failed, 1, sleep=slept.append)["job_status"] == "failed"
    assert failed.calls == 1


def test_flow_stops_waiting_after_timeout() -> None:
    """QTE-01: 끝나지 않으면 정한 시간 뒤에 그때의 상태를 돌려준다(끝없이 기다리지 않는다)."""
    slept: list[float] = []
    api = JobCaller(["running"])
    detail = wait_for_job(api, 1, timeout=3.0, poll=1.0, sleep=slept.append)
    assert detail["job_status"] == "running" and slept == [1.0, 1.0, 1.0]


def test_flow_today_at_dawn_is_the_korean_day() -> None:
    """생성기의 "오늘"은 한국 시간의 날짜다. 시계를 한국 시간 새벽 01:00(UTC로는 전날)에 고정한다.

    실패하던 경우: UTC 시각을 그대로 써서 새벽에는 클레임 접수일·수주일이 하루 전, 1월 1일 새벽에는
    번호의 연도가 작년이 됐다.
    """
    dawn = datetime(2026, 12, 31, 16, 0, tzinfo=UTC)  # 한국 시간 2027-01-01 01:00
    now = business_now(dawn)
    assert now == dawn  # 같은 순간이다(시간대만 다르다)
    assert now.date().isoformat() == "2027-01-01" and f"{now:%y}" == "27"
    assert dawn.date().isoformat() == "2026-12-31"  # UTC 날짜를 그대로 쓰면 틀린다는 뜻
    assert business_now().utcoffset() == now.utcoffset()


def generate(client: TestClient, engine: Engine, count_: int = 4) -> list[str]:
    # 가상 품목·거래처(실행 때는 simulator.orders.seed_master가 넣는다)는 한 번만 넣는다
    if scalar(engine, "SELECT count(*) FROM items") == 0:
        seed_master(engine)
    with override_settings(company=scenario_company()), Session(engine) as db:
        lines: list[str] = run(ClientCaller(client), db, count_, NOW)
        return lines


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
