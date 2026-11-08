"""분석 항목 3: 변환된 DXF 분석 (ezdxf, 실패 시 recover 모드).

파일마다 별도 프로세스로 분석한다(오래 걸리거나 죽는 파일이 전체를 멈추지 않게).
도면 텍스트와 좌표는 저장소 밖 /reports/texts/<id>.json 에만 저장한다.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from common import (
    ANALYZE_CSV, CONVERT_CSV, DXF_DIR, TEXT_DIR, dump_json, file_id, load_done, log, read_csv,
    write_csv,
)

PER_FILE_TIMEOUT_S = 300
MAX_DEPTH = 6          # 블록 안 블록 전개 깊이
MAX_TEXTS = 200_000    # 비정상적으로 큰 도면 방어

RE_HANGUL = re.compile(r"[\uac00-\ud7a3\u3131-\u318e]")
RE_QRUN = re.compile(r"\?{2,}")
RE_UESC = re.compile(r"\\U\+[0-9A-Fa-f]{4}|\\M\+\d[0-9A-Fa-f]{4}")
RE_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
RE_HAN = re.compile(r"[\u4e00-\u9fff]")
RE_SURR = re.compile(r"[\ud800-\udfff]")
OK_LATIN1 = set("°±²³µ×øØ·¼½¾")


def garble_flags(s: str) -> list[str]:
    flags = []
    hangul = bool(RE_HANGUL.search(s))
    if "\ufffd" in s:
        flags.append("replacement_char")
    if RE_SURR.search(s):
        flags.append("lone_surrogate")
    if RE_QRUN.search(s):
        flags.append("question_run")
    if RE_UESC.search(s):
        flags.append("unresolved_unicode_escape")
    if RE_CTRL.search(s):
        flags.append("control_char")
    latin = [c for c in s if "\u0080" <= c <= "\u00ff" and c not in OK_LATIN1]
    if len(latin) >= 2 and not hangul:
        flags.append("latin1_mojibake")
    if len(RE_HAN.findall(s)) >= 2 and not hangul:
        flags.append("han_without_hangul")
    return flags


# ---------------------------------------------------------------- 파일 1개 분석

def collect_texts(entities, space: str, layout_idx: int, out: list, depth: int = 0) -> None:
    for e in entities:
        if len(out) >= MAX_TEXTS:
            return
        t = e.dxftype()
        try:
            if t == "TEXT":
                p = e.dxf.insert
                out.append([space, layout_idx, t, p.x, p.y, e.dxf.get("height", 0), e.dxf.text, depth])
            elif t == "MTEXT":
                p = e.dxf.insert
                out.append([space, layout_idx, t, p.x, p.y, e.dxf.get("char_height", 0), e.plain_text(), depth])
            elif t == "INSERT":
                for a in e.attribs:
                    p = a.dxf.insert
                    out.append([space, layout_idx, "ATTRIB", p.x, p.y, a.dxf.get("height", 0), a.dxf.text, depth])
                if depth < MAX_DEPTH:
                    collect_texts(e.virtual_entities(), space, layout_idx, out, depth + 1)
        except Exception as exc:  # 개별 엔터티 실패는 건너뛰고 셈만 한다
            out.append([space, layout_idx, "ERROR", 0, 0, 0, type(exc).__name__, depth])


def analyze_one(dxf_path: Path, text_json: Path) -> dict:
    import ezdxf
    from ezdxf import recover
    from ezdxf.lldxf.const import BLK_XREF, BLK_XREF_OVERLAY

    res: dict = {"load_mode": "", "load_error": ""}
    t0 = time.monotonic()
    try:
        doc = ezdxf.readfile(dxf_path)
        auditor = doc.audit()
        res["load_mode"] = "normal"
    except Exception as exc:
        res["load_error"] = f"{type(exc).__name__}: {exc}"
        try:
            doc, auditor = recover.readfile(dxf_path)
            res["load_mode"] = "recover"
        except Exception as exc2:
            res["load_mode"] = "failed"
            res["load_error"] += f" | recover {type(exc2).__name__}: {exc2}"
            res["seconds"] = time.monotonic() - t0
            return res

    res["audit_errors"] = len(auditor.errors)
    res["audit_fixes"] = len(auditor.fixes)
    res["audit_error_codes"] = dict(Counter(str(e.code) for e in auditor.errors))

    h = doc.header
    res["acadver"] = doc.dxfversion
    res["insunits"] = h.get("$INSUNITS", "missing")
    res["dwgcodepage"] = h.get("$DWGCODEPAGE", "missing")

    msp = doc.modelspace()
    res["msp_counts"] = dict(Counter(e.dxftype() for e in msp))
    psp_counts: Counter = Counter()
    psp_layouts = [l for l in doc.layouts if l.name != "Model"]
    psp_nonempty = 0
    for lay in psp_layouts:
        c = Counter(e.dxftype() for e in lay)
        if sum(c.values()):
            psp_nonempty += 1
        psp_counts.update(c)
    res["psp_counts"] = dict(psp_counts)
    res["psp_layouts"] = len(psp_layouts)
    res["psp_layouts_nonempty"] = psp_nonempty

    res["layers"] = len(doc.layers)
    blocks = [b for b in doc.blocks if not b.name.lower().startswith(("*model_space", "*paper_space"))]
    res["blocks_total"] = len(blocks)
    res["blocks_named"] = sum(1 for b in blocks if not b.name.startswith("*"))
    # BLOCK 플래그 4=xref, 8=xref overlay (ezdxf 1.4.5에는 overlay 판별 속성이 없음)
    res["xref_blocks"] = sum(1 for b in blocks if b.block.dxf.get("flags", 0) & (BLK_XREF | BLK_XREF_OVERLAY))

    inserts = 0
    inserts_attrib = 0
    dims = 0
    dim_override = 0
    dim_annotated = 0
    images = 0
    underlays = 0
    ole = 0
    all_layouts = [msp, *psp_layouts]
    for lay in all_layouts:
        for e in lay:
            t = e.dxftype()
            if t == "INSERT":
                inserts += 1
                if len(e.attribs):
                    inserts_attrib += 1
            elif t == "DIMENSION":
                dims += 1
                txt = e.dxf.get("text", "")
                if txt and txt != "<>":
                    if "<>" in txt:
                        dim_annotated += 1  # 측정값 + 접두/접미 문구
                    else:
                        dim_override += 1   # 측정값을 문자로 덮어씀
            elif t == "IMAGE":
                images += 1
            elif t.endswith("UNDERLAY"):
                underlays += 1
            elif t == "OLE2FRAME":
                ole += 1
    res.update(
        inserts=inserts, inserts_with_attrib=inserts_attrib, dimensions=dims,
        dim_override=dim_override, dim_annotated=dim_annotated, images=images,
        imagedefs=len(doc.objects.query("IMAGEDEF")), underlays=underlays, ole2frames=ole,
    )

    texts: list = []
    collect_texts(msp, "model", 0, texts)
    for i, lay in enumerate(psp_layouts, 1):
        collect_texts(lay, "paper", i, texts)
    dump_json(text_json, texts)

    flag_counts: Counter = Counter()
    n_text = n_hangul = n_garbled = n_hangul_ok = 0
    for row in texts:
        if row[2] == "ERROR":
            continue
        s = (row[6] or "").strip()
        if not s:
            continue
        n_text += 1
        flags = garble_flags(s)
        has_h = bool(RE_HANGUL.search(s))
        n_hangul += has_h
        if flags:
            n_garbled += 1
            flag_counts.update(flags)
        elif has_h:
            n_hangul_ok += 1
    res.update(
        texts_nonempty=n_text, texts_hangul=n_hangul, texts_hangul_ok=n_hangul_ok,
        texts_garbled=n_garbled, garble_flags=dict(flag_counts),
        text_errors=sum(1 for r in texts if r[2] == "ERROR"),
        texts_truncated=int(len(texts) >= MAX_TEXTS),
    )
    res["seconds"] = time.monotonic() - t0
    return res


# ---------------------------------------------------------------- 전체 실행

FIELDS = [
    "sha256", "dwg_version", "convert_status", "load_mode", "load_error", "seconds",
    "audit_errors", "audit_fixes", "audit_error_codes", "acadver", "insunits", "dwgcodepage",
    "msp_counts", "psp_counts", "psp_layouts", "psp_layouts_nonempty", "layers",
    "blocks_total", "blocks_named", "xref_blocks", "inserts", "inserts_with_attrib",
    "dimensions", "dim_override", "dim_annotated", "images", "imagedefs", "underlays",
    "ole2frames", "texts_nonempty", "texts_hangul", "texts_hangul_ok", "texts_garbled",
    "garble_flags", "text_errors", "texts_truncated",
]


def main() -> None:
    conv = [r for r in read_csv(CONVERT_CSV) if int(r["dxf_size"]) > 0]
    # 이어서 하기: 결과 CSV에 행이 있는 파일(timeout·process_error 포함)은 건너뛴다
    rows = load_done(ANALYZE_CSV)
    done = {r["sha256"] for r in rows}
    log(f"analyze: targets {len(conv)}, already done {len(done & {c['sha256'] for c in conv})}")
    for i, c in enumerate(conv, 1):
        if c["sha256"] in done:
            continue
        fid = file_id(c["sha256"])
        dxf = DXF_DIR / f"{fid}.dxf"
        tj = TEXT_DIR / f"{fid}.json"
        row = {"sha256": c["sha256"], "dwg_version": c["dwg_version"], "convert_status": c["status"]}
        try:
            p = subprocess.run(
                [sys.executable, __file__, "--one", str(dxf), str(tj)],
                capture_output=True, timeout=PER_FILE_TIMEOUT_S,
            )
            if p.returncode == 0:
                res = json.loads(p.stdout)
            else:
                res = {"load_mode": "process_error",
                       "load_error": p.stderr.decode("utf-8", "replace")[-4000:]}
        except subprocess.TimeoutExpired:
            res = {"load_mode": "timeout", "load_error": f"> {PER_FILE_TIMEOUT_S}s"}
        for k, v in res.items():
            row[k] = json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v
        rows.append(row)
        log(f"[{i}/{len(conv)}] {row.get('load_mode')} audit_err={row.get('audit_errors')}")
        write_csv(ANALYZE_CSV, rows, FIELDS)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--one":
        print(json.dumps(analyze_one(Path(sys.argv[2]), Path(sys.argv[3])), ensure_ascii=False, default=str))
    else:
        main()
