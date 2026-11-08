"""분석 항목 5: 육안 확인용 렌더링과 PDF 비교 이미지.

- 무작위 10개 DXF(모형 공간)를 PNG로 렌더링 → /reports/png/
- 파일명(확장자 제외, 정규화)이 같은 PDF·DWG 짝을 찾아
  DXF 렌더링과 PDF 첫 페이지를 나란히 놓은 이미지 → /reports/compare/
"""

from __future__ import annotations

import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from common import ANALYZE_CSV, DATA, DXF_DIR, INVENTORY_CSV, REPORTS, file_id, log, read_csv, write_csv

N_RANDOM = 10
SEED = 20261106
RENDER_TIMEOUT_S = 300


def render_one(dxf: Path, png: Path) -> None:
    import ezdxf
    import matplotlib

    matplotlib.use("Agg")
    from ezdxf import recover
    from ezdxf.addons.drawing import matplotlib as mpl_draw

    try:
        doc = ezdxf.readfile(dxf)
    except Exception:
        doc, _ = recover.readfile(dxf)
    mpl_draw.qsave(doc.modelspace(), str(png), bg="#FFFFFF", dpi=150, size_inches=(16, 11))


def render(dxf: Path, png: Path) -> str:
    png.parent.mkdir(parents=True, exist_ok=True)
    try:
        p = subprocess.run([sys.executable, __file__, "--one", str(dxf), str(png)],
                           capture_output=True, timeout=RENDER_TIMEOUT_S)
        if p.returncode == 0 and png.exists():
            return "ok"
        return "error: " + p.stderr.decode("utf-8", "replace")[-2000:]
    except subprocess.TimeoutExpired:
        return "timeout"


def norm_stem(relpath: str) -> str:
    return re.sub(r"[\s_\-.()]+", "", Path(relpath).stem.lower())


def compose(left: Path, right: Path, out: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(22, 8.5))
    for ax, img, title in ((axes[0], left, "DXF (LibreDWG -> ezdxf render)"), (axes[1], right, "PDF page 1")):
        ax.imshow(plt.imread(str(img)))
        ax.set_title(title)
        ax.axis("off")
    fig.tight_layout()
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=100)
    plt.close(fig)


def main() -> None:
    loaded = [a for a in read_csv(ANALYZE_CSV) if a.get("load_mode") in ("normal", "recover")]
    loaded_sha = {a["sha256"] for a in loaded}

    # 1) 무작위 10개
    picks = random.Random(SEED).sample(loaded, min(N_RANDOM, len(loaded)))
    rows = []
    for a in picks:
        fid = file_id(a["sha256"])
        st = render(DXF_DIR / f"{fid}.dxf", REPORTS / "png" / f"{fid}.png")
        rows.append({"kind": "random", "sha256": a["sha256"], "status": st, "pdf": "", "compare": ""})
        log(f"render {fid}: {st[:60]}")

    # 2) PDF ↔ DWG 짝 (파일명 기준)
    inv = read_csv(INVENTORY_CSV)
    dwgs: dict[str, list[dict]] = {}
    for r in inv:
        if r["category"] == "dwg":
            dwgs.setdefault(norm_stem(r["relpath"]), []).append(r)
    pdfs = [r for r in inv if r["format"] == "pdf"]
    pair_no = 0
    for pdf in pdfs:
        cands = dwgs.get(norm_stem(pdf["relpath"]), [])
        if not cands:
            rows.append({"kind": "pdf_unmatched", "sha256": pdf["sha256"], "status": "", "pdf": pdf["relpath"], "compare": ""})
            continue
        # 같은 폴더의 DWG를 우선
        cands.sort(key=lambda d: Path(d["relpath"]).parent != Path(pdf["relpath"]).parent)
        dwg = cands[0]
        pair_no += 1
        fid = file_id(dwg["sha256"])
        status = "dwg_not_loaded"
        cmp_path = ""
        if dwg["sha256"] in loaded_sha:
            png = REPORTS / "png" / f"{fid}.png"
            status = "ok" if png.exists() else render(DXF_DIR / f"{fid}.dxf", png)
            if status == "ok":
                with tempfile.TemporaryDirectory() as td:
                    base = Path(td) / "page"
                    p = subprocess.run(["pdftoppm", "-f", "1", "-l", "1", "-png", "-r", "100", "-singlefile",
                                        str(DATA / pdf["relpath"]), str(base)], capture_output=True, timeout=120)
                    pdf_png = base.with_suffix(".png")
                    if p.returncode == 0 and pdf_png.exists():
                        out = REPORTS / "compare" / f"pair{pair_no:02d}_{fid}.png"
                        compose(png, pdf_png, out)
                        cmp_path = str(out.relative_to(REPORTS))
                    else:
                        status = "pdf_render_error: " + p.stderr.decode("utf-8", "replace")[-500:]
        rows.append({"kind": "pdf_pair", "sha256": dwg["sha256"], "status": status,
                     "pdf": pdf["relpath"], "compare": cmp_path})
        log(f"pair {pair_no}: {status[:60]}")

    write_csv(REPORTS / "render.csv", rows, ["kind", "sha256", "status", "pdf", "compare"])


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--one":
        render_one(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        main()
