"""답변 숫자 대조 (AGT-01).

최종 답변에 나온 숫자가 이번 질문의 도구 결과(또는 질문 원문)에 실제로 있는 값인지 검사한다.
예외 목록 없이 엄격하게 적용한다(사용자 승인 2026-11-10). 계산이 필요한 값
(합계·건수·전월 대비 차이)은 도구가 결과에 넣으므로,
모델이 직접 계산한 숫자는 근거 없는 숫자로 잡힌다.

정규화: 쉼표 제거, 소수점 끝의 0 제거, 앞자리 0 제거("0071" → "71", "1,200.50" → "1200.5").
부호는 보지 않는다("-120"과 "120 감소"를 같은 값으로 본다).
날짜·시각·코드는 숫자 부분으로 나뉘어 비교된다.
"""

import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation

# 1,234 / 1234.5 / 0071 같은 숫자. 쉼표는 세 자리 묶음일 때만 숫자의 일부로 본다.
NUMBER_PATTERN = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")


def normalize_number(token: str) -> str:
    cleaned = token.replace(",", "")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return cleaned
    if value == value.to_integral_value():
        return str(value.quantize(Decimal(1)))
    return format(value.normalize(), "f")


def numbers_in(text: str) -> set[str]:
    return {normalize_number(m.group(0)) for m in NUMBER_PATTERN.finditer(text)}


def unverified_numbers(answer: str, evidence_texts: Iterable[str]) -> list[str]:
    """답변의 숫자 중 근거 텍스트(도구 결과 JSON, 질문 원문)에 없는 것. 답변 등장 순서."""
    allowed: set[str] = set()
    for text in evidence_texts:
        allowed |= numbers_in(text)
    seen: list[str] = []
    for match in NUMBER_PATTERN.finditer(answer):
        value = normalize_number(match.group(0))
        if value not in allowed and value not in seen:
            seen.append(value)
    return seen
