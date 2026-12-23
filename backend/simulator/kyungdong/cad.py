"""가상(synthetic) 압력용기 DXF 생성기 (QTE-01 테스트·synthetic 시연).

실제 회사 도면이 아니다. 치수(D, H, t)를 바꿔 만들 수 있어, 도면 치수가 바뀌면 추출 Feature와
(QTE-2의) BOM 수량이 바뀌는 것을 보여주는 데 쓴다. 도면 글자에는 종류 표시를 넣지 않는다
(2026-12-23 PM 결정). 생성기 도면인지는 도면번호의 V 접두어와 행의 data_source로 구분한다.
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
        # 도면 글자는 화면의 미리보기·추출 결과에 나온다. 종류 표시는 넣지 않는다
        "NOTE : ALL DIMENSIONS IN MM",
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


def _pdf_document(objects: list[bytes]) -> bytes:
    """PDF 객체 목록(1번부터) → 파일 바이트. 교차 참조 표를 직접 만든다."""
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii")
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode("ascii")
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n".encode("ascii")
    out += f"startxref\n{xref}\n%%EOF\n".encode("ascii")
    return bytes(out)


def vessel_pdf_bytes(spec: VesselSpec | None = None, pages: int = 1) -> bytes:
    """가상 압력용기 도면 PDF(벡터, 글자 층 있음). 글자는 영문·숫자만 쓴다(기본 글꼴).

    A3 가로 한 쪽에 동체 윤곽과 주기·표제란 글자를 넣는다. pages > 1이면 같은 쪽을 반복한다.
    실제 회사 도면이 아니다.
    """
    spec = spec or VesselSpec()
    d, h, t = spec.inner_diameter_mm, spec.height_mm, spec.thickness_mm
    width, height = 1191, 842  # A3 가로(pt)
    scale = 380 / max(d, h)
    x0, y0 = 620.0, 260.0
    w, hh = d * scale, h * scale
    top, mid, right = y0 + hh, x0 + w / 2, x0 + w
    lines = [
        f"{x0:.1f} {y0:.1f} {w:.1f} {hh:.1f} re S",  # 동체
        f"{x0:.1f} {top:.1f} m {mid:.1f} {top + w / 4:.1f} {right:.1f} {top:.1f} v S",
        f"{x0:.1f} {y0:.1f} m {mid:.1f} {y0 - w / 4:.1f} {right:.1f} {y0:.1f} v S",
        "820 40 340 90 re S",  # 표제란
    ]
    texts: list[tuple[float, float, int, str]] = [
        (60, 700, 14, f"SHELL : I.D {d:,} x {t}T x H{h:,}"),
        (60, 676, 14, f"MATERIAL : {spec.material}"),
        (60, 652, 14, f"CAPACITY : {spec.capacity_l:,}L"),
        (60, 628, 14, f"DESIGN PRESS : {spec.design_pressure}"),
        (60, 604, 12, "NOTE : ALL DIMENSIONS IN MM"),
        (830, 100, 12, "DWG NO"),
        (930, 100, 12, spec.drawing_no),
        (830, 70, 12, "SCALE 1/20"),
    ]
    if spec.jacket:
        texts.append((x0 + w + 20, y0 + hh / 2, 12, "JACKET"))
    if spec.agitator:
        texts.append((x0, y0 + hh + w / 4 + 20, 12, "AGITATOR 5.5kW"))
    for i in range(spec.nozzles):
        texts.append((x0 + (i + 1) * w / (spec.nozzles + 1), y0 + hh + w / 4 + 40, 10, f"N{i + 1}"))
    for x, y, size, text in texts:
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        lines.append(f"BT /F1 {size} Tf {x:.1f} {y:.1f} Td ({escaped}) Tj ET")
    stream = "\n".join(lines).encode("ascii")
    content = f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
    page_numbers = [3 + 2 * i for i in range(pages)]
    kids = " ".join(f"{n} 0 R" for n in page_numbers)
    font_number = 3 + 2 * pages
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode("ascii"),
    ]
    for number in page_numbers:
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] "
                f"/Contents {number + 1} 0 R "
                f"/Resources << /Font << /F1 {font_number} 0 R >> >> >>"
            ).encode("ascii")
        )
        objects.append(content)
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    return _pdf_document(objects)


def scanned_pdf_bytes(spec: VesselSpec | None = None) -> bytes:
    """글자 층이 없는 PDF(스캔본 흉내): 가상 도면 PDF의 첫 쪽을 그림으로 그려 그림만 넣는다."""
    import pypdfium2 as pdfium  # type: ignore[import-untyped]

    source = pdfium.PdfDocument(vessel_pdf_bytes(spec))
    try:
        image = source[0].render(scale=1.5).to_pil().convert("RGB")
    finally:
        source.close()
    stream = io.BytesIO()
    image.save(stream, format="PDF")
    return stream.getvalue()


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
    """python -m simulator.cad write --out <폴더>: 시연용 가상 도면 DXF·PDF를 만든다."""
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(prog="python -m simulator.cad")
    sub = parser.add_subparsers(dest="command", required=True)
    write = sub.add_parser("write", help="가상 압력용기 DXF·PDF 파일 생성")
    write.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, spec in DEMO_SPECS:
        (out / name).write_bytes(vessel_dxf_bytes(spec))
        print(out / name)
    # 가상 PDF 도면(벡터, 글자 층 있음)과 글자 층이 없는 PDF(스캔본 흉내)
    pdf_spec = VesselSpec(
        inner_diameter_mm=1200, height_mm=1500, capacity_l=1500, drawing_no="VD-0003"
    )
    (out / "VD-0003_vessel.pdf").write_bytes(vessel_pdf_bytes(pdf_spec))
    print(out / "VD-0003_vessel.pdf")
    (out / "VD-0004_vessel_scan.pdf").write_bytes(
        scanned_pdf_bytes(VesselSpec(drawing_no="VD-0004"))
    )
    print(out / "VD-0004_vessel_scan.pdf")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
