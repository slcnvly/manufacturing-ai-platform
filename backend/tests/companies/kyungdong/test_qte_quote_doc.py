"""견적서 테스트 (QTE-03). 모두 가상(synthetic) 데이터: 가상 양식·도면·산식·단가."""

import re
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from tests.companies.kyungdong.test_qte_bom import (
    add_outsource_rate,
    expected_quote,
    make_bom,
    quote,
    ready_drawing,
    setup_baseline,
)
from tests.companies.kyungdong.test_qte_cad import MakeClient, detail, features
from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, role_client


def post_document(client: TestClient, bom_id: int, **body: Any) -> Any:
    return client.post(
        f"/qte/boms/{bom_id}/quote-documents", json={"quantity": 1, **body}, headers=CSRF
    )


def count_documents(engine: Engine) -> int:
    with engine.connect() as connection:
        value = connection.execute(text("SELECT count(*) FROM quote_documents")).scalar_one()
    assert isinstance(value, int)
    return value


def test_qte03_full_flow_drawing_to_quote_document(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 정상 경로(synthetic 전체 흐름): 도면 → Feature 확정 → BOM → 원가 → 견적서."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)  # 업로드·처리·필수 Feature 확정
    assert features(detail(client, file_id))["shell_inner_diameter_mm"]["status"] == "confirmed"
    bom = make_bom(client, file_id)
    rule = quote(client, bom["id"])
    assert rule["status"] == "complete"

    response = post_document(client, bom["id"], quantity=3, customer_name="  가상 고객사  ")
    assert response.status_code == 201, response.text
    document = response.json()
    unit = expected_quote(1100, 1400, 6)["total"]
    assert Decimal(document["unit_price"]) == unit == Decimal(rule["total_amount"])
    assert Decimal(document["total_amount"]) == unit * 3
    assert document["customer_name"] == "가상 고객사"
    assert (document["cost_status"], document["needs_review"], document["notes"]) == (
        "complete",
        False,
        [],
    )
    assert document["data_source"] == "synthetic"
    assert re.fullmatch(r"QT-\d{8}-\d{5}", document["quote_no"])
    with test_engine.connect() as connection:
        stored = connection.execute(
            text(  # 작성일은 업무 시간대(한국)의 날짜
                "SELECT total_amount, valid_until - (created_at AT TIME ZONE 'Asia/Seoul')::date "
                "FROM quote_documents"
            )
        ).one()
    assert stored[0] == unit * 3 and stored[1] == 30
    audits = audit_rows(test_engine, "quote_document.created")
    assert len(audits) == 1 and audits[0]["after"]["quantity"] == 3
    assert "amount" not in str(audits[0]["after"]) and "price" not in str(audits[0]["after"])
    listed = client.get(f"/qte/boms/{bom['id']}/quote-documents").json()
    assert [d["quote_no"] for d in listed] == [document["quote_no"]]
    assert client.get(f"/qte/quote-documents/{document['id']}").json() == document


def test_qte03_incomplete_cost_shows_on_document(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 불완전한 원가로 만든 견적서는 단가·금액 미확정과 빠진 입력값이 그대로 보인다."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    execute(test_engine, "DELETE FROM quote_rates WHERE target_code = 'VG-MOTOR-5K'")
    bom = make_bom(client, ready_drawing(client, test_engine))
    response = post_document(client, bom["id"], quantity=2)
    assert response.status_code == 201
    document = response.json()
    assert document["cost_status"] == "incomplete"
    assert document["unit_price"] is None and document["total_amount"] is None
    assert document["notes"][0].startswith("원가 불완전: 빠진 입력값 2건")
    assert "빠진 입력값: 자재 단가(17, VG-MOTOR-5K)" in document["notes"]


def test_qte03_review_note_shows_on_document(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 원가의 "확인 필요"(외주 공정 지정 없음)는 견적서에도 표시된다."""
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    add_outsource_rate(test_engine, "외주-도장", 300000, "원/set")
    bom = make_bom(client, ready_drawing(client, test_engine))
    document = post_document(client, bom["id"]).json()
    assert document["cost_status"] == "complete" and document["unit_price"] is not None
    assert document["needs_review"] is True
    assert document["notes"][0].startswith("확인 필요: 외주 공정 지정 없음")


def test_qte03_document_permissions_and_validation(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 금액·쓰기 권한, 로그인, CSRF, 입력 검증, 없는 BOM.

    거부된 요청 뒤에는 견적서가 생기지 않는다.
    """
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    bom_id = make_bom(client, ready_drawing(client, test_engine))["id"]

    for quantity in (0, -1, 100_001):
        assert post_document(client, bom_id, quantity=quantity).status_code == 422
    assert post_document(client, bom_id, customer_name="가" * 201).status_code == 422
    assert post_document(client, bom_id, remarks="가" * 501).status_code == 422
    missing = client.post(f"/qte/boms/{bom_id}/quote-documents", json={}, headers=CSRF)
    assert missing.status_code == 422
    assert post_document(client, 999999).status_code == 404
    assert (
        client.post(f"/qte/boms/{bom_id}/quote-documents", json={"quantity": 1}).status_code == 403
    )

    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert post_document(viewer, bom_id).status_code == 403
    denied = viewer.get(f"/qte/boms/{bom_id}/quote-documents")
    assert denied.status_code == 403 and "amount" not in denied.text
    # 생산은 금액 열람만(QTE 읽기), 작성은 쓰기 권한이 없어 403
    production = role_client(make_client, test_engine, "prod1", "production")
    assert post_document(production, bom_id).status_code == 403
    logistics = role_client(make_client, test_engine, "log1", "logistics")
    assert logistics.get(f"/qte/boms/{bom_id}/quote-documents").status_code == 403
    assert make_client().get(f"/qte/boms/{bom_id}/quote-documents").status_code == 401
    assert count_documents(test_engine) == 0

    estimator = role_client(make_client, test_engine, "est1", "estimator")
    created = post_document(estimator, bom_id)
    assert created.status_code == 201
    document_id = created.json()["id"]
    assert production.get(f"/qte/quote-documents/{document_id}").status_code == 200
    assert viewer.get(f"/qte/quote-documents/{document_id}").status_code == 403
    assert viewer.get("/qte/quote-documents/999999").status_code == 403  # 존재 여부도 숨김
    assert client.get("/qte/quote-documents/999999").status_code == 404
    assert count_documents(test_engine) == 1


def test_qte03_document_keeps_cost_snapshot(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 견적서는 만들 때의 원가를 남긴다.

    단가가 바뀌어 BOM을 다시 만들어도 이전 견적서는 그대로다.
    """
    client = admin_client(make_client, test_engine)
    setup_baseline(client, test_engine)
    file_id = ready_drawing(client, test_engine)
    first = post_document(client, make_bom(client, file_id)["id"]).json()
    execute(
        test_engine, "UPDATE quote_rates SET unit_price = 3000000 WHERE target_code = 'VG-MOTOR-5K'"
    )
    second = post_document(client, make_bom(client, file_id)["id"]).json()
    assert Decimal(second["unit_price"]) > Decimal(first["unit_price"])
    again = client.get(f"/qte/quote-documents/{first['id']}").json()
    assert again["unit_price"] == first["unit_price"]
