"""자동 테스트 전용 회사의 도면 글자 규칙(실제 회사 규칙이 아니다).

추출 자식 프로세스가 모듈 이름(tests.company_fixtures.testco.drawing_rules)으로 불러 쓴다.
"""

import re
from decimal import Decimal
from typing import Any

from app.cad_extract import MISSING, NUM, TextItem, _feature, _keyword, _number_feature, _scan

WIDTH_PAT = re.compile(r"\bW\s*=\s*" + NUM)
LENGTH_PAT = re.compile(r"\bL\s*=\s*" + NUM)
MATERIAL_PAT = re.compile(r"\bMAT\s*:\s*([A-Z0-9-]+)")
COVER_PAT = re.compile(r"COVER", re.I)
TABLE_NUMBER_FEATURES = frozenset({"panel_width_mm"})


def _material(texts: list[TextItem]) -> dict[str, Any]:
    for item in texts:
        match = MATERIAL_PAT.search(item.text)
        if match:
            return _feature(match.group(1), None, "text_rule", "medium", evidence=[])
    return dict(MISSING)


def rule_features(
    texts: list[TextItem], dims: list[tuple[int, float, str]]
) -> dict[str, dict[str, Any]]:
    return {
        "material": _material(texts),
        "panel_width_mm": _number_feature(_scan(texts, WIDTH_PAT), "medium"),
        "panel_length_mm": _number_feature(_scan(texts, LENGTH_PAT), "medium"),
        "has_cover": _keyword(texts, COVER_PAT),
    }


def table_value(feature: str, text: str, unit: str) -> tuple[str | None, str | None]:
    if feature == "panel_width_mm":
        try:
            return None, f"{Decimal(text.strip()).normalize():f}"
        except ArithmeticError:
            return None, None
    return None, None
