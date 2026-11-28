"""가상(synthetic) 롤포밍 제품 도면 DXF 생성기(이 회사 전용). 실제 회사 도면이 아니다.

  python -m simulator.cad write --out <폴더>

길이·두께·단면 치수·홀·슬롯 수를 바꿔 만들 수 있어, 도면 값이 바뀌면 읽은 항목과 BOM 수량이 바뀌는
것을 보여 주는 데 쓴다. 표제란 글자에 "가상 도면"을 넣는다.
도면에 적는 방식(주기 글자, HOLE·SLOT 레이어)은 지은 것이다 [가정]. 실제 도면과 무관하다.
"""

import io
from dataclasses import dataclass
from decimal import Decimal

from ezdxf.document import Drawing
from ezdxf.filemanagement import new as new_document

# 형상 코드 → (제품군 이름, 도면에 적는 영문 이름). 제품군 이름은 회사 프로필과 같다(계획서 15쪽)
SHAPES: dict[str, tuple[str, str]] = {
    "CH": ("잔넬", "CHANNEL"),
    "TB": ("T바", "T-BAR"),
    "SQ": ("각관", "SQUARE PIPE"),
    "CS": ("C형강", "C-STEEL"),
}
HOLE_DIAMETER = 9
SLOT_SIZE = (30, 9)


@dataclass(frozen=True)
class ProfileSpec:
    shape: str = "CH"
    length_mm: int = 3000
    thickness_mm: str = "1.6"
    width_mm: int = 41
    height_mm: int = 41
    holes: int = 12
    slots: int = 4
    material: str = "SS400"
    drawing_no: str = "VPD-0001"


def expected_features(spec: ProfileSpec) -> dict[str, str]:
    """이 가상 도면에서 읽혀야 하는 값(항목 이름 → 화면에 보이는 값)."""
    return {
        "drawing_no": spec.drawing_no,
        "material": spec.material,
        "thickness_mm": f"{Decimal(spec.thickness_mm).normalize():f}",
        "cut_length_mm": str(spec.length_mm),
        "section_width_mm": str(spec.width_mm),
        "section_height_mm": str(spec.height_mm),
        "profile_shape": SHAPES[spec.shape][0],
        "hole_count": str(spec.holes),
        "slot_count": str(spec.slots),
    }


def profile_document(spec: ProfileSpec | None = None) -> Drawing:
    spec = spec or ProfileSpec()
    doc = new_document("R2010", setup=True)
    doc.header["$INSUNITS"] = 4  # mm
    for layer in ("PROFILE", "HOLE", "SLOT"):
        doc.layers.add(layer)
    msp = doc.modelspace()
    length, height = spec.length_mm, spec.height_mm
    # 측면도: 길이 × 단면 높이
    msp.add_lwpolyline(
        [(0, 0), (length, 0), (length, height), (0, height)],
        close=True,
        dxfattribs={"layer": "PROFILE"},
    )
    middle = height / 2
    for index in range(spec.holes):
        x = (index + 1) * length / (spec.holes + 1)
        msp.add_circle((x, middle), HOLE_DIAMETER / 2, dxfattribs={"layer": "HOLE"})
    slot_w, slot_h = SLOT_SIZE
    for index in range(spec.slots):
        x = (index + 0.5) * length / max(spec.slots, 1)
        y = height + 40  # 평면도 쪽에 따로 그린다(홀과 겹치지 않게)
        msp.add_lwpolyline(
            [(x, y), (x + slot_w, y), (x + slot_w, y + slot_h), (x, y + slot_h)],
            close=True,
            dxfattribs={"layer": "SLOT"},
        )
    dim = msp.add_linear_dim(base=(0, -60), p1=(0, 0), p2=(length, 0))
    dim.render()
    name, english = SHAPES[spec.shape]
    notes = [
        "가상 도면 (synthetic) - 실제 도면 아님",
        f"가상 {name} ({english})",
        f"MATERIAL : {spec.material}",
        f"T={spec.thickness_mm}",
        f"L={spec.length_mm}",
        f"{spec.width_mm}x{spec.height_mm}",
        f"{spec.holes}-Ø{HOLE_DIAMETER} HOLE",
        f"SLOT {spec.slots}EA",
        f"DWG NO : {spec.drawing_no}",
    ]
    for row, text in enumerate(notes):
        msp.add_text(text, dxfattribs={"height": 12}).set_placement((0, -120 - 22 * row))
    return doc


def profile_dxf_bytes(spec: ProfileSpec | None = None) -> bytes:
    stream = io.StringIO()
    profile_document(spec).write(stream)
    return stream.getvalue().encode("utf-8")


DEMO_SPECS: tuple[tuple[str, ProfileSpec], ...] = (
    ("VPD-0001_channel.dxf", ProfileSpec()),
    (
        "VPD-0002_square_pipe.dxf",
        ProfileSpec(
            shape="SQ",
            length_mm=6000,
            thickness_mm="2.3",
            width_mm=50,
            height_mm=50,
            holes=24,
            slots=0,
            material="SS400",
            drawing_no="VPD-0002",
        ),
    ),
    (
        "VPD-0003_c_steel.dxf",
        ProfileSpec(
            shape="CS",
            length_mm=4500,
            thickness_mm="2",
            width_mm=75,
            height_mm=45,
            holes=8,
            slots=6,
            material="SUS304",
            drawing_no="VPD-0003",
        ),
    ),
)


def main(argv: list[str] | None = None) -> int:
    """python -m simulator.cad write --out <폴더>: 시연용 가상 도면 DXF를 만든다."""
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(prog="python -m simulator.cad")
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("write", help="가상 롤포밍 제품 도면 DXF 파일 생성")
    write.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, spec in DEMO_SPECS:
        (out / name).write_bytes(profile_dxf_bytes(spec))
        print(out / name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
