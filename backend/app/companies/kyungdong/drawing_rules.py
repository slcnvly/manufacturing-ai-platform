"""도면 글자 규칙(이 회사 전용): 탱크·용기 도면에서 동체 내경·높이·두께·용량·설계 압력 등을 찾는다.

추출 자식 프로세스(app.cad_extract, app.cad_pdf)가 이 모듈만 불러 쓴다(DB·설정을 읽지 않는다).
- rule_features(texts, dims): 글자 규칙으로 찾은 항목별 결과
- table_value(feature, text, unit): 표 칸의 값 글자를 항목 값으로 해석
도면번호와 모델 코드는 공통 엔진이 다룬다(app/cad_extract.py).
"""

import re
from collections.abc import Iterable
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
    _keyword,
    _number,
    _number_feature,
    _scan,
)

ID_PAT = re.compile(r"(?<![A-Z])(?:I\.?\s?D\.?|INSIDE\s*DIA\.?)\s*[:=]?\s*[ØΦφ]?\s*" + NUM, re.I)
DIA_PAT = re.compile(r"[ØΦφ]\s*" + NUM)
# 높이: "T.L-T.L 2400", "H=1500", "H 1200".
# H 앞에 숫자·Ø가 붙으면 끼워맞춤 공차 등급(Ø50h6, 152H8)이므로 받지 않는다.
# 부품 기호(H1, H2)와 공차 등급 숫자는 MIN_SHELL_MM 미만이라 _height에서 한 번 더 걸러진다.
H_PAT = re.compile(
    r"(?:T\.?\s?L\.?\s*(?:-|TO|~)\s*T\.?\s?L\.?|(?<![A-Z0-9ØΦφ.])H)\s*[:=]?\s*" + NUM, re.I
)
# 동체 내경·높이로 받는 최소 값(mm). 표 칸 경로(TABLE_NUMBER_RANGES)와 같은 기준이다.
MIN_SHELL_MM = Decimal(100)
THK_AFTER = re.compile(r"(?<![A-Za-z0-9.])(\d{1,2}(?:\.\d)?)\s*(?:T|t|THK)(?![A-Za-z0-9])")
THK_BEFORE = re.compile(r"(?<![A-Za-z])(?:THK|T|t)\s*[=.:]\s*(\d{1,2}(?:\.\d)?)(?![\d])")
# 판재 글자 안의 붙여 쓴 두께(예: "PLATE, T10"). 판재 문맥(PLATE·PL·판)이 있을 때만 쓴다.
THK_GLUED = re.compile(r"(?<![A-Za-z0-9])T(\d{1,2}(?:\.\d)?)(?![\d.A-Za-z])")
PLATE_CONTEXT = re.compile(r"PLATE|(?<![A-Z])PL(?![A-Z])|판재|철판", re.I)
# 강종: 스테인리스(SUS·STS·S.S) + 일반 구조용(SS 3자리, SM490) + 기계 구조용(SCM 3자리, S45C·SM45C)
# + 냉간·열간 압연(SPCC·SPHC) + 특수 재질.
# 기계 가공 부품도의 SCM440·S45C가 빠지던 것을 보강(새 세트 표본).
MATERIAL_PAT = re.compile(
    r"\b(?:(SUS|STS|S\.S\.?)\s*-?\s*(304L?|316L?|310S?|321|430)|(SS\s*\d{3}|SM\s*490[ABC]?|"
    r"SM\s*\d{2}C|SCM\s*\d{3}|S\d{2}C|SPCC|SPHC|HASTELLOY|TITANIUM))\b",
    re.I,
)
# 스테인리스 강종 번호(316L 등)는 용량 L로 보지 않는다.
STEEL_GRADES = frozenset({"304", "316", "310", "321", "430"})
# 숫자 앞에 글자가 붙으면 용량이 아니다(예: SUS316L의 316L)
CAPACITY_PAT = re.compile(
    r"(?<![A-Za-z0-9.])" + NUM + r"\s*(L|LIT|LITER|LITRE|ℓ|KL|M3|M³|㎥|CBM)(?![A-Za-z0-9])", re.I
)
PRESSURE_CONTEXT = re.compile(r"DESIGN\s*PRESS|설계\s*압력|(?<![A-Z])W\.?\s?P(?![A-Z])", re.I)
PRESSURE_PAT = re.compile(NUM + r"\s*(KG/CM2G|KG/CM2|KG/CM²G|KG/CM²|KGF/CM2|MPA|KPA|BAR)", re.I)
NOZZLE_MARK = re.compile(r"^N\s?-?(\d{1,2})$", re.I)
SHELL_CONTEXT = re.compile(r"SHELL|동체|몸통", re.I)
MATERIAL_CONTEXT = re.compile(r"MATERIAL|MAT'L|재질|SHELL|동체", re.I)
CAPACITY_CONTEXT = re.compile(r"CAPACITY|VOLUME|용량", re.I)
JACKET_PAT = re.compile(r"JACKET|자켓|쟈켓", re.I)
AGITATOR_PAT = re.compile(r"AGITATOR|IMPELLER|MIXER|교반|임펠", re.I)


def _diameter(texts: list[TextItem], dims: list[tuple[int, float, str]]) -> dict[str, Any]:
    ids = _scan(texts, ID_PAT)
    if ids.hits:
        return _number_feature(ids, "medium")
    shell = _scan([t for t in texts if SHELL_CONTEXT.search(t.text)], DIA_PAT)
    shell.hits = [h for h in shell.hits if Decimal(h[0]) >= 100]
    if shell.hits:
        return _number_feature(shell, "medium")
    diameter_dims = Found()
    for dimtype, measurement, handle in dims:
        if dimtype == 3 and measurement >= 100:
            value = _number(str(round(measurement, 1)))
            if value is not None:
                item = TextItem(f"DIMENSION Ø{value}", handle, 0.0, 0.0, "")
                diameter_dims.add(value, item)
    if diameter_dims.hits:
        return _number_feature(diameter_dims, "low", "dimension")
    plain = _scan(texts, DIA_PAT)
    plain.hits = [h for h in plain.hits if Decimal(h[0]) >= 100]
    return _number_feature(plain, "low")


def _height(texts: list[TextItem]) -> dict[str, Any]:
    """글자 규칙 경로의 높이. 표 칸 경로와 같이 100mm 미만은 높이로 받지 않는다."""
    found = _scan(texts, H_PAT)
    found.hits = [h for h in found.hits if Decimal(h[0]) >= MIN_SHELL_MM]
    return _number_feature(found, "medium")


def _thickness(texts: list[TextItem]) -> dict[str, Any]:
    def scan(items: Iterable[TextItem]) -> Found:
        found = Found()
        for item in items:
            patterns = [THK_AFTER, THK_BEFORE]
            if PLATE_CONTEXT.search(item.text):
                patterns.append(THK_GLUED)
            for pattern in patterns:
                for match in pattern.finditer(item.text):
                    value = _number(match.group(1))
                    if value is not None and Decimal("1") <= Decimal(value) <= Decimal("50"):
                        found.add(value, item)
        return found

    shell = scan(t for t in texts if SHELL_CONTEXT.search(t.text))
    if shell.hits:
        return _number_feature(shell, "medium")
    return _number_feature(scan(texts), "low")


def _material(texts: list[TextItem]) -> dict[str, Any]:
    found = Found()
    context = Found()
    for item in texts:
        for match in MATERIAL_PAT.finditer(item.text):
            value = re.sub(r"[\s-]", "", match.group(0)).upper()
            found.add(value, item)
            if MATERIAL_CONTEXT.search(item.text):
                context.add(value, item)
    if context.hits:
        best = context.best()
        return _feature(best, None, "text_rule", "medium", found, best)
    best = found.best()
    if best is None:
        return dict(MISSING)
    return _feature(best, None, "text_rule", "low", found, best)


def _capacity(texts: list[TextItem]) -> dict[str, Any]:
    found = Found()
    context = Found()
    for item in texts:
        for match in CAPACITY_PAT.finditer(item.text):
            number = _number(match.group(1))
            if number is None:
                continue
            unit = match.group(2).upper()
            glued = match.group(0)[len(match.group(1)) :][:1] not in (" ", "\t")
            if unit == "L" and glued and number in STEEL_GRADES:
                continue
            liters = Decimal(number) * (1000 if unit in {"KL", "M3", "M³", "㎥", "CBM"} else 1)
            value = f"{liters.normalize():f}"
            found.add(value, item)
            if CAPACITY_CONTEXT.search(item.text):
                context.add(value, item)
    if context.hits:
        return _number_feature(context, "medium")
    return _number_feature(found, "low")


def _pressure(texts: list[TextItem]) -> dict[str, Any]:
    found = Found()
    for item in texts:
        if not PRESSURE_CONTEXT.search(item.text):
            continue
        match = PRESSURE_PAT.search(item.text)
        if match:
            number = _number(match.group(1))
            if number is not None:
                found.add(f"{number} {match.group(2).upper()}", item)
    best = found.best()
    if best is None:
        return dict(MISSING)
    return _feature(best, None, "text_rule", "medium", found, best)


def _nozzles(texts: list[TextItem]) -> dict[str, Any]:
    marks: dict[str, TextItem] = {}
    for item in texts:
        match = NOZZLE_MARK.match(item.text)
        if match:
            marks.setdefault(match.group(1), item)
    if not marks:
        return dict(MISSING)
    evidence = [_evidence(i) for i in list(marks.values())[:EVIDENCE_LIMIT]]
    return _feature(None, str(len(marks)), "text_rule", "low", evidence=evidence)


def rule_features(
    texts: list[TextItem], dims: list[tuple[int, float, str]]
) -> dict[str, dict[str, Any]]:
    return {
        "material": _material(texts),
        "shell_inner_diameter_mm": _diameter(texts, dims),
        "shell_height_mm": _height(texts),
        "shell_thickness_mm": _thickness(texts),
        "capacity_l": _capacity(texts),
        "design_pressure": _pressure(texts),
        "nozzle_count": _nozzles(texts),
        "has_jacket": _keyword(texts, JACKET_PAT),
        "has_agitator": _keyword(texts, AGITATOR_PAT),
    }


# ---------------------------------------------------------------- 표 칸의 값 해석

# 라벨에 붙은 단위(정규화) → 값 단위
_PRESSURE_UNITS = {
    "KGCM2G": "KG/CM2G",
    "KGCM²G": "KG/CM2G",
    "KGCM2": "KG/CM2",
    "KGFCM2": "KGF/CM2",
    "MPA": "MPA",
    "KPA": "KPA",
    "BAR": "BAR",
}
_LITERS_PER = {"L": Decimal(1), "LIT": Decimal(1), "KL": Decimal(1000), "M3": Decimal(1000)}
_LITERS_PER.update({"M³": Decimal(1000), "㎥": Decimal(1000)})
_PLAIN_NUMBER = re.compile(r"^[ØΦφ]?\s*" + NUM + r"\s*(?:MM)?$", re.I)
TABLE_NUMBER_RANGES: dict[str, tuple[Decimal, Decimal | None]] = {
    "shell_inner_diameter_mm": (Decimal(100), None),
    "shell_height_mm": (Decimal(100), None),
    "shell_thickness_mm": (Decimal(1), Decimal(50)),
}
# 표 칸에서 숫자로 받는 항목
TABLE_NUMBER_FEATURES = frozenset(TABLE_NUMBER_RANGES) | {"capacity_l"}


def table_value(feature: str, text: str, unit: str) -> tuple[str | None, str | None]:
    """값 칸 글자 → (value_text, value_number). 해석할 수 없으면 (None, None)."""
    if feature == "material":
        # 재질 패턴에 맞는 값만 받는다. 이웃 칸 글자(SERVICE·PROJECT NAME 등)를 재질로 잡지 않게
        match = MATERIAL_PAT.search(text)
        if match:
            return re.sub(r"[\s-]", "", match.group(0)).upper(), None
        return None, None
    if feature == "design_pressure":
        match = PRESSURE_PAT.search(text)
        if match and (number := _number(match.group(1))) is not None:
            return f"{number} {match.group(2).upper()}", None
        plain = re.search(NUM, text)
        if plain and unit in _PRESSURE_UNITS and (number := _number(plain.group(1))) is not None:
            return f"{number} {_PRESSURE_UNITS[unit]}", None
        return None, None
    if feature == "capacity_l":
        match = CAPACITY_PAT.search(text)
        if match and (number := _number(match.group(1))) is not None:
            factor = 1000 if match.group(2).upper() in {"KL", "M3", "M³", "㎥", "CBM"} else 1
            return None, f"{(Decimal(number) * factor).normalize():f}"
        plain = _PLAIN_NUMBER.match(text)
        if plain and unit in _LITERS_PER and (number := _number(plain.group(1))) is not None:
            return None, f"{(Decimal(number) * _LITERS_PER[unit]).normalize():f}"
        return None, None
    if feature in TABLE_NUMBER_RANGES:
        plain = _PLAIN_NUMBER.match(text)
        number = _number(plain.group(1)) if plain else None
        if number is None:
            return None, None
        low, high = TABLE_NUMBER_RANGES[feature]
        if Decimal(number) < low or (high is not None and Decimal(number) > high):
            return None, None
        return None, number
    return None, None
