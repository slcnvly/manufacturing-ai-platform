"""견적 이력 보기·수정과 "시스템 계산 vs 최종 견적" 정확도 (QTE-05).

금액은 모두 지어낸 값이다. Decimal로 정확히 비교한다.
"""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models import QuoteHistory
from app.qte_history_api import TOTAL_MISMATCH, resolve_costs
from tests.companies.kyungdong.company_generators import VesselSpec
from tests.companies.kyungdong.test_qte_bom import make_bom, quote, ready_drawing, setup_baseline
from tests.companies.kyungdong.test_qte_cad import MakeClient
from tests.helpers import CSRF, audit_holds_number, audit_rows
from tests.order_helpers import admin_client, role_client


def add_history(engine: Engine, quote_no: str, amount: str, **fields: Any) -> int:
    with Session(engine) as db:
        history = QuoteHistory(
            quote_no=quote_no,
            quote_date=fields.pop("quote_date", date(2026, 3, 2)),
            quote_amount=Decimal(amount),
            data_source="synthetic",
            **fields,
        )
        db.add(history)
        db.commit()
        return int(history.id)


def _put(client: TestClient, history_id: int, body: dict[str, Any]) -> Any:
    return client.put(f"/qte/quote-history/{history_id}", json=body, headers=CSRF)


def _row(engine: Engine, history_id: int) -> dict[str, Any]:
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT * FROM quote_history WHERE id = :id"), {"id": history_id}
        ).one()
        return dict(row._mapping)


# ---------------------------------------------------------------- 순수 계산


def test_actual_cost_total_is_sum_of_three_parts() -> None:
    """QTE-05: 내역 세 칸이 모두 있으면 합계는 그 합이다."""
    total = resolve_costs(Decimal("9000000"), Decimal("3000000"), Decimal("11000000.5"), None)
    assert total == Decimal("23000000.5")
    assert resolve_costs(Decimal(1), Decimal(2), Decimal(3), Decimal(6)) == Decimal(6)


def test_actual_cost_total_kept_when_parts_are_incomplete() -> None:
    """QTE-05: 내역을 다 모르면 적어 준 합계를 그대로 둔다(없으면 빈 값, 0이 아니다)."""
    assert resolve_costs(None, None, None, Decimal("5000000")) == Decimal("5000000")
    assert resolve_costs(Decimal(100), None, None, None) is None


def test_actual_cost_total_mismatch_is_rejected() -> None:
    """QTE-05: 합계가 내역의 합과 다르면 받지 않는다."""
    with pytest.raises(ValueError, match="합계"):
        resolve_costs(Decimal(1), Decimal(2), Decimal(3), Decimal(7))


# ---------------------------------------------------------------- 보기·수정


def test_update_flags_drawings_and_costs(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-05: 도면 연결(여러 개)·최종 판·수주 여부·실제 원가를 고치고 다시 읽는다."""
    client = admin_client(make_client, test_engine)
    history_id = add_history(test_engine, "VQ-0001", "30000000", source_file_name="가상 견적서.pdf")

    body = {
        "is_final": True,
        "is_ordered": False,
        "drawing_file_names": ["가상 폴더/VD-0001-조립도.dwg", "VD-0001-부품.dwg"],
        "actual_material_cost": "9000000",
        "actual_outsourcing_cost": "3000000",
        "actual_labor_cost": "11000000",
    }
    response = _put(client, history_id, body)
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["is_final"] is True and saved["is_ordered"] is False
    assert [d["file_name"] for d in saved["drawings"]] == body["drawing_file_names"]
    assert all(d["cad_file_id"] is None for d in saved["drawings"])
    assert saved["actual_cost"] == "23000000"

    row = _row(test_engine, history_id)
    assert row["actual_cost"] == Decimal("23000000")
    assert row["actual_labor_cost"] == Decimal("11000000")
    assert row["quote_amount"] == Decimal("30000000")

    listing = client.get("/qte/quote-history").json()
    assert listing["total"] == 1 and listing["prices_visible"] is True and listing["can_edit"]
    assert listing["items"][0]["quote_amount"] == "30000000"
    assert len(listing["items"][0]["drawings"]) == 2
    assert client.get("/qte/quote-history?scope=answers").json()["total"] == 1

    # 도면을 하나로 줄이고 표시를 지운다(빈 값 = 모름)
    response = _put(client, history_id, {"drawing_file_names": ["VD-0001-부품.dwg"]})
    assert response.status_code == 200
    assert [d["file_name"] for d in response.json()["drawings"]] == ["VD-0001-부품.dwg"]
    assert response.json()["is_final"] is None
    # 금액 칸을 보내지 않았으므로 실제 원가는 그대로다
    assert _row(test_engine, history_id)["actual_cost"] == Decimal("23000000")
    assert client.get("/qte/quote-history?scope=answers").json()["total"] == 0

    rows = audit_rows(test_engine, "quote_history.updated")
    assert len(rows) == 2
    assert rows[0]["after"]["costs_changed"] is True and rows[1]["after"]["costs_changed"] is False
    assert not audit_holds_number(test_engine, "23000000")
    assert not audit_holds_number(test_engine, "9000000")


def test_update_rejects_bad_input_and_keeps_row(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-05: 합계 불일치·음수·같은 도면 두 번·없는 건은 거부하고 DB는 그대로다."""
    client = admin_client(make_client, test_engine)
    history_id = add_history(test_engine, "VQ-0002", "1000")

    mismatch = _put(
        client,
        history_id,
        {
            "actual_material_cost": "1",
            "actual_outsourcing_cost": "2",
            "actual_labor_cost": "3",
            "actual_cost": "7",
        },
    )
    assert mismatch.status_code == 422 and mismatch.json()["detail"] == TOTAL_MISMATCH
    assert _put(client, history_id, {"actual_cost": "-1"}).status_code == 422
    duplicate = _put(client, history_id, {"drawing_file_names": ["a.dwg", "a.dwg"]})
    assert duplicate.status_code == 422
    assert _put(client, history_id, {"drawing_file_names": [" "]}).status_code == 422
    assert _put(client, history_id + 99, {"is_final": True}).status_code == 404

    row = _row(test_engine, history_id)
    assert row["actual_cost"] is None and row["is_final"] is None
    assert audit_rows(test_engine, "quote_history.updated") == []


def test_prices_hidden_and_cost_edit_forbidden_without_price_role(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-05: 금액 열람 권한이 없는 역할은 금액을 보지 못하고, 쓰기 권한이 없으면 고치지 못한다."""
    history_id = add_history(test_engine, "VQ-0003", "5000000", actual_cost=Decimal("4000000"))

    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    item = viewer.get("/qte/quote-history").json()
    assert item["prices_visible"] is False and item["can_edit"] is False
    assert item["items"][0]["quote_amount"] is None and item["items"][0]["actual_cost"] is None
    assert item["items"][0]["has_actual_cost"] is True
    assert _put(viewer, history_id, {"is_final": True}).status_code == 403
    assert viewer.put(f"/qte/quote-history/{history_id}", json={}).status_code == 403  # CSRF

    anonymous = make_client()
    assert anonymous.get("/qte/quote-history").status_code == 401
    assert anonymous.get("/qte/quote-accuracy").status_code == 401

    # 생산 역할: 금액은 보지만 수주견적 쓰기 권한이 없다
    production = role_client(make_client, test_engine, "prod1", "production")
    assert production.get("/qte/quote-history").json()["items"][0]["quote_amount"] == "5000000"
    assert _put(production, history_id, {"actual_cost": "1"}).status_code == 403
    assert _row(test_engine, history_id)["actual_cost"] == Decimal("4000000")


# ---------------------------------------------------------------- 시스템 계산 vs 최종 견적


def test_accuracy_counts_only_final_or_ordered(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-05: 최종·수주 표시가 있는 건만 집계한다. 평균 오차율과 ±5%·±10% 안 비율."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    # 가상 기초데이터의 견적 이력(도면이 이어지지 않은 건)이 먼저 들어 있다
    base = client.get("/qte/quote-accuracy").json()["summary"]
    assert base["compared_count"] == 0
    first = ready_drawing(client, test_engine)
    second = ready_drawing(
        client,
        test_engine,
        VesselSpec(inner_diameter_mm=1400, height_mm=1600, thickness_mm=8, drawing_no="VD-0009"),
        model="VM-R1000",
    )
    totals = []
    for file_id in (first, second):
        bom = make_bom(client, file_id)
        result = quote(client, bom["id"])
        assert result["status"] == "complete"
        totals.append(Decimal(result["total_amount"]))

    # 견적 금액을 시스템 계산의 +4%(= 오차율 약 −3.8%), +25%(= −20%)로 지어낸다
    near = add_history(test_engine, "VQ-A", str(totals[0] * Decimal("1.04")), is_final=True)
    far = add_history(test_engine, "VQ-B", str(totals[1] * Decimal("1.25")), is_ordered=True)
    unlinked = add_history(test_engine, "VQ-C", "1000000", is_final=True)
    unmarked = add_history(test_engine, "VQ-D", "1000000")
    assert (
        _put(client, near, {"is_final": True, "drawing_file_names": ["VD-0001.dxf"]}).json()[
            "drawings"
        ][0]["cad_file_id"]
        == first
    )
    assert (
        _put(client, far, {"is_ordered": True, "drawing_file_names": ["폴더/VD-0009.dxf"]}).json()[
            "drawings"
        ][0]["cad_file_id"]
        == second
    )
    # 표시가 없는 건은 도면이 이어져 있어도 집계에 들어가지 않는다
    assert _put(client, unmarked, {"drawing_file_names": ["VD-0001.dxf"]}).status_code == 200

    body = client.get("/qte/quote-accuracy").json()
    summary = body["summary"]
    assert summary["answer_count"] == base["answer_count"] + 3
    assert summary["compared_count"] == 2
    assert summary["unmarked_count"] == base["unmarked_count"] + 1
    assert summary["excluded"] == {"no_drawing": base["excluded"].get("no_drawing", 0) + 1}
    # |−3.846…| 과 |−20| 의 평균 = 11.9, ±5% 안 1/2, ±10% 안 1/2
    assert summary["mean_abs_error_percent"] == "11.9"
    assert summary["within_5_percent"] == "50" and summary["within_10_percent"] == "50"
    by_id = {item["id"]: item for item in body["items"]}
    assert by_id[near]["error_percent"] == "-3.8" and by_id[far]["error_percent"] == "-20"
    assert Decimal(by_id[near]["system_amount"]) == totals[0]
    assert by_id[unlinked]["status"] == "no_drawing" and by_id[unlinked]["error_percent"] is None
    assert unmarked not in by_id

    # 금액 열람 권한이 없으면 오차율만 보인다
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    hidden = viewer.get("/qte/quote-accuracy").json()
    assert hidden["prices_visible"] is False
    assert hidden["summary"]["mean_abs_error_percent"] == "11.9"
    assert all(i["quote_amount"] is None and i["system_amount"] is None for i in hidden["items"])


def test_accuracy_is_empty_not_zero_without_answers(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-05: 비교한 건이 없으면 오차율은 0이 아니라 빈 값이다."""
    client = admin_client(make_client, test_engine)
    add_history(test_engine, "VQ-E", "1000000")
    summary = client.get("/qte/quote-accuracy").json()["summary"]
    assert summary["answer_count"] == 0 and summary["unmarked_count"] == 1
    assert summary["mean_abs_error_percent"] is None and summary["within_5_percent"] is None
