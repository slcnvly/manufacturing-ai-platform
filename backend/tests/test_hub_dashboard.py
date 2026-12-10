"""데이터시각화 대시보드 API 테스트 (HUB-03).

데이터는 모두 synthetic(가상)이며 손으로 계산한 기대값과 비교한다.
"""

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.models import (
    AgentModelRequest,
    AgentQuestion,
    CadFeature,
    CadFile,
    CadJob,
    Customer,
    GeneratedBom,
    Item,
    OrderImportBatch,
    QuoteDocument,
    RuleQuote,
    SalesOrder,
)
from tests.helpers import CSRF, create_user, holds_number, login_ok
from tests.order_helpers import override_settings

MakeClient = Callable[[], TestClient]
SRC = "synthetic"


def _client(make_client: MakeClient, engine: Engine, login_id: str, role: str) -> TestClient:
    create_user(engine, login_id, role=role)
    client = make_client()
    login_ok(client, login_id)
    return client


def _user_id(engine: Engine, login_id: str) -> int:
    with engine.connect() as connection:
        value = connection.execute(
            text("SELECT id FROM users WHERE login_id = :l"), {"l": login_id}
        ).scalar_one()
    assert isinstance(value, int)
    return value


# (원가 상태, 확인 필요, 금액)
QuoteSpec = tuple[str, bool, str | None]
DEFAULT_QUOTES: list[QuoteSpec] = [
    ("complete", False, "1234.5"),
    ("complete", True, "100"),
    ("incomplete", False, None),
]


def seed(engine: Engine, user_id: int, quotes: list[QuoteSpec] | None = None) -> None:
    """가상 집계 대상: 수주 5라인, 도면 3개, 견적서(기본 3건), Agent 질문 3건."""
    with Session(engine) as db:
        customers = [
            Customer(customer_code=f"C{i}", customer_name=f"가상 거래처 {i}", data_source=SRC)
            for i in range(1, 3)
        ]
        items = [
            Item(item_code=f"I{i}", item_name=f"가상 품목 {i}", default_unit="EA", data_source=SRC)
            for i in range(1, 3)
        ]
        batch = OrderImportBatch(
            file_name="v.xlsx",
            file_size=1,
            file_sha256="0" * 64,
            sheet_name="수주",
            data_source=SRC,
            status="confirmed",
            total_rows=5,
            valid_rows=5,
            error_rows=0,
            uploaded_by=user_id,
        )
        db.add_all([*customers, *items, batch])
        db.flush()
        # (수주일자, 거래처, 품목, 수량, 단가)
        lines = [
            (date(2026, 9, 3), 0, 0, "2", "1000.5"),
            (date(2026, 9, 20), 0, 1, "1", None),
            (date(2026, 10, 1), 1, 0, "3", "200"),
            (date(2026, 10, 2), 0, 0, "1.5", "10"),
            (date(2026, 10, 31), 1, 0, "4", "0"),
        ]
        for n, (d, c, i, q, p) in enumerate(lines, start=1):
            db.add(
                SalesOrder(
                    order_no=f"SO-{n}",
                    line_no=1,
                    order_date=d,
                    customer_id=customers[c].id,
                    item_id=items[i].id,
                    quantity=Decimal(q),
                    unit="EA",
                    unit_price=None if p is None else Decimal(p),
                    batch_id=batch.id,
                    source_row_number=n + 1,
                    data_source=SRC,
                )
            )

        files = [
            CadFile(
                file_name=f"v{n}.dxf",
                file_size=10,
                file_sha256=f"{n}" * 64,
                file_format="dxf",
                data_source=SRC,
                uploaded_by=user_id,
            )
            for n in range(1, 4)
        ]
        db.add_all(files)
        db.flush()
        db.add(CadJob(file_id=files[0].id, status="succeeded"))
        db.add(CadJob(file_id=files[1].id, status="failed"))  # files[2]는 작업 없음
        for f, name, conf in [
            (0, "material", "high"),
            (0, "panel_width_mm", "medium"),
            (1, "material", "none"),
            (1, "panel_width_mm", "medium"),
        ]:
            db.add(
                CadFeature(
                    file_id=files[f].id,
                    name=name,
                    source="manual",
                    confidence=conf,
                    evidence=[],
                    candidates=[],
                    status="suggested",
                )
            )

        bom = GeneratedBom(
            file_id=files[0].id,
            status="complete",
            variables={},
            notes=[],
            data_source=SRC,
            created_by=user_id,
        )
        db.add(bom)
        db.flush()
        rule = RuleQuote(
            bom_id=bom.id, status="complete", price_date=date(2026, 11, 1), settings_snapshot={}
        )
        db.add(rule)
        db.flush()
        # (원가 상태, 확인 필요, 금액)
        for n, (cost, review, amount) in enumerate(
            DEFAULT_QUOTES if quotes is None else quotes,
            start=1,
        ):
            db.add(
                QuoteDocument(
                    quote_no=f"Q-{n}",
                    bom_id=bom.id,
                    rule_quote_id=rule.id,
                    file_id=files[0].id,
                    quantity=1,
                    unit_price=None if amount is None else Decimal(amount),
                    total_amount=None if amount is None else Decimal(amount),
                    cost_status=cost,
                    needs_review=review,
                    notes=[],
                    valid_until=date(2026, 12, 31),
                    data_source=SRC,
                    created_by=user_id,
                )
            )

        questions = [
            AgentQuestion(
                user_id=user_id,
                question="가상 질문",
                status=s,
                needs_evidence_check=e,
                model="m",
                data_source=SRC,
            )
            for s, e in [("completed", True), ("completed", False), ("failed", False)]
        ]
        db.add_all(questions)
        db.flush()
        for seq, (inp, out) in enumerate([(100, 20), (50, 5)], start=1):
            db.add(
                AgentModelRequest(
                    question_id=questions[0].id,
                    seq=seq,
                    attempt=1,
                    model="m",
                    status="completed",
                    input_tokens=inp,
                    cached_input_tokens=10,
                    output_tokens=out,
                    reasoning_tokens=None,
                    cost_usd=Decimal("0.5"),
                    duration_ms=1,
                )
            )
        db.commit()


def amounts(body: dict[str, Any]) -> list[Any]:
    """응답 안의 금액 필드 값 전부."""
    o = body["orders"]
    values = [o["amount"], body["quotes"]["total_amount"]]
    values += [m["amount"] for m in o["monthly"]]
    values += [t["amount"] for t in o["top_customers"] + o["top_items"]]
    return values


def test_hub03_dashboard_aggregates_for_price_role(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-03 정상 경로: 수주·도면·견적·Agent 집계와 금액(can_view_prices 역할)."""
    client = _client(make_client, test_engine, "est1", "estimator")
    seed(test_engine, _user_id(test_engine, "est1"))
    response = client.get("/hub/dashboard")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data_kind"] == "synthetic"
    assert body["prices_visible"] is True

    orders = body["orders"]
    assert (orders["line_count"], orders["unpriced_line_count"]) == (5, 1)
    # 2×1000.5 + 3×200 + 1.5×10 + 4×0 = 2001 + 600 + 15 = 2616
    assert Decimal(orders["amount"]) == Decimal("2616")
    assert [
        (m["month"], m["line_count"], m["unpriced_line_count"], Decimal(m["amount"]))
        for m in orders["monthly"]
    ] == [
        ("2026-09", 2, 1, Decimal("2001")),
        ("2026-10", 3, 0, Decimal("615")),
    ]
    assert [
        (t["code"], t["line_count"], Decimal(t["amount"])) for t in orders["top_customers"]
    ] == [
        ("C1", 3, Decimal("2016")),
        ("C2", 2, Decimal("600")),
    ]
    assert [(t["code"], t["line_count"]) for t in orders["top_items"]] == [("I1", 4), ("I2", 1)]
    # 단가 없는 라인만 있는 품목의 금액은 0(빠진 라인 수는 월별·전체로 표시)
    assert Decimal(orders["top_items"][1]["amount"]) == 0

    cad = body["cad"]
    assert cad["file_count"] == 3
    assert cad["status_counts"] == {
        "queued": 0,
        "running": 0,
        "succeeded": 1,
        "failed": 1,
        "no_job": 1,
    }
    assert cad["feature_confidence"] == [
        # 항목 이름과 표시 이름은 테스트 전용 회사의 도면 정의다
        {"name": "material", "label": "판 재질", "high": 1, "medium": 0, "low": 0, "none": 1},
        {
            "name": "panel_width_mm",
            "label": "판 너비 W",
            "high": 0,
            "medium": 2,
            "low": 0,
            "none": 0,
        },
    ]

    quotes = body["quotes"]
    assert (
        quotes["document_count"],
        quotes["complete"],
        quotes["incomplete"],
        quotes["needs_review"],
        quotes["amount_count"],
        quotes["amount_missing_count"],
    ) == (3, 1, 1, 1, 2, 1)
    assert Decimal(quotes["total_amount"]) == Decimal("1334.5")

    agent = body["agent"]
    assert agent["question_count"] == 3
    assert agent["status_counts"] == {"completed": 2, "failed": 1}
    assert agent["needs_evidence_check_count"] == 1
    assert agent["model_request_count"] == 2
    assert (agent["input_tokens"], agent["cached_input_tokens"], agent["output_tokens"]) == (
        150,
        20,
        25,
    )
    assert agent["reasoning_tokens"] == 0
    # 질문 원문·비용(USD)은 대시보드 응답에 없다
    assert "가상 질문" not in response.text
    assert "cost_usd" not in response.text


@pytest.mark.parametrize("role", ["viewer", "logistics"])
def test_hub03_dashboard_hides_amounts_without_price_permission(
    make_client: MakeClient, test_engine: Engine, role: str
) -> None:
    """HUB-03 실패 경로(금액 권한): can_view_prices가 아닌 역할은 API에서도 금액이 모두 null."""
    client = _client(make_client, test_engine, f"{role}1", role)
    seed(test_engine, _user_id(test_engine, f"{role}1"))
    response = client.get("/hub/dashboard")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["prices_visible"] is False
    values = amounts(body)
    assert len(values) == 2 + 2 + 2 + 2  # 전체 2 + 월 2 + 거래처 2 + 품목 2
    assert all(v is None for v in values)
    for amount_text in ("2616", "2001", "615", "2016", "1334.5"):
        assert not holds_number(body, amount_text)
    # 금액 아닌 집계는 그대로 보인다
    assert body["orders"]["line_count"] == 5
    assert body["quotes"]["document_count"] == 3
    assert (body["quotes"]["amount_count"], body["quotes"]["amount_missing_count"]) == (2, 1)


def _quotes_of(make_client: MakeClient, engine: Engine, role: str, specs: list[QuoteSpec]) -> Any:
    client = _client(make_client, engine, f"{role}1", role)
    seed(engine, _user_id(engine, f"{role}1"), specs)
    response = client.get("/hub/dashboard")
    assert response.status_code == 200, response.text
    return response.json()["quotes"]


def test_hub03_quote_total_all_incomplete_is_not_zero(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-03 실패 경로: 견적서가 모두 원가 불완전이면 합계는 null(0이 아님) + 불완전 건수."""
    quotes = _quotes_of(
        make_client,
        test_engine,
        "estimator",
        [("incomplete", False, None), ("incomplete", True, None)],
    )
    assert quotes["total_amount"] is None
    assert (quotes["amount_count"], quotes["amount_missing_count"]) == (0, 2)


def test_hub03_quote_total_excludes_incomplete_even_with_amount(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-03: 원가 불완전 견적서는 금액 값이 있더라도 합계에서 뺀다(완료 건만 합계)."""
    quotes = _quotes_of(
        make_client,
        test_engine,
        "admin",
        [("complete", False, "10.5"), ("complete", True, "20"), ("incomplete", False, "999")],
    )
    assert Decimal(quotes["total_amount"]) == Decimal("30.5")
    assert (quotes["amount_count"], quotes["amount_missing_count"]) == (2, 1)


def test_hub03_quote_total_all_complete(make_client: MakeClient, test_engine: Engine) -> None:
    """HUB-03 정상 경로: 모두 원가 완료면 제외 0건, 합계는 전체."""
    quotes = _quotes_of(
        make_client, test_engine, "production", [("complete", False, "1"), ("complete", False, "2")]
    )
    assert Decimal(quotes["total_amount"]) == Decimal("3")
    assert (quotes["amount_count"], quotes["amount_missing_count"]) == (2, 0)


def test_hub03_quote_total_hidden_without_price_permission(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-03 실패 경로(금액 권한): 원가 완료 견적서가 있어도 권한 없는 역할은 합계 null."""
    quotes = _quotes_of(make_client, test_engine, "viewer", [("complete", False, "77")])
    assert quotes["total_amount"] is None
    assert (quotes["amount_count"], quotes["amount_missing_count"]) == (1, 0)


def test_hub03_dashboard_empty_db(make_client: MakeClient, test_engine: Engine) -> None:
    """HUB-03 경계: 데이터가 없으면 0과 빈 목록, 토큰 기록 없음은 null(0으로 꾸미지 않음)."""
    client = _client(make_client, test_engine, "admin1", "admin")
    body = client.get("/hub/dashboard").json()
    assert body["orders"]["line_count"] == 0
    assert Decimal(body["orders"]["amount"]) == 0
    assert body["orders"]["monthly"] == []
    assert body["orders"]["top_customers"] == []
    assert body["cad"]["file_count"] == 0
    assert body["cad"]["feature_confidence"] == []
    assert body["quotes"]["document_count"] == 0
    assert body["quotes"]["total_amount"] is None
    assert (body["quotes"]["amount_count"], body["quotes"]["amount_missing_count"]) == (0, 0)
    assert body["agent"]["question_count"] == 0
    assert body["agent"]["input_tokens"] is None
    # 리드타임(KPI-01): 대상이 0건이면 평균은 null(0으로 꾸미지 않음)
    assert body["lead_times"] and body["on_time_rate"] is None
    assert all(k["count"] == 0 and k["average_hours"] is None for k in body["lead_times"])


def test_hub03_dashboard_reports_reference_environment(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-03: 응답의 데이터 종류는 설정값(DATA_KIND)을 따른다."""
    client = _client(make_client, test_engine, "admin1", "admin")
    with override_settings(data_kind="real"):
        body = client.get("/hub/dashboard").json()
    assert body["data_kind"] == "real"


def test_hub03_dashboard_requires_login_and_is_read_only(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-03 실패 경로: 로그인 안 함 401, 쓰기 메서드는 없음(405)."""
    anonymous = make_client()
    assert anonymous.get("/hub/dashboard").status_code == 401
    client = _client(make_client, test_engine, "admin1", "admin")
    assert client.post("/hub/dashboard", headers=CSRF).status_code == 405


def test_hub03_dashboard_forbidden_without_hub_permission(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HUB-03 실패 경로: HUB 메뉴 권한이 없는 역할은 403."""
    from app import permissions

    monkeypatch.setitem(permissions.PERMISSIONS, "viewer", {"DSH": "read"})
    client = _client(make_client, test_engine, "viewer1", "viewer")
    response = client.get("/hub/dashboard")
    assert response.status_code == 403
    assert response.json()["detail"] == permissions.FORBIDDEN_DETAIL
