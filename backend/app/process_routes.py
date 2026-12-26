"""제품에 따라 다른 공정 순서 (PRC-01, PRC-03, DSH-01).

회사 프로필의 process_routes에 제품마다 거치는 공정을 순서대로 둔다. 맞는 순서가 없는 제품과
이 설정이 없는 회사는 표준 공정을 모두 거친다. 제품은 규격의 모양(부재 규격으로 만든 건)으로 보고,
규격이 없으면 제품 이름으로 본다.
이미 적힌 실적은 순서에 없는 공정이어도 숨기지 않는다(적힌 사실이 우선이다).
"""

from collections.abc import Iterable
from typing import Any

from sqlalchemy import and_, false, not_, or_, select
from sqlalchemy.orm import Session

from app.company import CompanyProfile, ProcessRoute, StandardProcess
from app.models import MemberSpec, ProductionOrder

NOT_IN_ROUTE = "이 제품은 거치지 않는 공정입니다. 공정을 다시 골라 주세요."


def route_for(
    profile: CompanyProfile, product_name: str, shape: str | None = None
) -> ProcessRoute | None:
    """이 제품의 공정 순서. 모양을 알면 모양으로, 모르면 제품 이름에 든 말로 찾는다."""
    for route in profile.process_routes:
        if shape is not None:
            if shape in route.shapes:
                return route
        elif any(word in product_name for word in route.words):
            return route
    return None


def processes_of(
    profile: CompanyProfile, product_name: str, shape: str | None = None
) -> tuple[StandardProcess, ...]:
    """이 제품이 거치는 표준 공정(순서대로)."""
    route = route_for(profile, product_name, shape)
    if route is None:
        return profile.standard_processes
    by_code = {p.code: p for p in profile.standard_processes}
    return tuple(by_code[code] for code in route.process_codes)


def processes_for_order(
    db: Session, profile: CompanyProfile, order: ProductionOrder
) -> tuple[StandardProcess, ...]:
    if not profile.process_routes:
        return profile.standard_processes
    shape = None
    if order.spec_id is not None:
        shape = db.scalar(select(MemberSpec.shape).where(MemberSpec.id == order.spec_id))
    return processes_of(profile, order.product_name, shape)


def spec_shapes(db: Session, orders: Iterable[ProductionOrder]) -> dict[int, str]:
    """여러 건을 한 번에 볼 때 쓰는 규격 번호 → 모양."""
    ids = {o.spec_id for o in orders if o.spec_id is not None}
    if not ids:
        return {}
    rows = db.execute(select(MemberSpec.id, MemberSpec.shape).where(MemberSpec.id.in_(ids)))
    return {spec_id: shape for spec_id, shape in rows}


def passes_through(profile: CompanyProfile, process_code: str) -> Any:
    """이 공정을 거치는 건인가(ProductionOrder에 거는 조건). route_for와 같은 순서로 본다."""
    skipped: list[Any] = []
    earlier: Any = false()
    for route in profile.process_routes:
        named = and_(
            ProductionOrder.spec_id.is_(None),
            or_(false(), *(ProductionOrder.product_name.contains(w) for w in route.words)),
        )
        shaped = ProductionOrder.spec_id.in_(
            select(MemberSpec.id).where(MemberSpec.shape.in_(route.shapes))
        )
        # IN은 값이 비면(NULL) 참도 거짓도 아니므로 spec_id가 있을 때만 본다
        matched = or_(named, and_(ProductionOrder.spec_id.is_not(None), shaped))
        if process_code not in route.process_codes:
            skipped.append(and_(matched, not_(earlier)))
        earlier = or_(earlier, matched)
    return not_(or_(false(), *skipped))
