"""표 형식 표제란 라벨-값 짝짓기 테스트 (QTE-01). 도면은 ezdxf로 만든 가상 표다.

라벨 사전과 값 해석 규칙은 도면 정의가 있는 회사의 것을 쓴다(같은 폴더의 drawing_helpers.py).
"""

from typing import Any

from ezdxf.filemanagement import new as new_document

from app.cad_table import (
    Pair,
    collect_geometry,
    evidence,
    find_pairs,
    normalize_label,
)
from tests.companies.kyungdong.drawing_helpers import company_drawing_spec, rules

DEFAULT_TABLE_LABELS = company_drawing_spec().default_table_labels()
H = 5.0  # 글자 높이


def grid(msp: Any, x0: float, y0: float, widths: list[float], rows: int, row_h: float) -> None:
    """LINE으로 그린 표(왼쪽 위 x0, y0)."""
    total = sum(widths)
    for r in range(rows + 1):
        msp.add_line((x0, y0 - r * row_h), (x0 + total, y0 - r * row_h))
    x = x0
    for w in [0.0, *widths]:
        x += w
        msp.add_line((x, y0), (x, y0 - rows * row_h))


def put(msp: Any, text: str, x: float, y: float) -> None:
    msp.add_text(text, height=H, dxfattribs={"insert": (x, y)})


def pairs_of(doc: Any) -> dict[str, list[Pair]]:
    found: dict[str, list[Pair]] = {}
    for pair in find_pairs(collect_geometry(doc), DEFAULT_TABLE_LABELS):
        found.setdefault(pair.feature, []).append(pair)
    return found


def row_table(
    msp: Any, x0: float = 0, y0: float = 100, values: dict[str, str] | None = None
) -> None:
    """라벨 왼쪽 칸, 값 오른쪽 칸(DESIGN DATA 표 형태)."""
    rows = values or {
        "MATERIAL": "SUS316L",
        "DESIGN PRESSURE": "3.5 KG/CM2G",
        "CAPACITY(L)": "1,000",
        "DWG. NO.": "VD-1234",
    }
    grid(msp, x0, y0, [80, 80], len(rows), 10)
    for i, (label, value) in enumerate(rows.items()):
        y = y0 - (i + 1) * 10 + 2.5
        put(msp, label, x0 + 2, y)
        if value:
            put(msp, value, x0 + 82, y)


def test_qte01_normalize_label_variants() -> None:
    """QTE-01: 라벨 표기 변형(공백·점·따옴표)은 같은 라벨이다."""
    assert normalize_label("DWG. NO.") == normalize_label("DWG NO") == "DWGNO"
    assert normalize_label("MAT'L") == "MATL"
    assert normalize_label("설계 압력") == "설계압력"


def test_qte01_row_table_right_cell() -> None:
    """QTE-01: 라벨 칸 오른쪽 칸의 글자를 값으로 짝짓는다(칸 경계 = 선)."""
    doc = new_document()
    row_table(doc.modelspace())
    found = pairs_of(doc)
    assert {k: v[0].value.text for k, v in found.items()} == {
        "material": "SUS316L",
        "design_pressure": "3.5 KG/CM2G",
        "capacity_l": "1,000",
        "drawing_no": "VD-1234",
    }
    assert all(v[0].method == "cell" and v[0].position == "right" for v in found.values())
    assert found["capacity_l"][0].unit == "L"
    ev = evidence(found["material"][0])
    assert [e["role"] for e in ev] == ["label", "value"]
    assert ev[0]["text"] == "MATERIAL" and ev[1]["text"] == "SUS316L"
    assert ev[1]["x"] == 82.0 and ev[1]["method"] == "cell"


def test_qte01_column_table_below_and_same_cell() -> None:
    """QTE-01: 머리글 행 표는 아래 칸, 넓은 칸은 같은 칸 안 값을 짝짓는다.

    오른쪽 칸의 다른 머리글(Q'TY 등)은 값으로 잡지 않는다.
    """
    doc = new_document()
    msp = doc.modelspace()
    grid(msp, 0, 50, [30, 60, 30], 2, 12)
    for x, header, value in ((2, "NO", "1"), (32, "MAT'L", "SS400"), (92, "Q'TY", "2")):
        put(msp, header, x, 40)
        put(msp, value, x, 28)
    grid(msp, 0, 200, [200], 1, 12)
    put(msp, "재질", 2, 190)  # 넓은 칸 하나에 라벨과 값
    put(msp, "STS304", 100, 190)
    found = pairs_of(doc)
    values = sorted((p.value.text, p.position) for p in found["material"])
    assert values == [("SS400", "below"), ("STS304", "same")]


def test_qte01_empty_value_cell() -> None:
    """QTE-01 실패 경로: 값 칸이 비면 짝이 없다(아래 칸의 다른 라벨을 값으로 잡지 않는다)."""
    doc = new_document()
    row_table(doc.modelspace(), values={"MATERIAL": "", "DESIGN PRESSURE": "FV~3.5 KG/CM2G"})
    found = pairs_of(doc)
    assert "material" not in found
    assert found["design_pressure"][0].value.text == "FV~3.5 KG/CM2G"


def test_qte01_label_without_table_uses_distance() -> None:
    """QTE-01: 표 선이 없으면 글자 높이 기준 거리로 짝짓고 방법을 distance로 남긴다."""
    doc = new_document()
    msp = doc.modelspace()
    put(msp, "MATERIAL", 0, 0)
    put(msp, "SUS304", 40, 0.5)  # 같은 줄 오른쪽(8h 안)
    put(msp, "CAPACITY", 0, 100)  # 짝이 없는 라벨
    put(msp, "500", 300, 100)  # 너무 멀다(15h 밖)
    found = pairs_of(doc)
    assert found["material"][0].method == "distance"
    assert found["material"][0].value.text == "SUS304"
    assert "capacity_l" not in found


def test_qte01_multiple_tables() -> None:
    """QTE-01: 표가 여러 개면 표마다 짝을 따로 찾는다(서로 섞지 않는다)."""
    doc = new_document()
    msp = doc.modelspace()
    row_table(msp, 0, 100, {"MATERIAL": "SUS304", "CAPACITY": "500L"})
    row_table(msp, 500, 100, {"MATERIAL": "SUS316L", "CAPACITY": "2,000L"})
    found = pairs_of(doc)
    assert sorted(p.value.text for p in found["material"]) == ["SUS304", "SUS316L"]
    assert sorted(p.value.text for p in found["capacity_l"]) == ["2,000L", "500L"]
    assert all(p.method == "cell" for p in found["material"])


def test_qte01_table_inside_scaled_block() -> None:
    """QTE-01: 표제란 블록(LWPOLYLINE 칸, 크기 2배로 삽입)도 실제 위치로 짝짓는다."""
    doc = new_document()
    block = doc.blocks.new("TITLE")
    for x0 in (0, 40):
        block.add_lwpolyline([(x0, 0), (x0 + 40, 0), (x0 + 40, 10), (x0, 10)], close=True)
    block.add_text("DWG NO", height=3, dxfattribs={"insert": (2, 3)})
    block.add_text("KD-0001", height=3, dxfattribs={"insert": (42, 3)})
    doc.modelspace().add_blockref("TITLE", (1000, 500), dxfattribs={"xscale": 2, "yscale": 2})
    found = pairs_of(doc)
    pair = found["drawing_no"][0]
    assert (pair.value.text, pair.method) == ("KD-0001", "cell")
    assert (pair.value.x, pair.value.y) == (1084.0, 506.0)


def test_qte01_sentence_is_not_label() -> None:
    """QTE-01: 라벨로 시작하는 문장("MATERIAL SHALL BE …")은 라벨이 아니다."""
    doc = new_document()
    msp = doc.modelspace()
    put(msp, "MATERIAL SHALL BE CERTIFIED", 0, 0)
    put(msp, "SUS304", 200, 0)
    assert "material" not in pairs_of(doc)


# ---------------------------------------------------------------- worker 경로(추출 → Feature)


def table_drawing() -> bytes:
    import io

    doc = new_document()
    msp = doc.modelspace()
    row_table(
        msp,
        values={
            "MATERIAL": "SUS316L",
            "설계 압력(MPa)": "0.35",
            "CAPACITY(M3)": "2.5",
            "DWG. NO.": "KD-9999-01",
            "I.D": "Ø1,200",
            "SHELL THK": "8",
        },
    )
    # 표 밖의 글자 규칙 후보(재질 문맥 없는 SUS304)는 표 값보다 우선하지 않는다
    put(msp, "NOTE: FLANGE SUS304", 0, -50)
    stream = io.StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")


def test_qte01_table_pairs_become_features(make_client: Any, test_engine: Any) -> None:
    """QTE-01: 칸으로 짝지은 값이 Feature(표 칸, 중간)가 되고 근거에 라벨·값 좌표가 남는다."""
    from tests.companies.kyungdong.test_qte_cad import detail, features, run_worker, upload_ok
    from tests.order_helpers import admin_client

    client = admin_client(make_client, test_engine)
    file_id = upload_ok(client, table_drawing(), "table.dxf")["id"]
    run_worker(test_engine)
    found = features(detail(client, file_id))
    expected = {
        "material": "SUS316L",
        "design_pressure": "0.35 MPA",
        "capacity_l": "2500",
        "drawing_no": "KD-9999-01",
        "shell_inner_diameter_mm": "1200",
        "shell_thickness_mm": "8",
    }
    for name, value in expected.items():
        assert (found[name]["value"], found[name]["source"], found[name]["confidence"]) == (
            value,
            "table_cell",
            "medium",
        ), name
    evidence_rows = found["material"]["evidence"]
    assert [e["role"] for e in evidence_rows] == ["label", "value"]
    assert evidence_rows[0]["text"] == "MATERIAL" and evidence_rows[1]["text"] == "SUS316L"
    assert {"x", "y"} <= set(evidence_rows[1])


def test_qte01_table_merge_rules() -> None:
    """QTE-01: 블록 속성(높음)은 표 값으로 바꾸지 않고, 거리 짝(낮음)은 빈 Feature만 채운다."""
    from app.cad_extract import MISSING, merge_table

    attrib = {**MISSING, "value_text": "A-1", "source": "dxf_attrib", "confidence": "high"}
    low_rule = {**MISSING, "value_text": "SS400", "source": "text_rule", "confidence": "low"}
    cell = {**MISSING, "value_text": "X", "source": "table_cell", "confidence": "medium"}
    distance = {**MISSING, "value_text": "Y", "source": "table_cell", "confidence": "low"}
    merged = merge_table(
        {"drawing_no": attrib, "material": low_rule, "capacity_l": dict(MISSING)},
        {"drawing_no": cell, "material": distance, "capacity_l": distance},
    )
    assert merged["drawing_no"] is attrib
    assert merged["material"] is low_rule  # 거리 짝은 기존 값을 바꾸지 않는다
    assert merged["capacity_l"] is distance
    assert merge_table({"material": low_rule}, {"material": cell})["material"] is cell


def test_qte01_table_values_must_look_like_values() -> None:
    """QTE-01 실패 경로: 칸 짝이라도 재질 패턴·도면번호 형식이 아니면 버린다."""
    from app import cad_extract

    def table_value(feature: str, text: str, unit: str) -> tuple[str | None, str | None]:
        return cad_extract.table_value(feature, text, unit, rules())

    assert table_value("material", "SERVICE", "") == (None, None)
    assert table_value("material", "PROJECT NAME", "") == (None, None)
    assert table_value("material", "STS 316L EP", "") == ("STS316L", None)
    assert table_value("drawing_no", "-01", "") == (None, None)
    assert table_value("drawing_no", "1/20", "") == (None, None)
    assert table_value("drawing_no", "2026.11.13", "") == (None, None)
    assert table_value("drawing_no", "WFI-HE-01 (참고용)", "") == ("WFI-HE-01", None)
    assert table_value("drawing_no", "GD2309-0209-00", "") == ("GD2309-0209-00", None)
    assert table_value("capacity_l", "2.5", "M3") == (None, "2500")
    assert table_value("capacity_l", "2.5", "") == (None, None)  # 단위 모르면 추측하지 않음
    assert table_value("design_pressure", "FV~3.5 kg/cm2G", "") == ("3.5 KG/CM2G", None)
    assert table_value("shell_thickness_mm", "80", "") == (None, None)  # 1~50mm 밖
