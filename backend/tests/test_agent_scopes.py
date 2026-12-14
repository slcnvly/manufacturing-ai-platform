"""메뉴별 Agent 화면(도구 묶음·예시 질문)과 의사결정 지원 API 테스트.

요구사항: INB-05, SHP-05, AGT-02, AGT-03. 데이터는 synthetic(가상), 모델 호출 없음(가짜 모델).
"""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app import permissions
from app.agent_scopes import SCOPES
from app.agent_tools import TOOL_DEFINITIONS, TOOL_NAMES
from tests.agent_fakes import answer, call, fake_agent
from tests.helpers import CSRF
from tests.order_helpers import admin_client, count, override_settings, role_client
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import scalar, seed_generated

MakeClient = Callable[[], TestClient]


def _ask(client: TestClient, question: str, scope: str | None) -> Any:
    body: dict[str, Any] = {"question": question}
    if scope is not None:
        body["scope"] = scope
    return client.post("/agt/questions", json=body, headers=CSRF)


def test_agent_scopes_use_registered_tools_only() -> None:
    """화면마다의 도구 묶음은 등록된 도구의 부분집합이고 화면 코드와 맞는다."""
    assert set(SCOPES) == {"INB-05", "SHP-05", "AGT-02"}
    for code, scope in SCOPES.items():
        assert scope.feature_id == code and scope.menu in permissions.MENUS
        assert scope.tools and set(scope.tools) < TOOL_NAMES


def test_inb05_shp05_agt02_scope_info_and_examples_from_data(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """화면 정보: 도구 설명과, 지금 자료에서 고른 번호가 든 예시 질문 (INB-05, SHP-05, AGT-02)."""
    with override_settings(company=scenario_company()):
        client = admin_client(make_client, test_engine)
        # 자료가 없으면 번호가 필요한 예시는 뺀다
        assert client.get("/agt/scopes/INB-05").json()["examples"] == []
        assert len(client.get("/agt/scopes/SHP-05").json()["examples"]) == 2
        seed_generated(test_engine)
        inbound = client.get("/agt/scopes/INB-05").json()
        assert inbound["title"] == "입고 AI Agent" and inbound["data_kind"] == "synthetic"
        assert [t["name"] for t in inbound["tools"]] == list(SCOPES["INB-05"].tools)
        assert all(t["description"] for t in inbound["tools"])
        # 화면에 보이는 글에는 도구의 영문 이름과 채우지 않은 낱말 자리가 없다
        assert all(
            t["label"] and t["name"] not in t["label"] and "{" not in t["label"]
            for t in inbound["tools"]
        )
        lot_no = scalar(
            test_engine,
            "SELECT l.lot_no FROM material_lots l JOIN material_usages u"
            " ON u.material_lot_id = l.id ORDER BY l.received_on DESC, l.lot_no DESC LIMIT 1",
        )
        assert all(lot_no in example for example in inbound["examples"])
        shipping = client.get("/agt/scopes/SHP-05").json()
        claimed_lot = scalar(
            test_engine,
            "SELECT s.product_lot_no FROM shipments s JOIN claims c ON c.shipment_id = s.id"
            " ORDER BY c.received_on DESC, c.id DESC LIMIT 1",
        )
        assert claimed_lot in shipping["examples"][0] and len(shipping["examples"]) == 4
        analysis = client.get("/agt/scopes/AGT-02").json()
        assert len(analysis["examples"]) == 5 and len(analysis["tools"]) == 4
        assert client.get("/agt/scopes/NO-SUCH").status_code == 404
        assert make_client().get("/agt/scopes/SHP-05").status_code == 401


def test_shp05_question_uses_only_the_scope_tools(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """화면의 도구 묶음만 모델에 알려 주고, 묶음 밖 도구는 실행하지 않는다 (SHP-05)."""
    seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    steps = [
        # 묶음에 없는 도구를 모델이 부르면 실행하지 않고 "사용할 수 없는 도구"로 답한다
        call("get_quote_breakdown", {"number": "X"}, call_id="c1"),
        call(
            "summarize_claims",
            {"received_date_from": None, "received_date_to": None, "group_by": "type"},
            call_id="c2",
        ),
        answer("클레임 집계입니다."),
    ]
    with fake_agent(steps, company=scenario_company()) as fake:
        response = _ask(client, "클레임 유형별 건수는?", "SHP-05")
    assert response.status_code == 200, response.text
    body = response.json()
    assert [t["name"] for t in fake.requests[0].tools] == [
        t["name"] for t in TOOL_DEFINITIONS if t["name"] in SCOPES["SHP-05"].tools
    ]
    assert len(fake.requests[0].tools) == 5  # 2026-11-23: 문서 검색 도구가 묶음에 더해졌다
    assert [(c["tool_name"], c["status"]) for c in body["tool_calls"]] == [
        ("get_quote_breakdown", "unknown_tool"),
        ("summarize_claims", "ok"),
    ]
    assert body["status"] == "completed"

    # scope 없이 물으면(통합 AI질의) 전체 도구를 쓴다
    with fake_agent([answer("네.")], company=scenario_company()) as fake:
        assert _ask(client, "안녕?", None).status_code == 200
    assert len(fake.requests[0].tools) == len(TOOL_DEFINITIONS)


def test_scope_requires_menu_permission_and_known_code(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """그 화면의 메뉴 읽기 권한이 없으면 질문도 화면 정보도 거부한다. 없는 화면 코드는 404."""
    admin_client(make_client, test_engine)
    monkeypatch.setitem(permissions.PERMISSIONS, "agt_only", {"AGT": "read"})
    limited = role_client(make_client, test_engine, "agtonly", "agt_only")
    with fake_agent([answer("x")], company=scenario_company()) as fake:
        assert _ask(limited, "LOT 추적", "INB-05").status_code == 403
        assert _ask(limited, "LOT 추적", "SHP-05").status_code == 403
        assert _ask(limited, "LOT 추적", "NO-SUCH").status_code == 404
        assert limited.get("/agt/scopes/INB-05").status_code == 403
        assert fake.requests == []  # 모델을 부르지 않았다
        # AGT 메뉴만 있으면 되는 화면은 열린다(도구는 메뉴 권한이 없어 거부된다)
        assert limited.get("/agt/scopes/AGT-02").status_code == 200
    assert count(test_engine, "agent_questions") == 0


def test_agt03_delivery_risks_match_tool_and_shipping_screen(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """의사결정 지원: 납기 위험 건과 근거가 출하현황 화면·Agent 도구와 같다 (AGT-03)."""
    seed_generated(test_engine)
    with override_settings(company=scenario_company()):
        client = admin_client(make_client, test_engine)
        screen = client.get("/dsh/shipping").json()
        risks = client.get("/agt/delivery-risks").json()
        assert risks["overdue_count"] == screen["overdue_count"]
        assert risks["soon_days"] == screen["soon_days"] and risks["today"] == screen["today"]
        assert risks["count"] == risks["overdue_count"] + risks["due_soon_unfinished_count"]
        assert len(risks["rows"]) == risks["count"] > 0
        for row in risks["rows"]:
            assert row["reason"] in ("overdue", "due_soon_unfinished") and row["reason_text"]
            assert "not_passed_inspections" in row and "remaining_process_count" in row
        assert "amount" not in str(risks) and "price" not in str(risks)
        wider = client.get("/agt/delivery-risks", params={"soon_days": 30}).json()
        assert wider["soon_days"] == 30 and wider["count"] >= risks["count"]
        assert client.get("/agt/delivery-risks", params={"soon_days": -1}).status_code == 422

        assert make_client().get("/agt/delivery-risks").status_code == 401
        viewer = role_client(make_client, test_engine, "viewer1", "viewer")
        assert viewer.get("/agt/delivery-risks").status_code == 200
        monkeypatch.setitem(permissions.PERMISSIONS, "agt_prc", {"AGT": "read", "PRC": "read"})
        partial = role_client(make_client, test_engine, "agtprc", "agt_prc")
        assert partial.get("/agt/delivery-risks").status_code == 403


def test_shp05_example_lot_is_stable_when_ship_times_are_equal(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """출하 시각이 같으면 id가 큰 출하의 LOT를 예시로 쓴다 — 고를 때마다 같다 (SHP-05)."""
    with override_settings(company=scenario_company()):
        client = admin_client(make_client, test_engine)
        seed_generated(test_engine)
        with test_engine.begin() as connection:
            connection.execute(text("DELETE FROM claims"))
            # id가 작은 것부터 고쳐서 표에는 id가 작은 출하가 먼저 놓이게 한다
            ids = connection.execute(
                text("SELECT id FROM shipments WHERE shipped_at IS NOT NULL ORDER BY id")
            ).scalars()
            for shipment_id in list(ids):
                connection.execute(
                    text("UPDATE shipments SET shipped_at = '2026-01-01T00:00+00' WHERE id = :i"),
                    {"i": shipment_id},
                )
        expected = scalar(
            test_engine,
            "SELECT product_lot_no FROM shipments WHERE shipped_at IS NOT NULL"
            " ORDER BY id DESC LIMIT 1",
        )
        for _ in range(3):
            assert expected in client.get("/agt/scopes/SHP-05").json()["examples"][0]
