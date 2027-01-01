"""견적 작성 공통 틀 테스트 (QTE-03). 테스트 전용 회사의 견적 도구로 돈다. 값은 모두 가상 값이다.

- 정상 경로: 자료가 0건이면 없음(빨강)·합계는 0으로 계산, 사람이 고치면 알림이 사라지고 합계가 바뀜,
  "0이 맞음" 확인, 추정 한꺼번에 확인, 확정, 확정한 값이 다음 추천의 자료(근거 건수·범위), 새 판,
  줄 더하기·빼기, 확인 필요 사항·견적서 엑셀.
- 실패 경로: 확정 조건을 채우지 않으면 409, 확정한 판은 못 고침(409), 금액 권한 없는 역할 403,
  견적 도구가 없는 회사 404, 음수·없는 선택지 422, 기간 밖 견적은 추천에 쓰지 않음.
"""

import io
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import Engine, text

from app.config import get_settings
from app.estimate import Cells, Computed, count_states, kit_for, summary_text, won
from app.estimate_recommend import Observation, median, recommend
from tests.helpers import CSRF, audit_holds_number, audit_rows, execute
from tests.order_helpers import admin_client, role_client

MakeClient = Callable[[], TestClient]
D = Decimal


def _obs(value: str, day: int, feature: str | None = None) -> Observation:
    return Observation(
        D(value), date(2026, 1, day), f"가상-{day}", None if feature is None else D(feature)
    )


def test_qte03_recommend_none_without_history() -> None:
    """QTE-03: 지난 자료가 0건이면 추천하지 않는다(호출한 쪽이 없음으로 둔다)."""
    assert recommend([], "median") is None


def test_qte03_recommend_methods_and_basis() -> None:
    """QTE-03: 방법별 추천값과 근거(건수, 범위, 최근 견적번호, 건수가 적으면 weak)."""
    rows = [_obs("100", 1, "10"), _obs("300", 2, "20"), _obs("200", 3, "30"), _obs("400", 4, "40")]
    assert median([o.value for o in rows]) == D(250)
    latest = recommend(rows, "latest")
    assert latest is not None and latest.value == D(400) and latest.method == "latest"
    middle = recommend(rows, "median")
    assert middle is not None and (middle.value, middle.count) == (D(250), 4)
    assert (middle.minimum, middle.maximum, middle.weak) == (D(100), D(400), False)
    assert middle.sources[0] == "가상-4"
    near = recommend(rows, "nearest", feature=D(12))
    # 크기 12에 가까운 세 건(10, 20, 30)의 가운데 값
    assert near is not None and near.value == D(200) and near.method == "nearest"
    few = recommend(rows[:2], "median", min_count=3)
    assert few is not None and few.weak is True
    assert "근거 건수가 적습니다" in few.reason()


def test_qte03_recommend_linear_and_fallback() -> None:
    """QTE-03: 직선 추정은 크기 값이 다른 건이 3건 이상일 때만 쓴다(아니면 가운데 값)."""
    line = [_obs("100", 1, "10"), _obs("200", 2, "20"), _obs("300", 3, "30")]
    fitted = recommend(line, "linear", feature=D(25))
    assert fitted is not None and (fitted.value, fitted.method) == (D(250), "linear")
    fallback = recommend(line[:2], "linear", feature=D(25))
    assert fallback is not None and (fallback.value, fallback.method) == (D(150), "median")
    no_feature = recommend(line, "nearest")
    assert no_feature is not None and no_feature.method == "median"


def test_qte03_counts_and_rounding() -> None:
    """QTE-03: 건수 문구와 원 단위 반올림(5 이상 올림)."""
    counts = count_states([("sure", False), ("estimated", False), ("estimated", True)])
    assert (counts.estimated, counts.missing, counts.open_estimated) == (2, 0, 1)
    # 화면의 추정은 아직 확인하지 않은 것만 센다
    assert summary_text(counts) == "추정 1건, 없음 0건 포함"
    assert (won(D("0.5")), won(D("1.5")), won(D("2.4"))) == (D(1), D(2), D(2))


def _create(client: TestClient, quantity: int = 2, **more: Any) -> dict[str, Any]:
    # 같은 자료로 여러 번 만드는 테스트가 많다: 이미 있어도 새로 만든다고 밝힌다
    body = {"source_type": "sample", "source_id": quantity, "again": True, **more}
    response = client.post("/qte/estimates", json=body, headers=CSRF)
    assert response.status_code == 201, response.text
    made: dict[str, Any] = response.json()
    return made


def test_qte03_asks_before_second_estimate_of_same_source(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 같은 자료의 견적이 있으면 그 번호를 알리고 만들지 않는다.

    다른 자료이거나, 사람이 새로 만들기를 고르면 만든다.
    """
    client = admin_client(make_client, test_engine)
    body = {"source_type": "sample", "source_id": 2}
    made = client.post("/qte/estimates", json=body, headers=CSRF)
    assert made.status_code == 201, made.text
    first = made.json()

    asked = client.post("/qte/estimates", json=body, headers=CSRF)
    assert asked.status_code == 409
    assert asked.json()["code"] == "already_exists"
    assert asked.json()["existing"] == {"id": first["id"], "label": first["estimate_no"]}
    assert "작성 중인" in asked.json()["detail"]
    assert len(client.get("/qte/estimates").json()["items"]) == 1

    assert (
        client.post("/qte/estimates", json={**body, "source_id": 3}, headers=CSRF).status_code
        == 201
    )
    again = client.post("/qte/estimates", json={**body, "again": True}, headers=CSRF)
    assert again.status_code == 201 and again.json()["id"] != first["id"]


def _cell(estimate: dict[str, Any], line_key: str, name: str) -> dict[str, Any]:
    for section in estimate["sections"]:
        for line in section["lines"]:
            if line["line_key"] == line_key:
                for cell in line["cells"]:
                    if cell["field"] == name:
                        found: dict[str, Any] = cell
                        return found
    raise AssertionError(f"칸 없음: {line_key} {name}")


def _edit(client: TestClient, estimate: dict[str, Any], cell: dict[str, Any], **body: Any) -> Any:
    return client.patch(
        f"/qte/estimates/{estimate['id']}/values/{cell['id']}", json=body, headers=CSRF
    )


def _confirmed(client: TestClient, price: str, quantity: int = 2, **more: Any) -> dict[str, Any]:
    """단가를 넣고 운반은 0이 맞음으로 확인한 뒤 확정한 견적."""
    made = _create(client, quantity, **more)
    assert _edit(client, made, _cell(made, "item:1", "unit_price"), value=price).status_code == 200
    fee = _cell(client.get(f"/qte/estimates/{made['id']}").json(), "transport", "fee")
    if fee["state"] == "missing":
        zero = client.post(f"/qte/estimates/{made['id']}/values/{fee['id']}/zero-ok", headers=CSRF)
        assert zero.status_code == 200, zero.text
    client.post(f"/qte/estimates/{made['id']}/accept-estimated", headers=CSRF)
    _fill_head(client, made["id"])
    done = client.post(f"/qte/estimates/{made['id']}/confirm", headers=CSRF)
    assert done.status_code == 200, done.text
    result: dict[str, Any] = done.json()
    return result


def _fill_head(client: TestClient, estimate_id: int) -> None:
    """확정에 필요한 머리 칸(받는 곳, 유효기간)이 비어 있으면 채운다."""
    url = f"/qte/estimates/{estimate_id}"
    now = client.get(url).json()
    body = {
        name: text
        for name, text in (("customer_name", "가상 거래처"), ("validity", "견적일로부터 30일"))
        if not now[name]
    }
    if body:
        assert client.patch(url, json=body, headers=CSRF).status_code == 200


def test_qte03_missing_values_still_total(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 지난 자료가 없으면 없음(빨강)이고, 그래도 합계를 낸다(없는 값은 0)."""
    client = admin_client(make_client, test_engine)
    made = _create(client)
    assert made["status"] == "draft" and made["estimate_no"].startswith("ES-")
    price = _cell(made, "item:1", "unit_price")
    assert (price["state"], price["origin"], price["value"]) == ("missing", "none", None)
    assert _cell(made, "item:1", "quantity")["state"] == "sure"
    assert _cell(made, "rule", "rounding")["state"] == "estimated"
    assert D(made["total_amount"]) == 0
    # 없음 = 값 2건(단가, 운송비) + 비어 있는 필수 머리 칸 2건(받는 곳, 유효기간).
    # 목록·견적서 머리·첫 화면이 모두 이 숫자를 쓴다
    assert (made["estimated_count"], made["missing_count"]) == (1, 4)
    assert len(made["head_missing"]) == 2
    assert made["summary_text"] == "추정 1건, 없음 4건 포함"
    (listed,) = client.get("/qte/estimates").json()["items"]
    assert (listed["missing_count"], listed["summary_text"]) == (4, made["summary_text"])
    # 머리 칸을 채우면 그만큼 줄어든다(값의 없음 2건만 남는다)
    head = {"customer_name": "가상 거래처", "validity": "견적일로부터 30일"}
    filled = client.patch(f"/qte/estimates/{made['id']}", json=head, headers=CSRF)
    assert filled.status_code == 200 and filled.json()["missing_count"] == 2
    assert client.get("/qte/estimates").json()["items"][0]["missing_count"] == 2
    assert [item["no"] for item in made["checklist"]] == [1, 2, 3]
    assert made["checklist"][0]["what"] == "시험 품목 · 시험품 · 단가"
    # 확정을 막는 것: 비어 있는 머리 칸(받는 곳·유효기간), 없음, 확인하지 않은 추정
    assert len(made["blockers"]) == 3


def test_qte03_edit_clears_alert_and_recalculates(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 고치면 사람이 넣음(확실)이 되고 알림이 사라지며 합계가 바로 바뀐다. 기록이 남는다."""
    client = admin_client(make_client, test_engine)
    made = _create(client)
    edited = _edit(client, made, _cell(made, "item:1", "unit_price"), value="7654321.4")
    assert edited.status_code == 200, edited.text
    body = edited.json()
    price = _cell(body, "item:1", "unit_price")
    # 금액은 원 단위 정수
    assert (price["state"], price["origin"], D(price["value"])) == ("sure", "human", D(7654321))
    # 없음: 값 1건(운송비) + 비어 있는 필수 머리 칸 2건
    assert D(body["total_amount"]) == 15308642 and body["missing_count"] == 3
    assert [item["field"] for item in body["checklist"]] == ["fee", "rounding"]
    edits = client.get(f"/qte/estimates/{made['id']}/edits").json()["items"]
    assert (edits[0]["action"], edits[0]["old_state"], D(edits[0]["new_value"])) == (
        "edit",
        "missing",
        D(7654321),
    )
    assert edits[0]["old_value"] is None and edits[0]["user_name"]
    # 감사 로그에는 금액이 없다
    assert audit_rows(test_engine, "estimate.value_edited")
    assert not audit_holds_number(test_engine, "7654321")


def test_qte03_confirm_conditions(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 없음은 하나씩(값 또는 0이 맞음), 추정은 한꺼번에 확인해야 확정된다."""
    client = admin_client(make_client, test_engine)
    made = _create(client)
    url = f"/qte/estimates/{made['id']}"
    blocked = client.post(f"{url}/confirm", headers=CSRF)
    assert blocked.status_code == 409 and "0이 맞음" in blocked.json()["detail"]
    assert _edit(client, made, _cell(made, "item:1", "unit_price"), value="1500").status_code == 200
    fee = _cell(made, "transport", "fee")
    zero = client.post(f"{url}/values/{fee['id']}/zero-ok", headers=CSRF)
    assert zero.status_code == 200
    assert _cell(zero.json(), "transport", "fee")["state"] == "sure"
    again = client.post(f"{url}/values/{fee['id']}/zero-ok", headers=CSRF)
    assert again.status_code == 409  # 이미 없음이 아니다
    still = client.post(f"{url}/confirm", headers=CSRF)
    assert still.status_code == 409 and "추천값 그대로 씀" in still.json()["detail"]
    accepted = client.post(f"{url}/accept-estimated", headers=CSRF).json()
    # 확인하면 화면의 추정은 줄고(0), 처음에 추정이었던 칸 수(1)와 값의 상태는 그대로 남는다
    assert (accepted["estimated_count"], accepted["open_estimated_count"]) == (1, 0)
    assert accepted["summary_text"].startswith("추정 0건")
    rounding = _cell(accepted, "rule", "rounding")
    assert (rounding["state"], rounding["accepted"]) == ("estimated", True)
    (listed,) = client.get("/qte/estimates").json()["items"]
    assert (listed["estimated_count"], listed["open_estimated_count"]) == (1, 0)
    # 첫 화면과 목록 위 요약도 같은 숫자다
    home = {s["key"]: s for s in client.get("/flow/home").json()["sections"]}
    assert home["estimate_open"]["rows"][0]["detail"] == "없음 2 · 추정 0"
    assert client.get("/qte/estimates", params={"focus": "estimated"}).json()["items"] == []
    # 비어 있는 필수 머리 칸도 "없음"이다(요약의 "없음이 있는 견적"에 들어간다)
    assert len(client.get("/qte/estimates", params={"focus": "missing"}).json()["items"]) == 1
    # 받는 곳과 유효기간이 비어 있으면 확정되지 않고, 확인 목록에 "없음"으로 나온다
    assert [h["key"] for h in accepted["head_missing"]] == ["customer_name", "validity"]
    (blocker,) = accepted["blockers"]
    assert "받는 곳, 유효기간" in blocker
    no_head = client.post(f"{url}/confirm", headers=CSRF)
    assert no_head.status_code == 409 and "받는 곳" in no_head.json()["detail"]
    half = client.patch(url, json={"customer_name": "가상 거래처"}, headers=CSRF).json()
    assert [h["label"] for h in half["head_missing"]] == ["유효기간"]
    assert client.post(f"{url}/confirm", headers=CSRF).status_code == 409
    filled = client.patch(url, json={"validity": "견적일로부터 30일"}, headers=CSRF).json()
    assert filled["head_missing"] == [] and filled["blockers"] == []
    done = client.post(f"{url}/confirm", headers=CSRF)
    assert done.status_code == 200, done.text
    body = done.json()
    assert (body["status"], body["is_final"]) == ("confirmed", True)
    assert D(body["total_amount"]) == 3000
    locked = _edit(client, made, _cell(made, "item:1", "unit_price"), value="1")
    assert locked.status_code == 409


def test_qte03_confirmed_values_feed_next_recommendation(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 확정한 견적의 값만 다음 추천의 자료가 된다. 근거(방법, 건수, 범위)가 함께 온다."""
    client = admin_client(make_client, test_engine)
    first = _confirmed(client, "1000")
    draft_only = _create(client)
    assert _edit(client, draft_only, _cell(draft_only, "item:1", "unit_price"), value="9999").json()
    made = _create(client, 3)
    price = _cell(made, "item:1", "unit_price")
    assert (price["state"], price["origin"], D(price["value"])) == (
        "estimated",
        "recommended",
        D(1000),
    )
    basis = price["basis"]
    assert (basis["method"], basis["count"], basis["weak"]) == ("median", 1, True)
    assert basis["sources"] == [first["estimate_no"]] and (basis["min"], basis["max"]) == (
        "1000",
        "1000",
    )
    assert "근거 건수가 적습니다" in price["reason"]
    # 운반은 확정한 0원이 가장 최근 값으로 추천된다
    assert _cell(made, "transport", "fee")["state"] == "estimated"
    # 값의 없음은 0건이고, 새 견적이라 필수 머리 칸 2건(받는 곳, 유효기간)만 비어 있다
    assert D(made["total_amount"]) == 3000 and made["missing_count"] == 2
    assert not any(item["state"] == "missing" for item in made["checklist"])
    _confirmed(client, "2000")
    _confirmed(client, "4000")
    later = _cell(_create(client), "item:1", "unit_price")
    assert (D(later["value"]), later["basis"]["count"], later["basis"]["weak"]) == (
        D(2000),
        3,
        False,
    )


def test_qte03_old_estimates_not_used(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 설정한 기간(기본 2년)보다 오래된 견적은 추천에 쓰지 않는다."""
    client = admin_client(make_client, test_engine)
    old = _confirmed(client, "1000")
    execute(
        test_engine,
        "UPDATE estimates SET quote_date = CURRENT_DATE - 800 WHERE id = :id",
        id=old["id"],
    )
    assert _cell(_create(client), "item:1", "unit_price")["state"] == "missing"


def test_qte03_revise_and_final(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 확정한 견적에서 새 판을 만들고, 새 판을 확정하면 그 판이 최종이 된다."""
    client = admin_client(make_client, test_engine)
    first = _confirmed(client, "1000")
    not_yet = client.post(f"/qte/estimates/{_create(client)['id']}/revise", headers=CSRF)
    assert not_yet.status_code == 409
    revised = client.post(f"/qte/estimates/{first['id']}/revise", headers=CSRF)
    assert revised.status_code == 201, revised.text
    second = revised.json()
    assert (second["estimate_no"], second["revision"], second["status"]) == (
        first["estimate_no"],
        2,
        "draft",
    )
    # 고치는 중인 판이 있으면 또 만들지 않고 그 판을 알려 준다
    twice = client.post(f"/qte/estimates/{first['id']}/revise", headers=CSRF)
    assert twice.status_code == 409 and twice.json()["existing"]["id"] == second["id"]
    assert _edit(client, second, _cell(second, "item:1", "quantity"), value="5").status_code == 200
    client.post(f"/qte/estimates/{second['id']}/accept-estimated", headers=CSRF)
    done = client.post(f"/qte/estimates/{second['id']}/confirm", headers=CSRF).json()
    assert done["is_final"] is True and D(done["total_amount"]) == 5000
    assert client.get(f"/qte/estimates/{first['id']}").json()["is_final"] is False
    listed = client.get("/qte/estimates", params={"status": "confirmed"}).json()["items"]
    assert {row["revision"] for row in listed} == {1, 2}


def test_qte03_lines_add_remove_and_choice(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 줄 더하기·빼기(더할 수 있는 묶음만), 선택 칸, 끝자리 규칙이 합계에 반영된다."""
    client = admin_client(make_client, test_engine)
    made = _create(client)
    url = f"/qte/estimates/{made['id']}"
    added = client.post(f"{url}/lines", json={"section": "items"}, headers=CSRF)
    assert added.status_code == 201, added.text
    body = added.json()
    assert _cell(body, "item:new1", "quantity")["state"] == "missing"
    assert client.post(f"{url}/lines", json={"section": "rule"}, headers=CSRF).status_code == 422
    for name, value in (("quantity", "3"), ("unit_price", "1234")):
        assert _edit(client, body, _cell(body, "item:new1", name), value=value).status_code == 200
    rounding = _cell(body, "rule", "rounding")
    assert _edit(client, body, rounding, text_value="없는 값").status_code == 422
    floored = _edit(client, body, rounding, text_value="floor_1000").json()
    assert D(floored["total_amount"]) == 3000  # 3,702 → 천 원 아래 버림
    fixed = client.post(f"{url}/lines/remove", json={"line_key": "rule"}, headers=CSRF)
    assert fixed.status_code == 422
    removed = client.post(f"{url}/lines/remove", json={"line_key": "item:new1"}, headers=CSRF)
    assert removed.status_code == 200 and D(removed.json()["total_amount"]) == 0
    actions = [e["action"] for e in client.get(f"{url}/edits").json()["items"]]
    assert actions[0] == "remove_line" and "add_line" in actions


def _sheet_rows(content: bytes) -> list[tuple[Any, ...]]:
    sheet = load_workbook(io.BytesIO(content)).active
    assert sheet is not None
    return list(sheet.iter_rows(values_only=True))


def test_qte03_downloads(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 확인 필요 사항과 견적서를 엑셀로 내려받는다(번호, 상태, 합계 옆 문구)."""
    client = admin_client(make_client, test_engine)
    made = _create(client)
    _edit(client, made, _cell(made, "item:1", "unit_price"), value="1000")
    checklist = client.get(f"/qte/estimates/{made['id']}/checklist.xlsx")
    assert checklist.status_code == 200
    rows = _sheet_rows(checklist.content)
    assert rows[1][:3] == ("번호", "무엇이", "상태")
    assert [(r[0], r[2]) for r in rows[2:]] == [(1, "없음"), (2, "추정")]
    document = client.get(f"/qte/estimates/{made['id']}/document.xlsx")
    assert document.status_code == 200
    cells = [value for row in _sheet_rows(document.content) for value in row if value is not None]
    assert "시험 견적서" in cells and "합계" in cells and 2000 in cells
    # 없음 3건 = 값 1건(운송비) + 비어 있는 필수 머리 칸 2건. 화면과 같은 숫자다
    assert "추정 1건, 없음 3건 포함" in cells


def test_qte03_failures(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QTE-03: 금액 권한 없는 역할 403, 없는 출처·음수 422, 없는 견적·견적 도구 없는 회사 404."""
    client = admin_client(make_client, test_engine)
    made = _create(client)
    price = _cell(made, "item:1", "unit_price")
    assert _edit(client, made, price, value="-1").status_code == 422
    assert _edit(client, made, price).status_code == 422
    bad_source = client.post(
        "/qte/estimates", json={"source_type": "없는 종류", "source_id": 1}, headers=CSRF
    )
    assert bad_source.status_code == 422
    no_source = client.post(
        "/qte/estimates", json={"source_type": "sample", "source_id": 0}, headers=CSRF
    )
    assert no_source.status_code == 422
    assert client.get("/qte/estimates/999999").status_code == 404
    assert client.get("/qte/estimate-sources", params={"source_type": "sample"}).status_code == 200
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.get("/qte/estimates").status_code == 403
    assert viewer.get(f"/qte/estimates/{made['id']}").status_code == 403
    logistics = role_client(make_client, test_engine, "logi1", "logistics")
    assert logistics.get("/qte/estimate-kit").status_code == 403
    monkeypatch.setattr("app.estimate_api.kit_for", lambda settings: None)
    assert client.get("/qte/estimate-kit").status_code == 404
    assert client.get(f"/qte/estimates/{made['id']}").status_code == 404


def _bulk(client: TestClient, estimate: dict[str, Any], **body: Any) -> Any:
    return client.post(f"/qte/estimates/{estimate['id']}/values/bulk", json=body, headers=CSRF)


def test_qte03_groups_bulk_and_zero_ok(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 확인 항목은 묶음으로 오고, 묶음 단위로 값을 넣거나 확인한다.

    "0이 맞음"으로 확인한 줄은 "해당 없음(확인함)"이고 견적서 엑셀에서 빠진다(기록에는 남는다).
    """
    client = admin_client(make_client, test_engine)
    made = _create(client)
    groups = made["groups"]
    assert [(g["no"], g["state"], g["count"]) for g in groups] == [
        (1, "missing", 1),
        (2, "missing", 1),
        (3, "estimated", 1),
    ]
    price, fee, rule = groups
    assert price["what"] == "시험 품목 · 시험품 · 단가" and price["editable"] is True
    assert price["value_ids"] == [_cell(made, "item:1", "unit_price")["id"]]
    # 묶음에 값을 한 번에 넣는다
    filled = _bulk(client, made, value_ids=price["value_ids"], value="1000")
    assert filled.status_code == 200, filled.text
    cell = _cell(filled.json(), "item:1", "unit_price")
    assert (cell["state"], cell["origin"], D(cell["value"])) == ("sure", "human", D(1000))
    # 없음 묶음을 "0이 맞음"으로 확인한다
    zero = _bulk(client, made, value_ids=fee["value_ids"], zero_ok=True)
    assert zero.status_code == 200, zero.text
    cell = _cell(zero.json(), "transport", "fee")
    assert (cell["state"], cell["origin"], D(cell["value"])) == ("sure", "zero_ok", D(0))
    # 값의 없음은 다 풀렸고 비어 있는 필수 머리 칸 2건만 남는다
    assert zero.json()["missing_count"] == 2
    assert not any(item["state"] == "missing" for item in zero.json()["checklist"])
    # 추정 묶음 하나만 확인한다
    url = f"/qte/estimates/{made['id']}"
    accepted = client.post(
        f"{url}/accept-estimated", json={"value_ids": rule["value_ids"]}, headers=CSRF
    )
    assert accepted.status_code == 200, accepted.text
    assert [g["accepted"] for g in accepted.json()["groups"]] == [True]
    # 값은 다 확인했다. 남은 것은 비어 있는 머리 칸뿐이다
    assert accepted.json()["blockers"] == [
        "받는 곳, 유효기간 칸이 비어 있습니다. 적어야 확정됩니다."
    ]
    # 고친 기록은 무엇을 어떻게 고쳤는지 글로 온다
    edit_rows = client.get(f"{url}/edits").json()["items"]
    assert all(row["count"] == 1 for row in edit_rows)
    texts = [row["text"] for row in edit_rows]
    assert any(t.endswith("단가: 없음 → 1,000 원") for t in texts), texts
    assert any(t.endswith(": 없음 → 해당 없음") for t in texts), texts
    # 견적서 엑셀에는 "해당 없음" 줄이 없다
    before = [v for r in _sheet_rows(client.get(f"{url}/document.xlsx").content) for v in r if v]
    other = _create(client)
    other_url = f"/qte/estimates/{other['id']}/document.xlsx"
    full = [v for r in _sheet_rows(client.get(other_url).content) for v in r if v]
    # 운반이 없음 그대로면 묶음 제목 · 줄 · 합계 표에 나오고, 확인한 견적에는 합계 표에만 남는다
    assert (full.count("시험 운반"), before.count("시험 운반")) == (3, 1)
    assert audit_rows(test_engine, "estimate.values_edited")


def test_qte03_bulk_edit_is_one_line_in_the_record(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 한꺼번에 넣은 값은 고친 기록에 한 줄로 온다("… 수량 2줄: 없음 → 3 개")."""
    client = admin_client(make_client, test_engine)
    made = _create(client)
    url = f"/qte/estimates/{made['id']}"
    for _ in range(2):
        added = client.post(f"{url}/lines", json={"section": "items"}, headers=CSRF)
        assert added.status_code == 201 or added.status_code == 200, added.text
    now = client.get(url).json()
    ids = [_cell(now, key, "quantity")["id"] for key in ("item:new1", "item:new2")]
    assert _bulk(client, made, value_ids=ids, value="3").status_code == 200
    rows = client.get(f"{url}/edits").json()["items"]
    (many,) = [row for row in rows if row["count"] > 1]
    assert many["count"] == 2 and many["action"] == "edit"
    assert many["text"] == "시험 품목 수량 2줄: 없음 → 3 개"
    # 한 줄씩 고친 것은 그대로 한 줄씩이다
    one = _cell(now, "item:new1", "unit_price")
    assert _edit(client, now, one, value="500").status_code == 200
    rows = client.get(f"{url}/edits").json()["items"]
    assert [row["count"] for row in rows if row["field"] == "unit_price"] == [1]


def test_qte03_bulk_failures(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 묶음 값 넣기의 실패 경로 — 값 없음·음수 422, 없음이 아닌 칸의 0 확인 409,
    다른 견적의 칸 404, 확정한 견적 409. 하나라도 틀리면 아무 칸도 바뀌지 않는다."""
    client = admin_client(make_client, test_engine)
    made = _create(client)
    other = _create(client)
    price = _cell(made, "item:1", "unit_price")
    quantity = _cell(made, "item:1", "quantity")
    assert _bulk(client, made, value_ids=[]).status_code == 422
    assert _bulk(client, made, value_ids=[price["id"]]).status_code == 422
    assert _bulk(client, made, value_ids=[price["id"]], value="-5").status_code == 422
    foreign = _cell(other, "item:1", "unit_price")["id"]
    assert _bulk(client, made, value_ids=[price["id"], foreign], value="5").status_code == 404
    not_missing = _bulk(client, made, value_ids=[price["id"], quantity["id"]], zero_ok=True)
    assert not_missing.status_code == 409
    again = client.get(f"/qte/estimates/{made['id']}").json()
    assert _cell(again, "item:1", "unit_price")["state"] == "missing"
    done = _confirmed(client, "1000")
    locked = _cell(done, "item:1", "unit_price")["id"]
    assert _bulk(client, done, value_ids=[locked], value="5").status_code == 409


def test_qte03_head_fields(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 견적서 머리 칸을 고친다. 견적 번호가 겹치면 409, 확정한 판은 409."""
    client = admin_client(make_client, test_engine)
    kit = client.get("/qte/estimate-kit").json()
    assert [f["key"] for f in kit["head"]] == [
        "customer_name",
        "title",
        "quote_date",
        "validity",
        "delivery",
        "delivery_place",
        "estimate_no",
    ]
    made = _create(client)
    other = _create(client)
    url = f"/qte/estimates/{made['id']}"
    body = {
        "customer_name": " 가상 거래처 ",
        "title": "가상 건명",
        "quote_date": "2026-05-06",
        "validity": "견적일부터 30일",
        "delivery": "협의",
        "delivery_place": "가상 현장 도착도",
        "estimate_no": "가상-0001",
    }
    edited = client.patch(url, json=body, headers=CSRF)
    assert edited.status_code == 200, edited.text
    out = edited.json()
    assert {name: out[name] for name in body} == {**body, "customer_name": "가상 거래처"}
    # 받는 곳으로 고를 이름은 거래처 기준정보에서 온다(여기서는 거래처가 없다)
    assert client.get("/qte/estimate-customers").json() == {"items": []}
    # 빈 글자는 그 칸을 비운다. 보내지 않은 칸은 그대로다
    cleared = client.patch(url, json={"delivery": ""}, headers=CSRF).json()
    assert cleared["delivery"] is None and cleared["validity"] == "견적일부터 30일"
    # 견적서 엑셀에 머리 칸이 들어간다
    cells = [v for r in _sheet_rows(client.get(f"{url}/document.xlsx").content) for v in r if v]
    assert "가상 현장 도착도" in cells and "가상-0001 (판 1, 작성 중)" in cells
    assert audit_rows(test_engine, "estimate.head_edited")
    # 실패 경로
    taken = client.patch(
        f"/qte/estimates/{other['id']}", json={"estimate_no": "가상-0001"}, headers=CSRF
    )
    assert taken.status_code == 409
    assert client.patch(url, json={"title": ""}, headers=CSRF).status_code == 422
    assert client.patch(url, json={"quote_date": "날짜 아님"}, headers=CSRF).status_code == 422
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.patch(url, json={"title": "x"}, headers=CSRF).status_code == 403
    done = _confirmed(client, "1000")
    locked = client.patch(f"/qte/estimates/{done['id']}", json={"title": "x"}, headers=CSRF)
    assert locked.status_code == 409


def _amounts(estimate: dict[str, Any]) -> dict[str, Any]:
    """화면에 보이는 금액 전부: 합계, 합계 표, 줄 금액."""
    return {
        "total": D(estimate["total_amount"]),
        "summary": [(row["key"], D(row["amount"])) for row in estimate["summary"]],
        "lines": {
            line["line_key"]: None if line["amount"] is None else D(line["amount"])
            for section in estimate["sections"]
            for line in section["lines"]
        },
    }


def test_qte03_confirmed_amounts_stay_when_rule_changes(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QTE-03: 확정한 견적은 다시 열어도, 엑셀로 받아도 확정할 때의 금액 그대로다.

    계산 규칙이 나중에 바뀌어도(여기서는 줄 금액을 세 배로 내는 규칙으로 바꾼다) 확정한 견적의
    합계·합계 표·줄 금액은 바뀌지 않는다. 화면의 인쇄는 다시 연 화면(같은 응답)을 그대로 찍는다.
    """
    client = admin_client(make_client, test_engine)
    done = _confirmed(client, "1000")
    url = f"/qte/estimates/{done['id']}"
    at_confirm = _amounts(done)
    assert at_confirm["total"] == 2000 and at_confirm["lines"]["item:1"] == 2000
    sheet_at_confirm = _sheet_rows(client.get(f"{url}/document.xlsx").content)

    # 계산 규칙을 바꾼다: 모든 금액이 세 배가 되는 규칙
    kit = kit_for(get_settings())
    assert kit is not None
    old_compute = kit.compute

    def tripled(cells: Cells) -> Computed:
        before = old_compute(cells)
        return Computed(
            amounts={key: amount * 3 for key, amount in before.amounts.items()},
            summary=tuple(replace(row, amount=row.amount * 3) for row in before.summary),
            total=before.total * 3,
        )

    changed = replace(kit, compute=tripled)
    monkeypatch.setattr("app.estimate_api.kit_for", lambda settings: changed)

    # 다시 열기(상세), 목록, 엑셀: 확정할 때의 금액 그대로
    assert _amounts(client.get(url).json()) == at_confirm
    listed = next(e for e in client.get("/qte/estimates").json()["items"] if e["id"] == done["id"])
    assert D(listed["total_amount"]) == 2000
    assert _sheet_rows(client.get(f"{url}/document.xlsx").content) == sheet_at_confirm
    # 새 판(작성 중)은 지금 규칙으로 계산한다 — 규칙이 정말 바뀌었다는 뜻이기도 하다
    revised = client.post(f"{url}/revise", headers=CSRF)
    assert revised.status_code == 201, revised.text
    draft = client.get(f"/qte/estimates/{revised.json()['id']}").json()
    assert _amounts(draft)["lines"]["item:1"] == 6000
    # 새 판을 만든 뒤에도 확정한 판은 그대로다
    assert _amounts(client.get(url).json()) == at_confirm
    # 금액을 저장하기 전에 확정한 옛 견적(칸이 비어 있음)은 전처럼 계산해서 보여 준다
    clear = "UPDATE estimates SET confirmed_amounts = NULL WHERE id = :i"
    execute(test_engine, clear, i=done["id"])
    assert _amounts(client.get(url).json())["lines"]["item:1"] == 6000


def test_qte03_draft_total_is_same_everywhere_after_rule_change(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QTE-03: 작성 중인 견적은 계산 규칙이 바뀐 뒤에도 목록·상세·엑셀의 합계가 같다.

    합계를 견적 행에 저장해 두는데, 그 값은 마지막으로 고친 때의 규칙으로 낸 것이다. 규칙이
    바뀌면(여기서는 세 배) 목록은 옛 합계, 상세의 합계 표는 새 합계를 보여 주던 문제를 막는다.
    확정한 견적은 확정할 때의 합계 그대로다(읽는 것만으로 저장된 값이 바뀌지도 않는다).
    """
    client = admin_client(make_client, test_engine)
    done = _confirmed(client, "1000")
    made = _create(client)
    assert _edit(client, made, _cell(made, "item:1", "unit_price"), value="1000").status_code == 200
    url = f"/qte/estimates/{made['id']}"

    def listed(estimate_id: int) -> Decimal:
        items = client.get("/qte/estimates").json()["items"]
        return D(next(e for e in items if e["id"] == estimate_id)["total_amount"])

    def summary_total(estimate: dict[str, Any]) -> Decimal:
        return next(D(row["amount"]) for row in estimate["summary"] if row["key"] == "total")

    before = client.get(url).json()
    assert listed(made["id"]) == D(before["total_amount"]) == summary_total(before) == 2000

    kit = kit_for(get_settings())
    assert kit is not None
    old_compute = kit.compute

    def tripled(cells: Cells) -> Computed:
        computed = old_compute(cells)
        return Computed(
            amounts={key: amount * 3 for key, amount in computed.amounts.items()},
            summary=tuple(replace(row, amount=row.amount * 3) for row in computed.summary),
            total=computed.total * 3,
        )

    changed = replace(kit, compute=tripled)
    monkeypatch.setattr("app.estimate_api.kit_for", lambda settings: changed)

    # 아무것도 고치지 않았는데도 목록 합계 = 상세 합계 = 합계 표 = 엑셀의 합계(새 규칙)
    after = client.get(url).json()
    assert summary_total(after) == 6000
    assert D(after["total_amount"]) == 6000
    assert listed(made["id"]) == 6000
    sheet = _sheet_rows(client.get(f"{url}/document.xlsx").content)
    assert any(6000 in row for row in sheet)
    # 읽기만 했으므로 저장된 값은 그대로다(고칠 때 다시 저장된다)
    stored = "SELECT total_amount FROM estimates WHERE id = :i"
    with test_engine.connect() as connection:
        assert connection.execute(text(stored), {"i": made["id"]}).scalar_one() == 2000
    # 확정한 견적은 목록과 상세 모두 확정할 때의 합계 그대로다
    assert listed(done["id"]) == 2000
    assert D(client.get(f"/qte/estimates/{done['id']}").json()["total_amount"]) == 2000
