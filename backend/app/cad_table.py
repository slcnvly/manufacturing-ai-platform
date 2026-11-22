"""표 형식 표제란·설계 데이터 표의 라벨-값 짝짓기 (QTE-01).

표제란과 DESIGN DATA 표는 라벨 글자("MATERIAL")와 값 글자("SUS304")가 서로 다른 TEXT 객체다.

1. 글자 수집: 모형 공간 TEXT·MTEXT·ATTRIB와 블록 안 글자를 **실제 위치(블록 변환 적용)**로 모은다.
   선(LINE·LWPOLYLINE·POLYLINE 변)은 수평·수직 선분만 모은다(블록 안 표 선 포함).
2. 라벨 찾기: 라벨 사전(설정, 한·영 표기 변형)과 정규화 글자를 비교
   (대문자, 공백·점·콜론·따옴표 제거).
3. 칸 찾기: 라벨 기준점을 둘러싼 가장 가까운 위·아래 수평선, 왼쪽·오른쪽 수직선 → 칸.
   값 후보 순서: 같은 칸(라벨 아닌 글자) → 같은 행 오른쪽 칸 → 같은 열 아래 칸.
   칸으로 짝지으면 신뢰도 medium, 선을 못 찾아 글자 높이 기준 거리로 짝지으면 low.
4. 근거: 라벨 글자·값 글자와 두 좌표, 짝짓기 방법(cell·distance).

이 모듈은 Feature 값을 해석하지 않는다(값 글자만 찾는다). 해석은 app/cad_extract.py.
"""

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

# 기본 라벨 사전(설정 CAD_TABLE_LABELS가 비면 이 값). 정규화 전 표기로 적는다.
DEFAULT_TABLE_LABELS: dict[str, list[str]] = {
    "drawing_no": [
        "DWG NO",
        "DWG. NO.",
        "DRAWING NO",
        "DRAWING NUMBER",
        "도면번호",
        "도번",
        "도면 번호",
    ],
    "material": ["MATERIAL", "MAT'L", "MATL", "MATERIALS", "재질", "재 질", "주재질"],
    "design_pressure": [
        "DESIGN PRESSURE",
        "DESIGN PRESS",
        "DESIGN PRESS.",
        "DES. PRESS",
        "설계압력",
        "설계 압력",
    ],
    "capacity_l": ["CAPACITY", "VOLUME", "용량", "CAPA", "NOMINAL CAPACITY"],
    "shell_inner_diameter_mm": [
        "I.D",
        "I.D.",
        "INSIDE DIA",
        "INSIDE DIAMETER",
        "SHELL I.D",
        "내경",
    ],
    "shell_height_mm": ["HEIGHT", "SHELL HEIGHT", "T.L~T.L", "T.L-T.L", "높이", "동체 높이"],
    "shell_thickness_mm": ["THICKNESS", "SHELL THK", "SHELL THICKNESS", "THK", "두께", "동체 두께"],
    # 값이 아닌 표 머리글(짝짓지 않고 다른 라벨의 값으로도 잡지 않는다). "_"로 시작하면 머리글
    "_header": [
        "NO",
        "NO.",
        "DESCRIPTION",
        "PART NAME",
        "Q'TY",
        "QTY",
        "QUANTITY",
        "REMARKS",
        "REMARK",
        "SIZE",
        "SPEC",
        "SPECIFICATION",
        "WEIGHT",
        "UNIT",
        "SCALE",
        "DATE",
        "REV",
        "REV.",
        "REV NO",
        "REV. NO.",
        "REVISION",
        "TITLE",
        "CLIENT",
        "JOB NO",
        "DRAWN",
        "DRN",
        "CHECKED",
        "CHK",
        "APPROVED",
        "APP",
        "DES",
        "DESIGNED",
        "SHT",
        "SHEET",
        "품명",
        "수량",
        "비고",
        "규격",
        "단위",
        "중량",
        "척도",
        "일자",
        "설계",
        "검토",
        "승인",
    ],
}
HEADER_PREFIX = "_"

MAX_BLOCK_INSERTS = 5_000  # 블록 변환으로 펼칠 INSERT 수 상한(큰 도면 시간 보호)
MAX_VIRTUAL_ENTITIES = 300_000
MAX_DEPTH = 3
DEFAULT_HEIGHT = 2.5  # 글자 높이를 모를 때(도면 단위)
SEARCH_HEIGHTS = 60.0  # 칸 경계를 찾는 최대 거리(글자 높이 배수)
AXIS_TOLERANCE = 1e-3  # 수평·수직 판단(선분 길이 대비 기울기)


@dataclass
class TableText:
    text: str
    handle: str
    x: float
    y: float
    height: float
    layer: str
    key: str = ""  # 정규화 글자

    @property
    def ref(self) -> tuple[float, float]:
        """칸 안에 들어갈 기준점(삽입점에서 글자 높이 반만큼 위, 조금 오른쪽)."""
        return self.x + 0.3 * self.height, self.y + 0.5 * self.height


@dataclass
class Segment:
    a: float  # 수평선: x 시작, 수직선: y 시작
    b: float  # 끝
    c: float  # 수평선: y, 수직선: x


@dataclass
class Geometry:
    texts: list[TableText] = field(default_factory=list)
    horizontal: list[Segment] = field(default_factory=list)
    vertical: list[Segment] = field(default_factory=list)


@dataclass
class Pair:
    feature: str
    label: TableText
    value: TableText
    method: str  # "cell" | "distance"
    position: str  # "same" | "right" | "below"
    unit: str = ""  # 라벨에 붙은 단위(정규화)


_NORMALIZE = re.compile(r"[\s.:'’`\"·_\-~()/\[\]]")


def normalize_label(text: str) -> str:
    return _NORMALIZE.sub("", text).upper()


def label_index(labels: Mapping[str, Iterable[str]]) -> dict[str, str]:
    """정규화 라벨 → Feature 이름. 같은 정규화 라벨이 여러 Feature에 있으면 처음 것."""
    index: dict[str, str] = {}
    for feature, variants in labels.items():
        for variant in variants:
            key = normalize_label(variant)
            if key:
                index.setdefault(key, feature)
    return index


# ---------------------------------------------------------------- 수집


def _plain(entity: Any) -> str:
    kind = entity.dxftype()
    if kind == "MTEXT":
        return str(entity.plain_text())
    return str(entity.dxf.text)


def _height(entity: Any) -> float:
    kind = entity.dxftype()
    value = entity.dxf.get("char_height" if kind == "MTEXT" else "height", None)
    try:
        height = float(value) if value is not None else DEFAULT_HEIGHT
    except (TypeError, ValueError):
        height = DEFAULT_HEIGHT
    return height if height > 0 else DEFAULT_HEIGHT


def _point(entity: Any) -> tuple[float, float]:
    point = entity.dxf.insert
    if entity.dxftype() == "TEXT" and entity.dxf.get("halign", 0) not in (0, None):
        align = entity.dxf.get("align_point", None)
        if align is not None:
            point = align
    return float(point[0]), float(point[1])


def _segments_of(entity: Any) -> Iterator[tuple[tuple[float, float], tuple[float, float]]]:
    kind = entity.dxftype()
    if kind == "LINE":
        s, e = entity.dxf.start, entity.dxf.end
        yield (float(s[0]), float(s[1])), (float(e[0]), float(e[1]))
    elif kind == "LWPOLYLINE":
        points = [(float(p[0]), float(p[1])) for p in entity.get_points("xy")]
        if entity.closed and len(points) > 2:
            points.append(points[0])
        yield from zip(points, points[1:], strict=False)
    elif kind == "POLYLINE" and not entity.is_3d_polyline and not entity.is_polygon_mesh:
        points = [(float(v.dxf.location[0]), float(v.dxf.location[1])) for v in entity.vertices]
        if entity.is_closed and len(points) > 2:
            points.append(points[0])
        yield from zip(points, points[1:], strict=False)


def _add_segment(geometry: Geometry, p: tuple[float, float], q: tuple[float, float]) -> None:
    dx, dy = q[0] - p[0], q[1] - p[1]
    length = (dx * dx + dy * dy) ** 0.5
    if length == 0:
        return
    if abs(dy) <= AXIS_TOLERANCE * length:
        geometry.horizontal.append(Segment(min(p[0], q[0]), max(p[0], q[0]), (p[1] + q[1]) / 2))
    elif abs(dx) <= AXIS_TOLERANCE * length:
        geometry.vertical.append(Segment(min(p[1], q[1]), max(p[1], q[1]), (p[0] + q[0]) / 2))


def collect_geometry(doc: Any) -> Geometry:
    """모형 공간의 글자(블록 변환 적용)와 수평·수직 선분."""
    geometry = Geometry()
    budget = {"inserts": MAX_BLOCK_INSERTS, "entities": MAX_VIRTUAL_ENTITIES}

    def add_text(entity: Any, raw: str, point: tuple[float, float], height: float) -> None:
        from app.cad_extract import normalize_text

        text = normalize_text(raw or "")
        if text:
            geometry.texts.append(
                TableText(
                    text,
                    entity.dxf.get("handle", "") or "",
                    point[0],
                    point[1],
                    height,
                    entity.dxf.get("layer", "0"),
                    normalize_label(text),
                )
            )

    def visit(entities: Iterable[Any], depth: int) -> None:
        for entity in entities:
            kind = entity.dxftype()
            if kind in ("TEXT", "MTEXT"):
                add_text(entity, _plain(entity), _point(entity), _height(entity))
            elif kind in ("LINE", "LWPOLYLINE", "POLYLINE"):
                for p, q in _segments_of(entity):
                    _add_segment(geometry, p, q)
            elif kind == "INSERT":
                for attrib in entity.attribs:
                    add_text(attrib, attrib.dxf.text, _point(attrib), _height(attrib))
                if depth >= MAX_DEPTH or budget["inserts"] <= 0 or budget["entities"] <= 0:
                    continue
                budget["inserts"] -= 1
                try:
                    children = list(entity.virtual_entities())
                except Exception:  # 변환할 수 없는 블록(비균일 크기 등)은 건너뛴다
                    continue
                budget["entities"] -= len(children)
                visit(children, depth + 1)

    visit(doc.modelspace(), 0)
    return geometry


# ---------------------------------------------------------------- 칸 찾기


@dataclass
class Cell:
    left: float
    right: float
    bottom: float
    top: float

    def contains(self, point: tuple[float, float]) -> bool:
        return self.left < point[0] < self.right and self.bottom < point[1] < self.top


def _nearest(
    segments: list[Segment], along: float, across: float, limit: float, above: bool
) -> float | None:
    """along 위치를 덮는 선분 중 across 기준 위(또는 아래)로 가장 가까운 것의 좌표."""
    best: float | None = None
    for seg in segments:
        if not (seg.a <= along <= seg.b):
            continue
        distance = seg.c - across if above else across - seg.c
        if 0 < distance <= limit and (best is None or distance < abs(best - across)):
            best = seg.c
    return best


def cell_at(geometry: Geometry, point: tuple[float, float], limit: float) -> Cell | None:
    x, y = point
    top = _nearest(geometry.horizontal, x, y, limit, above=True)
    bottom = _nearest(geometry.horizontal, x, y, limit, above=False)
    right = _nearest(geometry.vertical, y, x, limit, above=True)
    left = _nearest(geometry.vertical, y, x, limit, above=False)
    if None in (top, bottom, right, left):
        return None
    assert top is not None and bottom is not None and right is not None and left is not None
    return Cell(left, right, bottom, top)


def _right_cell(geometry: Geometry, cell: Cell, limit: float) -> Cell | None:
    middle = (cell.bottom + cell.top) / 2
    nxt = _nearest(geometry.vertical, middle, cell.right + 1e-9, limit, above=True)
    return None if nxt is None else Cell(cell.right, nxt, cell.bottom, cell.top)


def _below_cell(geometry: Geometry, cell: Cell, limit: float) -> Cell | None:
    middle = (cell.left + cell.right) / 2
    nxt = _nearest(geometry.horizontal, middle, cell.bottom - 1e-9, limit, above=False)
    return None if nxt is None else Cell(cell.left, cell.right, nxt, cell.bottom)


# ---------------------------------------------------------------- 짝짓기


# 라벨 뒤에 붙어도 라벨로 보는 단위(정규화 후). 예: "CAPACITY(L)" → CAPACITYL, "설계압력(MPa)"
UNIT_SUFFIXES = frozenset(
    {
        "L",
        "M3",
        "M³",
        "㎥",
        "KL",
        "LIT",
        "MM",
        "KGCM2G",
        "KGCM²G",
        "KGCM2",
        "KGFCM2",
        "MPA",
        "KPA",
        "BAR",
    }
)


def label_of(text: TableText, index: Mapping[str, str]) -> tuple[str, str] | None:
    """라벨이면 (Feature 이름, 라벨에 붙은 단위). 라벨 + 단위가 아닌 글자(문장)는 아니다."""
    key = text.key
    if key in index:
        return index[key], ""
    for label, feature in index.items():
        if key.startswith(label) and key[len(label) :] in UNIT_SUFFIXES:
            return feature, key[len(label) :]
    return None


def _is_value(text: TableText, index: Mapping[str, str]) -> bool:
    if not text.key or label_of(text, index) is not None:
        return False
    return text.text.strip() not in {"-", "--", "/", "N/A"}


def _closest(texts: list[TableText], origin: tuple[float, float]) -> TableText | None:
    if not texts:
        return None
    return min(texts, key=lambda t: (t.x - origin[0]) ** 2 + (t.y - origin[1]) ** 2)


def find_pairs(geometry: Geometry, labels: Mapping[str, Iterable[str]]) -> list[Pair]:
    index = label_index(labels)
    labelled: list[tuple[TableText, str, str]] = []
    for text in geometry.texts:
        found = label_of(text, index)
        if found is not None and not found[0].startswith(HEADER_PREFIX):
            labelled.append((text, found[0], found[1]))
    pairs: list[Pair] = []
    values = [t for t in geometry.texts if _is_value(t, index)]
    for label, feature, unit in labelled:
        limit = SEARCH_HEIGHTS * label.height
        cell = cell_at(geometry, label.ref, limit)
        if cell is not None:
            for position, target in (
                ("same", cell),
                ("right", _right_cell(geometry, cell, limit)),
                ("below", _below_cell(geometry, cell, limit)),
            ):
                if target is None:
                    continue
                inside = [v for v in values if v is not label and target.contains(v.ref)]
                value = _closest(inside, (target.left, target.top))
                if value is not None:
                    pairs.append(Pair(feature, label, value, "cell", position, unit))
                    break
            continue
        # 선이 없으면 글자 높이 기준 거리: 같은 줄 오른쪽(15h 안), 바로 아래(3h 안)
        h = label.height
        right = [
            v
            for v in values
            if v is not label and 0 < v.x - label.x <= 15 * h and abs(v.y - label.y) <= 0.6 * h
        ]
        below = [
            v
            for v in values
            if v is not label and abs(v.x - label.x) <= 3 * h and 0 < label.y - v.y <= 3 * h
        ]
        for position, group in (("right", right), ("below", below)):
            value = _closest(group, (label.x, label.y))
            if value is not None:
                pairs.append(Pair(feature, label, value, "distance", position, unit))
                break
    return pairs


def evidence(pair: Pair) -> list[dict[str, Any]]:
    def one(text: TableText, role: str) -> dict[str, Any]:
        return {
            "text": text.text[:120],
            "handle": text.handle,
            "x": round(text.x, 2),
            "y": round(text.y, 2),
            "layer": text.layer,
            "role": role,
            "method": pair.method,
            "position": pair.position,
        }

    return [one(pair.label, "label"), one(pair.value, "value")]
