"""DXF 구조 요약·Feature 추출·SVG 미리보기 (QTE-01). worker가 별도 자식 프로세스로 실행한다.

  python -m app.cad_extract <in.dxf> <out_dir> [--file-name 이름] [--svg-max-bytes N]

- 결과: <out_dir>/result.json, 미리보기 <out_dir>/preview.svg(상한 안일 때만).
- 이 프로세스에는 DB 접속 정보 등 환경변수를 넘기지 않는다(app/cad_processing.py).
- 종료 코드: 0 성공, 2 DXF 읽기 실패, 3 그 밖의 오류, 4 메모리 부족,
  5 시작 실패(ezdxf를 불러오지 못함, 보통 메모리 상한이 너무 낮을 때). 오류 원문은 출력하지 않는다.
"""

import argparse
import json
import logging
import re
import sys
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePath
from typing import Any

EXIT_READ_FAILED = 2
EXIT_OTHER = 3
EXIT_MEMORY = 4
EXIT_START = 5

MAX_TEXTS = 200_000
EVIDENCE_LIMIT = 5
CANDIDATE_LIMIT = 10
EVIDENCE_TEXT_CHARS = 120


@dataclass
class TextItem:
    text: str
    handle: str
    x: float
    y: float
    layer: str
    tag: str | None = None  # ATTRIB 태그


@dataclass
class Found:
    """규칙 하나의 발견 목록(값, 근거 텍스트)."""

    hits: list[tuple[str, TextItem]] = field(default_factory=list)

    def add(self, value: str, item: TextItem) -> None:
        self.hits.append((value, item))

    def best(self) -> str | None:
        if not self.hits:
            return None
        return Counter(v for v, _ in self.hits).most_common(1)[0][0]

    def candidates(self) -> list[dict[str, Any]]:
        counts = Counter(v for v, _ in self.hits)
        return [{"value": v, "count": n} for v, n in counts.most_common(CANDIDATE_LIMIT)]

    def evidence(self, value: str) -> list[dict[str, Any]]:
        items = [item for v, item in self.hits if v == value][:EVIDENCE_LIMIT]
        return [_evidence(i) for i in items]


def _evidence(item: TextItem) -> dict[str, Any]:
    return {
        "text": item.text[:EVIDENCE_TEXT_CHARS],
        "handle": item.handle,
        "x": round(item.x, 2),
        "y": round(item.y, 2),
        "layer": item.layer,
    }


# ---------------------------------------------------------------- 텍스트 정규화

_UNICODE_ESCAPE = re.compile(r"\\U\+([0-9A-Fa-f]{4})")
_SPECIAL = {"%%c": "Ø", "%%C": "Ø", "%%d": "°", "%%D": "°", "%%p": "±", "%%P": "±"}


def normalize_text(text: str) -> str:
    """DXF 텍스트의 \\U+XXXX 이스케이프와 %%c(Ø) 등 특수 코드를 바꾼다."""
    text = _UNICODE_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), text)
    for code, char in _SPECIAL.items():
        text = text.replace(code, char)
    return text.strip()


# ---------------------------------------------------------------- 패턴(규칙)

NUM = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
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
DRAWING_LABEL = re.compile(
    r"^(?:DWG\.?\s?NO\.?|DRAWING\s*NO\.?|도\s*면\s*번\s*호|도\s*번)\s*[:.]?\s*(.*)$", re.I
)
DRAWING_TAGS = {"DWGNO", "DRAWINGNO", "DWGNUMBER", "DRWNO", "도면번호", "도번"}


def _number(text: str) -> str | None:
    try:
        value = Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None
    return f"{value.normalize():f}"


# ---------------------------------------------------------------- 수집


def collect_texts(doc: Any) -> tuple[list[TextItem], list[tuple[int, float, str]]]:
    """모형 공간의 TEXT·MTEXT·ATTRIB와 블록 안 텍스트, 치수(종류, 측정값, 핸들)."""
    msp = doc.modelspace()
    texts: list[TextItem] = []

    def add(entity: Any, raw: str, x: float, y: float, tag: str | None = None) -> None:
        if len(texts) >= MAX_TEXTS:
            return
        text = normalize_text(raw or "")
        if text:
            texts.append(TextItem(text, entity.dxf.handle or "", x, y, entity.dxf.layer, tag))

    def plain(entity: Any) -> str:
        if entity.dxftype() == "MTEXT":
            return str(entity.plain_text())
        return str(entity.dxf.text)

    for entity in msp.query("TEXT MTEXT"):
        point = entity.dxf.insert
        add(entity, plain(entity), point.x, point.y)
    for insert in msp.query("INSERT"):
        point = insert.dxf.insert
        for attrib in insert.attribs:
            add(attrib, attrib.dxf.text, point.x, point.y, attrib.dxf.tag)
        block = doc.blocks.get(insert.dxf.name)
        if block is None:
            continue
        for entity in block.query("TEXT MTEXT"):
            add(entity, plain(entity), point.x, point.y)
    dims: list[tuple[int, float, str]] = []
    for dim in msp.query("DIMENSION"):
        try:
            measurement = float(dim.get_measurement())
        except Exception:
            continue
        dims.append((int(dim.dxf.dimtype) % 32, measurement, dim.dxf.handle or ""))
    return texts, dims


# ---------------------------------------------------------------- Feature 규칙


def _feature(
    value_text: str | None,
    value_number: str | None,
    source: str,
    confidence: str,
    found: Found | None = None,
    chosen: str | None = None,
    evidence: list[dict[str, Any]] | None = None,
    unit: str | None = None,
) -> dict[str, Any]:
    return {
        "value_text": value_text,
        "value_number": value_number,
        "unit": unit,
        "source": source,
        "confidence": confidence,
        "evidence": evidence
        if evidence is not None
        else (found.evidence(chosen) if found and chosen else []),
        "candidates": found.candidates() if found else [],
    }


MISSING: dict[str, Any] = {
    "value_text": None,
    "value_number": None,
    "unit": None,
    "source": "text_rule",
    "confidence": "none",
    "evidence": [],
    "candidates": [],
}


def _number_feature(found: Found, confidence: str, source: str = "text_rule") -> dict[str, Any]:
    best = found.best()
    if best is None:
        return dict(MISSING)
    return _feature(None, best, source, confidence, found, best)


def _scan(texts: Iterable[TextItem], pattern: re.Pattern[str], group: int = 1) -> Found:
    found = Found()
    for item in texts:
        for match in pattern.finditer(item.text):
            value = _number(match.group(group))
            if value is not None:
                found.add(value, item)
    return found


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


def _keyword(texts: list[TextItem], pattern: re.Pattern[str]) -> dict[str, Any]:
    hits = [t for t in texts if pattern.search(t.text)]
    if hits:
        evidence = [_evidence(i) for i in hits[:EVIDENCE_LIMIT]]
        return _feature("Y", None, "text_rule", "medium", evidence=evidence)
    return _feature("N", None, "text_rule", "low", evidence=[])


def drawing_no_value(text: str, label_keys: Collection[str] = ()) -> str | None:
    """도면번호로 받을 수 있는 글자면 그 값, 아니면 None. 모든 경로가 이 검사를 쓴다.

    - 숫자가 있고 4자 이상 100자 이하
    - 날짜·축척처럼 숫자·구분자만인 글자는 제외(실제 표본: "-01", "1/20")
    - 라벨 사전의 칸 이름(예: "REV. NO.", "SCALE")은 값이 아니다
    """
    text = re.sub(r"\s*\(.*\)\s*$", "", text.strip())
    if not (4 <= len(text) <= 100) or not re.search(r"\d", text):
        return None
    if re.fullmatch(r"[\d\s./:-]+", text):
        return None
    if _label_key(text) in label_keys:
        return None
    return text


def _label_key(text: str) -> str:
    from app.cad_table import normalize_label

    return normalize_label(text)


def _default_label_keys() -> frozenset[str]:
    from app.cad_table import DEFAULT_TABLE_LABELS, label_index

    return frozenset(label_index(DEFAULT_TABLE_LABELS))


def _drawing_no(
    texts: list[TextItem], file_name: str | None, label_keys: Collection[str] | None = None
) -> dict[str, Any]:
    keys = _default_label_keys() if label_keys is None else label_keys
    for item in texts:
        if item.tag and re.sub(r"[^0-9A-Za-z가-힣]", "", item.tag).upper() in DRAWING_TAGS:
            value = drawing_no_value(item.text, keys)
            if value is not None:
                return _feature(value, None, "dxf_attrib", "high", evidence=[_evidence(item)])
    labels = [(t, DRAWING_LABEL.match(t.text)) for t in texts]
    for item, match in labels:
        value = drawing_no_value(match.group(1), keys) if match else None
        if value is not None:
            return _feature(value, None, "text_rule", "medium", evidence=[_evidence(item)])
    for label, match in labels:
        if not match:
            continue
        best: tuple[float, TextItem, str] | None = None
        for item in texts:
            if item is label or DRAWING_LABEL.match(item.text):
                continue
            dx, dy = item.x - label.x, label.y - item.y
            # 라벨의 오른쪽(같은 줄) 또는 아래쪽 가까운 텍스트 중 도면번호로 받을 수 있는 것만
            if (dx > 0 and abs(dy) < 15) or (abs(dx) < 30 and 0 < dy < 30):
                value = drawing_no_value(item.text, keys)
                if value is None:
                    continue
                distance = dx * dx + dy * dy
                if best is None or distance < best[0]:
                    best = (distance, item, value)
        if best is not None:
            item = best[1]
            return _feature(
                best[2], None, "text_rule", "low", evidence=[_evidence(label), _evidence(item)]
            )
    if file_name:
        value = drawing_no_value(PurePath(file_name).stem, keys)
        if value is not None:
            return _feature(value, None, "filename", "low", evidence=[])
    return dict(MISSING)


# ---------------------------------------------------------------- 표 칸 짝짓기 (app/cad_table.py)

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
TABLE_NUMBER_RANGES = {
    "shell_inner_diameter_mm": (Decimal(100), None),
    "shell_height_mm": (Decimal(100), None),
    "shell_thickness_mm": (Decimal(1), Decimal(50)),
}


def table_value(feature: str, text: str, unit: str) -> tuple[str | None, str | None]:
    """값 칸 글자 → (value_text, value_number). 해석할 수 없으면 (None, None)."""
    text = text.strip()
    if feature == "drawing_no":
        # 값 칸이 라벨인 경우는 짝짓기 단계(cad_table._is_value)에서 이미 빠진다.
        return drawing_no_value(text), None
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


def table_features(pairs: list[Any]) -> dict[str, dict[str, Any]]:
    """짝 목록 → Feature별 결과. 칸으로 짝지은 값이 하나라도 있으면 medium, 거리로만이면 low."""
    from app.cad_table import evidence as pair_evidence

    grouped: dict[str, list[tuple[str, Any]]] = {}
    for pair in pairs:
        value_text, value_number = table_value(pair.feature, pair.value.text, pair.unit)
        value = value_text or value_number
        if value is not None:
            grouped.setdefault(pair.feature, []).append((value, pair))
    results: dict[str, dict[str, Any]] = {}
    for feature, hits in grouped.items():
        cell_hits = [h for h in hits if h[1].method == "cell"]
        chosen_hits = cell_hits or hits
        counts = Counter(v for v, _ in chosen_hits)
        best = counts.most_common(1)[0][0]
        pair = next(p for v, p in chosen_hits if v == best)
        number_feature = feature in TABLE_NUMBER_RANGES or feature == "capacity_l"
        results[feature] = {
            "value_text": None if number_feature else best,
            "value_number": best if number_feature else None,
            "unit": None,
            "source": "table_cell",
            "confidence": "medium" if cell_hits else "low",
            "evidence": pair_evidence(pair),
            "candidates": [
                {"value": v, "count": n}
                for v, n in Counter(v for v, _ in hits).most_common(CANDIDATE_LIMIT)
            ],
        }
    return results


_RANK = {"none": 0, "low": 1, "medium": 2, "high": 3}


def merge_table(
    features: dict[str, dict[str, Any]], table: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """표 칸 결과 반영: 칸 짝(medium)은 같거나 낮은 신뢰도의 글자 규칙 결과를 대신한다
    (블록 속성 high는 유지). 거리 짝(low)은 기존 결과가 없을 때만 채운다."""
    merged = dict(features)
    for name, found in table.items():
        current = merged.get(name) or dict(MISSING)
        has_value = current.get("value_text") is not None or current.get("value_number") is not None
        if current.get("source") == "dxf_attrib" and has_value:
            continue
        if not has_value or _RANK[found["confidence"]] >= _RANK[current.get("confidence", "none")]:
            if found["confidence"] == "low" and has_value:
                continue
            merged[name] = found
    return merged


def extract_features(
    texts: list[TextItem],
    dims: list[tuple[int, float, str]],
    file_name: str | None,
    table: dict[str, dict[str, Any]] | None = None,
    label_keys: Collection[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """label_keys: 라벨 사전의 정규화된 칸 이름(도면번호 값으로 받지 않는다). None이면 기본 사전."""
    return merge_table(_rule_features(texts, dims, file_name, label_keys), table or {})


def _rule_features(
    texts: list[TextItem],
    dims: list[tuple[int, float, str]],
    file_name: str | None,
    label_keys: Collection[str] | None = None,
) -> dict[str, dict[str, Any]]:
    return {
        "drawing_no": _drawing_no(texts, file_name, label_keys),
        # 모델 코드는 도면번호 ↔ 20 매핑(worker)이나 사람이 정한다.
        "model_code": dict(MISSING, source="manual"),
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


# ---------------------------------------------------------------- 문서 읽기·요약·SVG


def read_document(path: Path) -> tuple[Any, list[str]]:
    from ezdxf import recover
    from ezdxf.filemanagement import readfile

    warnings: list[str] = []
    try:
        return readfile(path), warnings
    except Exception:
        doc, auditor = recover.readfile(path)
        warnings.append("recover 모드로 읽었습니다.")
        if auditor.has_errors:
            warnings.append(f"복구 중 오류 {len(auditor.errors)}건")
        return doc, warnings


# 헤더 범위의 절댓값이 이 이상이면 자리표시 값(빈 도면의 ±1e20 등)으로 본다.
EXTENTS_PLACEHOLDER_ABS = 1e19
EXTENTS_UNKNOWN_WARNING = "도면 범위 미상: 헤더 값($EXTMIN/$EXTMAX)이 없거나 자리표시 값입니다."


def header_extents(low: Any, high: Any) -> dict[str, Any] | None:
    """헤더 $EXTMIN/$EXTMAX → 범위. 미상(없음, 최솟값 > 최댓값, 절댓값 1e19 이상)이면 None.

    헤더 범위는 오래된 값일 수 있어 표시용 참고값으로만 쓴다. Feature(D·H 등) 근거로 쓰지 않는다.
    """
    try:
        if low is None or high is None:
            return None
        values = [float(low[0]), float(low[1]), float(high[0]), float(high[1])]
    except (TypeError, ValueError, IndexError):
        return None
    if any(v != v or abs(v) >= EXTENTS_PLACEHOLDER_ABS for v in values):  # NaN 포함
        return None
    if values[0] > values[2] or values[1] > values[3]:
        return None
    return {
        "min": [round(values[0], 2), round(values[1], 2)],
        "max": [round(values[2], 2), round(values[3], 2)],
    }


def summarize(doc: Any) -> dict[str, Any]:
    msp = doc.modelspace()
    counts = Counter(e.dxftype() for e in msp)
    # 도면 범위는 헤더 값($EXTMIN/$EXTMAX)을 쓴다. 엔터티로 다시 계산(ezdxf bbox)하면
    # 큰 도면(엔터티 약 12만 개)에서 120초 가까이 걸린다(실측). 표시용이라 정확도는 따지지 않는다.
    try:
        extents = header_extents(doc.header.get("$EXTMIN"), doc.header.get("$EXTMAX"))
    except Exception:
        extents = None
    insunits = doc.header.get("$INSUNITS")
    return {
        "dxf_version": str(doc.dxfversion),
        "insunits": int(insunits) if insunits is not None else None,
        "entity_counts": dict(counts.most_common()),
        "dimension_count": counts.get("DIMENSION", 0),
        "layer_count": len(doc.layers),
        "extents": extents,
    }


def render_svg(doc: Any) -> str:
    from ezdxf.addons.drawing import config, layout, svg
    from ezdxf.addons.drawing.frontend import Frontend
    from ezdxf.addons.drawing.properties import RenderContext

    backend = svg.SVGBackend()
    cfg = config.Configuration(
        background_policy=config.BackgroundPolicy.WHITE,
        color_policy=config.ColorPolicy.BLACK,
    )
    Frontend(RenderContext(doc), backend, config=cfg).draw_layout(doc.modelspace())
    page = layout.Page(0, 0, layout.Units.mm, margins=layout.Margins.all(2))
    return str(backend.get_string(page, settings=layout.Settings(fit_page=True)))


# 형상 없는 기성 부품 심볼(내용이 빈 블록 정의 + INSERT) 표시.
# 미리보기 전용(Feature에는 쓰지 않는다).
SYMBOL_LAYER = "_QTE_SYMBOL_MARK"
SYMBOL_MARK_RATIO = 0.004  # 도면 범위 대각선 대비 표시 크기
SYMBOL_MARK_DEFAULT = 10.0  # 범위 미상일 때(도면 단위)


def empty_block_inserts(doc: Any) -> list[Any]:
    """모형 공간 INSERT 중 블록 정의에 엔터티가 하나도 없는 것."""
    found = []
    for insert in doc.modelspace().query("INSERT"):
        block = doc.blocks.get(insert.dxf.name)
        if block is not None and len(block) == 0:
            found.append(insert)
    return found


def mark_symbols(doc: Any, extents: dict[str, Any] | None) -> Counter[str]:
    """빈 블록 INSERT 위치에 작은 원과 블록 이름을 그린다(메모리 안의 문서만 바꾼다, 저장 안 함)."""
    inserts = empty_block_inserts(doc)
    names: Counter[str] = Counter(str(i.dxf.name) for i in inserts)
    if not inserts:
        return names
    size = SYMBOL_MARK_DEFAULT
    if extents is not None:
        dx = extents["max"][0] - extents["min"][0]
        dy = extents["max"][1] - extents["min"][1]
        diagonal = (dx * dx + dy * dy) ** 0.5
        if diagonal > 0:
            size = diagonal * SYMBOL_MARK_RATIO
    if SYMBOL_LAYER not in doc.layers:
        doc.layers.add(SYMBOL_LAYER)
    msp = doc.modelspace()
    for insert in inserts:
        point = insert.dxf.insert
        attribs = {"layer": SYMBOL_LAYER}
        msp.add_circle((point.x, point.y), size / 2, dxfattribs=attribs)
        msp.add_text(
            str(insert.dxf.name)[:40], height=size * 0.8, dxfattribs=attribs
        ).set_placement((point.x + size * 0.7, point.y))
    return names


class _SkipPreview(Exception):
    """미리보기를 그리지 않는 사유(사용자에게 보여주는 고정 문구)."""


def run(
    path: Path,
    out_dir: Path,
    file_name: str | None,
    svg_max_bytes: int,
    svg_max_entities: int = 50_000,
    table_labels: Mapping[str, list[str]] | None = None,
) -> int:
    if table_labels is None:
        from app.cad_table import DEFAULT_TABLE_LABELS

        table_labels = DEFAULT_TABLE_LABELS
    try:
        import ezdxf  # noqa: F401  (numpy 포함. 주소 공간 상한이 낮으면 여기서 실패한다)
        from ezdxf.addons.drawing import svg  # noqa: F401
    except MemoryError:
        return EXIT_MEMORY
    except ImportError:
        return EXIT_START
    try:
        doc, warnings = read_document(path)
    except MemoryError:
        return EXIT_MEMORY
    except Exception:
        return EXIT_READ_FAILED
    try:
        stats = summarize(doc)
        if stats["extents"] is None:
            warnings.append(EXTENTS_UNKNOWN_WARNING)
        texts, dims = collect_texts(doc)
        from app.cad_table import collect_geometry, find_pairs, label_index

        geometry = collect_geometry(doc)
        pairs = find_pairs(geometry, table_labels)
        features = extract_features(
            texts, dims, file_name, table_features(pairs), frozenset(label_index(table_labels))
        )
        svg_note: str | None = None
        svg_bytes: int | None = None
        entity_total = sum(stats["entity_counts"].values())
        try:
            if entity_total > svg_max_entities:
                raise _SkipPreview(
                    f"미리보기 없음: 엔터티가 많아({entity_total:,}개) 그리지 않았습니다."
                )
            symbols = mark_symbols(doc, stats["extents"])
            if symbols:
                warnings.append(
                    f"형상 없는 기성 부품 심볼 {sum(symbols.values()):,}개"
                    f"({len(symbols):,}종): 미리보기에 위치와 블록 이름만 표시합니다."
                )
            content = render_svg(doc).encode("utf-8")
            svg_bytes = len(content)
            if svg_bytes > svg_max_bytes:
                svg_note = f"미리보기 없음: SVG 크기({svg_bytes:,} 바이트)가 상한을 넘습니다."
            else:
                (out_dir / "preview.svg").write_bytes(content)
        except MemoryError:
            raise
        except _SkipPreview as skip:
            svg_note = str(skip)
        except Exception as exc:
            svg_note = f"미리보기 없음: 그리기 실패({type(exc).__name__})"
        result = {
            **stats,
            "text_count": len(texts),
            "warnings": warnings,
            "features": features,
            "preview_bytes": svg_bytes,
            "preview_note": svg_note,
        }
        (out_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False), "utf-8")
    except MemoryError:
        return EXIT_MEMORY
    except Exception:
        return EXIT_OTHER
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cad_extract")
    parser.add_argument("dxf")
    parser.add_argument("out_dir")
    parser.add_argument("--file-name")
    parser.add_argument("--svg-max-bytes", type=int, default=10 * 1024 * 1024)
    parser.add_argument("--svg-max-entities", type=int, default=50_000)
    # 표 라벨 사전 JSON 파일(worker가 설정 CAD_TABLE_LABELS로 만든다). 없으면 기본 사전
    parser.add_argument("--table-labels")
    args = parser.parse_args(argv)
    labels = None
    if args.table_labels:
        try:
            labels = json.loads(Path(args.table_labels).read_text("utf-8"))
        except (OSError, ValueError):
            return EXIT_START
    # 글꼴이 없는 환경의 ezdxf 경고가 대량으로 나오지 않게 한다(도면 텍스트는 출력하지 않는다).
    logging.getLogger("ezdxf").setLevel(logging.ERROR)
    return run(
        Path(args.dxf),
        Path(args.out_dir),
        args.file_name,
        args.svg_max_bytes,
        args.svg_max_entities,
        labels,
    )


if __name__ == "__main__":
    sys.exit(main())
