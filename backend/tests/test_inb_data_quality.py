"""입고 데이터관리 API 테스트 (INB-03). 데이터는 모두 synthetic(가상)이다."""

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app import permissions
from app.company import profile_for, term
from app.config import get_settings
from app.inb_data_quality import CHECKS, LOT_LIMIT, normalize_grade
from app.models import Inspection, MaterialUsage
from tests.helpers import CSRF, holds_number
from tests.order_helpers import admin_client, role_client
from tests.test_inb_receipts import body as lot_body
from tests.test_inb_receipts import supplier
from tests.trace_helpers import make_order, seed_generated

MakeClient = Callable[[], TestClient]
NOW = datetime.now(UTC)


def _lot(client: TestClient, supplier_id: int, **changes: Any) -> dict[str, Any]:
    response = client.post(
        "/inb/material-lots", json=lot_body(supplier_id, **changes), headers=CSRF
    )
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def _inspect(engine: Engine, lot_id: int, result: str, days_ago: int) -> None:
    with Session(engine) as db, db.begin():
        db.add(
            Inspection(
                inspection_type="incoming",
                material_lot_id=lot_id,
                result=result,
                inspected_at=NOW - timedelta(days=days_ago),
            )
        )


def _use(
    engine: Engine, lot_id: int, order_id: int, weight: str | None, used_on: date | None
) -> None:
    with Session(engine) as db, db.begin():
        db.add(
            MaterialUsage(
                material_lot_id=lot_id,
                production_order_id=order_id,
                used_weight_kg=None if weight is None else Decimal(weight),
                used_on=used_on,
            )
        )


def _check(body: dict[str, Any], code: str) -> dict[str, Any]:
    (found,) = [c for c in body["checks"] if c["code"] == code]
    return dict(found)


def test_inb03_empty_and_clean_lots(make_client: MakeClient, test_engine: Engine) -> None:
    """LOT이 없으면 모두 0. 검사에 합격하고 성적서가 있는 LOT은 어느 점검에도 걸리지 않는다."""
    client = admin_client(make_client, test_engine)
    empty = client.get("/inb/data-quality").json()
    assert empty["data_kind"] == "synthetic" and empty["lot_count"] == 0
    assert [c["code"] for c in empty["checks"]] == [code for code, *_ in CHECKS]
    assert all(c["count"] == 0 and c["lots"] == [] for c in empty["checks"])
    assert empty["grade_groups"] == [] and empty["clean_lot_count"] == 0

    sid = supplier(test_engine)
    lot = _lot(client, sid)
    _inspect(test_engine, lot["id"], "pass", 3)
    body = client.get("/inb/data-quality").json()
    assert body["lot_count"] == 1 and body["clean_lot_count"] == 1
    assert all(c["count"] == 0 for c in body["checks"])


def test_inb03_each_rule_flags_only_matching_lots(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """점검 규칙 6개가 해당하는 LOT만 잡는다 (INB-03)."""
    client = admin_client(make_client, test_engine)
    sid = supplier(test_engine)
    order_a = make_order(test_engine, "VSO-T-0001")
    order_b = make_order(test_engine, "VSO-T-0002")

    clean = _lot(client, sid, weight_kg="100")
    _inspect(test_engine, clean["id"], "pass", 5)
    bare = _lot(client, sid, weight_kg="200", mill_cert_no=...)  # 검사도 성적서도 없음
    failed_used = _lot(client, sid, weight_kg="300")
    _inspect(test_engine, failed_used["id"], "fail", 6)
    _use(test_engine, failed_used["id"], order_a, "10", date(2026, 11, 10))
    # 불합격 뒤 재검사 합격이면 "불합격 LOT 사용"이 아니다(가장 최근 결과로 본다)
    retested = _lot(client, sid, weight_kg="400")
    _inspect(test_engine, retested["id"], "fail", 9)
    _inspect(test_engine, retested["id"], "pass", 2)
    _use(test_engine, retested["id"], order_a, "10", date(2026, 11, 10))
    # 입고일(2026-11-02)보다 앞선 사용일, 사용 합계 500.5 > 입고 500
    odd = _lot(client, sid, weight_kg="500")
    _inspect(test_engine, odd["id"], "pass", 4)
    _use(test_engine, odd["id"], order_a, "300.5", date(2026, 11, 1))
    _use(test_engine, odd["id"], order_b, "200", date(2026, 11, 5))
    # 사용 중량이 비어 있으면 합계에 넣지 않는다(0으로 치지도, 초과로 보지도 않는다)
    unknown_weight = _lot(client, sid, weight_kg="600")
    _inspect(test_engine, unknown_weight["id"], "pass", 4)
    _use(test_engine, unknown_weight["id"], order_a, None, None)
    twin_1 = _lot(client, sid, weight_kg="700")
    twin_2 = _lot(client, sid, weight_kg="700")
    for twin in (twin_1, twin_2):
        _inspect(test_engine, twin["id"], "pass", 1)

    body = client.get("/inb/data-quality").json()
    assert body["lot_count"] == 8

    def lots(code: str) -> set[str]:
        return {x["lot_no"] for x in _check(body, code)["lots"]}

    assert lots("no_inspection") == {bare["lot_no"]}
    assert lots("no_mill_cert") == {bare["lot_no"]}
    assert lots("used_after_fail") == {failed_used["lot_no"]}
    assert lots("used_before_receipt") == {odd["lot_no"]}
    assert lots("over_used") == {odd["lot_no"]}
    assert lots("duplicate_suspect") == {twin_1["lot_no"], twin_2["lot_no"]}
    assert body["clean_lot_count"] == 3  # clean, retested, unknown_weight
    assert _check(body, "used_after_fail")["severity"] == "error"
    assert _check(body, "no_mill_cert")["severity"] == "warning"
    # 왜 걸렸는지 숫자·날짜로 알려 준다
    (over,) = _check(body, "over_used")["lots"]
    assert over["detail"] == "입고 500 kg, 사용 합계 500.5 kg"
    (early,) = _check(body, "used_before_receipt")["lots"]
    assert early["detail"] == "입고일 2026-11-02, 가장 이른 사용일 2026-11-01"
    # 만드는 일의 단위는 회사 프로필의 말이다(설명에 자리 표시가 그대로 남지 않는다)
    unit = term(profile_for(get_settings()), "production_order")
    used = _check(body, "used_after_fail")
    assert f"{unit} 1건" in used["lots"][0]["detail"]
    assert unit in used["description"] and "{" not in used["description"]
    # 단가·금액은 나가지 않는다
    assert "price" not in str(body) and not holds_number(body, "4200")


def test_inb03_grade_spelling_groups_and_list_limit(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """대소문자·빈칸·하이픈만 다른 재질 표기를 묶어 보여 준다. 목록은 50개까지만 (INB-03)."""
    assert normalize_grade(" sts-304 L ") == normalize_grade("STS304L") == "STS304L"
    assert normalize_grade("STS316") != normalize_grade("STS304")
    client = admin_client(make_client, test_engine)
    sid = supplier(test_engine)
    for index, grade in enumerate(["STS304", "STS304", "sts 304", "STS-304", "STS316L"]):
        _lot(client, sid, material_grade=grade, weight_kg=str(100 + index))
    body = client.get("/inb/data-quality").json()
    (group,) = body["grade_groups"]  # 표기가 하나뿐인 STS316L은 나오지 않는다
    assert group["normalized"] == "STS304"
    assert group["variants"] == [
        {"text": "STS304", "lot_count": 2},
        {"text": "STS-304", "lot_count": 1},
        {"text": "sts 304", "lot_count": 1},
    ]
    for index in range(LOT_LIMIT):
        _lot(client, sid, weight_kg=str(1000 + index))
    more = _check(client.get("/inb/data-quality").json(), "no_inspection")
    assert more["count"] == LOT_LIMIT + 5 and len(more["lots"]) == LOT_LIMIT
    assert more["truncated"] is True


def test_inb03_generated_data_has_no_record_conflicts(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """가상 데이터 생성기 결과: 불합격 LOT 수는 생성 결과와 맞고 기록 충돌은 없다 (INB-03)."""
    data = seed_generated(test_engine)
    client = admin_client(make_client, test_engine)
    body = client.get("/inb/data-quality").json()
    assert body["lot_count"] == len(data.lots)
    assert _check(body, "no_inspection")["count"] == sum(1 for lot in data.lots if not lot.result)
    assert _check(body, "used_before_receipt")["count"] == 0
    assert _check(body, "over_used")["count"] == 0
    failed = {lot.lot_no for lot in data.lots if lot.result == "fail"}
    used = {lot_no for order in data.orders for lot_no in order.lot_nos}
    assert _check(body, "used_after_fail")["count"] == len(failed & used)


def test_inb03_requires_login_and_read_permission(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """로그인 필요, 입고재고관리 읽기 권한이 없으면 403, 쓰기 경로 없음 (INB-03)."""
    assert make_client().get("/inb/data-quality").status_code == 401
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert viewer.get("/inb/data-quality").status_code == 200
    assert viewer.post("/inb/data-quality", headers=CSRF).status_code == 405
    monkeypatch.setitem(permissions.PERMISSIONS, "no_inb", {"DSH": "read"})
    outsider = role_client(make_client, test_engine, "outsider1", "no_inb")
    assert outsider.get("/inb/data-quality").status_code == 403
