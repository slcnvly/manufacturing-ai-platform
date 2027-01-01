"""등급 단가, 두께 바꾸기, 운반비 기준표에서 값을 찾는다 (QTE-03). 값은 모두 DB에 있다.

이 파일은 찾기만 한다. 넣고 고치는 API는 qte_terms_api.py, 도면 규격 → 견적 규격은
qte_site_api.quote_spec_for가 이 파일의 두께 규칙을 함께 쓴다.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import CustomerPriceTerm, GradeRate, MemberSpec, ThicknessRule, TransportRate


@dataclass(frozen=True)
class TermPrice:
    """거래처의 방식으로 찾은 kg 단가. price가 None이면 사람이 넣어야 하고, reason이 까닭이다."""

    price: Decimal | None
    reason: str
    # 타공 여부를 몰라 타공 단가를 넣었다(사람이 확인해야 한다)
    punch_unknown: bool = False


NEGOTIATE = "이 거래처는 견적할 때마다 협의합니다. 협의한 단가를 넣어 주세요."
PUNCH_UNKNOWN = "타공 여부를 몰라 타공 단가를 넣었습니다."


def term_for(db: Session, kind: str, customer_id: int, on: date) -> CustomerPriceTerm | None:
    """견적일에 적용되는 거래처의 방식(적용 시작일이 가장 늦은 줄)."""
    return db.scalar(
        select(CustomerPriceTerm)
        .where(
            CustomerPriceTerm.data_source == kind,
            CustomerPriceTerm.customer_id == customer_id,
            CustomerPriceTerm.valid_from <= on,
        )
        .order_by(CustomerPriceTerm.valid_from.desc())
        .limit(1)
    )


def price_by_term(
    db: Session, kind: str, customer_id: int, shape: str, is_punched: bool | None, on: date
) -> TermPrice | None:
    """거래처의 방식으로 정한 kg 단가. 방식이 등록되지 않은 거래처면 None(전의 방법을 쓴다)."""
    term = term_for(db, kind, customer_id, on)
    if term is None:
        return None
    if term.method == "negotiate":
        return TermPrice(None, NEGOTIATE)
    owner = (
        GradeRate.grade == term.grade
        if term.method == "grade"
        else GradeRate.customer_id == customer_id
    )
    name = f"{term.grade} 등급 단가" if term.method == "grade" else "이 거래처의 단가"
    row = db.scalar(
        select(GradeRate)
        .where(
            GradeRate.data_source == kind,
            owner,
            GradeRate.shape == shape,
            GradeRate.is_punched.is_(is_punched is not False),
            GradeRate.valid_from <= on,
        )
        .order_by(GradeRate.valid_from.desc())
        .limit(1)
    )
    if row is None:
        return TermPrice(None, f"{name}에 이 종류의 값이 없습니다. 단가를 넣어 주세요.")
    reason = f"{name}({row.valid_from.isoformat()}부터)"
    if is_punched is None:
        return TermPrice(row.price_per_kg, f"{reason}. {PUNCH_UNKNOWN}", punch_unknown=True)
    return TermPrice(row.price_per_kg, reason)


@dataclass(frozen=True)
class Thickness:
    """두께 규칙을 적용한 결과. spec이 None이면 그 두께의 규격이 등록되지 않은 것이다."""

    spec: MemberSpec | None
    quote_thickness: Decimal


def thickness_for(
    db: Session, kind: str, drawing: MemberSpec, customer_id: int
) -> Thickness | None:
    """도면 규격의 두께를 견적 두께로 바꾼다. 거래처 규칙 → 기본 규칙. 바꿀 것이 없으면 None."""
    rule = db.scalar(
        select(ThicknessRule)
        .where(
            ThicknessRule.data_source == kind,
            ThicknessRule.is_active.is_(True),
            ThicknessRule.drawing_thickness == drawing.thickness,
            (ThicknessRule.customer_id == customer_id) | ThicknessRule.customer_id.is_(None),
        )
        .order_by(ThicknessRule.customer_id.is_(None))
        .limit(1)
    )
    if rule is None or rule.quote_thickness == drawing.thickness:
        return None
    spec = db.scalar(
        select(MemberSpec)
        .where(
            MemberSpec.data_source == kind,
            MemberSpec.is_active.is_(True),
            MemberSpec.shape == drawing.shape,
            MemberSpec.height == drawing.height,
            MemberSpec.width == drawing.width,
            MemberSpec.thickness == rule.quote_thickness,
        )
        .order_by(MemberSpec.id)
        .limit(1)
    )
    return Thickness(spec, rule.quote_thickness)


def transport_rates(db: Session, kind: str, on: date) -> Sequence[TransportRate]:
    """견적일에 쓸 운반비 기준표: 차종 × 지역마다 적용 시작일이 가장 늦은 줄."""
    latest = (
        select(
            TransportRate.id,
            func.row_number()
            .over(
                partition_by=(TransportRate.vehicle, TransportRate.region),
                order_by=TransportRate.valid_from.desc(),
            )
            .label("rank"),
        )
        .where(TransportRate.data_source == kind, TransportRate.valid_from <= on)
        .subquery()
    )
    return list(
        db.scalars(
            select(TransportRate)
            .join(latest, latest.c.id == TransportRate.id)
            .where(latest.c.rank == 1, TransportRate.is_active.is_(True))
            .order_by(TransportRate.region, TransportRate.vehicle)
        )
    )
