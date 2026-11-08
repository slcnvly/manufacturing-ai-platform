"""분석 항목 4: 부품표·표제란 탐지(휴리스틱)와 표 재구성 실험.

입력: /reports/texts/<id>.json (analyze.py가 만든 텍스트+좌표)
출력: /reports/structure.csv, /reports/tables/<id>.csv (재구성한 표, 사람 확인용)
"""

from __future__ import annotations

import csv
import json
import random
import re
import statistics

from common import ANALYZE_CSV, REPORTS, STRUCTURE_CSV, TEXT_DIR, file_id, log, read_csv, write_csv

# 키워드 그룹. 정규화(대문자, 공백·마침표 제거) 후 비교한다.
BOM_GROUPS = {
    "name": ["품명", "부품명", "PARTNAME", "PART", "DESCRIPTION", "DESC"],
    "material": ["재질", "MATERIAL", "MAT'L", "MATL"],
    "qty": ["수량", "QTY", "Q'TY", "QUANTITY"],
    "item": ["ITEM", "품번", "ITEMNO"],
}
TITLE_GROUPS = {
    "dwg_no": ["도면번호", "도번", "DWGNO", "DRAWINGNO", "DWG.NO"],
    "scale": ["SCALE", "척도"],
    "date": ["DATE", "일자", "날짜"],
    "sign": ["DRAWN", "CHECKED", "APPROVED", "설계", "제도", "검도", "검토", "승인"],
    "title": ["TITLE", "도명"],
}
MAX_EXTRA = 6  # 머리글 칸은 짧다. 키워드보다 이만큼 이상 길면 본문으로 본다.
N_TABLE_TRIALS = 3
SEED = 20261106


def norm(s: str) -> str:
    return re.sub(r"[\s.:\-_()]+", "", s.upper())


def match_groups(text: str, groups: dict[str, list[str]]) -> set[str]:
    n = norm(text)
    hit = set()
    for g, kws in groups.items():
        for kw in kws:
            k = norm(kw)
            if k and k in n and len(n) <= len(k) + MAX_EXTRA:
                hit.add(g)
    return hit


def load_texts(fid: str) -> list:
    p = TEXT_DIR / f"{fid}.json"
    if not p.exists():
        return []
    return [r for r in json.loads(p.read_text(encoding="utf-8")) if r[2] != "ERROR" and (r[6] or "").strip()]


def reconstruct(texts: list, header_items: list) -> dict:
    """머리글 텍스트 행을 기준으로 위·아래 행을 모아 표를 만든다."""
    hs = [t for t in header_items]
    heights = [t[5] for t in hs if t[5]] or [2.5]
    h = statistics.median(heights)
    ys = [t[4] for t in hs]
    y0 = statistics.median(ys)
    row_hdr = [t for t in hs if abs(t[4] - y0) <= 1.5 * h]
    if len(row_hdr) < 2:
        return {"ok": False, "reason": "header_not_aligned"}
    cols = sorted(t[3] for t in row_hdr)
    x_min, x_max = cols[0] - 3 * h, cols[-1] + 20 * h
    same = [t for t in texts if t[0] == row_hdr[0][0] and t[1] == row_hdr[0][1]]
    band = [t for t in same if x_min <= t[3] <= x_max]

    # y로 행 묶기
    band.sort(key=lambda t: t[4])
    rows: list[list] = []
    for t in band:
        if rows and abs(rows[-1][0][4] - t[4]) <= 0.6 * h:
            rows[-1].append(t)
        else:
            rows.append([t])
    centers = [statistics.median(r_[4] for r_ in r) for r in rows]
    hdr_idx = min(range(len(rows)), key=lambda i: abs(centers[i] - y0))

    def walk(step: int) -> list[int]:
        idx = []
        i = hdr_idx + step
        prev = centers[hdr_idx]
        gap0 = None
        while 0 <= i < len(rows):
            gap = abs(centers[i] - prev)
            if gap0 is None:
                if gap > 6 * h:
                    break
                gap0 = gap
            elif gap > 2.0 * gap0 + h:
                break
            idx.append(i)
            prev = centers[i]
            i += step
        return idx

    up, down = walk(1), walk(-1)
    data_idx = up if len(up) >= len(down) else down
    if len(data_idx) < 3:
        return {"ok": False, "reason": "too_few_rows", "rows": len(data_idx), "cols": len(cols)}

    def col_of(x: float) -> int:
        return min(range(len(cols)), key=lambda j: abs(cols[j] - x))

    table = []
    for i in data_idx:
        cells = [""] * len(cols)
        for t in sorted(rows[i], key=lambda t: t[3]):
            j = col_of(t[3])
            cells[j] = (cells[j] + " " + t[6]).strip()
        table.append(cells)
    filled = sum(1 for r in table if sum(1 for c in r if c) >= max(2, len(cols) // 2))
    ok = len(cols) >= 3 and filled / len(table) >= 0.7
    header = [t[6] for t in sorted(row_hdr, key=lambda t: t[3])]
    return {"ok": ok, "reason": "" if ok else "sparse_rows", "rows": len(table),
            "cols": len(cols), "filled_ratio": filled / len(table), "header": header, "table": table}


def main() -> None:
    rows = []
    bom_candidates = []
    for a in read_csv(ANALYZE_CSV):
        if a.get("load_mode") not in ("normal", "recover"):
            continue
        fid = file_id(a["sha256"])
        texts = load_texts(fid)
        bom_hits: dict[str, list] = {}
        title_hits: set[str] = set()
        for t in texts:
            for g in match_groups(t[6], BOM_GROUPS):
                bom_hits.setdefault(g, []).append(t)
            title_hits |= match_groups(t[6], TITLE_GROUPS)
        row = {
            "sha256": a["sha256"], "dwg_version": a["dwg_version"],
            "texts": len(texts),
            "bom_groups": ",".join(sorted(bom_hits)),
            "bom_any": int(bool(bom_hits)),
            "bom_2plus": int(len(bom_hits) >= 2),
            "title_groups": ",".join(sorted(title_hits)),
            "title_any": int(bool(title_hits)),
            "title_2plus": int(len(title_hits) >= 2),
            "table_trial": 0, "table_ok": "", "table_reason": "", "table_rows": "", "table_cols": "",
        }
        rows.append(row)
        if len(bom_hits) >= 3:
            bom_candidates.append((row, texts, bom_hits))

    random.Random(SEED).shuffle(bom_candidates)
    (REPORTS / "tables").mkdir(exist_ok=True)
    for row, texts, hits in bom_candidates[:N_TABLE_TRIALS]:
        # 각 그룹에서 첫 머리글 하나씩을 같은 공간·배치 기준으로 고른다
        first = next(iter(hits.values()))[0]
        hdr = []
        for g, ts in hits.items():
            same = [t for t in ts if t[0] == first[0] and t[1] == first[1]]
            if same:
                hdr.append(min(same, key=lambda t: abs(t[4] - first[4])))
        res = reconstruct(texts, hdr)
        row.update(table_trial=1, table_ok=int(res["ok"]), table_reason=res.get("reason", ""),
                   table_rows=res.get("rows", ""), table_cols=res.get("cols", ""))
        if "table" in res:
            with (REPORTS / "tables" / f"{file_id(row['sha256'])}.csv").open("w", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(res["header"])
                w.writerows(res["table"])

    write_csv(STRUCTURE_CSV, rows, list(rows[0].keys()) if rows else ["sha256"])
    log(f"structure: {len(rows)} files, bom candidates(3+ groups) {len(bom_candidates)}")


if __name__ == "__main__":
    main()
