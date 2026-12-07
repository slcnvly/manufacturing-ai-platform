"""견적 작성 공통 틀 테스트 (QTE-03). 테스트 전용 회사의 견적 도구로 돈다. 값은 모두 가상 값이다.

- 정상 경로: 자료가 0건이면 없음(빨강)·합계는 0으로 계산, 사람이 고치면 알림이 사라지고 합계가 바뀜,
  "0이 맞음" 확인, 추정 한꺼번에 확인, 확정, 확정한 값이 다음 추천의 자료(근거 건수·범위), 새 판,
  줄 더하기·빼기, 확인 필요 사항·견적서 엑셀.
- 실패 경로: 확정 조건을 채우지 않으면 409, 확정한 판은 못 고침(409), 금액 권한 없는 역할 403,
  견적 도구가 없는 회사 404, 음수·없는 선택지 422, 기간 밖 견적은 추천에 쓰지 않음.
"""

import io
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import Engine

from app.estimate import count_states, summary_text, won
from app.estimate_recommend import Observation, median, recommend
from tests.helpers import CSRF, audit_rows, audit_text, execute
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
    assert summary_text(counts) == "추정 2건, 없음 0건 포함"
    assert (won(D("0.5")), won(D("1.5")), won(D("2.4"))) == (D(1), D(2), D(2))


def _create(client: TestClient, quantity: int = 2, **more: Any) -> dict[str, Any]:
    body = {"source_type": "sample", "source_id": quantity, **more}
    response = client.post("/qte/estimates", json=body, headers=CSRF)
    assert response.status_code == 201, response.text
    made: dict[str, Any] = response.json()
    return made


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
    done = client.post(f"/qte/estimates/{made['id']}/confirm", headers=CSRF)
    assert done.status_code == 200, done.text
    result: dict[str, Any] = done.json()
    return result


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
    assert (made["estimated_count"], made["missing_count"]) == (1, 2)
    assert made["summary_text"] == "추정 1건, 없음 2건 포함"
    assert [item["no"] for item in made["checklist"]] == [1, 2, 3]
    assert made["checklist"][0]["what"] == "시험 품목 · 시험품 · 단가"
    assert len(made["blockers"]) == 2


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
    assert D(body["total_amount"]) == 15308642 and body["missing_count"] == 1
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
    assert "7654321" not in audit_text(test_engine)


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
    # 추정은 그대로 추정으로 세고(합계 옆 문구), 확정을 막지 않는다
    assert accepted["estimated_count"] == 1 and accepted["blockers"] == []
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
    assert D(made["total_amount"]) == 3000 and made["missing_count"] == 0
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
    assert "추정 1건, 없음 1건 포함" in cells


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
