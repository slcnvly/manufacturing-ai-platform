"""현장 도면(DXF) → 부재 줄. 규칙 r6 (이 회사 전용, QTE-01).

추출 자식 프로세스(app.cad_extract)가 회사 규칙 모듈을 거쳐 부른다(DB·설정을 읽지 않는다).
레이어 이름을 쓰지 않는다. 규칙은 저장소 밖에서 실제 도면으로 다듬은 것을 그대로 옮긴 것이고,
실제 도면에 대한 성능은 저장소 밖 측정(docs/onetouch/measurement-protocol.md)으로만 말한다.
여기 테스트는 가상 도면으로 규칙이 적힌 대로 도는지만 확인한다.

규칙(출처 origin: table = 표, text = 글자, dimension = 치수)
  T  부재표: 한 줄에 수량 글자("12EA")와 길이 숫자가 나란히 있으면 한 부재. 규격이 그 줄에 없으면
     위쪽의 가장 가까운 규격 글자를 쓴다.
  I  한 글자 표기: 한 글자에 길이와 수량이 함께 있으면("G1 5,000mm 10ea", "6m-12ea") 한 부재.
  R  옆으로 그린 단품도: 수량 글자가 세로로 줄지어 있으면 그 높이대의 치수 가운데 가장 큰 값이 길이.
     "각 N ea"는 그 높이대에 나란히 그린 부재마다 한 줄을 낸다.
  C  가로로 늘어선 단품도: 수량 글자 위쪽 같은 칸의 치수 가운데 가장 큰 값이 길이.
  도면 하나에서 T가 3줄 이상이면 T와 I만 쓴다(같은 부재를 표와 그림에서 두 번 세지 않으려고).
"""

import bisect
import math
import re
from dataclasses import dataclass
from typing import Any

# r5 = 저장소 밖에서 다듬어 확인 측정까지 한 규칙. r6 = r5 + "SQ" 표기를 각관으로 읽기(2026-12-03).
# r6의 실제 도면 숫자는 "참고(확인용 사용 후)"다(docs/onetouch/measurement-protocol.md 9.7절).
MEMBER_RULE_VERSION = "r6"
LEN_MIN, LEN_MAX = 300, 13000
BLOCK_DEPTH = 3

# 수량 글자: "12EA", "Q'TY : 12EA", "각 12ea", "140ea(36,36,34,34)"
EA = re.compile(
    r"^\s*(?:Q\s*'?\s*TY\s*[:：]?\s*|각\s*|[A-Za-z]{1,3}\s*-\s*)?(\d{1,5})\s*(?:EA|ea|Ea|개|본)"
    r"\s*(?:\([\d,\s]*\))?\s*$"
)
INLINE_MM = re.compile(r"(\d{1,2},\d{3}|\d{3,5})\s*mm\s*[-,]?\s*(\d{1,5})\s*(?:EA|ea|Ea)")
INLINE_M = re.compile(r"(\d{1,2}(?:\.\d+)?)\s*[mM]\s*-\s*(\d{1,5})\s*(?:EA|ea|Ea)")
NUMBER = re.compile(r"^\s*(?:L\s*=\s*)?(\d{1,2},\d{3}|\d{3,5})(?:\.0+)?\s*(?:mm|MM)?\s*$")
SPEC = re.compile(
    r"(ㅁ|□|각관|[Cc]|[Bb])?[^\d]{0,10}?(\d{2,3})\s*[*xX×]\s*(\d{2,3})"
    r"(?:\s*[*xX×]\s*(\d{1,2}(?:\.\d)?))?\s*[*xX×]\s*(\d(?:\.\d{1,2})?)\s*[tT]"
)
NOT_MEMBER = re.compile(r"PL|플레이트|판넬|패널|모듈|브라켓|커버|M\d", re.I)
TOTAL = re.compile(r"합\s*계|소\s*계|TOTAL", re.I)
MARK = re.compile(r"[A-Za-z가-힣]{1,4}[\d\-]{0,5}")
MARK_START = re.compile(r"\s*([A-Za-z가-힣]{1,4}[\d\-]{0,5})")
FORMAT_CODE = re.compile(r"\\[A-Za-z]+[^;]*;")

ORIGIN = {"T": "table", "I": "text", "R": "dimension", "C": "dimension"}


@dataclass(frozen=True)
class Spec:
    """shape: square_tube / c_channel / ""(종류를 알 수 없음)."""

    shape: str
    height: int
    width: int
    thickness: str


@dataclass(frozen=True)
class Text:
    x: float
    y: float
    h: float
    s: str


@dataclass(frozen=True)
class Dim:
    x: float
    y: float
    v: float


@dataclass(frozen=True)
class SpecText:
    x: float
    y: float
    h: float
    spec: Spec


@dataclass
class Member:
    spec: Spec
    length: int
    qty: int
    rule: str
    mark: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "shape": self.spec.shape,
            "height": self.spec.height,
            "width": self.spec.width,
            "thickness": self.spec.thickness,
            "length_mm": self.length,
            "quantity": self.qty,
            "origin": ORIGIN[self.rule[0]],
            "rule": self.rule,
            "mark": self.mark[:20],
        }


def clean(text: str) -> str:
    text = text.replace("\\U+00D8", "Ø").replace("%%c", "Ø").replace("%%C", "Ø")
    return FORMAT_CODE.sub("", text).strip()


def parse_spec(text: str) -> Spec | None:
    """규격 글자 → 종류·높이·폭·두께. 부재가 아닌 것(플레이트·볼트)은 None."""
    if NOT_MEMBER.search(text):
        return None
    compact = text.replace(" ", "")
    m = SPEC.search(compact)
    if not m:
        return None
    prefix, h, b, lip, t = m.groups()
    before = compact[: m.start(2)]
    square = ("각관", "ㅁ", "□", "SQ")  # r6: "SQ100*50*2.3T"도 각관으로 읽는다
    if prefix in ("ㅁ", "□", "각관") or any(mark in before.upper() for mark in square):
        shape = "square_tube"
    elif prefix in ("C", "c") or "C형강" in before or "C-" in before:
        shape = "c_channel"
    elif prefix in ("B", "b"):
        shape = "square_tube"
    elif lip is not None:
        shape = "c_channel"
    else:
        shape = ""
    return Spec(shape, int(h), int(b), str(round(float(t), 1)))


def _int(text: str) -> int:
    return int(text.replace(",", ""))


def _qty(text: str) -> int:
    m = EA.match(text)
    assert m is not None
    return int(m.group(1))


def _number(text: str) -> int:
    m = NUMBER.match(text)
    assert m is not None
    return _int(m.group(1))


def collect(doc: Any) -> tuple[list[Text], list[Dim]]:
    """모델 공간과 블록 안의 글자·치수(블록은 3단계까지 펼친다)."""
    texts: list[Text] = []
    dims: list[Dim] = []

    def visit(entities: Any, depth: int) -> None:
        for e in entities:
            kind = e.dxftype()
            try:
                if kind == "TEXT":
                    p = e.dxf.insert
                    texts.append(Text(p.x, p.y, abs(e.dxf.height) or 1.0, clean(e.dxf.text)))
                elif kind == "MTEXT":
                    p = e.dxf.insert
                    h = abs(e.dxf.char_height) or 1.0
                    for i, line in enumerate(e.plain_text().split("\n")):
                        if line.strip():
                            texts.append(Text(p.x, p.y - i * h * 1.6, h, clean(line)))
                elif kind == "DIMENSION":
                    p = e.dxf.get("text_midpoint")
                    m = e.dxf.get("actual_measurement")
                    if p is not None and m is not None:
                        dims.append(Dim(p.x, p.y, float(m)))
                elif kind == "INSERT" and depth < BLOCK_DEPTH:
                    visit(e.virtual_entities(), depth + 1)
            except Exception:  # noqa: S112 - 깨진 도형 하나 때문에 도면 전체를 버리지 않는다
                continue

    visit(doc.modelspace(), 0)
    return [t for t in texts if t.s], dims


def _rows(texts: list[Text]) -> dict[int, list[Text]]:
    """수량 글자마다 같은 줄(글자 높이 0.6배 안)의 글자들."""
    ordered = sorted(texts, key=lambda t: t.y)
    ys = [t.y for t in ordered]
    result: dict[int, list[Text]] = {}
    for i, t in enumerate(texts):
        if not EA.match(t.s):
            continue
        tol = 0.6 * t.h
        lo = bisect.bisect_left(ys, t.y - tol)
        hi = bisect.bisect_right(ys, t.y + tol)
        result[i] = [o for o in ordered[lo:hi] if o is not t and abs(o.x - t.x) < 400 * t.h]
    return result


def _nearest_above(specs: list[SpecText], x: float, y: float) -> SpecText | None:
    best: tuple[float, SpecText] | None = None
    for s in specs:
        if s.y < y - 2 * s.h:
            continue
        d = math.hypot(s.x - x, s.y - y)
        if best is None or d < best[0]:
            best = (d, s)
    return best[1] if best else None


def _stacked(specs: list[SpecText], ea: Text) -> SpecText | None:
    """수량 글자 바로 위·아래에 쌓아 적은 규격 글자(기호·규격·수량을 한 묶음으로 적는 도면)."""
    near = [s for s in specs if abs(s.x - ea.x) <= 2 * ea.h and 0 < abs(s.y - ea.y) <= 4.5 * ea.h]
    return min(near, key=lambda s: abs(s.y - ea.y)) if near else None


def _closest(texts: list[Text], to: Text) -> Text:
    return min(texts, key=lambda o: math.hypot(o.x - to.x, o.y - to.y))


def _closest_x(specs: list[SpecText], x: float) -> SpecText:
    return min(specs, key=lambda s: abs(s.x - x))


def _mark(texts: list[Text]) -> str:
    return texts[0].s if texts else ""


def extract_members(texts: list[Text], dims: list[Dim]) -> list[Member]:
    specs: list[SpecText] = []
    for t in texts:
        parsed = parse_spec(t.s)
        if parsed:
            specs.append(SpecText(t.x, t.y, t.h, parsed))
    table: list[Member] = []
    loose: list[tuple[Text, int]] = []
    for i, row in _rows(texts).items():
        ea = texts[i]
        qty = _qty(ea.s)
        if any(TOTAL.search(o.s) for o in row):
            continue
        numbers = [o for o in row if NUMBER.match(o.s) and o.x < ea.x]
        numbers = [o for o in numbers if LEN_MIN <= _number(o.s) <= LEN_MAX]
        if not numbers:
            loose.append((ea, qty))
            continue
        length = _number(max(numbers, key=lambda o: o.x).s)  # 수량 바로 왼쪽의 숫자
        row_specs = [s for s in (parse_spec(o.s) for o in row) if s]
        if any(NOT_MEMBER.search(o.s) for o in row) and not row_specs:
            continue
        rule = "T"
        if row_specs:
            spec = row_specs[0]
        else:
            found = _nearest_above(specs, ea.x, ea.y)
            if not found:
                continue
            spec = found.spec
            rule = "T-위 규격"
        table.append(
            Member(spec, length, qty, rule, _mark([o for o in row if MARK.fullmatch(o.s)]))
        )

    inline: list[Member] = []
    for t in texts:
        m = INLINE_MM.search(t.s)
        if m:
            length = _int(m.group(1))
        else:
            m = INLINE_M.search(t.s)
            if not m:
                continue
            length = round(float(m.group(1)) * 1000)
        if not (LEN_MIN <= length <= LEN_MAX) or NOT_MEMBER.search(t.s):
            continue
        own = parse_spec(t.s)
        if own is None:
            found = _nearest_above(specs, t.x, t.y)
            if not found:
                continue
            own = found.spec
        mark = MARK_START.match(t.s)
        inline.append(Member(own, length, int(m.group(2)), "I", mark.group(1) if mark else ""))
    if len(table) >= 3:
        return table + inline

    column: list[Member] = []
    # R: 수량 글자가 세로로 줄지어 있는가(같은 줄에 다른 수량 글자가 있으면 가로로 늘어선 것이다)
    vertical: set[int] = set()
    for ea, _ in loose:
        others = [o for o, _ in loose if o is not ea]
        if not others:
            vertical.add(id(ea))
            continue
        if any(abs(o.y - ea.y) < 1.5 * ea.h for o in others):
            continue
        nearest = _closest(others, ea)
        if abs(nearest.y - ea.y) > abs(nearest.x - ea.x):
            vertical.add(id(ea))
    for ea, qty in loose:
        if id(ea) not in vertical:
            continue
        gaps = [abs(o.y - ea.y) for o, _ in loose if o is not ea and abs(o.x - ea.x) < 6 * ea.h]
        gaps = [g for g in gaps if g > 2 * ea.h]
        gap = min(gaps) if gaps else 30 * ea.h
        low, high = ea.y - 0.4 * gap, ea.y + 0.6 * gap
        inside = [
            d
            for d in dims
            if low < d.y < high and abs(d.x - ea.x) <= 15 * gap and LEN_MIN <= d.v <= LEN_MAX
        ]
        if not inside:
            continue
        band = [s for s in specs if low < s.y < high and abs(s.x - ea.x) <= 15 * gap]
        found = _stacked(specs, ea) or (
            _closest_x(band, ea.x) if band else _nearest_above(specs, ea.x, ea.y)
        )
        if found is None:
            continue
        if ea.s.lstrip().startswith("각"):
            # 치수를 부재별로 묶는다(가장 긴 치수의 폭 안에 중심이 드는 치수는 같은 부재)
            groups: list[Dim] = []
            for d in sorted(inside, key=lambda d: -d.v):
                if not any(abs(d.x - g.x) <= g.v / 2 for g in groups):
                    groups.append(d)
            for g in groups:
                near = _closest_x(band, g.x) if band else found
                column.append(Member(near.spec, round(g.v), qty, "R-각", ""))
            continue
        marks = [
            t
            for t in texts
            if 0 < t.y - ea.y < high - ea.y and abs(t.x - ea.x) < 6 * ea.h and MARK.fullmatch(t.s)
        ]
        column.append(Member(found.spec, round(max(d.v for d in inside)), qty, "R", _mark(marks)))

    loose = [(ea, qty) for ea, qty in loose if id(ea) not in vertical]
    for ea, qty in loose:
        same_row = [o.x for o, _ in loose if abs(o.y - ea.y) < 1.5 * ea.h and o is not ea]
        row_gaps = [abs(x - ea.x) for x in same_row if abs(x - ea.x) > ea.h]
        width = min(row_gaps) if row_gaps else 40 * ea.h
        above = [o.y for o, _ in loose if o.y > ea.y + 3 * ea.h and abs(o.x - ea.x) < width]
        top = min(above) if above else ea.y + 3 * width
        values = [
            d.v
            for d in dims
            if abs(d.x - ea.x) <= width / 2 and ea.y < d.y < top and LEN_MIN <= d.v <= LEN_MAX
        ]
        if not values:
            continue
        found = _stacked(specs, ea)
        left = [s for s in specs if ea.y - 2 * ea.h <= s.y <= top and s.x <= ea.x]
        if found is None and left:
            found = max(left, key=lambda s: s.x)
        if found is None:
            found = _nearest_above(specs, ea.x, ea.y)
        if found is None:
            continue
        marks = [
            t
            for t in texts
            if 0 < t.y - ea.y < 4 * ea.h and abs(t.x - ea.x) < width / 2 and MARK.fullmatch(t.s)
        ]
        column.append(Member(found.spec, round(max(values)), qty, "C", _mark(marks)))
    return table + inline + column


def member_lines(doc: Any) -> list[dict[str, Any]]:
    """추출 프로그램이 부르는 곳: 도면 하나의 부재 줄(도면에 적힌 규격 그대로)."""
    texts, dims = collect(doc)
    return [m.as_dict() for m in extract_members(texts, dims)]
