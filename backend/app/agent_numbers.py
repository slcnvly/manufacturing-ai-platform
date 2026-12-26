"""답변 숫자 대조 (AGT-01).

최종 답변에 나온 숫자가 이번 질문의 도구 결과 "값 필드"(또는 질문 원문)에
실제로 있는 값인지 검사한다.
예외 목록 없이 엄격하게 적용한다(사용자 승인 2026-11-10). 계산이 필요한 값
(합계·건수·전월 대비 차이)은 도구가 결과에 넣으므로,
모델이 직접 계산한 숫자는 근거 없는 숫자로 잡힌다.

근거로 쓰는 숫자(값 필드): 건수(count 등), 합계·수량, 행 수, 날짜·시각.
근거로 쓰지 않는 숫자:
- 식별자 필드(ID·행 번호·배치 ID·라인 번호, IDENTIFIER_KEYS):
  틀린 건수가 우연히 ID와 같아도 통과하지 않게 한다.
  답변에서 식별자는 "#번호" 형식으로 언급한다(시스템 지시).
  "#번호"가 결과의 식별자와 같으면 대조에서 뺀다.
- 코드·이름 문자열(수주번호, 거래처코드, 파일명 등, CODE_KEYS) 안의 숫자:
  답변에 그 문자열이 그대로 있으면 문자열째 대조에서 빼고,
  그 숫자를 다른 값의 근거로 쓰지 않는다("0071"이 71건의 근거가 되지 않는다).

정규화: 쉼표 제거, 소수점 끝의 0 제거, 앞자리 0 제거("1,200.50" → "1200.5").
부호는 보지 않는다("-120"과 "120 감소"를 같은 값으로 본다).
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

# 1,234 / 1234.5 / 0071 같은 숫자. 쉼표는 세 자리 묶음일 때만 숫자의 일부로 본다.
NUMBER_PATTERN = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
# 날짜·월·시각 값(문자열이어도 값 필드로 본다): 2026-10, 2026-10-05, 2026-10-05 09:30
DATE_VALUE_PATTERN = re.compile(r"^\d{4}-\d{2}(-\d{2})?( \d{2}:\d{2})?$")
# 답변에서 식별자를 언급하는 형식: "#12", "# 12"
ID_REFERENCE_PATTERN = re.compile(r"#\s?(\d+)")

# 식별자 필드: 숫자를 근거로 쓰지 않는다.
IDENTIFIER_KEYS = frozenset(
    {
        "id",
        "ids",
        "sales_order_id",
        "batch_id",
        "row_number",
        "line_no",
        "evidence_sales_order_ids",
        "chunk_seq",
    }
)
# 코드·이름·문구 필드: 안의 숫자를 근거로 쓰지 않는다(답변의 같은 문자열은 대조에서 뺀다).
CODE_KEYS = frozenset(
    {
        "order_no",
        "customer_code",
        "item_code",
        "code",
        "key",
        "label",
        "name",
        "customer_name",
        "item_name",
        "file_name",
        "uploaded_by",
        "field",
        "message",
        "query",
        # 2차 도구(클레임·LOT 추적·리드타임·견적 설명·납기 위험)의 번호·이름·문구 필드
        "number",
        "claim_no",
        "product_lot_no",
        "shipment_no",
        "work_order_no",
        "lot_no",
        "quote_no",
        "drawing_no",
        "drawing_file_name",
        "mill_cert_no",
        "model_code",
        "product_name",
        "supplier_name",
        "vendor_name",
        "material_grade",
        "spec",
        "description",
        "details",
        "inspector",
        "definition",
        "note",
        "share_basis",
        "review_notes",
        "missing",
        "reason_text",
        "process_code",
        "process_name",
        "current_process_name",
        "packing_process_name",
        "cause_process_name",
        "inspection_name",
        "not_passed_inspections",
        "claim_type",
        "claim_type_name",
        # 3차 도구(문서 검색)의 문서번호·제목·절 제목·개정
        "doc_no",
        "doc_type_name",
        "title",
        "section",
        # 현황·견적 목록 도구의 번호와 이름(agent_tools_status.py)
        "estimate_no",
        "target_no",
        "product_lot_nos",
        "site_name",
        "defect_type",
        "date_check_needed_orders",
    }
)
# 절 제목은 "문서 제목 › 1. 절 제목"처럼 이어 붙인 글자라, 답변이 한 토막만 옮겨도 대조에서 빼도록
# 토막마다 따로 담는다. 개정 번호는 코드가 아니라 값으로 둔다("1" 같은 한 글자를 답변 전체에서
# 지우면 다른 숫자가 깨진다).
SECTION_KEY = "section"
SECTION_SEPARATOR = " › "
# 문서 본문 필드: 안에 적힌 숫자를 모두 근거 값으로 인정하고, 어느 문서의 어느 부분인지 함께 남긴다
# (사용자 결정 2026-11-23).
DOCUMENT_TEXT_KEY = "excerpt"
DOCUMENT_SOURCE_KEYS = ("doc_no", "revision", "title", "section", "chunk_seq")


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


@dataclass
class Evidence:
    """이번 질문의 근거 숫자 모음."""

    values: set[str] = field(default_factory=set)
    identifiers: set[str] = field(default_factory=set)
    code_strings: set[str] = field(default_factory=set)
    # 문서 검색으로 받은 부분: (문서번호·개정·제목·절·순서, 그 부분에 적힌 숫자)
    documents: list[tuple[dict[str, Any], set[str]]] = field(default_factory=list)

    def add_text(self, text: str) -> None:
        """질문 원문: 안의 숫자를 모두 값으로 본다(현재 시각은 근거가 아니다)."""
        self.values |= numbers_in(text)

    def add_tool_output(self, output: Any, key: str | None = None) -> None:
        """도구 결과(JSON 구조)를 필드 이름 기준으로 나눠 담는다."""
        if isinstance(output, dict):
            excerpt = output.get(DOCUMENT_TEXT_KEY)
            if isinstance(excerpt, str) and "doc_no" in output:
                found = numbers_in(excerpt)
                self.values |= found
                source = {k: output.get(k) for k in DOCUMENT_SOURCE_KEYS}
                if all(source != seen for seen, _ in self.documents):
                    self.documents.append((source, found))
            for k, v in output.items():
                self.add_tool_output(v, str(k))
        elif isinstance(output, list):
            for v in output:
                self.add_tool_output(v, key)
        elif isinstance(output, bool) or output is None:
            return
        elif key in IDENTIFIER_KEYS:
            self.identifiers |= numbers_in(str(output))
        elif isinstance(output, str) and DATE_VALUE_PATTERN.match(output):
            self.values |= numbers_in(output)
        elif key in CODE_KEYS:
            if isinstance(output, str) and NUMBER_PATTERN.search(output):
                self.code_strings.add(output)
                if key == SECTION_KEY:
                    self.code_strings |= {
                        part
                        for part in output.split(SECTION_SEPARATOR)
                        if NUMBER_PATTERN.search(part)
                    }
        elif isinstance(output, int | float | Decimal) or (
            isinstance(output, str) and NUMBER_PATTERN.fullmatch(output.lstrip("-"))
        ):
            self.values |= numbers_in(str(output))


def unverified_numbers(answer: str, evidence: Evidence) -> list[str]:
    """답변의 숫자 중 근거 값에 없는 것. 답변 등장 순서, 중복 없이."""
    text = answer
    # 결과에 있는 코드·이름 문자열을 그대로 쓴 부분은 대조에서 뺀다(긴 문자열부터).
    for code in sorted(evidence.code_strings, key=len, reverse=True):
        text = text.replace(code, " ")
    # "#번호" 형식으로 언급한 결과 식별자는 대조에서 뺀다.
    text = ID_REFERENCE_PATTERN.sub(
        lambda m: " " if normalize_number(m.group(1)) in evidence.identifiers else m.group(0),
        text,
    )
    seen: list[str] = []
    for match in NUMBER_PATTERN.finditer(text):
        value = normalize_number(match.group(0))
        if value not in evidence.values and value not in seen:
            seen.append(value)
    return seen


def document_sources(answer: str, evidence: Evidence) -> list[dict[str, Any]]:
    """문서 검색으로 받은 부분마다, 답변의 숫자 가운데 그 부분에 적혀 있는 것을 붙여 돌려준다."""
    in_answer = [normalize_number(m.group(0)) for m in NUMBER_PATTERN.finditer(answer)]
    sources: list[dict[str, Any]] = []
    for source, found in evidence.documents:
        numbers = [n for n in dict.fromkeys(in_answer) if n in found]
        sources.append({**source, "numbers": numbers})
    return sources
