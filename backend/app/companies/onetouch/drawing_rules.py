"""도면 규칙 모듈(이 회사 전용). 추출 자식 프로세스(app.cad_extract)가 이 모듈만 불러 쓴다.

이 회사는 도면 한 장에서 항목 값을 읽지 않는다(읽는 항목 없음). 현장 도면의 부재 줄만 뽑는다.
- member_lines(doc), MEMBER_RULE_VERSION: 부재 줄 규칙(member_rules.py)
- rule_features / table_value / TABLE_NUMBER_FEATURES: 추출 프로그램이 부르는 자리
  (읽는 항목이 없어 비어 있다)
"""

from typing import Any

from app.companies.onetouch.member_rules import MEMBER_RULE_VERSION as MEMBER_RULE_VERSION
from app.companies.onetouch.member_rules import member_lines as member_lines

TABLE_NUMBER_FEATURES: frozenset[str] = frozenset()


def rule_features(texts: list[Any], dims: list[Any]) -> dict[str, dict[str, Any]]:
    """글자 규칙으로 읽는 항목: 없다."""
    return {}


def table_value(feature: str, text: str, unit: str) -> tuple[str | None, str | None]:
    """표 칸의 값을 항목 값으로 해석: 읽는 항목이 없다."""
    return None, None
