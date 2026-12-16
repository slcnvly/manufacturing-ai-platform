"""줄인 자료 요청 표(3장) 가져오기 (HUB-01, QTE-03, QTE-05).

① 견적과 도면 짝, ② 제작 작업량 기준, ③ 단가 없는 구매품·제어반.

엑셀은 simulator.request_table이 만든 가상 값이다(실제 회사 값이 없다).
"""

from decimal import Decimal
from io import BytesIO
from typing import Any

import pytest
from openpyxl import load_workbook
from sqlalchemy import Engine

from app.companies.kyungdong.request_form import (
    SHEET_ORDER,
    SHORT_PAIRS,
    SHORT_PARTS,
    SHORT_SHEET_ORDER,
    SHORT_WORK,
    CellError,
    build_workbook,
    head_count,
    mark_prefill_changes,
    parse_workbook,
    read_workbook,
    size_range,
    work_code,
)
from app.order_excel import UploadLimits
from tests.companies.kyungdong.company_generators import (
    filled_workbook,
    short_filled_rows,
    short_filled_workbook,
    short_sent_rows,
    short_sent_workbook,
)
from tests.companies.kyungdong.test_qte_cad import MakeClient
from tests.companies.kyungdong.test_request_import import _all, _confirm, _rows, _sheets, _upload
from tests.helpers import audit_holds_number
from tests.order_helpers import admin_client, role_client

LIMITS = UploadLimits(50_000_000, 200, 5000)


def resaved(content: bytes) -> bytes:
    """엑셀에서 열어 그대로 다시 저장한 것처럼: 내용은 같고 파일 바이트는 다르다."""
    workbook = load_workbook(BytesIO(content))
    workbook.properties.title = "다시 저장"
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------- 읽기와 형식 검증(DB 없음)


def test_size_range_head_count_and_work_code() -> None:
    """QTE-03: 크기 구간 글자, 인원 글자, 작업 종류 코드. 읽을 수 없는 구간은 오류다."""
    assert size_range("500L 이상 2,000L 미만") == (Decimal(500), Decimal(2000))
    assert size_range("500L 미만") == (None, Decimal(500))
    assert size_range("10,000L 이상") == (Decimal(10000), None)
    assert size_range(None) == (None, None) and size_range("(크기 모름)") == (None, None)
    for bad in ("큰 것", "2000L 이상 500L 미만"):
        with pytest.raises(CellError):
            size_range(bad)
    assert head_count("기술자 1, 보조 2") == Decimal(3) and head_count(2) == Decimal(2)
    assert head_count("기술자") is None and head_count(None) is None
    assert work_code("가상 WELDING") == work_code(" 가상  welding ")
    assert work_code("가상 WELDING") != work_code("가상 ASSEMBLING")


def test_short_workbook_parses_three_sheets() -> None:
    """HUB-01: 줄인 표 3장을 읽는다. 보통 값을 적은 줄과 견적서 값만 있는 줄을 가른다."""
    data = read_workbook(short_filled_workbook(), LIMITS)
    parse_workbook(data)
    assert list(data.sheets) == SHORT_SHEET_ORDER and data.skipped == []
    assert all(not r.errors for rows in data.sheets.values() for r in rows)
    answered = {
        name: sum(1 for r in rows if r.values["answered"]) for name, rows in data.sheets.items()
    }
    assert answered == {SHORT_PAIRS: 3, SHORT_WORK: 4, SHORT_PARTS: 2}
    pairs = data.sheets[SHORT_PAIRS]
    assert pairs[1].values["drawings"] == ["가상-조립도-01.dwg", "가상-부품-01.dwg"]
    assert pairs[2].values["is_ordered"] is None  # "모름"
    assert pairs[0].values["seed"]["quote_amount"] == "31000000"
    work = [r.values for r in data.sheets[SHORT_WORK]]
    # 보통 값이 견적서 값을 이긴다. 하루 단가는 적지 않았으면 견적서 값
    assert (work[0]["persons"], work[0]["days"], work[0]["rate"]) == ("3", "4", "480000")
    assert work[0]["confirmed"] is True
    # 견적서 값만 있는 줄: 인원 글자의 숫자를 더하고 후보로 둔다
    assert (work[1]["persons"], work[1]["days"], work[1]["confirmed"]) == ("2", "5", False)
    assert (work[3]["size_min"], work[3]["size_max"], work[3]["rate"]) == (None, "500", None)
    assert work[4]["answered"] is False


def test_short_bad_cells_become_row_errors() -> None:
    """HUB-01: 보통 인원만 적음, 읽을 수 없는 구간, 예/아니오가 아닌 값, 같은 줄 두 번은 오류다."""
    rows = short_filled_rows()
    rows[SHORT_PAIRS][0]["is_final"] = "글쎄요"
    rows[SHORT_WORK][0]["days"] = None
    rows[SHORT_WORK][2]["size"] = "큰 것"
    rows[SHORT_WORK].append(dict(rows[SHORT_WORK][3]))
    rows[SHORT_PARTS][0]["price"] = "비쌈"
    data = read_workbook(build_workbook(rows), LIMITS)
    parse_workbook(data)
    errors = {
        name: [str(e["message"]) for r in sheet_rows for e in r.errors]
        for name, sheet_rows in data.sheets.items()
    }
    assert errors[SHORT_PAIRS] == ["예 또는 아니요로 적어 주세요."]
    assert "보통 일수도 적어 주세요" in errors[SHORT_WORK][0]
    assert "크기 구간은" in errors[SHORT_WORK][1] and "같은 줄입니다" in errors[SHORT_WORK][2]
    assert errors[SHORT_PARTS] == ["숫자로 적어 주세요."]


def test_short_gray_cell_changes_are_marked() -> None:
    """HUB-01: 회색 칸(미리 채운 값)을 고친 줄에 경고를 단다. 노란 칸만 채운 줄은 경고가 없다."""
    rows = short_filled_rows()
    rows[SHORT_WORK][1]["quote_days"] = 6  # 견적서 값이 틀렸다고 고쳐 주었다
    data = read_workbook(build_workbook(rows), LIMITS)
    sent = read_workbook(short_sent_workbook(), LIMITS)
    assert mark_prefill_changes(data, sent) == 1
    assert data.sheets[SHORT_WORK][1].warnings == [
        {"field": "일수(견적서 값)", "message": "미리 채운 칸이 보낸 값과 다릅니다."}
    ]
    assert data.sheets[SHORT_WORK][0].warnings == []


# ---------------------------------------------------------------- 업로드 → 미리보기 → 확정


def test_short_preview_then_confirm(make_client: MakeClient, test_engine: Engine) -> None:
    """HUB-01·QTE-05·QTE-03: ① → 견적 이력, ② → 작업량 기준과 임률, ③ → 단가 기준."""
    client = admin_client(make_client, test_engine)
    response = _upload(client, short_filled_workbook(), short_sent_workbook())
    assert response.status_code == 201, response.text
    batch = response.json()
    sheets = _sheets(batch)
    assert list(sheets) == SHORT_SHEET_ORDER and batch["sent_file_compared"] is True
    assert all(s["error_rows"] == 0 for s in sheets.values())
    assert (sheets[SHORT_PAIRS]["insert_rows"], sheets[SHORT_PAIRS]["unchanged_rows"]) == (3, 1)
    assert (sheets[SHORT_WORK]["insert_rows"], sheets[SHORT_WORK]["unchanged_rows"]) == (4, 1)
    assert sheets[SHORT_PARTS]["insert_rows"] == 2
    assert "견적 합계(원)" in sheets[SHORT_PAIRS]["price_headers"]
    for table in ("quote_history", "quote_rates", "quote_work_standards"):
        assert _all(test_engine, f"SELECT count(*) AS n FROM {table}")[0]["n"] == 0
    candidate = _rows(client, batch["id"], SHORT_WORK)[1]
    assert "후보" in candidate["warnings"][0]["message"]

    confirmed = _confirm(client, batch["id"], SHORT_SHEET_ORDER)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "completed"

    history = {
        r["source_file_name"]: r
        for r in _all(test_engine, "SELECT * FROM quote_history ORDER BY quote_date")
    }
    # 같은 견적의 두 판은 따로 한 건씩이다. 답이 없는 견적은 만들지 않는다
    assert len(history) == 3
    old, new = history["가상 견적서 VQ-S-01.pdf"], history["가상 견적서 VQ-S-01-수정.pdf"]
    assert (old["is_final"], old["is_ordered"], old["quote_amount"]) == (
        False,
        False,
        Decimal("31000000"),
    )
    assert (new["is_final"], new["is_ordered"], new["quote_amount"]) == (
        True,
        True,
        Decimal("30000000"),
    )
    assert history["가상 견적서 VQ-S-02.pdf"]["is_ordered"] is None  # 모름
    assert _all(test_engine, "SELECT count(*) AS n FROM quote_history_drawings")[0]["n"] == 3

    standards = _all(
        test_engine,
        "SELECT work_type_name, product_family, size_min, size_max, persons, days, is_active, "
        "rate_code, work_type_code FROM quote_work_standards ORDER BY id",
    )
    assert [
        (s["work_type_name"], s["size_min"], s["size_max"], s["persons"], s["days"], s["is_active"])
        for s in standards
    ] == [
        ("가상 WELDING", Decimal(500), Decimal(2000), Decimal(3), Decimal(4), True),
        ("가상 ASSEMBLING", Decimal(500), Decimal(2000), Decimal(2), Decimal(5), False),
        ("가상 DESIGN", Decimal(500), Decimal(2000), Decimal(1), Decimal(2), True),
        ("가상 WELDING", None, Decimal(500), Decimal(2), Decimal("2.5"), True),
    ]
    assert all(s["product_family"] == "가상 반응기" for s in standards)
    # 임률 코드는 줄마다 따로다(같은 작업도 크기 구간마다 하루 단가가 다를 수 있다)
    assert all(s["rate_code"].startswith(s["work_type_code"] + "-") for s in standards)
    assert len({s["rate_code"] for s in standards}) == 4

    rates = _all(test_engine, "SELECT * FROM quote_rates ORDER BY id")
    # 하루 단가는 원/md(1인 1일)로 넣는다. 단가가 없는 줄(크기 500L 미만 WELDING)은 임률이 없다
    assert {r["price_unit"] for r in rates} == {"원/md"}
    labor = {r["target_code"]: r["unit_price"] for r in rates}
    assert labor == {
        standards[0]["rate_code"]: Decimal("480000"),
        standards[1]["rate_code"]: Decimal("400000"),
        standards[2]["rate_code"]: Decimal("300000"),
    }
    assert rates[0]["target_name"] == "가상 WELDING (가상 반응기 · 500L 이상 2,000L 미만)"
    # ③ → 구매품 단가표(품목 이름, 규격 글자, 단가, 구매처, 비고)
    parts = {
        r["name"]: r for r in _all(test_engine, "SELECT * FROM quote_part_prices ORDER BY id")
    }
    assert {name: r["unit_price"] for name, r in parts.items()} == {
        "가상 사이트 글라스": Decimal("180000"),
        "가상 제어반": Decimal("1500000"),
    }
    assert parts["가상 사이트 글라스"]["vendor"] == "가상 상사"
    assert parts["가상 사이트 글라스"]["match_texts"] == [
        "가상 사이트 글라스",
        "가상 SIGHT GLASS Ø150",
    ]
    assert parts["가상 제어반"]["memo"] == "가상: 인버터 1대 기준"
    assert not audit_holds_number(test_engine, "1500000")

    # 작업량 기준 화면과 견적 이력 화면에 바로 보인다
    listing = client.get("/qte/work-standards").json()["items"]
    assert len(listing) == 4
    assert client.get("/qte/quote-history?scope=answers").json()["total"] == 2


def test_short_resaved_file_does_not_duplicate(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-01: 같은 내용을 다시 저장한 파일(바이트가 다름)을 올려도 줄이 겹쳐 쌓이지 않는다."""
    client = admin_client(make_client, test_engine)
    content = short_filled_workbook()
    first = _upload(client, content).json()
    assert _confirm(client, first["id"], SHORT_SHEET_ORDER).status_code == 200
    counts = {
        table: _all(test_engine, f"SELECT count(*) AS n FROM {table}")[0]["n"]
        for table in ("quote_history", "quote_history_drawings", "quote_rates", "quote_part_prices")
    }
    standards = _all(test_engine, "SELECT count(*) AS n FROM quote_work_standards")[0]["n"]
    assert _upload(client, content).status_code == 409  # 바이트까지 같은 파일은 올릴 수 없다

    again = resaved(content)
    assert again != content
    second = _upload(client, again, name="resaved.xlsx")
    assert second.status_code == 201, second.text
    sheets = _sheets(second.json())
    for sheet in sheets.values():
        assert (sheet["insert_rows"], sheet["update_rows"], sheet["error_rows"]) == (0, 0, 0)
    assert _confirm(client, second.json()["id"], SHORT_SHEET_ORDER).status_code == 200
    for table, before in counts.items():
        assert _all(test_engine, f"SELECT count(*) AS n FROM {table}")[0]["n"] == before
    assert _all(test_engine, "SELECT count(*) AS n FROM quote_work_standards")[0]["n"] == standards


def test_short_second_upload_updates_values(make_client: MakeClient, test_engine: Engine) -> None:
    """QTE-03: 값을 고쳐 다시 올리면 같은 줄을 고친다. 같은 날 바뀐 단가는 한 줄로 남는다."""
    client = admin_client(make_client, test_engine)
    first = _upload(client, short_filled_workbook()).json()
    assert _confirm(client, first["id"], SHORT_SHEET_ORDER).status_code == 200
    rows = short_filled_rows()
    rows[SHORT_WORK][1].update(persons=2, days=6)  # 후보였던 줄에 보통 값을 적어 주었다
    rows[SHORT_WORK][0]["rate"] = 500_000
    rows[SHORT_PARTS][0]["price"] = 200_000
    second = _upload(client, build_workbook(rows), name="again.xlsx").json()
    sheets = _sheets(second)
    assert (sheets[SHORT_WORK]["update_rows"], sheets[SHORT_WORK]["insert_rows"]) == (2, 0)
    assert sheets[SHORT_PARTS]["update_rows"] == 1
    assert _confirm(client, second["id"], SHORT_SHEET_ORDER).status_code == 200
    standards = _all(
        test_engine, "SELECT days, is_active, rate_code FROM quote_work_standards ORDER BY id"
    )
    assert len(standards) == 4
    assert (standards[1]["days"], standards[1]["is_active"]) == (Decimal(6), True)
    prices = {
        r["target_code"]: r["unit_price"]
        for r in _all(test_engine, "SELECT target_code, unit_price FROM quote_rates")
    }
    assert prices[standards[0]["rate_code"]] == Decimal("500000") and len(prices) == 3
    parts = {
        r["name"]: r["unit_price"]
        for r in _all(test_engine, "SELECT name, unit_price FROM quote_part_prices")
    }
    assert parts["가상 사이트 글라스"] == Decimal("200000") and len(parts) == 2


def test_short_and_full_tables_are_both_accepted(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-01: 6장짜리 표 가져오기는 그대로다. 줄인 표의 시트를 6장짜리 이름으로 확정할 수 없다."""
    client = admin_client(make_client, test_engine)
    full = _upload(client, filled_workbook()).json()
    assert list(_sheets(full)) == SHEET_ORDER
    short = _upload(client, short_filled_workbook()).json()
    assert _confirm(client, short["id"], SHEET_ORDER).status_code == 404
    assert _confirm(client, full["id"], SHEET_ORDER).status_code == 200
    assert _confirm(client, short["id"], SHORT_SHEET_ORDER).status_code == 200
    # 두 표가 같은 견적 이력 표에 들어간다(견적 파일 이름이 달라 서로 건드리지 않는다)
    assert _all(test_engine, "SELECT count(*) AS n FROM quote_history")[0]["n"] == 6

    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert _upload(viewer, short_filled_workbook()).status_code == 403
    assert _confirm(viewer, short["id"], SHORT_SHEET_ORDER).status_code == 403


def test_short_tables_are_deterministic() -> None:
    """HUB-01: 가상 줄인 표는 실행할 때마다 같은 줄을 만든다."""
    assert short_sent_rows() == short_sent_rows() and short_filled_rows() == short_filled_rows()
    rows: dict[str, list[dict[str, Any]]] = short_filled_rows(["a.dxf"])
    assert rows[SHORT_PAIRS][1]["drawings"].startswith("a.dxf")
