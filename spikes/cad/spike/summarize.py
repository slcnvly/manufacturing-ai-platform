"""상세 CSV를 집계해 개수·비율 표만 출력한다 (/reports/summary.md).

출력에는 파일명, 경로, 도면 텍스트를 넣지 않는다. 커밋할 리포트의 초안이다.
"""

from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from common import (
    ACAD_VERSIONS, ANALYZE_CSV, CONVERT_CSV, INVENTORY_CSV, REPORTS, STRUCTURE_CSV,
    read_csv, version_group,
)

OUT: list[str] = []


def emit(s: str = "") -> None:
    OUT.append(s)


def pct(a: int, b: int) -> str:
    return f"{a / b * 100:.1f}%" if b else "-"


def table(headers: list[str], rows: list[list]) -> None:
    emit("| " + " | ".join(headers) + " |")
    emit("|" + "|".join("---" for _ in headers) + "|")
    for r in rows:
        emit("| " + " | ".join(str(c) for c in r) + " |")
    emit()


def vname(v: str) -> str:
    return f"{v} ({ACAD_VERSIONS.get(v, '?')})" if v else "-"


def inventory() -> list[dict]:
    inv = read_csv(INVENTORY_CSV)
    emit("## 1. 파일 목록")
    emit(f"전체 파일 {len(inv)}개")
    emit()
    by_ext = Counter(r["ext"] for r in inv)
    fmt_by_ext: dict[str, Counter] = defaultdict(Counter)
    for r in inv:
        fmt_by_ext[r["ext"]][r["format"]] += 1
    table(["확장자", "개수", "매직 바이트 기준 실제 형식"],
          [[e, n, ", ".join(f"{f} {c}" for f, c in fmt_by_ext[e].most_common())] for e, n in by_ext.most_common()])
    cat = Counter(r["category"] for r in inv)
    table(["분류", "개수"], [[k, v] for k, v in cat.most_common()])

    dwg = [r for r in inv if r["category"] == "dwg"]
    emit(f"실제 DWG(.bak 제외) {len(dwg)}개, 확장자별: "
         + ", ".join(f"{e} {n}" for e, n in Counter(r["ext"] for r in dwg).most_common()))
    bak = [r for r in inv if r["category"] == "backup"]
    emit(f".bak {len(bak)}개(집계 제외), 실제 형식: "
         + ", ".join(f"{f} {n}" for f, n in Counter(r['format'] for r in bak).most_common()))
    emit()
    vers = Counter(r["dwg_version"] for r in dwg)
    table(["DWG 버전", "개수", "비율"], [[vname(v), n, pct(n, len(dwg))] for v, n in sorted(vers.items())])

    hashes = Counter(r["sha256"] for r in inv)
    dup_files = sum(n - 1 for n in hashes.values() if n > 1)
    dwg_hashes = Counter(r["sha256"] for r in dwg)
    emit(f"- 전체 파일 중 내용 해시 중복(첫 파일 제외) {dup_files}개, 중복 그룹 {sum(1 for n in hashes.values() if n > 1)}개")
    emit(f"- DWG 중 중복(첫 파일 제외) {sum(n - 1 for n in dwg_hashes.values() if n > 1)}개 → 고유 DWG {len(dwg_hashes)}개를 변환 대상으로 사용")
    emit()
    return inv


def convert() -> list[dict]:
    conv = read_csv(CONVERT_CSV)
    n = len(conv)
    emit("## 2. 변환 (dwg2dxf, timeout 60초, 메모리 상한 2g)")
    st = Counter(r["status"] for r in conv)
    table(["상태", "개수", "비율"], [[k, v, pct(v, n)] for k, v in st.most_common()])
    by_v: dict[str, Counter] = defaultdict(Counter)
    for r in conv:
        by_v[r["dwg_version"]][r["status"]] += 1
    ok_states = ("success", "success_warn")
    table(["DWG 버전", "대상", "성공(경고 포함)", "성공률", "partial", "fail", "crash", "timeout"],
          [[vname(v), sum(c.values()), sum(c[s] for s in ok_states), pct(sum(c[s] for s in ok_states), sum(c.values())),
            c["partial"], c["fail"], c["crash"], c["timeout"]] for v, c in sorted(by_v.items())])
    secs = sorted(float(r["seconds"]) for r in conv)
    if secs:
        q = statistics.quantiles(secs, n=20) if len(secs) >= 2 else secs * 19
        table(["변환 시간(초)", "값"], [["최소", f"{secs[0]:.2f}"], ["중앙값", f"{statistics.median(secs):.2f}"],
                                    ["p90", f"{q[17]:.2f}"], ["p95", f"{q[18]:.2f}"], ["최대", f"{secs[-1]:.2f}"],
                                    ["합계", f"{sum(secs):.1f}"]])
    emit(f"- stderr에 warning 줄이 있는 파일 {sum(1 for r in conv if int(r['warning_lines']))}개, "
         f"error 줄이 있는 파일 {sum(1 for r in conv if int(r['error_lines']))}개")
    emit()
    return conv


def analyze(conv: list[dict]) -> None:
    an = read_csv(ANALYZE_CSV)
    n = len(an)
    emit("## 3. 변환된 DXF 분석 (ezdxf)")
    emit(f"DXF가 생성된 파일 {n}개 기준")
    emit()
    lm = Counter(r.get("load_mode", "") for r in an)
    table(["읽기 방식", "개수", "비율"], [[k, v, pct(v, n)] for k, v in lm.most_common()])
    ok = [r for r in an if r.get("load_mode") in ("normal", "recover")]
    m = len(ok)
    if not m:
        return
    ae = [int(r["audit_errors"]) for r in ok]
    emit(f"- audit 오류: 오류 있는 파일 {sum(1 for x in ae if x)}개({pct(sum(1 for x in ae if x), m)}), "
         f"파일당 중앙값 {statistics.median(ae)}, 최대 {max(ae)}, 합계 {sum(ae)}")
    codes: Counter = Counter()
    for r in ok:
        codes.update(json.loads(r["audit_error_codes"] or "{}"))
    if codes:
        emit("- audit 오류 코드 상위: " + ", ".join(f"{k} {v}" for k, v in codes.most_common(8)))
    emit()
    table(["$ACADVER(DXF)", "개수"], [[k, v] for k, v in Counter(r["acadver"] for r in ok).most_common()])
    ins = Counter(r["insunits"] for r in ok)
    table(["$INSUNITS", "개수", "비율"], [[k, v, pct(v, m)] for k, v in ins.most_common()])
    emit(f"- 단위 미설정(0 또는 없음) 비율: {pct(ins.get('0', 0) + ins.get('missing', 0), m)}")
    emit()
    table(["$DWGCODEPAGE", "개수"], [[k, v] for k, v in Counter(r["dwgcodepage"] for r in ok).most_common()])

    msp: Counter = Counter()
    psp: Counter = Counter()
    msp_files: Counter = Counter()
    psp_files: Counter = Counter()
    for r in ok:
        a = json.loads(r["msp_counts"] or "{}")
        b = json.loads(r["psp_counts"] or "{}")
        msp.update(a)
        psp.update(b)
        msp_files.update(a.keys())
        psp_files.update(b.keys())
    types = sorted(set(msp) | set(psp), key=lambda t: -(msp[t] + psp[t]))
    table(["엔터티", "모형 공간 합계", "모형 공간 보유 파일", "배치 공간 합계", "배치 공간 보유 파일"],
          [[t, msp[t], msp_files[t], psp[t], psp_files[t]] for t in types])
    psp_used = sum(1 for r in ok if int(r["psp_layouts_nonempty"]))
    emit(f"- 배치 공간(Layout)에 엔터티가 있는 파일 {psp_used}개({pct(psp_used, m)})")

    def med(k: str) -> str:
        v = [int(r[k]) for r in ok]
        return f"중앙값 {statistics.median(v)}, 최대 {max(v)}"

    emit(f"- 레이어 수: {med('layers')}")
    emit(f"- 블록 정의 수(익명 포함): {med('blocks_total')} / 이름 있는 블록: {med('blocks_named')}")
    ins_t = sum(int(r["inserts"]) for r in ok)
    ins_a = sum(int(r["inserts_with_attrib"]) for r in ok)
    emit(f"- 블록 참조(INSERT) {ins_t}개 중 ATTRIB 보유 {ins_a}개({pct(ins_a, ins_t)}); "
         f"ATTRIB 보유 참조가 있는 파일 {sum(1 for r in ok if int(r['inserts_with_attrib']))}개")
    d = sum(int(r["dimensions"]) for r in ok)
    do = sum(int(r["dim_override"]) for r in ok)
    da = sum(int(r["dim_annotated"]) for r in ok)
    emit(f"- DIMENSION {d}개 중 치수 텍스트 덮어쓰기(<> 없음) {do}개({pct(do, d)}), "
         f"측정값+문구(<> 포함) {da}개({pct(da, d)})")
    xr = sum(1 for r in ok if int(r["xref_blocks"]))
    im = sum(1 for r in ok if int(r["images"]) or int(r["imagedefs"]))
    ud = sum(1 for r in ok if int(r["underlays"]))
    ol = sum(1 for r in ok if int(r["ole2frames"]))
    emit(f"- 외부 참조(xref) 블록이 있는 파일 {xr}개({pct(xr, m)}), 이미지 참조 {im}개({pct(im, m)}), "
         f"언더레이 {ud}개, OLE 개체 {ol}개")
    emit()

    emit("### 한글 텍스트 (DWG 원본 버전 그룹별)")
    emit("텍스트 = 모형·배치 공간의 TEXT/MTEXT/ATTRIB, 블록 안 텍스트는 삽입 위치마다 셈(도면에 보이는 기준)")
    emit()
    grp: dict[str, Counter] = defaultdict(Counter)
    flags: dict[str, Counter] = defaultdict(Counter)
    for r in ok:
        g = version_group(r["dwg_version"])
        c = grp[g]
        c["files"] += 1
        for k in ("texts_nonempty", "texts_hangul", "texts_hangul_ok", "texts_garbled"):
            c[k] += int(r[k])
        c["files_garbled"] += int(int(r["texts_garbled"]) > 0)
        c["files_hangul"] += int(int(r["texts_hangul"]) > 0)
        flags[g].update(json.loads(r["garble_flags"] or "{}"))
    table(["그룹", "파일", "텍스트", "한글 포함", "한글 포함 비율", "한글 정상(깨짐 플래그 없음)", "깨짐 의심", "깨짐 의심 비율",
           "깨짐 의심 파일"],
          [[g, c["files"], c["texts_nonempty"], c["texts_hangul"], pct(c["texts_hangul"], c["texts_nonempty"]),
            c["texts_hangul_ok"], c["texts_garbled"], pct(c["texts_garbled"], c["texts_nonempty"]),
            f"{c['files_garbled']} ({pct(c['files_garbled'], c['files'])})"] for g, c in sorted(grp.items())])
    for g, f in sorted(flags.items()):
        if f:
            emit(f"- {g} 깨짐 플래그: " + ", ".join(f"{k} {v}" for k, v in f.most_common()))
    emit()


def structure() -> None:
    p = Path(STRUCTURE_CSV)
    if not p.exists():
        return
    st = read_csv(p)
    n = len(st)
    emit("## 4. 구조 탐지 (휴리스틱)")
    table(["항목", "도면 수", "비율"], [
        ["부품표 머리글 1그룹 이상", sum(int(r["bom_any"]) for r in st), pct(sum(int(r["bom_any"]) for r in st), n)],
        ["부품표 머리글 2그룹 이상", sum(int(r["bom_2plus"]) for r in st), pct(sum(int(r["bom_2plus"]) for r in st), n)],
        ["표제란 키워드 1그룹 이상", sum(int(r["title_any"]) for r in st), pct(sum(int(r["title_any"]) for r in st), n)],
        ["표제란 키워드 2그룹 이상", sum(int(r["title_2plus"]) for r in st), pct(sum(int(r["title_2plus"]) for r in st), n)],
    ])
    trials = [r for r in st if r["table_trial"] == "1"]
    emit(f"- 표 재구성 실험 {len(trials)}건: 성공 {sum(1 for r in trials if r['table_ok'] == '1')}건; "
         + "; ".join(f"행 {r['table_rows']}·열 {r['table_cols']} {'성공' if r['table_ok'] == '1' else '실패(' + r['table_reason'] + ')'}"
                     for r in trials))
    emit()


def render() -> None:
    p = REPORTS / "render.csv"
    if not p.exists():
        return
    rr = read_csv(p)
    rnd = [r for r in rr if r["kind"] == "random"]
    pairs = [r for r in rr if r["kind"] == "pdf_pair"]
    emit("## 5. 렌더링")
    emit(f"- 무작위 렌더링 {len(rnd)}개 중 PNG 생성 {sum(1 for r in rnd if r['status'] == 'ok')}개")
    emit(f"- PDF {len(pairs) + sum(1 for r in rr if r['kind'] == 'pdf_unmatched')}개 중 파일명 기준 DWG 짝 {len(pairs)}개, "
         f"비교 이미지 생성 {sum(1 for r in pairs if r['compare'])}개")
    emit()


def main() -> None:
    inventory()
    conv = convert()
    analyze(conv)
    structure()
    render()
    (REPORTS / "summary.md").write_text("\n".join(OUT), encoding="utf-8")
    print("\n".join(OUT))


if __name__ == "__main__":
    main()
