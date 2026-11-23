"""DXF → Vision용 PNG 그림 묶음 (QTE-01, QTE-02).

  python -m app.cad_render <in.dxf> <out_dir> [--cols 4 --rows 3]

- 그림: 01_full.png(도면 전체), 02_zoom.png(표제란 추정 영역 확대),
  03_… (도면을 cols×rows로 나눈 조각, 왼쪽 위부터 오른쪽으로, 가장자리 6% 겹침).
  기본 4×3이면 14장이다.
- ezdxf Recorder로 기록한 선·면을 Pillow로 직접 그린다(SVG → PNG 변환 도구를 쓰지 않는다).
- 자식 프로세스로 실행한다(app.cad_processing.run_limited: 시간·메모리 제한). 추출 규칙과 무관하다.
- 도면 글꼴(SHX 등)이 없으면 한글이 □로 나오므로 그리기 글꼴을 나눔고딕으로 바꾼다
  (글자 모양은 원본과 다를 수 있다).
- 종료 코드: 0 성공, 2 읽기 실패, 3 그릴 것이 없음.
"""

import argparse
import json
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

FULL_W = 1600
ZOOM_W = 2000
TILE_W = 1568
OVERLAP = 0.06
MAX_HEIGHT = 4000
HANGUL_FONT = "NanumGothic.ttf"
# 멀리 떨어진 점·작은 조각이 범위를 키워 그림이 비어 보이면 범위를 잡는 분위를 넓혀 다시 그린다.
TRIMS = (0.005, 0.02, 0.05, 0.10, 0.20, 0.30)
MIN_INK = 0.004  # 흰색이 아닌 점의 비율이 이보다 작으면 "비어 있다"고 본다
EXIT_READ_FAILED = 2
EXIT_EMPTY = 3

Point = tuple[float, float]
Box = tuple[float, float, float, float]
Primitive = tuple[str, list[Point]]


def use_hangul_font() -> None:
    from ezdxf.fonts import fonts

    original = fonts.make_font

    def make_font(font_name: str, cap_height: float, width_factor: float = 1.0) -> Any:
        return original(HANGUL_FONT, cap_height, width_factor)

    fonts.make_font = make_font


def record(dxf_path: str) -> Any:
    use_hangul_font()
    from ezdxf import recover
    from ezdxf.addons.drawing import config
    from ezdxf.addons.drawing.frontend import Frontend
    from ezdxf.addons.drawing.properties import RenderContext
    from ezdxf.addons.drawing.recorder import Recorder
    from ezdxf.filemanagement import readfile

    try:
        doc = readfile(dxf_path)
    except Exception:  # noqa: BLE001 - 구조가 깨진 파일은 복구 읽기로 한 번 더 시도한다
        doc, _ = recover.readfile(dxf_path)
    recorder = Recorder()
    cfg = config.Configuration(
        background_policy=config.BackgroundPolicy.WHITE,
        color_policy=config.ColorPolicy.BLACK,
    )
    Frontend(RenderContext(doc), recorder, config=cfg).draw_layout(doc.modelspace())
    return recorder.player()


def primitives(player: Any) -> Iterator[Primitive]:
    """(종류, 꼭짓점 목록) — line / poly / fill."""
    from ezdxf.addons.drawing.recorder import (
        FilledPathsRecord,
        PathRecord,
        PointsRecord,
        SolidLinesRecord,
    )

    for rec, _props in player.recordings():
        if isinstance(rec, PointsRecord):
            pts = [(v.x, v.y) for v in rec.points.vertices()]
            if len(pts) > 2:
                yield "fill", pts
            elif len(pts) == 2:
                yield "line", pts
        elif isinstance(rec, SolidLinesRecord):
            pts = [(v.x, v.y) for v in rec.lines.vertices()]
            for i in range(0, len(pts) - 1, 2):
                yield "line", [pts[i], pts[i + 1]]
        elif isinstance(rec, PathRecord):
            pts = [(v.x, v.y) for v in rec.path.flattening(0.5)]
            if len(pts) >= 2:
                yield "poly", pts
        elif isinstance(rec, FilledPathsRecord):
            for path in rec.paths:
                pts = [(v.x, v.y) for v in path.flattening(0.5)]
                if len(pts) > 2:
                    yield "fill", pts


def extent_for(prims: Sequence[Primitive], trim: float) -> Box:
    xs = sorted(p[0] for _, pts in prims for p in pts)
    ys = sorted(p[1] for _, pts in prims for p in pts)
    k = max(0, int(len(xs) * trim))
    return (xs[k], ys[k], xs[-1 - k], ys[-1 - k])


def padded(ext: Box) -> Box:
    pad_x, pad_y = (ext[2] - ext[0]) * 0.02, (ext[3] - ext[1]) * 0.02
    return (ext[0] - pad_x, ext[1] - pad_y, ext[2] + pad_x, ext[3] + pad_y)


def ink_ratio(img: Image.Image) -> float:
    hist = img.convert("L").histogram()
    total = sum(hist)
    return 0.0 if total == 0 else 1 - hist[255] / total


def paint(prims: Sequence[Primitive], box: Box, width: int) -> Image.Image:
    x0, y0, x1, y1 = box
    w, h = max(x1 - x0, 1e-9), max(y1 - y0, 1e-9)
    scale = width / w
    height = max(1, min(int(h * scale), MAX_HEIGHT))
    img = Image.new("RGB", (width, height), "white")
    pen = ImageDraw.Draw(img)
    for kind, pts in prims:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        if max(xs) < x0 or min(xs) > x1 or max(ys) < y0 or min(ys) > y1:
            continue
        q = [((p[0] - x0) * scale, height - (p[1] - y0) * scale) for p in pts]
        if kind == "fill":
            pen.polygon(q, fill="black")
        else:
            pen.line(q, fill="black", width=1)
    return img


def robust_extent(prims: Sequence[Primitive]) -> Box:
    """그림이 비어 보이지 않는 가장 작은 분위의 범위."""
    best: tuple[Box, float] | None = None
    for trim in TRIMS:
        ext = extent_for(prims, trim)
        if ext[2] - ext[0] <= 0 or ext[3] - ext[1] <= 0:
            continue
        ink = ink_ratio(paint(prims, padded(ext), 800))
        if best is None or ink > best[1]:
            best = (ext, ink)
        if ink >= MIN_INK:
            return ext
    return extent_for(prims, TRIMS[0]) if best is None else best[0]


def zoom_box(prims: Sequence[Primitive], ext: Box) -> Box:
    """표제란 추정 영역(오른쪽 아래). 비어 있으면 선·글자가 가장 많은 영역."""
    ext_w, ext_h = ext[2] - ext[0], ext[3] - ext[1]
    zw, zh = ext_w * 0.22, ext_h * 0.16
    box: Box = (ext[2] - zw, ext[1], ext[2], ext[1] + zh)
    if ink_ratio(paint(prims, box, 600)) >= MIN_INK:
        return box
    best_box, best_ink = box, 0.0
    for i in range(8):
        for j in range(8):
            bx = ext[0] + (ext_w - zw) * i / 7
            by = ext[1] + (ext_h - zh) * j / 7
            candidate: Box = (bx, by, bx + zw, by + zh)
            value = ink_ratio(paint(prims, candidate, 300))
            if value > best_ink:
                best_box, best_ink = candidate, value
    return best_box


def tile_boxes(ext: Box, cols: int, rows: int) -> list[Box]:
    x0, y0, x1, y1 = ext
    w, h = (x1 - x0) / cols, (y1 - y0) / rows
    boxes: list[Box] = []
    for row in range(rows):  # 위 → 아래
        for col in range(cols):
            boxes.append(
                (
                    x0 + col * w - w * OVERLAP,
                    y1 - (row + 1) * h - h * OVERLAP,
                    x0 + (col + 1) * w + w * OVERLAP,
                    y1 - row * h + h * OVERLAP,
                )
            )
    return boxes


def render(dxf_path: str, out_dir: Path, cols: int, rows: int) -> int:
    """그림 수를 돌려준다. 그릴 것이 없으면 0."""
    prims = list(primitives(record(dxf_path)))
    if not prims:
        return 0
    ext = robust_extent(prims)
    paint(prims, padded(ext), FULL_W).save(out_dir / "01_full.png", optimize=True)
    paint(prims, zoom_box(prims, ext), ZOOM_W).save(out_dir / "02_zoom.png", optimize=True)
    for number, box in enumerate(tile_boxes(ext, cols, rows), start=3):
        paint(prims, box, TILE_W).save(out_dir / f"{number:02d}_tile.png", optimize=True)
    return 2 + cols * rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cad_render")
    parser.add_argument("dxf")
    parser.add_argument("out_dir")
    parser.add_argument("--cols", type=int, default=4)
    parser.add_argument("--rows", type=int, default=3)
    args = parser.parse_args(argv)
    out_dir = Path(args.out_dir)
    try:
        count = render(args.dxf, out_dir, args.cols, args.rows)
    except MemoryError:
        raise
    except Exception as exc:  # noqa: BLE001 - 원문에는 도면 글자가 들어갈 수 있어 종류만 남긴다
        print(type(exc).__name__, file=sys.stderr)
        return EXIT_READ_FAILED
    if count == 0:
        return EXIT_EMPTY
    (out_dir / "render.json").write_text(json.dumps({"images": count}), "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
