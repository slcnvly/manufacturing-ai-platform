"""도면 글자·도형 규칙(이 회사 전용): 롤포밍 제품 도면의 재질·두께·길이·단면 치수와 홀·슬롯 수.

추출 자식 프로세스(app.cad_extract, app.cad_pdf)가 이 모듈만 불러 쓴다(DB·설정을 읽지 않는다).
근거: 사업계획서 31쪽 "객체 정보(홀, 슬롯, 길이, 형상, 치수, 재질, 두께)".
규칙은 모두 [가정]이다. 실제 도면을 받지 못해 가상 도면(simulator/onetouch/cad.py)의 적는 방식에
맞춰 지었다. 실제 도면의 표기·레이어 규칙이 오면 다시 정한다. 인식 정확도는 주장하지 않는다.

- rule_features(texts, dims): 글자 규칙으로 찾은 항목별 결과
- geometry_features(doc, current): 도형으로 센 항목(홀 = 원, 슬롯 = SLOT 레이어의 닫힌 선). DXF만
- table_value(feature, text, unit): 표 칸의 값 글자를 항목 값으로 해석
"""

import re
from decimal import Decimal
from typing import Any

from app.cad_extract import (
    EVIDENCE_LIMIT,
    MISSING,
    NUM,
    Found,
    TextItem,
    _evidence,
    _feature,
    _number,
    _number_feature,
    _scan,
)

# 현장 도면의 부재 줄 규칙(추출 프로그램이 이 모듈에서 member_lines 를 찾는다)
from app.companies.onetouch.member_rules import MEMBER_RULE_VERSION as MEMBER_RULE_VERSION
from app.companies.onetouch.member_rules import member_lines as member_lines

MATERIAL_PAT = re.compile(
    r"\b(SGCC|SGHC|SECC|SPCC|SPHC|SS\s?400|SUS\s?304L?|SUS\s?316L?|AL\s?\d{4})\b", re.I
)
THICKNESS_PAT = re.compile(
    r"(?<![A-Za-z0-9.])(?:T\s*[=:]\s*(\d{1,2}(?:\.\d{1,2})?)|(\d{1,2}(?:\.\d{1,2})?)\s*T)(?![A-Za-z0-9])"
)
LENGTH_PAT = re.compile(r"(?<![A-Za-z])(?:L|LENGTH|길이)\s*[=:]\s*" + NUM, re.I)
WIDTH_PAT = re.compile(r"(?<![A-Za-z])W\s*[=:]\s*" + NUM)
HEIGHT_PAT = re.compile(r"(?<![A-Za-z])H\s*[=:]\s*" + NUM)
# 단면 치수 "41x41", "41 X 21"
SECTION_PAT = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d)?)\s*[xX×]\s*(\d{1,3}(?:\.\d)?)(?![\d.])")
# 홀: "12-Ø9", "HOLE 12EA", "홀 12개"
HOLE_PAT = re.compile(r"(\d{1,3})\s*-\s*[ØΦφ]|(?:HOLES?|홀)\s*[:=]?\s*(\d{1,3})", re.I)
SLOT_PAT = re.compile(r"(\d{1,3})\s*-\s*SLOT|(?:SLOTS?|슬롯)\s*[:=]?\s*(\d{1,3})", re.I)
# 형상(제품군) 이름. 값은 회사 프로필의 제품군 이름과 같다(15쪽)
SHAPES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("잔넬", re.compile(r"잔넬|(?<![A-Z-])CHANNEL", re.I)),
    ("T바", re.compile(r"T\s?바|T-?BAR", re.I)),
    ("각관", re.compile(r"각관|SQUARE\s*(?:PIPE|TUBE)", re.I)),
    ("C형강", re.compile(r"C\s?형강|C-?STEEL|LIP\s*CHANNEL", re.I)),
)
THICKNESS_RANGE = (Decimal("0.3"), Decimal("12"))
MIN_LENGTH_MM = Decimal(100)
HOLE_LAYER = re.compile(r"HOLE|홀", re.I)
SLOT_LAYER = re.compile(r"SLOT|슬롯", re.I)
TABLE_NUMBER_FEATURES = frozenset({"thickness_mm", "cut_length_mm"})


def _first_group(found: Found, texts: list[TextItem], pattern: re.Pattern[str]) -> Found:
    """여러 묶음 가운데 값이 있는 첫 묶음을 값으로 받는다."""
    for item in texts:
        for match in pattern.finditer(item.text):
            raw = next((g for g in match.groups() if g), None)
            value = _number(raw) if raw else None
            if value is not None:
                found.add(value, item)
    return found


def _material(texts: list[TextItem]) -> dict[str, Any]:
    found = Found()
    for item in texts:
        for match in MATERIAL_PAT.finditer(item.text):
            found.add(re.sub(r"\s", "", match.group(1)).upper(), item)
    best = found.best()
    if best is None:
        return dict(MISSING)
    return _feature(best, None, "text_rule", "medium", found, best)


def _thickness(texts: list[TextItem]) -> dict[str, Any]:
    found = _first_group(Found(), texts, THICKNESS_PAT)
    low, high = THICKNESS_RANGE
    found.hits = [h for h in found.hits if low <= Decimal(h[0]) <= high]
    return _number_feature(found, "medium")


def _length(texts: list[TextItem], dims: list[tuple[int, float, str]]) -> dict[str, Any]:
    found = _scan(texts, LENGTH_PAT)
    found.hits = [h for h in found.hits if Decimal(h[0]) >= MIN_LENGTH_MM]
    if found.hits:
        return _number_feature(found, "medium")
    # 글자가 없으면 가장 긴 직선 치수를 절단 길이로 본다(낮은 신뢰도)
    linear = [(m, handle) for dimtype, m, handle in dims if dimtype in (0, 1) and m >= 100]
    if not linear:
        return dict(MISSING)
    measurement, handle = max(linear)
    value = _number(str(round(measurement, 1)))
    if value is None:
        return dict(MISSING)
    by_dim = Found()
    by_dim.add(value, TextItem(f"DIMENSION {value}", handle, 0.0, 0.0, ""))
    return _number_feature(by_dim, "low", "dimension")


def _section(texts: list[TextItem]) -> tuple[dict[str, Any], dict[str, Any]]:
    width, height = _scan(texts, WIDTH_PAT), _scan(texts, HEIGHT_PAT)
    if not width.hits or not height.hits:
        for item in texts:
            match = SECTION_PAT.search(item.text)
            if match:
                w, h = _number(match.group(1)), _number(match.group(2))
                if w is not None and h is not None:
                    if not width.hits:
                        width.add(w, item)
                    if not height.hits:
                        height.add(h, item)
    return _number_feature(width, "medium"), _number_feature(height, "medium")


def _shape(texts: list[TextItem]) -> dict[str, Any]:
    for name, pattern in SHAPES:
        hits = [t for t in texts if pattern.search(t.text)]
        if hits:
            evidence = [_evidence(i) for i in hits[:EVIDENCE_LIMIT]]
            return _feature(name, None, "text_rule", "medium", evidence=evidence)
    return dict(MISSING)


def rule_features(
    texts: list[TextItem], dims: list[tuple[int, float, str]]
) -> dict[str, dict[str, Any]]:
    width, height = _section(texts)
    return {
        "material": _material(texts),
        "thickness_mm": _thickness(texts),
        "cut_length_mm": _length(texts, dims),
        "section_width_mm": width,
        "section_height_mm": height,
        "profile_shape": _shape(texts),
        "hole_count": _number_feature(_first_group(Found(), texts, HOLE_PAT), "medium"),
        "slot_count": _number_feature(_first_group(Found(), texts, SLOT_PAT), "medium"),
    }


def _counted(count: int, what: str, text_value: dict[str, Any]) -> dict[str, Any] | None:
    """도형으로 센 수. 글자로 읽은 수와 같으면 신뢰도를 올리고, 다르면 글자 값을 그대로 둔다."""
    if count == 0:
        return None
    written = text_value.get("value_number")
    if written is None:
        # 출처는 "치수·도형에서 읽음"(dimension)으로 남긴다
        return _feature(
            None, str(count), "dimension", "low", evidence=[{"text": f"{what} {count}개(도형)"}]
        )
    if Decimal(str(written)) == count:
        return {
            **text_value,
            "confidence": "high",
            "evidence": [*text_value.get("evidence", []), {"text": f"{what} {count}개(도형)"}],
        }
    return None


def geometry_features(doc: Any, current: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """도형으로 센 홀·슬롯 수. 바꿀 항목만 돌려준다.

    [가정] 홀 = HOLE 레이어의 원(레이어 규칙이 없으면 모든 원), 슬롯 = SLOT 레이어의 닫힌 폴리선.
    """
    msp = doc.modelspace()
    circles = list(msp.query("CIRCLE"))
    on_layer = [c for c in circles if HOLE_LAYER.search(c.dxf.layer)]
    holes = len(on_layer) if on_layer else len(circles)
    slots = sum(1 for e in msp.query("LWPOLYLINE") if e.closed and SLOT_LAYER.search(e.dxf.layer))
    updates: dict[str, dict[str, Any]] = {}
    for name, count, what in (("hole_count", holes, "홀"), ("slot_count", slots, "슬롯")):
        changed = _counted(count, what, current.get(name) or dict(MISSING))
        if changed is not None:
            updates[name] = changed
    return updates


def table_value(feature: str, text: str, unit: str) -> tuple[str | None, str | None]:
    """값 칸 글자 → (value_text, value_number). 해석할 수 없으면 (None, None)."""
    if feature == "material":
        match = MATERIAL_PAT.search(text)
        return (re.sub(r"\s", "", match.group(1)).upper(), None) if match else (None, None)
    if feature in TABLE_NUMBER_FEATURES:
        match = re.fullmatch(NUM + r"\s*(?:MM|T)?", text.strip(), re.I)
        number = _number(match.group(1)) if match else None
        if number is None:
            return None, None
        if feature == "thickness_mm":
            low, high = THICKNESS_RANGE
            if not low <= Decimal(number) <= high:
                return None, None
        return None, number
    return None, None
