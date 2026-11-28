"""PDF 도면 읽기: 쪽을 그림으로 그리고, 글자 층이 있으면 글자를 뽑아 규칙 경로에 넣는다 (QTE-01).

  python -m app.cad_pdf pages <in.pdf> <out.json>
      쪽 수만 센다(업로드 때 상한 확인용).
  python -m app.cad_pdf extract <in.pdf> <out_dir> [--file-name …] [--max-pages N] [--scale S]
                                [--cols 4 --rows 3] [--table-labels labels.json]
      result.json(DXF 추출과 같은 형식), preview.png(첫 쪽), images/NN_*.png(Vision용)을 만든다.

- 자식 프로세스로만 실행한다(app.cad_processing.run_limited: 시간·메모리 제한). 손상된 PDF가
  API·worker 프로세스를 죽이지 않게 하기 위해서다.
- 글자: PDFium의 글자 층에서 글자 덩어리와 위치를 읽어 DXF 텍스트와 같은 규칙(app.cad_extract)에
  넣는다. 스캔본처럼 글자 층이 없으면 규칙으로는 값을 읽지 못하고 Vision만 쓴다(경고를 남긴다).
- 표 구조(선으로 나뉜 칸)와 치수 객체는 PDF에서 읽지 않는다 [가정: 글자 패턴 규칙만].
- 그림: 01_full(첫 쪽 전체), 02_zoom(첫 쪽 오른쪽 아래 = 표제란 추정), 03~ (첫 쪽을 cols×rows로 나눈
  조각), 그 뒤에 둘째 쪽부터 한 쪽에 한 장(최대 EXTRA_PAGE_LIMIT장).
- 종료 코드: 0 성공, 2 읽기 실패(손상·암호), 3 그 밖의 오류, 4 메모리 부족, 6 쪽 수 상한 초과.
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from app.config import Settings

EXIT_READ_FAILED = 2
EXIT_OTHER = 3
EXIT_MEMORY = 4
EXIT_TOO_MANY_PAGES = 6
FULL_W = 1600
ZOOM_W = 2000
TILE_W = 1568
OVERLAP = 0.06
# 둘째 쪽부터는 한 쪽에 한 장씩, 이 수까지만 Vision에 보낸다(그림 수 = 비용) [가정]
EXTRA_PAGE_LIMIT = 6
MAX_TEXTS = 200_000
PAGE_COUNT_TIMEOUT_SECONDS = 20
PAGE_COUNT_MAX_MEMORY_MB = 512
NO_TEXT_WARNING = (
    "글자 층이 없는 PDF입니다(스캔본으로 보입니다). "
    "규칙으로는 값을 읽지 못하고 Vision 값만 있습니다."
)
PDF_SCOPE_WARNING = "PDF 도면: 글자만 읽었습니다(표의 칸 구조와 치수 객체는 읽지 않습니다)."


def pdf_page_count(settings: Settings, content: bytes) -> int | None:
    """쪽 수. 열 수 없으면(손상·암호·시간 초과) None. 자식 프로세스에서 센다."""
    from app.cad_processing import BACKEND_DIR, child_env, run_limited

    with tempfile.TemporaryDirectory(prefix="pdf-") as work:
        source = Path(work) / "input.pdf"
        source.write_bytes(content)
        out = Path(work) / "pages.json"
        step = run_limited(
            [sys.executable, "-m", "app.cad_pdf", "pages", str(source), str(out)],
            timeout_seconds=PAGE_COUNT_TIMEOUT_SECONDS,
            max_memory_mb=PAGE_COUNT_MAX_MEMORY_MB,
            cwd=BACKEND_DIR,
            env=child_env(),
        )
        if step.timed_out or step.returncode != 0 or not out.exists():
            return None
        pages = json.loads(out.read_text("utf-8")).get("pages")
    return pages if isinstance(pages, int) and pages > 0 else None


def _open(path: str) -> Any:
    import pypdfium2 as pdfium  # type: ignore[import-untyped]

    return pdfium.PdfDocument(path)


def page_texts(page: Any, page_no: int, y_offset: float) -> list[Any]:
    """한 쪽의 글자 덩어리(위치 포함). 쪽마다 y를 아래로 밀어 쪽끼리 좌표가 겹치지 않게 한다."""
    from app.cad_extract import TextItem, normalize_text

    items: list[Any] = []
    textpage = page.get_textpage()
    try:
        for index in range(textpage.count_rects()):
            left, bottom, right, top = textpage.get_rect(index)
            text = normalize_text(textpage.get_text_bounded(left, bottom, right, top)).strip()
            if text:
                items.append(
                    TextItem(
                        text=text,
                        handle=f"p{page_no}-{index}",
                        x=float(left),
                        y=float(bottom) - y_offset,
                        layer=f"page{page_no}",
                    )
                )
    finally:
        textpage.close()
    return items


def _fit(image: Any, width: int) -> Any:
    if image.width <= width:
        return image
    return image.resize((width, max(1, round(image.height * width / image.width))))


def render_pages(pdf: Any, out_dir: Path, scale: float, cols: int, rows: int) -> int:
    """Vision용 그림과 미리보기를 만든다. 그림 수를 돌려준다."""
    images = out_dir / "images"
    images.mkdir()
    first = pdf[0].render(scale=scale).to_pil().convert("RGB")
    _fit(first, FULL_W).save(out_dir / "preview.png", optimize=True)
    _fit(first, FULL_W).save(images / "01_full.png", optimize=True)
    w, h = first.size
    zoom = first.crop((int(w * 0.62), int(h * 0.74), w, h))
    _fit(zoom, ZOOM_W).save(images / "02_zoom.png", optimize=True)
    number = 2
    tile_w, tile_h = w / cols, h / rows
    for row in range(rows):
        for col in range(cols):
            number += 1
            box = (
                max(0, int(col * tile_w - tile_w * OVERLAP)),
                max(0, int(row * tile_h - tile_h * OVERLAP)),
                min(w, int((col + 1) * tile_w + tile_w * OVERLAP)),
                min(h, int((row + 1) * tile_h + tile_h * OVERLAP)),
            )
            _fit(first.crop(box), TILE_W).save(images / f"{number:02d}_tile.png", optimize=True)
    for index in range(1, min(len(pdf), 1 + EXTRA_PAGE_LIMIT)):
        number += 1
        page_image = pdf[index].render(scale=scale).to_pil().convert("RGB")
        _fit(page_image, FULL_W).save(images / f"{number:02d}_page{index + 1}.png", optimize=True)
    return number


def extract(
    path: str,
    out_dir: Path,
    file_name: str | None,
    max_pages: int,
    scale: float,
    cols: int,
    rows: int,
    table_labels: dict[str, list[str]] | None,
    rules_module: str | None = None,
) -> int:
    from app.cad_extract import EXIT_START, extract_features, load_rules
    from app.cad_table import label_index

    try:
        rules = load_rules(rules_module)
    except ImportError:
        return EXIT_START
    try:
        pdf = _open(path)
        page_total = len(pdf)
    except MemoryError:
        return EXIT_MEMORY
    except Exception:  # noqa: BLE001 - 손상·암호 걸린 PDF. 원문 메시지는 남기지 않는다
        return EXIT_READ_FAILED
    try:
        if page_total == 0:
            return EXIT_READ_FAILED
        if page_total > max_pages:
            return EXIT_TOO_MANY_PAGES
        texts: list[Any] = []
        y_offset = 0.0
        for index in range(page_total):
            page = pdf[index]
            texts += page_texts(page, index + 1, y_offset)
            y_offset += float(page.get_height()) + 100.0
            if len(texts) > MAX_TEXTS:
                texts = texts[:MAX_TEXTS]
                break
        warnings = [PDF_SCOPE_WARNING]
        if not texts:
            warnings.append(NO_TEXT_WARNING)
        labels = table_labels or {}
        features = extract_features(
            texts, [], file_name, None, frozenset(label_index(labels)), rules
        )
        image_count = render_pages(pdf, out_dir, scale, cols, rows)
        result = {
            "dxf_version": None,
            "insunits": None,
            "entity_counts": {"PDF_PAGE": page_total},
            "text_count": len(texts),
            "dimension_count": 0,
            "layer_count": 0,
            "extents": None,
            "warnings": warnings,
            "features": features,
            "preview_bytes": (out_dir / "preview.png").stat().st_size,
            "preview_note": None,
            "image_count": image_count,
        }
        (out_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False), "utf-8")
    except MemoryError:
        return EXIT_MEMORY
    except Exception as exc:  # noqa: BLE001 - 종류만 남긴다(도면 글자가 들어갈 수 있다)
        print(type(exc).__name__, file=sys.stderr)
        return EXIT_OTHER
    finally:
        pdf.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cad_pdf")
    sub = parser.add_subparsers(dest="command", required=True)
    pages = sub.add_parser("pages")
    pages.add_argument("pdf")
    pages.add_argument("out")
    run = sub.add_parser("extract")
    run.add_argument("pdf")
    run.add_argument("out_dir")
    run.add_argument("--file-name")
    run.add_argument("--max-pages", type=int, default=10)
    run.add_argument("--scale", type=float, default=2.0)
    run.add_argument("--cols", type=int, default=4)
    run.add_argument("--rows", type=int, default=3)
    run.add_argument("--table-labels")
    run.add_argument("--rules")
    args = parser.parse_args(argv)
    if args.command == "pages":
        try:
            pdf = _open(args.pdf)
            count = len(pdf)
            pdf.close()
        except MemoryError:
            return EXIT_MEMORY
        except Exception:  # noqa: BLE001
            return EXIT_READ_FAILED
        Path(args.out).write_text(json.dumps({"pages": count}), "utf-8")
        return 0
    labels = None
    if args.table_labels:
        labels = json.loads(Path(args.table_labels).read_text("utf-8"))
    return extract(
        args.pdf,
        Path(args.out_dir),
        args.file_name,
        args.max_pages,
        args.scale,
        args.cols,
        args.rows,
        labels,
        args.rules,
    )


if __name__ == "__main__":
    raise SystemExit(main())
