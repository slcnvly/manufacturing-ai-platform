"""회사 기준표 칸과 구매품 단가표의 DB 규칙 (QTE-03, migration 0044). 데이터는 모두 가상이다."""

from decimal import Decimal

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.estimate import ORIGIN_LABELS
from app.models import QuotePartPrice, QuoteWorkStandard
from tests.helpers import create_user


def _standard(user_id: int, **changes: object) -> QuoteWorkStandard:
    values: dict[str, object] = {
        "work_type_code": "W-VIRTUAL",
        "work_type_name": "가상 작업",
        "product_family": "가상 설비",
        "persons": Decimal(1),
        "days": Decimal(1),
        "rate_code": "W-VIRTUAL",
        "data_source": "synthetic",
        "created_by": user_id,
    }
    values.update(changes)
    return QuoteWorkStandard(**values)


def test_qte03_standard_origin_is_allowed_and_labelled(test_engine: Engine) -> None:
    """QTE-03: 견적 값의 출처에 "회사 기준"이 있다(DB 규칙과 화면 말)."""
    assert ORIGIN_LABELS["standard"] == "회사 기준"
    with test_engine.connect() as conn:
        definition = conn.execute(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conname = 'ck_estimate_values_origin'"
            )
        ).scalar_one()
    assert "'standard'" in definition


def test_qte03_work_standard_pricing_defaults_to_md_and_accepts_lot(test_engine: Engine) -> None:
    """QTE-03: 작업량 기준은 기본이 인원 × 일수(md)이고, 금액만 정해진 작업(lot)과 비고를 둘 수 있다."""
    user_id = create_user(test_engine, "std_schema_ok")
    with Session(test_engine) as db:
        plain = _standard(user_id)
        lot = _standard(
            user_id, work_type_code="W-LOT", pricing="lot", memo="가상 비고: lot 1,000원"
        )
        db.add_all([plain, lot])
        db.commit()
        assert (plain.pricing, plain.memo) == ("md", None)
        assert (lot.pricing, lot.memo) == ("lot", "가상 비고: lot 1,000원")


def test_qte03_work_standard_rejects_unknown_pricing(test_engine: Engine) -> None:
    """QTE-03 실패 경로: md·lot 말고는 넣을 수 없다."""
    user_id = create_user(test_engine, "std_schema_bad")
    with Session(test_engine) as db:
        db.add(_standard(user_id, pricing="hour"))
        with pytest.raises(IntegrityError):
            db.commit()


def test_qte03_part_price_allows_blank_price_and_keeps_match_texts(test_engine: Engine) -> None:
    """QTE-03: 구매품 단가표는 단가가 빈 품목(회사도 모름)도 담고, 도면 글자 목록을 지킨다."""
    with Session(test_engine) as db:
        known = QuotePartPrice(
            name="가상 사이트 글라스",
            match_texts=["VIRTUAL SIGHT GLASS", "가상 투시창"],
            unit_price=Decimal(1000),
            vendor="가상상사",
            memo="가상 비고",
            data_source="synthetic",
        )
        unknown = QuotePartPrice(name="가상 베어링", match_texts=[], data_source="synthetic")
        db.add_all([known, unknown])
        db.commit()
        assert known.match_texts == ["VIRTUAL SIGHT GLASS", "가상 투시창"]
        assert (known.price_unit, known.is_active) == ("원/개", True)
        assert unknown.unit_price is None


@pytest.mark.parametrize(
    "changes",
    [
        {"unit_price": Decimal(-1)},
        {"data_source": "reference"},
    ],
)
def test_qte03_part_price_rejects_bad_rows(test_engine: Engine, changes: dict[str, object]) -> None:
    """QTE-03 실패 경로: 음수 단가와 없는 데이터 종류는 넣을 수 없다."""
    values: dict[str, object] = {"name": "가상 플랜지", "data_source": "synthetic"}
    values.update(changes)
    with Session(test_engine) as db:
        db.add(QuotePartPrice(**values))
        with pytest.raises(IntegrityError):
            db.commit()


def test_qte03_part_price_name_is_unique_per_data_source(test_engine: Engine) -> None:
    """QTE-03 실패 경로: 같은 데이터 종류에 같은 품목 이름은 한 줄만."""
    with Session(test_engine) as db:
        db.add(QuotePartPrice(name="가상 맨홀", data_source="synthetic"))
        db.commit()
        db.add(QuotePartPrice(name="가상 맨홀", data_source="synthetic"))
        with pytest.raises(IntegrityError):
            db.commit()
