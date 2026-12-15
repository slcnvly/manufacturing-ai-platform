"""역할별 첫 화면과 "지금 처리할 것" (QTE-03, PRC-01, INB-01, SHP-01, HUB-02).

현장 단위 회사의 "지금 처리할 것"은 그 회사의 테스트 폴더에서 본다.
"""

from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from simulator.orders import case_normal
from tests.helpers import CSRF, execute
from tests.order_helpers import admin_client, confirm, role_client, seed_master, upload_ok
from tests.test_estimate import _cell, _create, _edit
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
    # 값의 없음 2건 + 비어 있는 필수 머리 칸 2건(받는 곳, 유효기간). 견적 목록과 같은 숫자다
    assert "없음 4 · 추정 1" in row["detail"]
    listed = next(e for e in admin.get("/qte/estimates").json()["items"] if e["id"] == draft["id"])
    assert listed["missing_count"] == 4 and listed["estimated_count"] == 1
    assert seen["estimate_done"]["rows"][0]["link"] == f"/qte-03?estimate={done['id']}"

    production = role_client(make_client, test_engine, "prod1", "production")
    seen = _sections(production)
    assert list(seen) == ["work_todo", "overdue", "due_soon", "in_progress"]
    assert [r["action"] for r in seen["work_todo"]["rows"]] == ["작업지시 만들기"]
    assert seen["in_progress"]["rows"] == [] and seen["in_progress"]["empty"]
    # 작업지시를 만들면 할 일에서 빠지고, 납기가 가까우면(오늘부터 7일 안) 납기 임박에 뜬다
    today = date.fromisoformat(production.get("/flow/home").json()["today"])
    made = _work(production, done["id"], due_date=(today + timedelta(days=3)).isoformat())
    assert made.status_code == 201, made.text
    seen = _sections(production)
    assert seen["work_todo"]["rows"] == []
    (soon,) = seen["due_soon"]["rows"]
    assert done["estimate_no"] in soon["label"] and soon["action"] == "실적 넣기"
    assert "시작 전" in soon["detail"] and not soon["late"]
    assert seen["overdue"]["rows"] == [] and seen["overdue"]["tone"] == "danger"

    logistics = role_client(make_client, test_engine, "logi1", "logistics")
    seen = _sections(logistics)
    assert list(seen) == ["arriving_today", "received_today", "ship_today"]
    assert seen["arriving_today"]["rows"] == [] and seen["arriving_today"]["empty"]
    assert seen["received_today"]["button_label"] == "입고 등록"
    viewer = role_client(make_client, test_engine, "view1", "viewer")
    seen = _sections(viewer)
    assert list(seen) == ["overdue", "due_soon", "in_progress", "ship_today"]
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
    # 납기가 지난 끝나지 않은 건에는 표시가 붙는다
    assert item["overdue"] is True and item["can_act"] is True


def test_home_overdue_is_separate_and_no_row_appears_twice(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """PRC-01: 납기 임박에는 안 지난 것만, 지난 것은 "납기 지남"에. 한 건은 한 묶음에만 나온다."""
    admin = admin_client(make_client, test_engine)
    _customer(test_engine)
    today = date.fromisoformat(admin.get("/flow/home").json()["today"])
    done = _confirmed(admin, "1000", "가상 거래처")
    made = _work(admin, done["id"], due_date=(today - timedelta(days=2)).isoformat())
    assert made.status_code == 201, made.text
    # 같은 건을 번호와 납기만 바꿔 두 건 더 둔다(오늘 납기, 30일 뒤 납기)
    for suffix, days in (("-N", 0), ("-F", 30)):
        execute(
            test_engine,
            "INSERT INTO production_orders SELECT (jsonb_populate_record("
            "NULL::production_orders, to_jsonb(p) || jsonb_build_object('id', p.id + :shift, "
            "'order_no', p.order_no || CAST(:suffix AS text), "
            "'work_order_no', p.work_order_no || CAST(:suffix AS text), "
            "'due_date', CAST(:due AS text)))).* "
            "FROM production_orders p WHERE p.order_no = :no",
            shift=days + 1000,
            suffix=suffix,
            due=(today + timedelta(days=days)).isoformat(),
            no=done["estimate_no"],
        )
    past = {"estimate_no": done["estimate_no"]}
    near = {"estimate_no": done["estimate_no"] + "-N"}
    far = {"estimate_no": done["estimate_no"] + "-F"}
    # 세 건 모두 시작한 것으로 만든다(공정 실적 한 줄씩)
    execute(
        test_engine,
        "INSERT INTO process_results (production_order_id, process_code, started_at) "
        "SELECT id, 'P1', now() FROM production_orders",
    )
    seen = _sections(admin)
    keys = list(seen)
    assert keys.index("overdue") < keys.index("due_soon") < keys.index("in_progress")
    (late,) = seen["overdue"]["rows"]
    assert past["estimate_no"] in late["label"] and late["late"] and "2일 지남" in late["detail"]
    (soon,) = seen["due_soon"]["rows"]
    assert near["estimate_no"] in soon["label"] and "진행 중" in soon["detail"] and not soon["late"]
    (going,) = seen["in_progress"]["rows"]
    assert far["estimate_no"] in going["label"]
    # 처리할 것 목록은 납기가 이른 것부터(지난 것이 맨 위)
    board = admin.get("/flow/board").json()["items"]
    assert [i["no"] for i in board] == [
        past["estimate_no"],
        near["estimate_no"],
        far["estimate_no"],
    ]
    assert [i["overdue"] for i in board] == [True, False, False]
    # 첫 화면의 표에는 위 묶음에 나온 건이 다시 나오지 않는다(한 건은 첫 화면에 한 번만)
    home = admin.get("/flow/board", params={"scope": "home"}).json()
    assert home["items"] == [] and home["shown_above"] == 3
    assert admin.get("/flow/board").json()["shown_above"] == 0
    # 묶음이 없는 역할(입고·출하 담당)의 첫 화면에서는 빼지 않는다
    logistics = role_client(make_client, test_engine, "logi9", "logistics")
    assert logistics.get("/flow/board", params={"scope": "home"}).json()["shown_above"] == 0


def test_home_overdue_includes_orders_without_work_order_and_is_same_for_roles(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-02, PRC-01: 작업지시를 만들기 전인 수주도 납기가 지났으면 "납기 지남"에 나온다.

    실패하던 경우: 납기 지남 묶음이 작업지시가 있는 제작 건만 봐서, 작업지시도 없이 납기가 지난
    수주(가장 급한 일)가 아래 표의 "작업지시 만들기 전"에만 있었다.
    같은 시점·같은 자료라면 관리자·생산·조회의 납기 지남 건수와 주문이 같다.
    """
    seed_master(test_engine)
    admin = admin_client(make_client, test_engine)
    today = date.fromisoformat(admin.get("/flow/home").json()["today"])
    assert confirm(admin, upload_ok(admin, case_normal())["id"]).status_code == 200
    with test_engine.connect() as connection:
        numbers = list(
            connection.execute(text("SELECT DISTINCT order_no FROM sales_orders ORDER BY 1"))
            .scalars()
            .all()
        )
    assert len(numbers) >= 3
    late, soon, far = numbers[0], numbers[1], numbers[2]
    set_due = "UPDATE sales_orders SET due_date = :due WHERE order_no = :no"
    execute(test_engine, "UPDATE sales_orders SET due_date = :due", due=today + timedelta(days=90))
    execute(test_engine, set_due, due=today - timedelta(days=59), no=late)
    execute(test_engine, set_due, due=today + timedelta(days=1), no=soon)
    # 작업지시가 있는 건도 하나 둔다(납기 2일 지남, 시작 전)
    _customer(test_engine)
    done = _confirmed(admin, "1000", "가상 거래처")
    made = _work(admin, done["id"], due_date=(today - timedelta(days=2)).isoformat())
    assert made.status_code == 201, made.text

    seen = _sections(admin)
    overdue = seen["overdue"]["rows"]
    # 납기가 이른 것부터: 작업지시 없는 수주(59일 지남) → 작업지시 있는 건(2일 지남)
    assert [row["key"] for row in overdue] == [late, done["estimate_no"]]
    assert seen["overdue"]["total"] == 2 and all(row["late"] for row in overdue)
    assert "59일 지남" in overdue[0]["detail"] and "작업지시 없음" in overdue[0]["detail"]
    assert (overdue[0]["action"], overdue[0]["link"]) == ("작업지시 만들기", "/prc-01")
    assert [row["key"] for row in seen["due_soon"]["rows"]] == [soon]
    assert "작업지시 없음" in seen["due_soon"]["rows"][0]["detail"]
    # 납기가 먼 작업지시 전 수주는 묶음에 없고 아래 표에만 있다. 위에 나온 건은 표에서 빠진다
    cards = ("overdue", "due_soon", "in_progress")
    shown = {row["key"] for key in cards for row in seen[key]["rows"]}
    assert far not in shown
    board = admin.get("/flow/board", params={"scope": "home"}).json()
    below = {item["no"] for item in board["items"]}
    assert far in below and not below & {late, soon, done["estimate_no"]}
    assert board["shown_above"] == 3

    # 역할이 달라도 납기 지남의 건수와 주문은 같다(단추만 다르다)
    production = _sections(role_client(make_client, test_engine, "prod7", "production"))
    viewer = _sections(role_client(make_client, test_engine, "view7", "viewer"))
    for other in (production, viewer):
        assert other["overdue"]["total"] == seen["overdue"]["total"]
        assert [row["key"] for row in other["overdue"]["rows"]] == [row["key"] for row in overdue]
        assert [row["key"] for row in other["due_soon"]["rows"]] == [soon]
    assert production["overdue"]["rows"][0]["action"] == "작업지시 만들기"
    # 조회 역할은 만들 수 없으므로 "보기"로 수주를 연다
    assert viewer["overdue"]["rows"][0]["action"] == "보기"
    assert viewer["overdue"]["rows"][0]["link"].startswith("/hub-02?q=")
    # 작업지시를 만들면(제작 건이 생기면) 그 건은 제작 건으로 한 번만 나온다
    execute(
        test_engine,
        "UPDATE production_orders SET order_no = :no WHERE order_no = :old",
        no=late,
        old=done["estimate_no"],
    )
    again = _sections(admin)["overdue"]
    assert [row["key"] for row in again["rows"]] == [late] and again["total"] == 1
    assert "작업지시 없음" not in again["rows"][0]["detail"]


def test_home_board_shows_each_role_its_own_steps(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-02, PRC-01: 첫 화면의 처리할 것은 역할의 단계만, 권한 없는 다음 할 일에는 단추가 없다."""
    admin = admin_client(make_client, test_engine)
    _customer(test_engine)
    done = _confirmed(admin, "1000", "가상 거래처")
    # 단계 = 생산 시작 전. 납기가 멀어 위 묶음(납기 지남·임박·진행 중)에는 없고 표에만 나온다
    assert _work(admin, done["id"], due_date="2099-01-01").status_code == 201

    def home_board(login_id: str, role: str) -> dict[str, Any]:
        client = role_client(make_client, test_engine, login_id, role)
        response = client.get("/flow/board", params={"scope": "home"})
        assert response.status_code == 200, response.text
        board: dict[str, Any] = response.json()
        return board

    production = home_board("prod2", "production")
    assert [s["code"] for s in production["states"]] == ["register", "start", "produce"]
    assert [(i["state"], i["can_act"]) for i in production["items"]] == [("start", True)]
    # 입고·출하 담당: 출하 대기만. 생산 시작 전인 건은 보이지 않는다
    logistics = home_board("logi2", "logistics")
    assert [s["code"] for s in logistics["states"]] == ["ship"] and logistics["items"] == []
    # 견적 담당: 수주 단위 회사에서는 처리할 것 표가 없다(견적 묶음이 자기 일이다)
    estimator = home_board("est2", "estimator")
    assert estimator["states"] == [] and estimator["items"] == []
    # 조회: 모두 보되 단추는 없다
    viewer = home_board("view2", "viewer")
    assert [(i["state"], i["can_act"]) for i in viewer["items"]] == [("start", False)]
    # 메뉴 화면(scope 없음)에서는 모든 단계를 보지만 권한 없는 단추는 여전히 없다
    logi = role_client(make_client, test_engine, "logi3", "logistics")
    (item,) = logi.get("/flow/board").json()["items"]
    assert item["state"] == "start" and item["can_act"] is False


def test_board_scope_rejects_unknown_value(make_client: MakeClient, test_engine: Engine) -> None:
    """실패 경로: scope에 모르는 값을 주면 422."""
    admin = admin_client(make_client, test_engine)
    assert admin.get("/flow/board", params={"scope": "mine"}).status_code == 422


def test_home_estimate_rows_with_same_time_come_newest_id_first(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """시각이 같은 견적은 id가 큰 것부터 나온다 — 순서가 매번 같다 (QTE-03, PRC-01)."""
    admin = admin_client(make_client, test_engine)
    _customer(test_engine)
    drafts = [_create(admin)["id"] for _ in range(3)]
    finals = [_confirmed(admin, "1000", "가상 거래처")["id"]]
    for price in ("2000", "3000"):
        # 두 번째부터는 운송비가 앞 견적에서 채워져 있어 "0원 확인"이 필요 없다
        made = _create(admin)
        url = f"/qte/estimates/{made['id']}"
        head = {"customer_name": "가상 거래처", "validity": "견적일로부터 30일"}
        assert admin.patch(url, json=head, headers=CSRF).status_code == 200
        cell = _cell(made, "item:1", "unit_price")
        assert _edit(admin, made, cell, value=price).status_code == 200
        assert admin.post(f"{url}/accept-estimated", headers=CSRF).status_code == 200
        done = admin.post(f"{url}/confirm", headers=CSRF)
        assert done.status_code == 200, done.text
        finals.append(done.json()["id"])
    # 가운데 것부터 고쳐서 표에 놓인 순서가 id 순서와 달라지게 한다
    for estimate_id in (drafts[1], drafts[0], drafts[2], finals[1], finals[0], finals[2]):
        execute(
            test_engine,
            "UPDATE estimates SET updated_at = '2026-01-01T00:00:00+00',"
            " confirmed_at = CASE WHEN confirmed_at IS NULL THEN NULL"
            " ELSE '2026-01-01T00:00:00+00'::timestamptz END WHERE id = :id",
            id=estimate_id,
        )

    def links(ids: list[int]) -> list[str]:
        return [f"/qte-03?estimate={i}" for i in sorted(ids, reverse=True)]

    estimator = role_client(make_client, test_engine, "est1", "estimator")
    seen = _sections(estimator)
    assert [r["link"] for r in seen["estimate_open"]["rows"]] == links(drafts)
    assert [r["link"] for r in seen["estimate_done"]["rows"]] == links(finals)
    production = role_client(make_client, test_engine, "prod1", "production")
    todo = _sections(production)["work_todo"]["rows"]
    assert [r["key"] for r in todo] == [str(i) for i in sorted(finals, reverse=True)]
