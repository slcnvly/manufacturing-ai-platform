"""회사가 채워 준 작업량 기준표·구매품 단가표를 견적에 쓰기 (QTE-03, HUB-01).

- ② 제작 작업량 기준: 도면의 설비 종류·크기 구간에 맞는 줄은 "회사 기준"(확실), 크기 값이 없으면
  추정(이유: 기준표에 이 크기 값 없음), 금액만 적힌 작업(lot)은 인원 1 × 일수 1 × 금액(추정).
- ③ 구매품 단가표: 구매품 줄 이름에 표의 글자가 들어 있으면 대표 단가(추정, 비고가 이유),
  단가가 빈 품목은 없음.
데이터는 모두 가상이다(실제 회사 값이 없다).
"""

from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.companies.kyungdong.request_form import (
    SHORT_PARTS,
    SHORT_WORK,
    build_workbook,
    lot_amount,
    match_texts,
    parse_workbook,
    read_workbook,
)
from app.config import get_settings
from app.models import QuotePartPrice, QuoteRate, QuoteWorkStandard
from app.order_excel import UploadLimits
from simulator.kyungdong import company_standards
from tests.companies.kyungdong.test_estimate_structured import structured  # noqa: F401
from tests.companies.kyungdong.test_qte_bom import make_bom, ready_drawing
from tests.companies.kyungdong.test_qte_cost_structure import setup_structured
from tests.flow_helpers import lines_of, make_estimate
from tests.helpers import create_user
from tests.order_helpers import admin_client

MakeClient = Callable[[], TestClient]
LIMITS = UploadLimits(50_000_000, 200, 5000)
D = Decimal


# ---------------------------------------------------------------- 읽기(DB 없음)


def _parsed(work: list[dict[str, Any]], parts: list[dict[str, Any]] | None = None) -> Any:
    data = read_workbook(build_workbook({SHORT_WORK: work, SHORT_PARTS: parts or []}), LIMITS)
    parse_workbook(data)
    return data


def test_qte03_lot_amount_is_read_from_memo() -> None:
    """QTE-03: 비고의 "lot ○○원"에서 대표 금액(첫 금액)을 읽는다. 금액이 없으면 없음."""
    assert lot_amount("lot 425,000원 (300,000~4,000,000원)") == D(425000)
    assert lot_amount("LOT 6,000,000원") == D(6000000)
    assert lot_amount("일수 2~10일, 단가 350,000원") is None
    assert lot_amount("pilot 1,000원") is None  # 낱말 안의 lot은 아니다
    assert lot_amount(None) is None


def test_qte03_short_work_lot_and_blank_persons() -> None:
    """QTE-03: 금액만 적힌 줄은 lot(인원 1 × 일수 1 × 금액, 쓰는 기준), 보통 인원이 빈 줄은 1명."""
    data = _parsed(
        [
            {
                "family": "가상 탱크",
                "size": "500L 미만",
                "work_name": "가상 BENDING",
                "memo": "lot 425,000원 (300,000~4,000,000원)",
            },
            {
                "family": "가상 탱크",
                "size": "500L 미만",
                "work_name": "가상 DESIGN",
                "days": 3,
                "rate": 300_000,
                "memo": "가상: 일수 3~5일",
            },
            {
                "family": "가상 탱크",
                "size": "500L 미만",
                "work_name": "가상 WELDING",
                "quote_persons": "가상 기술자 1, 보조 2",
                "days": 10,
                "rate": 450_000,
            },
            # 비고에 lot 금액이 있어도 인원·일수를 적었으면 인원 × 일수다
            {
                "family": "가상 탱크",
                "size": "500L 미만",
                "work_name": "가상 LASER",
                "persons": 1,
                "days": 2,
                "rate": 200_000,
                "memo": "lot 6,000,000원",
            },
        ]
    )
    rows = [r for r in data.sheets[SHORT_WORK]]
    assert all(not r.errors for r in rows)
    lot, design, welding, laser = (r.values for r in rows)
    assert (lot["pricing"], lot["persons"], lot["days"], lot["rate"]) == ("lot", "1", "1", "425000")
    assert lot["confirmed"] is True and lot["memo"].startswith("lot 425,000원")
    assert (design["pricing"], design["persons"], design["days"]) == ("md", "1", "3")
    assert rows[1].warnings[0]["message"] == "보통 인원이 비어 있어 1명으로 봅니다."
    assert (welding["persons"], welding["confirmed"]) == ("3", True)  # 견적서 인원(1 + 2)
    assert (laser["pricing"], laser["persons"], laser["rate"]) == ("md", "1", "200000")


def test_qte03_short_work_persons_without_days_is_error() -> None:
    """QTE-03 실패 경로: 보통 인원만 적고 일수를 비우면 오류다."""
    row = {"family": "가상 탱크", "size": "500L 미만", "work_name": "가상 W", "persons": 2}
    data = _parsed([row])
    assert "보통 일수도 적어 주세요" in data.sheets[SHORT_WORK][0].errors[0]["message"]


def test_qte03_short_parts_blank_price_is_an_answer() -> None:
    """QTE-03: 단가를 비우고 비고만 적은 품목도 답이다(경고). 아무것도 안 적은 줄은 답이 아니다."""
    data = _parsed(
        [],
        [
            {
                "name": "가상 베어링",
                "spec": "가상 BEARING #6002ZZ / 가상 ROLLER BEARING",
                "memo": "가상: 규격마다 다름",
            },
            {"name": "가상 오링", "spec": "가상 O-RING"},
            {"name": "가상 사이트 글라스(투시창)", "spec": "가상 SIGHT GLASS", "price": 300_000},
        ],
    )
    bearing, oring, glass = (r for r in data.sheets[SHORT_PARTS])
    assert bearing.values["answered"] is True and bearing.values["price"] is None
    assert "단가가 비어 있습니다" in bearing.warnings[0]["message"]
    assert bearing.values["match_texts"] == [
        "가상 베어링",
        "가상 BEARING #6002ZZ",
        "가상 ROLLER BEARING",
    ]
    assert oring.values["answered"] is False
    assert glass.values["match_texts"] == ["가상 사이트 글라스", "투시창", "가상 SIGHT GLASS"]


def test_qte03_match_texts_drop_single_letters_and_duplicates() -> None:
    """QTE-03: 견줄 글자에서 한 글자와 같은 글자는 뺀다."""
    assert match_texts("A·가상 맨홀", "가상 맨홀 / B") == ["가상 맨홀"]
    assert match_texts(None, None) == []


# ---------------------------------------------------------------- 견적 화면


def _bom_facts(engine: Engine, bom_id: int) -> tuple[str, Decimal | None]:
    """테스트 도면 BOM의 제품 종류와 용량(L)."""
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT m.product_family AS family, b.variables->>'capacity_l' AS size "
                "FROM generated_boms b JOIN bom_templates t ON t.id = b.template_id "
                "JOIN product_models m ON m.id = t.model_id WHERE b.id = :id"
            ),
            {"id": bom_id},
        ).one()
    return row.family, (D(row.size) if row.size else None)


def _admin_id(engine: Engine) -> int:
    with engine.connect() as connection:
        found: int = connection.execute(
            text("SELECT id FROM users WHERE role = 'admin' ORDER BY id LIMIT 1")
        ).scalar_one()
    return found


def _add_standard(
    engine: Engine,
    family: str,
    size: tuple[Decimal | None, Decimal | None],
    code: str,
    *,
    pricing: str = "md",
    price: Decimal | None = None,
    memo: str | None = None,
    persons: str = "2",
    days: str = "4",
) -> None:
    labor = get_settings().qte_rate_type_labor
    with Session(engine) as db:
        db.add(
            QuoteWorkStandard(
                work_type_code=code,
                work_type_name=f"가상 {code}",
                product_family=family,
                size_min=size[0],
                size_max=size[1],
                persons=D(1) if pricing == "lot" else D(persons),
                days=D(1) if pricing == "lot" else D(days),
                rate_code=f"{code}-R",
                pricing=pricing,
                memo=memo,
                data_source="synthetic",
                created_by=_admin_id(engine),
            )
        )
        if price is not None:
            db.add(
                QuoteRate(
                    rate_type=labor,
                    target_code=f"{code}-R",
                    unit_price=price,
                    price_unit="원/lot" if pricing == "lot" else "원/md",
                    valid_from=_month_ago(db),
                    data_source="synthetic",
                )
            )
        db.commit()


def _month_ago(db: Session) -> Any:
    """견적일(오늘)보다 앞선 유효 시작일."""
    return db.execute(text("SELECT (now() AT TIME ZONE 'Asia/Seoul')::date - 30")).scalar_one()


def _ready(client: TestClient, engine: Engine) -> tuple[dict[str, Any], str, Decimal | None]:
    setup_structured(client, engine)
    bom = make_bom(client, ready_drawing(client, engine))
    family, size = _bom_facts(engine, bom["id"])
    return bom, family, size


def _work_line(estimate: dict[str, Any], code: str) -> dict[str, dict[str, Any]]:
    line = next(x for x in lines_of(estimate, "fabrication") if x["line_key"] == f"work:{code}")
    return {cell["field"]: cell for cell in line["cells"]}


def test_qte03_standard_for_drawing_size_is_company_standard(
    make_client: MakeClient,
    test_engine: Engine,
    structured: None,  # noqa: F811
) -> None:
    """QTE-03: 도면의 설비 종류·크기 구간에 맞는 줄은 인원·일수·하루 단가가 "회사 기준"(확실)."""
    client = admin_client(make_client, test_engine)
    bom, family, size = _ready(client, test_engine)
    assert size is not None, "테스트 도면에서 용량을 읽어야 한다"
    _add_standard(test_engine, family, (size - 1, size + 1), "VS-FIT", price=D(350000))
    _add_standard(test_engine, family, (None, None), "VS-FIT", persons="9", days="9")
    made = make_estimate(client, "bom", bom["id"])
    cells = _work_line(made, "VS-FIT")
    assert cells["name"]["text_value"] == "가상 VS-FIT"
    for field, value in (("persons", 2), ("days", 4), ("day_rate", 350000)):
        cell = cells[field]
        assert (cell["state"], cell["origin"], D(cell["value"])) == ("sure", "standard", D(value))
    assert client.get("/qte/estimate-kit").json()["origin_labels"]["standard"] == "회사 기준"
    line = next(x for x in lines_of(made, "fabrication") if x["line_key"] == "work:VS-FIT")
    assert D(line["amount"]) == D(2 * 4 * 350000)


def test_qte03_standard_without_size_row_stays_estimated_with_reason(
    make_client: MakeClient,
    test_engine: Engine,
    structured: None,  # noqa: F811
) -> None:
    """QTE-03: 그 크기의 줄이 없어 "크기 모름" 줄을 쓰면 추정이고, 확인 목록에 이유가 보인다."""
    client = admin_client(make_client, test_engine)
    bom, family, size = _ready(client, test_engine)
    assert size is not None
    # 다른 크기 구간의 줄만 있고, 이 도면 크기에는 "크기 모름" 줄만 맞는다
    _add_standard(test_engine, family, (size + 1, None), "VS-GAP", persons="7")
    unknown = (None, None)
    _add_standard(test_engine, family, unknown, "VS-GAP", price=D(250000), persons="1", days="3")
    made = make_estimate(client, "bom", bom["id"])
    cells = _work_line(made, "VS-GAP")
    persons = cells["persons"]
    assert (persons["state"], D(persons["value"])) == ("estimated", D(1))
    assert f"기준표에 이 크기({size.normalize():f}L) 값이 없어" in persons["reason"]
    # 하루 단가는 단가 기준의 값이지만 회사 기준(크기 맞음)은 아니다
    assert (cells["day_rate"]["state"], cells["day_rate"]["origin"]) == ("sure", "read")
    reasons = [item.get("why") or item.get("reason") or "" for item in made["checklist"]]
    assert any("기준표에 이 크기" in reason for reason in reasons)


def test_qte03_lot_work_is_estimated_one_by_one(
    make_client: MakeClient,
    test_engine: Engine,
    structured: None,  # noqa: F811
) -> None:
    """QTE-03: 금액만 적힌 작업(lot)은 인원 1 × 일수 1 × lot 금액이고, 비고가 이유인 추정이다."""
    client = admin_client(make_client, test_engine)
    bom, family, _size = _ready(client, test_engine)
    memo = "lot 400,000원 (가상 범위 200,000~900,000원)"
    unknown = (None, None)
    _add_standard(test_engine, family, unknown, "VS-LOT", pricing="lot", price=D(400000), memo=memo)
    _add_standard(test_engine, family, unknown, "VS-NOLOT", pricing="lot", memo="lot 1원")
    made = make_estimate(client, "bom", bom["id"])
    cells = _work_line(made, "VS-LOT")
    assert cells["name"]["text_value"] == "가상 VS-LOT (lot)"
    for field, value in (("persons", 1), ("days", 1), ("day_rate", 400000)):
        cell = cells[field]
        assert (cell["state"], cell["origin"]) == ("estimated", "standard")
        assert D(cell["value"]) == D(value)
        assert "금액만 적힌 작업(lot)" in cell["reason"] and memo in cell["reason"]
    # 실패 경로: lot 금액이 단가 기준에 없으면 없음(0으로 계산)
    missing = _work_line(made, "VS-NOLOT")["day_rate"]
    assert (missing["state"], missing["value"]) == ("missing", None)


def _purchase_line(estimate: dict[str, Any]) -> dict[str, dict[str, Any]]:
    line = lines_of(estimate, "purchase")[0]
    return {cell["field"]: cell for cell in line["cells"]}


def _drop_purchase_rate(engine: Engine, estimate: dict[str, Any]) -> str:
    """구매품 줄의 이름(품명). 그 품목의 단가 기준을 다른 코드로 옮겨 단가 기준에 없게 한다.

    (지난 원가 계산 줄이 그 단가를 가리켜 지울 수는 없다.)
    """
    name: str = _purchase_line(estimate)["name"]["text_value"]
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE quote_rates SET target_code = 'GONE-' || target_code WHERE target_code IN "
                "(SELECT item_code FROM items WHERE material_form LIKE '구매품%')"
            )
        )
    return name


def test_qte03_part_price_fills_purchase_as_estimate_with_memo(
    make_client: MakeClient,
    test_engine: Engine,
    structured: None,  # noqa: F811
) -> None:
    """QTE-03: 구매품 줄 이름에 단가표의 글자가 들어 있으면 대표 단가(추정, 이유 = 비고)."""
    client = admin_client(make_client, test_engine)
    bom, _family, _size = _ready(client, test_engine)
    name = _drop_purchase_rate(test_engine, make_estimate(client, "bom", bom["id"]))
    word = name.split("·")[-1].strip()
    with Session(test_engine) as db:
        db.add_all(
            [
                QuotePartPrice(
                    name="가상 다른 품목",
                    match_texts=["가상 없는 글자"],
                    unit_price=D(1),
                    data_source="synthetic",
                ),
                QuotePartPrice(
                    name="가상 구매품",
                    match_texts=[word],
                    unit_price=D(123000),
                    vendor="가상상사",
                    memo="가상: 규격마다 다름",
                    data_source="synthetic",
                ),
            ]
        )
        db.commit()
    price = _purchase_line(make_estimate(client, "bom", bom["id"]))["unit_price"]
    assert (price["state"], price["origin"]) == ("estimated", "standard")
    assert D(price["value"]) == D(123000)
    assert "회사 단가표 '가상 구매품'의 대표 단가" in price["reason"]
    assert "가상: 규격마다 다름" in price["reason"]


def test_qte03_part_without_price_stays_missing(
    make_client: MakeClient,
    test_engine: Engine,
    structured: None,  # noqa: F811
) -> None:
    """QTE-03: 단가표에서 단가가 빈 품목은 지난 견적이 있어도 없음(빨간 칸)으로 남는다."""
    client = admin_client(make_client, test_engine)
    bom, _family, _size = _ready(client, test_engine)
    name = _drop_purchase_rate(test_engine, make_estimate(client, "bom", bom["id"]))
    with Session(test_engine) as db:
        db.add(
            QuotePartPrice(
                name="가상 단가 모름",
                match_texts=[name.split("·")[-1].strip()],
                memo="가상: 규격마다 다름",
                data_source="synthetic",
            )
        )
        db.commit()
    price = _purchase_line(make_estimate(client, "bom", bom["id"]))["unit_price"]
    assert (price["state"], price["value"]) == ("missing", None)
    assert "회사 단가표에 '가상 단가 모름'의 단가가 비어 있습니다" in price["reason"]


def test_qte03_part_price_does_not_override_rate_or_unrelated_lines(
    make_client: MakeClient,
    test_engine: Engine,
    structured: None,  # noqa: F811
) -> None:
    """QTE-03 실패 경로: 단가 기준에 있는 품목은 그 단가(확실)가 먼저고, 안 맞는 글자는 안 쓴다."""
    client = admin_client(make_client, test_engine)
    bom, _family, _size = _ready(client, test_engine)
    first = _purchase_line(make_estimate(client, "bom", bom["id"]))
    word = first["name"]["text_value"].split("·")[-1].strip()
    with Session(test_engine) as db:
        db.add(
            QuotePartPrice(
                name="가상 구매품", match_texts=[word], unit_price=D(1), data_source="synthetic"
            )
        )
        db.add(
            QuotePartPrice(
                name="가상 무관",
                match_texts=["가상 맞지 않는 글자"],
                unit_price=D(2),
                data_source="synthetic",
            )
        )
        db.commit()
    again = _purchase_line(make_estimate(client, "bom", bom["id"]))["unit_price"]
    before = first["unit_price"]
    assert (again["state"], again["value"]) == (before["state"], before["value"])
    assert again["origin"] != "standard"


# ---------------------------------------------------------------- 가상 회사 기준표 생성기


def test_qte03_virtual_company_table_seeds_and_is_idempotent(test_engine: Engine) -> None:
    """QTE-03: 가상 회사 기준표는 가져오기와 같은 코드로 ②·③을 넣고, 다시 돌려도 바뀌지 않는다."""
    admin = _create_admin(test_engine)
    with Session(test_engine) as db:
        first = company_standards.seed(db, get_settings(), admin)
        db.commit()
    assert first[SHORT_WORK] == {"insert": 7} and first[SHORT_PARTS] == {"insert": 2}
    with Session(test_engine) as db:
        again = company_standards.seed(db, get_settings(), admin)
        db.commit()
    assert again[SHORT_WORK] == {"unchanged": 7} and again[SHORT_PARTS] == {"unchanged": 2}
    with test_engine.connect() as connection:
        lot = connection.execute(
            text(
                "SELECT persons, days, pricing, is_active FROM quote_work_standards "
                "WHERE work_type_name = 'BENDING & PRESSING'"
            )
        ).one()
        blank = connection.execute(
            text("SELECT unit_price FROM quote_part_prices WHERE name = '베어링'")
        ).scalar_one()
        # 2026-12-23 PM 결정: 화면에 나오는 이름·비고·구입처에 종류 표시가 없다
        work_shown = connection.execute(
            text(
                "SELECT string_agg(concat_ws(' ', work_type_name, memo), ' ') "
                "FROM quote_work_standards"
            )
        ).scalar_one()
        part_shown = connection.execute(
            text(
                "SELECT string_agg(concat_ws(' ', name, vendor, memo, match_texts::text), ' ') "
                "FROM quote_part_prices"
            )
        ).scalar_one()
    assert tuple(lot) == (D(1), D(1), "lot", True) and blank is None
    for shown in (work_shown, part_shown):
        assert shown and "가상" not in shown and "synthetic" not in shown.lower()


def test_qte03_virtual_company_table_refuses_real_environment(test_engine: Engine) -> None:
    """QTE-03 실패 경로: 실제 데이터 환경에서는 가상 기준표를 넣지 않는다."""
    admin = _create_admin(test_engine)
    real = get_settings().model_copy(update={"data_kind": "real"})
    with Session(test_engine) as db:
        with pytest.raises(ValueError, match="synthetic"):
            company_standards.seed(db, real, admin)
    with test_engine.connect() as connection:
        count = connection.execute(text("SELECT count(*) FROM quote_work_standards")).scalar_one()
    assert count == 0


def _create_admin(engine: Engine) -> int:
    return create_user(engine, "std_admin", role="admin")
