"""규칙 원가 → 견적서 (QTE-03). 라우터는 app/qte_quote_doc_api.py.

- 견적 구조의 견적서에는 금액 구성(본체와 그 안의 원재료비·구매품·제작비·제어반, 운반·설치,
  일반관리비, 기업이윤, 합계 밖 추가 옵션)을 1대 기준으로 함께 남긴다(build_breakdown).
- 단가 = 규칙 원가 합계(1대, 간접비 포함). 금액 = 단가 × 수량
  (Decimal, 정수 수량이라 추가 반올림 없음).
- 원가가 불완전하면 단가·금액 NULL, cost_status = incomplete,
  메모에 "원가 불완전 … 금액 미확정"과 빠진 입력값.
- 원가 줄 메모(외주 공정 지정 없음 등)가 있으면 needs_review = true, 메모를 그대로 남긴다.
- 견적번호 = 설정 접두어-YYYYMMDD-일련번호(id 5자리) [가정].
  유효기한 = 작성일 + 설정 일수 [가정].
"""

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import business_settings
from app.config import Settings
from app.models import GeneratedBom, QuoteDocument, RuleQuote, RuleQuoteLine
from app.qte_bom import latest_quote
from app.trace import local_date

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


# 견적서의 금액 구성: (코드, 이름, 원가 줄 종류, 본체 안의 항목인가)
BREAKDOWN_SECTIONS: tuple[tuple[str, str, str, bool], ...] = (
    ("material", "원재료비", "material", True),
    ("purchase", "구매품·부속", "purchase", True),
    ("fabrication", "제작비", "fabrication", True),
    ("control_panel", "제어반", "control_panel", True),
    ("transport", "운반·설치", "transport", False),
    ("admin", "일반관리비", "admin", False),
    ("profit", "기업이윤", "profit", False),
)


def _text(value: Decimal | None) -> str | None:
    return None if value is None else f"{value.normalize():f}"


def build_breakdown(rule: RuleQuote, lines: list[RuleQuoteLine]) -> dict[str, Any]:
    """견적 구조 원가의 금액 구성(1대 기준). 금액을 못 구한 항목은 null(0으로 적지 않는다)."""
    if rule.structure != "quote_structure":
        return {}
    items: list[dict[str, Any]] = []
    for code, label, kind, in_body in BREAKDOWN_SECTIONS:
        rows = [line for line in lines if line.kind == kind]
        if not rows:
            continue
        amounts = [line.amount for line in rows if line.amount is not None]
        total = sum(amounts, Decimal(0)) if len(amounts) == len(rows) else None
        if kind in ("admin", "profit") and rows[0].unit_price is not None:
            label = f"{label} {rows[0].unit_price.normalize():f}%"
        items.append({"code": code, "label": label, "amount": _text(total), "in_body": in_body})
    options = [
        {"label": line.description, "amount": _text(line.amount)}
        for line in lines
        if line.kind == "option"
    ]
    return {
        "body_amount": _text(rule.subtotal_amount),
        "items": items,
        "options": options,
        "total_amount": _text(rule.total_amount),
    }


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
    # 작성일은 업무 시간대의 날짜다(DB 시간대의 날짜를 쓰면 자정~오전에 하루 어긋난다)
    today = db.execute(select(local_date(func.now()))).scalar_one()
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
        breakdown=build_breakdown(rule, lines),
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
