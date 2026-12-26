"""시연 자료 다시 넣기(이 회사): 현장·견적·작업지시와 현장 화면 (ADM-04, QTE-01, QTE-03, PRC-01)."""

from collections.abc import Callable
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.config import get_settings
from app.trace import TIME_ZONE
from simulator import demo_reset
from simulator.onetouch import demo, demo_files
from tests.flow_helpers import ClientCaller
from tests.helpers import CSRF
from tests.order_helpers import admin_client, override_settings
from tests.test_flow import _work

MakeClient = Callable[[], TestClient]
CODE = "onetouch"


def test_adm04_demo_has_sites_to_try_and_recommendations(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """ADM-04: 두 번 넣어도 같고, 부재 목록 확정부터 작업지시까지 해 볼 현장이 3곳 이상이다."""
    settings = get_settings().model_copy(update={"company": CODE, "data_kind": "synthetic"})
    now = datetime.now(UTC).astimezone(ZoneInfo(TIME_ZONE))
    with override_settings(company=CODE):
        client = admin_client(make_client, test_engine)
        api = ClientCaller(client)
        results = []
        for _ in range(2):
            demo_reset.clear(test_engine)
            made = demo_reset.fill(api, test_engine, settings, now)
            results.append((made, demo_reset.report(test_engine, settings)))
        assert results[0] == results[1]
        assert results[0][1][1] == "납기 지난 수주: 2건"
        # 이미 출하까지 끝난 예시 한 건: 여덟 단계가 모두 끝났고 수주번호로 이어진다(PRC-01, SHP-01)
        example = demo_files.EXAMPLE
        case = client.get("/flow/case", params={"order": example.order_no}).json()
        assert case["title"] == example.site and case["next"] is None
        assert [s["state"] for s in case["steps"]] == ["done"] * 8
        trace = client.get(
            "/shp/lot-trace", params={"q": case["orders"][0]["product_lot_no"]}
        ).json()
        assert trace["order"]["estimate_id"] and trace["order"]["drawing_no"] == example.drawing_no
        assert [m["lot_no"] for m in trace["materials"]]
        # 시연 세 벌이 쓸 코일이 오늘 들어올 것에 있고, 적재 위치가 등록돼 있다(INB-01)
        plans = client.get("/inb/inbound-plans").json()["items"]
        assert {d.coil_lot for d in demo_files.SETS} <= {p["plan_no"] for p in plans}
        assert client.get("/field/setup").json()["locations"]
        # 현황 그래프(DSH-02, DSH-04, KPI-02): 출하 중량, 불량 유형, 목표값이 비어 있지 않다
        shipping = client.get("/dsh/shipping-charts").json()
        assert shipping["shipped_count"] == shipping["weighed_count"] > 0
        assert 0 < shipping["on_time_count"] < shipping["judged_count"]
        assert len([b for b in shipping["delays"] if b["count"]]) >= 4
        quality = client.get("/dsh/quality-charts?days=90").json()
        assert len(quality["defects"]) >= 3
        assert "유형 안 적음" not in {d["name"] for d in quality["defects"]}
        assert all(i["target"] is not None for i in quality["inspections"])
        params = {"source_type": "member_list"}
        sources = client.get("/qte/estimate-sources", params=params).json()["items"]
        blocked = [s for s in sources if s["first_step"]]
        assert len(blocked) == len(demo.DRAFT_SITES) >= 3
        # 해 볼 현장 하나로 끝까지 가 본다: 확정 → 견적 → 작업지시
        source = blocked[0]
        confirm = client.post(f"/qte/member-lists/{source['source_id']}/confirm", headers=CSRF)
        assert confirm.status_code == 200, confirm.text
        body = {"source_type": "member_list", "source_id": source["source_id"]}
        estimate = client.post("/qte/estimates", json=body, headers=CSRF).json()
        cells = [
            (section["key"], cell)
            for section in estimate["sections"]
            for line in section["lines"]
            for cell in line["cells"]
        ]
        # 운반비는 지난 견적에서 추천되고, 사람이 확인해야 하는 상태다
        (transport,) = [c for key, c in cells if key == "transport" and c["field"] == "price"]
        assert (transport["state"], transport["accepted"]) == ("estimated", False)
        assert not [c for _, c in cells if c["state"] == "missing"], "추천되지 않은 칸이 있다"
        url = f"/qte/estimates/{estimate['id']}"
        assert client.post(f"{url}/accept-estimated", headers=CSRF).status_code == 200
        head = {item["key"]: "견적일로부터 30일" for item in estimate["head_missing"]}
        if head:
            assert client.patch(url, json=head, headers=CSRF).status_code == 200
        assert client.post(f"{url}/confirm", headers=CSRF).status_code == 200
        assert _work(client, estimate["id"]).status_code == 201

        # 현장 화면: 처음 열리는 공정에 진행 중·대기·완료가 모두 있다
        process = client.get("/field/setup").json()["default_process"]
        today = client.get("/field/today", params={"process_code": process}).json()
        assert today["in_progress"] and today["waiting"] and today["done"]
