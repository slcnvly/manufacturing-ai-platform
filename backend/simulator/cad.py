"""가상(synthetic) 압력용기 DXF 생성기 (QTE-01 테스트·synthetic 시연).

실제 회사 도면이 아니다. 치수(D, H, t)를 바꿔 만들 수 있어, 도면 치수가 바뀌면 추출 Feature와
(QTE-2의) BOM 수량이 바뀌는 것을 보여주는 데 쓴다. 표제란 텍스트에 "가상 도면"을 넣는다.
"""

import io
from dataclasses import dataclass

from ezdxf import bbox
from ezdxf.document import Drawing
from ezdxf.filemanagement import new as new_document


@dataclass(frozen=True)
class VesselSpec:
    inner_diameter_mm: int = 1100
    height_mm: int = 1400
    thickness_mm: int = 6
    material: str = "SUS316L"
    capacity_l: int = 1000
    drawing_no: str = "VD-0001"
    nozzles: int = 4
    jacket: bool = True
    agitator: bool = False
    design_pressure: str = "3.5 KG/CM2G"
    # True면 도면번호를 표제란 블록 속성(ATTRIB)으로, False면 "DWG NO" 라벨 옆 텍스트로 넣는다.
    title_attrib: bool = True


def vessel_document(spec: VesselSpec | None = None) -> Drawing:
    spec = spec or VesselSpec()
    doc = new_document("R2010", setup=True)
    doc.header["$INSUNITS"] = 4  # mm
    msp = doc.modelspace()
    d, h, t = spec.inner_diameter_mm, spec.height_mm, spec.thickness_mm
    r = d / 2
    # 동체(정면도): 직사각형, 상·하부 경판: 호
    msp.add_lwpolyline(
        [(-r, 0), (r, 0), (r, h), (-r, h)], close=True, dxfattribs={"layer": "SHELL"}
    )
    msp.add_arc((0, h), r, 0, 180, dxfattribs={"layer": "HEAD"})
    msp.add_arc((0, 0), r, 180, 360, dxfattribs={"layer": "HEAD"})
    # 노즐
    for i in range(spec.nozzles):
        x = -r + (i + 1) * d / (spec.nozzles + 1)
        msp.add_line((x, h + r * 0.6), (x, h + r * 0.6 + 150), dxfattribs={"layer": "NOZZLE"})
        msp.add_text(f"N{i + 1}", dxfattribs={"height": 25, "layer": "NOZZLE"}).set_placement(
            (x, h + r * 0.6 + 180)
        )
    # 치수: 높이(선형), 내경(지름)
    dim = msp.add_linear_dim(base=(r + 200, 0), p1=(r, 0), p2=(r, h), angle=90)
    dim.render()
    dia = msp.add_diameter_dim(center=(0, -r * 1.8), radius=r, angle=30)
    dia.render()
    msp.add_circle((0, -r * 1.8), r, dxfattribs={"layer": "SHELL"})
    if spec.jacket:
        msp.add_lwpolyline(
            [(-r - 50, h * 0.1), (-r - 50, h * 0.8), (r + 50, h * 0.8), (r + 50, h * 0.1)],
            dxfattribs={"layer": "JACKET"},
        )
        msp.add_text("JACKET", dxfattribs={"height": 30}).set_placement((r + 80, h * 0.5))
    if spec.agitator:
        msp.add_text("AGITATOR 5.5kW", dxfattribs={"height": 30}).set_placement((0, h + r))
    # 주기·사양 텍스트
    notes = [
        f"SHELL : I.D {d:,} x {t}T x H{h:,}",
        f"MATERIAL : {spec.material}",
        f"CAPACITY : {spec.capacity_l:,}L",
        f"DESIGN PRESS : {spec.design_pressure}",
        "가상 도면(synthetic) - 실제 회사 도면 아님",
    ]
    for i, note in enumerate(notes):
        msp.add_text(note, dxfattribs={"height": 30}).set_placement((-r - 1200, h - i * 60))
    # 표제란
    tx, ty = r + 600, -r * 2.8
    if spec.title_attrib:
        block = doc.blocks.new("TITLE")
        block.add_text("DWG NO", dxfattribs={"height": 20}).set_placement((0, 0))
        block.add_attdef("DWG_NO", (150, 0), dxfattribs={"height": 20})
        insert = msp.add_blockref("TITLE", (tx, ty))
        insert.add_auto_attribs({"DWG_NO": spec.drawing_no})
    else:
        msp.add_text("DWG NO", dxfattribs={"height": 20}).set_placement((tx, ty))
        msp.add_text(spec.drawing_no, dxfattribs={"height": 20}).set_placement((tx + 150, ty))
    msp.add_text("SCALE 1/20", dxfattribs={"height": 20}).set_placement((tx, ty - 40))
    # 헤더 범위($EXTMIN/$EXTMAX)를 그림 범위로 채운다(비우면 "도면 범위 미상" 경고가 나온다).
    # 글자는 글꼴이 없는 환경에서 크기를 잴 수 없어 선·원 등 형상만으로 잰다(표시용).
    shapes = [e for e in msp if e.dxftype() not in ("TEXT", "MTEXT", "INSERT")]
    box = bbox.extents(shapes, fast=True)
    if box.has_data:
        msp.dxf.extmin, msp.dxf.extmax = box.extmin, box.extmax
    return doc


def vessel_dxf_bytes(spec: VesselSpec | None = None) -> bytes:
    stream = io.StringIO()
    vessel_document(spec).write(stream)
    return stream.getvalue().encode("utf-8")


DEMO_SPECS = (
    ("VD-0001_vessel_1000L.dxf", VesselSpec()),
    (
        "VD-0002_vessel_2000L.dxf",
        VesselSpec(
            inner_diameter_mm=1400,
            height_mm=1600,
            thickness_mm=8,
            capacity_l=2000,
            drawing_no="VD-0002",
            nozzles=6,
            agitator=True,
            title_attrib=False,
        ),
    ),
)


def main(argv: list[str] | None = None) -> int:
    """python -m simulator.cad write --out <폴더>: 시연용 가상 도면 DXF를 만든다."""
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(prog="python -m simulator.cad")
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("write", help="가상 압력용기 DXF 파일 생성")
    write.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, spec in DEMO_SPECS:
        (out / name).write_bytes(vessel_dxf_bytes(spec))
        print(out / name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
