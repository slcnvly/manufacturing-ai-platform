"""시연 자료 다시 넣기(이 회사): 납기 지남, 추천값, 현장 화면 (ADM-04, QTE-03, PRC-01)."""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.config import get_settings
from app.trace import TIME_ZONE
from simulator import demo_reset
from tests.flow_helpers import ClientCaller
from tests.helpers import CSRF
from tests.order_helpers import admin_client, override_settings

MakeClient = Callable[[], TestClient]
CODE = "kyungdong"


def test_adm04_demo_recommends_control_and_transport(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADM-04·QTE-03: 두 번 넣어도 같고, 새 견적의 제어반·운반·설치가 확인할 추천값으로 나온다."""
    settings = get_settings().model_copy(update={"company": CODE, "data_kind": "synthetic"})
    # 도면·견적 흐름 생성기는 실행 환경의 설정을 직접 읽는다
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    now = datetime.now(UTC).astimezone(ZoneInfo(TIME_ZONE))
    with override_settings(company=CODE):
        client = admin_client(make_client, test_engine)
        api = ClientCaller(client)
        results = []
        for _ in range(2):
            demo_reset.clear(test_engine)
            demo_reset.fill(api, test_engine, settings, now)
            results.append(demo_reset.report(test_engine, settings))
        assert results[0] == results[1]
        assert results[0][1] == "납기 지난 수주: 2건"
        # 첫 화면과 공정실적관리의 "납기 지남"이 같다
        home = {s["key"]: s for s in client.get("/flow/home").json()["sections"]}
        tiles = client.get("/flow/list-summary/orders").json()["tiles"]
        assert home["overdue"]["total"] == 2
        assert next(t["count"] for t in tiles if t["key"] == "overdue") == 2

        kit = client.get("/qte/estimate-kit").json()
        source_type = next(iter(kit["source_types"]))
        sources = client.get("/qte/estimate-sources", params={"source_type": source_type}).json()
        # 시연 자료에 이 도면의 견적이 이미 있어 하나 더 만든다고 알린다
        body = {
            "source_type": source_type,
            "source_id": sources["items"][0]["source_id"],
            "again": True,
        }
        estimate = client.post("/qte/estimates", json=body, headers=CSRF).json()
        prices = {
            (section["key"], line["line_key"]): cell
            for section in estimate["sections"]
            if section["key"] in ("control", "transport")
            for line in section["lines"]
            for cell in line["cells"]
            if cell["field"] == "price"
        }
        assert {key for key, _ in prices} == {"control", "transport"}
        for cell in prices.values():
            assert (cell["state"], cell["accepted"]) == ("estimated", False)
            assert Decimal(cell["value"]) > 0

        process = client.get("/field/setup").json()["default_process"]
        today = client.get("/field/today", params={"process_code": process}).json()
        assert today["in_progress"] and today["waiting"] and today["done"]
