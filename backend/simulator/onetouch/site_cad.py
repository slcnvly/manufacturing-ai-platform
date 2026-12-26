"""가상(synthetic) 현장 도면 DXF 생성기(이 회사 전용). 실제 회사 도면이 아니다.

  python -m simulator.onetouch.site_cad write --out <폴더>

현장 도면 한 장에 부재 여러 줄을 적는 두 가지 방식을 만든다. 기호·규격·길이·수량은 모두 지은 값이다.
- 부재표 방식(table): 기호 · 규격 · 길이 · 수량을 한 줄씩 적은 표(끝에 합계 줄).
- 단품도 방식(piece): 부재마다 막대와 길이 치수를 그리고, 그 아래에 기호 · 규격 · 수량 글자를
  쌓아 적는다.
부재 줄 규칙(app/companies/onetouch/member_rules.py)이 적힌 대로 도는지 보는 데 쓴다.
인식 정확도를 말하는 자료가 아니다.
"""

import argparse
import io
from dataclasses import dataclass
from pathlib import Path

from ezdxf.document import Drawing
from ezdxf.filemanagement import new as new_document

TEXT_HEIGHT = 100
# 도면 머리글과 파일 이름. 화면(도면 목록·미리보기)에 그대로 보이므로 "가상"을 넣지 않는다
# (2026-12-23 PM 결정: 화면에 표시하지 않는다). 지어낸 도면이고 실제 도면이 아니다.
TABLE_TITLE = "A동 부재표"
PIECE_TITLE = "A동 단품도"
TABLE_FILE_NAME = "A동_부재표.dxf"
PIECE_FILE_NAME = "A동_단품도.dxf"
RATE_FILE_NAME = "kg단가표_2026-07.xlsx"
SHAPE_NAMES = {"square_tube": "ㅁ", "c_channel": "C"}


@dataclass(frozen=True)
class MemberSpecText:
    """가상 규격. lip은 형강의 립 치수(각관은 0)."""

    shape: str
    height: int
    width: int
    thickness: str
    lip: int = 0

    @property
    def text(self) -> str:
        middle = f"x{self.lip}" if self.lip else ""
        return f"{SHAPE_NAMES[self.shape]}-{self.height}x{self.width}{middle}x{self.thickness}t"


@dataclass(frozen=True)
class SiteMember:
    mark: str
    spec: MemberSpecText
    length_mm: int
    quantity: int


CHANNEL = MemberSpecText("c_channel", 120, 60, "3.0", lip=20)
CHANNEL_THIN = MemberSpecText("c_channel", 120, 60, "2.6", lip=20)
TUBE = MemberSpecText("square_tube", 80, 80, "3.0")

# 가상 현장 하나의 부재(지은 값). 같은 규격·길이가 두 번 나오지 않는다.
DEMO_MEMBERS: tuple[SiteMember, ...] = (
    SiteMember("G1", CHANNEL, 5200, 24),
    SiteMember("G2", CHANNEL, 4100, 12),
    SiteMember("G3", CHANNEL, 2950, 8),
    SiteMember("P1", TUBE, 3300, 16),
    SiteMember("P2", TUBE, 2700, 16),
    SiteMember("B1", CHANNEL_THIN, 1850, 40),
)
PIECES_PER_ROW = 3


def expected_members(members: tuple[SiteMember, ...] = DEMO_MEMBERS) -> list[dict[str, object]]:
    """이 가상 도면에서 읽혀야 하는 부재 줄."""
    return [
        {
            "shape": m.spec.shape,
            "height": m.spec.height,
            "width": m.spec.width,
            "thickness": str(float(m.spec.thickness)),
            "length_mm": m.length_mm,
            "quantity": m.quantity,
            "mark": m.mark,
        }
        for m in members
    ]


def _document() -> Drawing:
    doc = new_document("R2010", setup=True)
    doc.header["$INSUNITS"] = 4  # mm
    return doc


def _text(doc: Drawing, text: str, x: float, y: float) -> None:
    doc.modelspace().add_text(text, dxfattribs={"height": TEXT_HEIGHT}).set_placement((x, y))


def table_document(
    members: tuple[SiteMember, ...] = DEMO_MEMBERS, title: str = TABLE_TITLE
) -> Drawing:
    """부재표 방식: 한 줄에 기호 · 규격 · 길이 · 수량."""
    doc = _document()
    _text(doc, title, 0, 900)
    for x, head in ((0, "기호"), (1000, "규격"), (4000, "길이"), (5500, "수량")):
        _text(doc, head, x, 400)
    for row, member in enumerate(members):
        y = -300 * row
        _text(doc, member.mark, 0, y)
        _text(doc, member.spec.text, 1000, y)
        _text(doc, f"{member.length_mm:,}", 4000, y)
        _text(doc, f"{member.quantity}EA", 5500, y)
    y = -300 * len(members)
    _text(doc, "합계", 0, y)
    _text(doc, f"{sum(m.length_mm for m in members):,}", 4000, y)
    _text(doc, f"{sum(m.quantity for m in members)}EA", 5500, y)
    return doc


def piece_document(members: tuple[SiteMember, ...] = DEMO_MEMBERS) -> Drawing:
    """단품도 방식: 부재마다 막대와 길이 치수, 그 아래에 기호 · 규격 · 수량 글자."""
    doc = _document()
    msp = doc.modelspace()
    _text(doc, PIECE_TITLE, 0, 3000)
    for index, member in enumerate(members):
        column, row = index % PIECES_PER_ROW, index // PIECES_PER_ROW
        left, base = column * 8000, -row * 5000
        length = member.length_mm
        msp.add_lwpolyline(
            [(left, base + 800), (left + length, base + 800), (left + length, base + 900)],
            close=True,
        )
        dim = msp.add_linear_dim(
            base=(left, base + 1300), p1=(left, base + 900), p2=(left + length, base + 900)
        )
        dim.render()
        # 치수 글자의 자리와 측정값을 도면에 적어 둔다(CAD가 저장한 도면에는 들어 있는 값이다)
        dim.dimension.dxf.text_midpoint = (left + length / 2, base + 1300)
        dim.dimension.dxf.actual_measurement = float(length)
        center = left + length / 2
        _text(doc, member.spec.text, center, base + 300)
        _text(doc, member.mark, center, base + 150)
        _text(doc, f"{member.quantity}EA", center, base)
    return doc


def _bytes(doc: Drawing) -> bytes:
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def table_dxf_bytes(members: tuple[SiteMember, ...] = DEMO_MEMBERS) -> bytes:
    return _bytes(table_document(members))


def piece_dxf_bytes(members: tuple[SiteMember, ...] = DEMO_MEMBERS) -> bytes:
    return _bytes(piece_document(members))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m simulator.onetouch.site_cad")
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("write", help="가상 현장 도면 DXF를 폴더에 만든다")
    write.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / TABLE_FILE_NAME).write_bytes(table_dxf_bytes())
    (out / PIECE_FILE_NAME).write_bytes(piece_dxf_bytes())
    # 단가표 올리기 화면 확인용 가상 단가표(가상 현장 흐름의 규격을 쓴다)
    from simulator.onetouch.site_flow import rate_workbook_bytes

    (out / RATE_FILE_NAME).write_bytes(rate_workbook_bytes())
    print(f"가상 현장 도면 2개와 가상 단가표를 만들었습니다: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
