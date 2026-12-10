"""역할별 첫 화면과 "지금 처리할 것" (QTE-03, PRC-01, INB-01, SHP-01, HUB-02).

현장 단위 회사의 "지금 처리할 것"은 그 회사의 테스트 폴더에서 본다.
"""

from collections.abc import Callable
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.order_helpers import admin_client, role_client
from tests.test_estimate import _create
from tests.test_flow import _confirmed, _customer, _work

MakeClient = Callable[[], TestClient]


def _sections(client: TestClient) -> dict[str, dict[str, Any]]:
    response = client.get("/flow/home")
    assert response.status_code == 200, response.text
    return {s["key"]: s for s in response.json()["sections"]}


def test_home_sections_follow_role(make_client: MakeClient, test_engine: Engine) -> None:
    """역할별 첫 화면: 견적 담당은 견적, 생산 담당은 작업지시·진행, 입고·출하 담당은 오늘 입출고."""
    admin = admin_client(make_client, test_engine)
    _customer(test_engine)
    draft = _create(admin)
    done = _confirmed(admin, "1000", "가상 거래처")

    estimator = role_client(make_client, test_engine, "est1", "estimator")
    seen = _sections(estimator)
    assert list(seen) == ["estimate_open", "new_sources", "estimate_done"]
    (row,) = seen["estimate_open"]["rows"]
    assert row["link"] == f"/qte-03?estimate={draft['id']}" and row["action"] == "확인하기"
    assert "없음 2 · 추정 1" in row["detail"]
    assert seen["estimate_done"]["rows"][0]["link"] == f"/qte-03?estimate={done['id']}"

    production = role_client(make_client, test_engine, "prod1", "production")
    seen = _sections(production)
    assert list(seen) == ["work_todo", "in_progress", "due_soon"]
    assert [r["action"] for r in seen["work_todo"]["rows"]] == ["작업지시 만들기"]
    assert seen["in_progress"]["rows"] == [] and seen["in_progress"]["empty"]
    # 작업지시를 만들면 할 일에서 빠지고, 납기가 가까우면 납기 임박에 뜬다
    made = _work(production, done["id"], due_date="2026-01-01")
    assert made.status_code == 201, made.text
    seen = _sections(production)
    assert seen["work_todo"]["rows"] == []
    (soon,) = seen["due_soon"]["rows"]
    assert done["estimate_no"] in soon["label"] and soon["action"] == "실적 넣기"

    logistics = role_client(make_client, test_engine, "logi1", "logistics")
    seen = _sections(logistics)
    assert list(seen) == ["arriving_today", "received_today", "ship_today"]
    assert seen["arriving_today"]["rows"] == [] and seen["arriving_today"]["empty"]
    assert seen["received_today"]["button_label"] == "입고 등록"
    viewer = role_client(make_client, test_engine, "view1", "viewer")
    seen = _sections(viewer)
    assert list(seen) == ["in_progress", "due_soon", "ship_today"]
    assert seen["due_soon"]["rows"][0]["action"] == "보기"
    assert "estimate_open" in _sections(admin) and "ship_today" in _sections(admin)


def test_home_and_board_need_login(make_client: MakeClient, test_engine: Engine) -> None:
    """실패 경로: 로그인하지 않으면 첫 화면과 처리할 것 목록을 볼 수 없다(401)."""
    client = make_client()
    assert client.get("/flow/home").status_code == 401
    assert client.get("/flow/board").status_code == 401


def test_board_orders(make_client: MakeClient, test_engine: Engine) -> None:
    """지금 처리할 것(수주 단위): 견적에서 만든 건이 단계·다음 할 일·이어진 서류와 함께 보인다."""
    admin = admin_client(make_client, test_engine)
    _customer(test_engine)
    board = admin.get("/flow/board").json()
    assert board["kind"] == "orders" and board["items"] == []
    assert [s["code"] for s in board["states"]][-1] == "done" and board["states"][-1]["done"]
    done = _confirmed(admin, "1000", "가상 거래처")
    assert _work(admin, done["id"]).status_code == 201
    (item,) = admin.get("/flow/board").json()["items"]
    assert item["no"] == done["estimate_no"] and item["customer_name"] == "가상 거래처"
    assert (item["state"], item["next_step"]) == ("start", "공정 실적 넣기")
    assert item["estimate_id"] == done["id"] and item["due_date"] == "2026-05-01"
    assert {"견적서", "작업지시·공정 실적", "출하"} <= {d["label"] for d in item["docs"]}
