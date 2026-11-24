"""규칙 원가 → 견적서 (QTE-03). 라우터는 app/qte_quote_doc_api.py.

- 단가 = 규칙 원가 합계(1대, 간접비 포함). 금액 = 단가 × 수량
  (Decimal, 정수 수량이라 추가 반올림 없음).
- 원가가 불완전하면 단가·금액 NULL, cost_status = incomplete,
  메모에 "원가 불완전 … 금액 미확정"과 빠진 입력값.
- 원가 줄 메모(외주 공정 지정 없음 등)가 있으면 needs_review = true, 메모를 그대로 남긴다.
- 견적번호 = 설정 접두어-YYYYMMDD-일련번호(id 5자리) [가정].
  유효기한 = 작성일 + 설정 일수 [가정].
"""

from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import business_settings
from app.config import Settings
from app.models import GeneratedBom, QuoteDocument, RuleQuoteLine
from app.qte_bom import latest_quote

INCOMPLETE_NOTE = "원가 불완전: 빠진 입력값 {count}건 — 단가·금액 미확정"
MAX_NOTES = 20


class QuoteNotFound(Exception):
    pass


def build_notes(lines: list[RuleQuoteLine], complete: bool) -> tuple[list[str], bool]:
    """(견적서 메모, 확인 필요 여부)."""
    missing = list(dict.fromkeys(m for line in lines for m in line.missing))
    review = list(dict.fromkeys(n for line in lines for n in line.notes))
    notes: list[str] = []
    if not complete:
        notes.append(INCOMPLETE_NOTE.format(count=len(missing)) if missing else "원가 불완전")
        notes.extend(missing[:MAX_NOTES])
    notes.extend(f"확인 필요: {n}" for n in review[:MAX_NOTES])
    return notes, bool(review)


def create(
    db: Session,
    settings: Settings,
    bom_id: int,
    user_id: int,
    *,
    quantity: int,
    customer_name: str | None,
    remarks: str | None,
) -> QuoteDocument:
    bom = db.get(GeneratedBom, bom_id)
    rule = latest_quote(db, bom_id)  # 가장 최근 계산으로 견적서를 만든다
    if bom is None or rule is None:
        raise QuoteNotFound
    lines = list(
        db.scalars(
            select(RuleQuoteLine)
            .where(RuleQuoteLine.quote_id == rule.id)
            .order_by(RuleQuoteLine.line_no)
        )
    )
    complete = rule.status == "complete" and rule.total_amount is not None
    notes, needs_review = build_notes(lines, complete)
    today = db.execute(select(func.current_date())).scalar_one()
    assert isinstance(today, date)
    unit_price = rule.total_amount if complete else None
    document = QuoteDocument(
        quote_no=f"TMP-{bom_id}-{user_id}",  # id를 받은 뒤 바꾼다
        bom_id=bom_id,
        rule_quote_id=rule.id,
        file_id=bom.file_id,
        customer_name=customer_name,
        quantity=quantity,
        unit_price=unit_price,
        total_amount=None if unit_price is None else unit_price * quantity,
        cost_status="complete" if complete else "incomplete",
        needs_review=needs_review,
        notes=notes,
        # 유효 기간은 시스템 설정(ADM-04)에서 바꾼 값이 있으면 그 값
        valid_until=today
        + timedelta(days=business_settings.int_value(db, settings, "qte_quote_valid_days")),
        remarks=remarks,
        data_source=bom.data_source,
        created_by=user_id,
    )
    db.add(document)
    db.flush()
    document.quote_no = f"{settings.qte_quote_no_prefix}-{today:%Y%m%d}-{document.id:05d}"
    db.flush()
    return document


def snapshot(document: QuoteDocument) -> dict[str, Any]:
    """감사 로그용(금액 제외)."""
    return {
        "quote_no": document.quote_no,
        "bom_id": document.bom_id,
        "quantity": document.quantity,
        "cost_status": document.cost_status,
        "needs_review": document.needs_review,
    }
