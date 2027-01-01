"""거래처의 단가 방식·등급 단가·두께 바꾸기·운반비 기준표 테스트 (QTE-03). 값은 모두 지어낸 값이다.

- 정상 경로: 등급/전용/협의 방식, 견적일에 맞는 단가, 거래처의 두께 규칙이 기본 규칙보다 먼저,
  같은 열쇠로 다시 저장하면 값만 바뀜, 기준표에서 골라 견적 줄 넣기, 회사 안에서만 보는 칸.
- 실패 경로: 방식이 없는 거래처는 전의 방법, 협의 거래처는 추천하지 않음, 단가가 없으면 사람이 넣음,
  바꿀 두께의 규격이 없으면 확인 필요, 금액 권한 없는 역할 403, 이 구조가 아닌 회사 404,
  감사 로그에 금액을 남기지 않음, 이유 없는 줄이 있으면 확정 409.
"""

import dataclasses
import io
from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app import estimate_api, qte_site_api
from app.company import profile_for
from app.config import Settings
from app.estimate import Cells, Column, EstimateKit, Preset, ValueDraft
from app.models import Customer, MemberSpec, User
from app.price_terms import price_by_term, transport_rates
from app.qte_site_api import quote_spec_for
from tests.company_fixtures.testco.estimate import KIT
from tests.helpers import CSRF, audit_holds_number, audit_rows
from tests.order_helpers import admin_client, override_settings, role_client

MakeClient = Callable[[], TestClient]
D = Decimal
KIND = "synthetic"


@pytest.fixture(autouse=True)
def site_company(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """테스트 회사에 현장 단위 견적 구조가 있는 것처럼 연다(이 파일 안에서만)."""

    def with_sites(settings: Settings) -> Any:
        return dataclasses.replace(
            profile_for(settings), weight_quote_module="tests.company_fixtures.testco.estimate"
        )

    monkeypatch.setattr(qte_site_api, "profile_for", with_sites)
    with override_settings(company="testco"):
        yield


def _seed(engine: Engine) -> None:
    """거래처 셋(가, 나, 다)과 두께만 다른 규격 둘."""
    with Session(engine) as db:
        user = db.scalar(select(User.id).limit(1))
        assert user is not None
        for code in ("C-A", "C-B", "C-C"):
            db.add(Customer(customer_code=code, customer_name=f"시험 {code}", data_source=KIND))
        for thickness in ("2.1", "2.3"):
            db.add(
                MemberSpec(
                    spec_code=f"T100x50x{thickness}",
                    shape="square_tube",
                    height=D(100),
                    width=D(50),
                    thickness=D(thickness),
                    data_source=KIND,
                    created_by=user,
                )
            )
        db.commit()


def _ids(db: Session) -> dict[str, int]:
    return {c.customer_code: c.id for c in db.scalars(select(Customer))}


def _post(client: TestClient, path: str, **body: Any) -> dict[str, Any]:
    response = client.post(f"/qte/{path}", json=body, headers=CSRF)
    assert response.status_code == 200, response.text
    saved: dict[str, Any] = response.json()
    return saved


def _rate(client: TestClient, price: str, start: str, punched: bool = True, **owner: str) -> None:
    _post(
        client,
        "grade-rates",
        shape="square_tube",
        is_punched=punched,
        valid_from=start,
        price_per_kg=price,
        **owner,
    )


def test_qte03_price_by_term(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 등급은 견적일에 맞는 단가, 전용은 그 거래처의 단가, 협의는 사람이 넣는다."""
    client = admin_client(make_client, test_engine)
    _seed(test_engine)
    _rate(client, "1111", "2026-01-01", grade="A")
    _rate(client, "1222", "2026-06-01", grade="A")
    _rate(client, "999", "2026-01-01", punched=False, grade="A")
    _rate(client, "1333", "2026-01-01", customer_code="C-B")
    _post(
        client,
        "price-terms",
        customer_code="C-A",
        valid_from="2026-01-01",
        method="grade",
        grade="A",
    )
    _post(client, "price-terms", customer_code="C-B", valid_from="2026-01-01", method="own")

    with Session(test_engine) as db:
        ids = _ids(db)

        def price(code: str, punched: bool | None, on: date) -> Any:
            return price_by_term(db, KIND, ids[code], "square_tube", punched, on)

        assert price("C-A", True, date(2026, 5, 31)).price == D(1111)
        assert price("C-A", True, date(2026, 6, 1)).price == D(1222)
        assert price("C-A", False, date(2026, 6, 1)).price == D(999)
        # 타공 여부를 모르면 타공 단가를 넣고 확인하게 한다
        unknown = price("C-A", None, date(2026, 6, 1))
        assert unknown.price == D(1222) and unknown.punch_unknown
        assert price("C-B", True, date(2026, 6, 1)).price == D(1333)
        # 그 종류의 단가가 없으면 비우고, 다른 단가로 대신하지 않는다
        none = price("C-B", False, date(2026, 6, 1))
        assert none.price is None and "단가를 넣어 주세요" in none.reason
        # 방식이 없는 거래처와 방식이 시작되기 전은 전의 방법을 쓴다
        assert price("C-C", True, date(2026, 6, 1)) is None
        assert price("C-A", True, date(2025, 12, 31)) is None

    # 협의로 바뀐 날부터는 단가가 있어도 추천하지 않는다
    _post(client, "price-terms", customer_code="C-B", valid_from="2026-07-01", method="negotiate")
    with Session(test_engine) as db:
        customer = _ids(db)["C-B"]
        talked = price_by_term(db, KIND, customer, "square_tube", True, date(2026, 7, 1))
        assert talked is not None and talked.price is None and "협의" in talked.reason


def test_qte03_thickness_rules(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 거래처 규칙 → 기본 규칙. 같은 두께로 적은 거래처는 그대로 쓴다."""
    client = admin_client(make_client, test_engine)
    _seed(test_engine)
    _post(client, "thickness-rules", drawing_thickness="2.1", quote_thickness="2.3")
    _post(
        client,
        "thickness-rules",
        customer_code="C-B",
        drawing_thickness="2.1",
        quote_thickness="2.1",
    )
    _post(
        client,
        "thickness-rules",
        customer_code="C-C",
        drawing_thickness="2.1",
        quote_thickness="3.2",
    )
    with Session(test_engine) as db:
        ids = _ids(db)
        thin = db.scalars(select(MemberSpec).where(MemberSpec.thickness == D("2.1"))).one()

        changed, why = quote_spec_for(db, KIND, thin, ids["C-A"])
        assert changed.thickness == D("2.3")
        assert why is not None and not why.is_assumed and "2.1T → 견적 2.3T" in why.note
        assert quote_spec_for(db, KIND, thin, ids["C-B"]) == (thin, None)
        # 3.2T 규격이 등록되지 않았다: 도면 규격을 두고 사람이 확인하게 한다
        same, missing = quote_spec_for(db, KIND, thin, ids["C-C"])
        assert same is thin and missing is not None and missing.is_assumed
        assert quote_spec_for(db, KIND, thin, None) == (thin, None)

    # 안 쓰기로 하면 바꾸지 않는다
    _post(
        client, "thickness-rules", drawing_thickness="2.1", quote_thickness="2.3", is_active=False
    )
    with Session(test_engine) as db:
        thin = db.scalars(select(MemberSpec).where(MemberSpec.thickness == D("2.1"))).one()
        assert quote_spec_for(db, KIND, thin, _ids(db)["C-A"]) == (thin, None)


def test_qte03_save_again_changes_value_and_hides_money_in_audit(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 같은 줄을 다시 저장하면 값만 바뀐다. 감사 로그에는 금액이 없다."""
    client = admin_client(make_client, test_engine)
    _seed(test_engine)
    _rate(client, "71234", "2026-01-01", grade="A")
    _rate(client, "75678", "2026-01-01", grade="A")
    (row,) = client.get("/qte/grade-rates").json()["items"]
    assert D(row["price_per_kg"]) == D(75678)
    trip = {"vehicle": "5톤", "region": "가지역", "valid_from": "2026-01-01"}
    _post(client, "transport-rates", **trip, amount="81234")
    _post(client, "transport-rates", **{**trip, "valid_from": "2026-06-01"}, amount="85678")
    with Session(test_engine) as db:
        assert [r.amount for r in transport_rates(db, KIND, date(2026, 5, 1))] == [D(81234)]
        assert [r.amount for r in transport_rates(db, KIND, date(2026, 6, 1))] == [D(85678)]
    assert len(audit_rows(test_engine, "grade_rate.created")) == 1
    assert len(audit_rows(test_engine, "grade_rate.updated")) == 1
    assert len(audit_rows(test_engine, "transport_rate.created")) == 2
    for money in (71234, 75678, 81234, 85678):
        assert not audit_holds_number(test_engine, money)


def test_qte03_terms_rejects(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QTE-03 실패 경로: 금액 권한 없음 403, 틀린 값 422, 없는 거래처 404, 다른 구조의 회사 404."""
    client = admin_client(make_client, test_engine)
    _seed(test_engine)
    rate = {
        "shape": "square_tube",
        "is_punched": True,
        "valid_from": "2026-01-01",
        "price_per_kg": "1",
    }
    for bad in (
        rate,
        {**rate, "grade": "A", "customer_code": "C-A"},
        {**rate, "grade": "A", "price_per_kg": "0"},
    ):
        assert client.post("/qte/grade-rates", json=bad, headers=CSRF).status_code == 422
    term = {"customer_code": "C-A", "valid_from": "2026-01-01", "method": "grade"}
    assert client.post("/qte/price-terms", json=term, headers=CSRF).status_code == 422
    unknown = {**term, "customer_code": "NONE", "method": "own"}
    assert client.post("/qte/price-terms", json=unknown, headers=CSRF).status_code in (404, 422)

    hidden = role_client(make_client, test_engine, "viewer1", "viewer")
    for path in ("grade-rates", "price-terms", "transport-rates"):
        assert hidden.get(f"/qte/{path}").status_code == 403
    monkeypatch.setattr(qte_site_api, "profile_for", profile_for)
    for path in ("grade-rates", "price-terms", "thickness-rules", "transport-rates"):
        assert client.get(f"/qte/{path}").status_code == 404


def _kit_with_presets() -> EstimateKit:
    """시험 품목 묶음에 기준표, 회사 안에서만 보는 이유 칸, 이유가 없으면 확정 막기를 더한 도구."""
    items = KIT.sections[0]
    section = dataclasses.replace(
        items,
        columns=(
            *items.columns,
            Column("why", "이유", "text", internal=True),
            Column("writer", "고친 사람", "text", derived=True, internal=True, writer=True),
        ),
    )

    def new_line(key: str, number: int) -> list[ValueDraft]:
        assert KIT.new_line is not None
        made = KIT.new_line(key, number)
        first = made[0]
        why = ValueDraft(
            "items", first.line_key, first.line_sort, "why", "text", text_value="이유 적기"
        )
        return [*made, why]

    def fill(drafts: list[ValueDraft], preset: Preset) -> list[ValueDraft]:
        for draft in drafts:
            if draft.field == "name":
                draft.text_value = preset.label
            elif draft.field == "quantity":
                draft.value, draft.state, draft.origin = D(1), "sure", "standard"
            elif draft.field == "unit_price":
                draft.value, draft.state, draft.origin = preset.amount, "sure", "standard"
        return drafts

    def blockers(cells: Cells) -> list[str]:
        waiting = [k for k in cells.lines("items") if cells.text(k, "why") == "이유 적기"]
        return ["이유를 적어 주세요."] if waiting else []

    return dataclasses.replace(
        KIT,
        sections=(section, *KIT.sections[1:]),
        new_line=new_line,
        preset_sections=("items",),
        presets=lambda db, settings, key, on: [Preset("one", "기준 줄", D(5000))],
        fill_preset=fill,
        line_blockers=blockers,
    )


def test_qte03_estimate_preset_internal_column_and_blocker(
    make_client: MakeClient, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """QTE-03: 기준표에서 고른 줄은 확인 안 한 추천 줄을 대신하고, 안쪽 칸은 엑셀에 없다."""
    monkeypatch.setattr(estimate_api, "kit_for", lambda settings: _kit_with_presets())
    client = admin_client(make_client, test_engine)
    body = {"source_type": "sample", "source_id": 2}
    made = client.post("/qte/estimates", json=body, headers=CSRF).json()
    url = f"/qte/estimates/{made['id']}"
    (preset,) = client.get(f"{url}/presets", params={"section": "items"}).json()["items"]
    assert (preset["key"], D(preset["amount"])) == ("one", D(5000))
    assert client.get(f"{url}/presets", params={"section": "transport"}).status_code == 422
    wrong = client.post(f"{url}/lines", json={"section": "items", "preset": "x"}, headers=CSRF)
    assert wrong.status_code == 422

    picked = client.post(f"{url}/lines", json={"section": "items", "preset": "one"}, headers=CSRF)
    assert picked.status_code in (200, 201), picked.text
    (line,) = picked.json()["sections"][0]["lines"]
    assert D(line["amount"]) == D(5000) and line["writer"] == "admin1 이름"
    assert "이유를 적어 주세요." in picked.json()["blockers"]
    assert client.post(f"{url}/confirm", headers=CSRF).status_code == 409

    why = next(c for c in line["cells"] if c["field"] == "why")
    saved = client.patch(
        f"{url}/values/{why['id']}", json={"text_value": "단골 거래"}, headers=CSRF
    )
    assert "이유를 적어 주세요." not in saved.json()["blockers"]
    sheet = load_workbook(io.BytesIO(client.get(f"{url}/document.xlsx").content)).active
    assert sheet is not None
    shown = [value for row in sheet.iter_rows(values_only=True) for value in row if value]
    assert "기준 줄" in shown
    assert not {"이유", "고친 사람", "단골 거래", "admin1 이름"} & set(shown)
