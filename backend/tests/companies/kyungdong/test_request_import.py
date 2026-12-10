"""자료 요청 표(엑셀) 가져오기: 읽기·형식 검증·미리보기·확정 (HUB-01, QTE-03, QTE-05).

엑셀은 simulator.request_table이 만든 가상 값이다(실제 회사 값이 없다).
"""

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.companies.kyungdong.request_form import (
    ANSWERS,
    COSTS,
    OPTIONS,
    PAIRS,
    RATES,
    SHEET_ORDER,
    WORK,
    CellError,
    build_workbook,
    mark_prefill_changes,
    month_start,
    number,
    parse_workbook,
    read_workbook,
    yes_no,
)
from app.order_excel import FileRejected, UploadLimits
from tests.companies.kyungdong.company_generators import (
    filled_rows,
    filled_workbook,
    sent_rows,
    sent_workbook,
)
from tests.companies.kyungdong.test_qte_cad import MakeClient
from tests.helpers import CSRF, audit_holds_number, audit_rows
from tests.order_helpers import XLSX_MIME, admin_client, override_settings, role_client


def _company_with_request_table() -> str:
    from app.company import installed_companies, load_profile

    for code in installed_companies():
        if "request_table" in load_profile(code).import_forms:
            return code
    raise AssertionError("자료 요청 표 양식이 있는 회사 프로필이 없습니다.")


LIMITS = UploadLimits(50_000_000, 200, 5000)


def _upload(
    client: TestClient, content: bytes, sent: bytes | None = None, name: str = "filled.xlsx"
) -> Any:
    files: dict[str, Any] = {"file": (name, content, XLSX_MIME)}
    if sent is not None:
        files["sent_file"] = ("sent.xlsx", sent, XLSX_MIME)
    return client.post(
        "/hub/request-imports", files=files, data={"data_source": "synthetic"}, headers=CSRF
    )


def _confirm(client: TestClient, batch_id: int, sheets: list[str], **options: Any) -> Any:
    return client.post(
        f"/hub/request-imports/{batch_id}/confirm",
        json={"sheets": sheets, **options},
        headers=CSRF,
    )


def _sheets(batch: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {s["sheet_name"]: s for s in batch["sheets"]}


def _rows(client: TestClient, batch_id: int, sheet: str, **params: str) -> list[dict[str, Any]]:
    response = client.get(
        f"/hub/request-imports/{batch_id}/rows", params={"sheet": sheet, **params}
    )
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


def _all(engine: Engine, sql: str) -> list[dict[str, Any]]:
    with engine.connect() as connection:
        return [dict(r._mapping) for r in connection.execute(text(sql))]


# ---------------------------------------------------------------- 읽기와 형식 검증(DB 없음)


def test_cells_are_read_strictly() -> None:
    """HUB-01: 예/아니요, 금액, 연-월 칸. 읽을 수 없는 값은 0이나 빈 값으로 바꾸지 않고 오류다."""
    assert yes_no("예") is True and yes_no(" 아니요 ") is False and yes_no(None) is None
    assert number("3,100") == Decimal("3100") and number(0.5) == Decimal("0.5")
    assert number("  ") is None
    assert month_start("2026-08") == date(2026, 8, 1)
    assert month_start("2026년 8월") == date(2026, 8, 1)
    for reader, bad in ((yes_no, "글쎄요"), (number, "약 3천"), (number, -1), (month_start, "8월")):
        with pytest.raises(CellError):
            reader(bad)


def test_workbook_parses_answers_and_skips_unanswered_rows() -> None:
    """HUB-01: 시트 6개를 읽는다. ✎ 칸이 빈 줄은 답 없음(오류 아님), 예시 줄은 읽지 않는다."""
    data = read_workbook(filled_workbook(), LIMITS)
    parse_workbook(data)
    assert list(data.sheets) == SHEET_ORDER and data.skipped == []
    answered = {
        name: sum(1 for r in rows if r.values["answered"]) for name, rows in data.sheets.items()
    }
    assert answered == {PAIRS: 3, RATES: 2, WORK: 2, OPTIONS: 2, COSTS: 2, ANSWERS: 3}
    assert all(not r.errors for rows in data.sheets.values() for r in rows)
    first = data.sheets[PAIRS][0]
    assert first.row_number == 5
    assert first.values["drawings"] == ["가상-조립도-01.dwg", "가상-부품-01.dwg"]
    polish = data.sheets[WORK][0].values["work"][2]
    assert polish == {"code": "W-POLISH", "name": "연마", "persons": "1", "days": "0.5"}


def test_bad_cells_become_row_errors() -> None:
    """HUB-01: 형식이 틀린 칸, 짝이 맞지 않는 칸, 합계 불일치, 같은 줄 두 번은 줄의 오류가 된다."""
    rows = filled_rows()
    rows[PAIRS][0]["is_final"] = "글쎄요"
    rows[PAIRS].append({**rows[PAIRS][1], "no": 9})  # 같은 견적 파일의 답이 두 줄
    rows[RATES][0]["unit"] = None  # 단가는 있는데 단위가 없다
    rows[WORK][0]["W-WELD:days"] = None  # 인원만 있다
    rows[COSTS][0]["total"] = 1  # 합계 ≠ 세 칸의 합
    rows[ANSWERS][0]["side"] = "사람"
    data = read_workbook(build_workbook(rows), LIMITS)
    parse_workbook(data)
    errors = {
        name: [str(e["message"]) for r in sheet_rows for e in r.errors]
        for name, sheet_rows in data.sheets.items()
    }
    assert errors[PAIRS][0] == "예 또는 아니요로 적어 주세요."
    assert "같은 줄입니다" in errors[PAIRS][1]
    assert errors[RATES] == ["단가를 적은 줄은 단위도 적어 주세요."]
    assert errors[WORK] == ["용접: 인원과 일수를 둘 다 적어 주세요."]
    assert errors[COSTS] == ["합계가 자재비 + 외주비 + 인건비와 다릅니다."]
    assert "가운데 하나로" in errors[ANSWERS][0]
    assert errors[OPTIONS] == []


def test_changed_header_skips_only_that_sheet_and_wrong_file_is_rejected() -> None:
    """HUB-01: 머리글이 다른 시트는 가져오지 않고 이유를 알려 준다. 표가 아닌 파일은 거부한다."""
    from io import BytesIO

    from openpyxl import load_workbook

    workbook = load_workbook(BytesIO(filled_workbook()))
    workbook[COSTS]["F3"] = "✎ 재료비(원)"
    buffer = BytesIO()
    workbook.save(buffer)
    data = read_workbook(buffer.getvalue(), LIMITS)
    assert COSTS not in data.sheets and len(data.sheets) == 5
    assert data.skipped[0]["sheet"] == COSTS and "6번째 칸" in data.skipped[0]["reason"]

    other = BytesIO()
    from openpyxl import Workbook

    Workbook().save(other)
    with pytest.raises(FileRejected):
        read_workbook(other.getvalue(), LIMITS)
    with pytest.raises(FileRejected):
        read_workbook(b"not an excel file", LIMITS)


def test_prefilled_cell_changes_are_marked() -> None:
    """HUB-01: 보낸 표와 견줘 미리 채운 칸이 바뀐 줄과 보낸 표에 없는 줄에 경고를 단다."""
    rows = filled_rows()
    rows[COSTS][0]["quote_amount"] = 31_000_000  # 미리 채운 견적 합계를 고쳤다
    rows[RATES].append({"kind": "자재", "name": "가상 판재 10T", "price": 1, "unit": "장"})
    data = read_workbook(build_workbook(rows), LIMITS)
    sent = read_workbook(sent_workbook(), LIMITS)
    assert mark_prefill_changes(data, sent) == 2
    assert data.sheets[COSTS][0].warnings == [
        {"field": "견적 합계(원)", "message": "미리 채운 칸이 보낸 값과 다릅니다."}
    ]
    assert "보낸 표에 없는 줄" in str(data.sheets[RATES][3].warnings[0]["message"])
    assert data.sheets[PAIRS][0].warnings == []  # ✎ 칸만 채운 줄은 경고가 없다


# ---------------------------------------------------------------- 업로드 → 미리보기 → 확정


def test_preview_then_confirm_applies_each_sheet(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-01·QTE-05·QTE-03: 미리보기는 DB를 바꾸지 않고, 확정하면 시트마다 제자리에 들어간다."""
    client = admin_client(make_client, test_engine)
    response = _upload(client, filled_workbook(), sent_workbook())
    assert response.status_code == 201, response.text
    batch = response.json()
    assert batch["status"] == "preview" and batch["sent_file_compared"] is True
    sheets = _sheets(batch)
    assert list(sheets) == SHEET_ORDER
    assert (sheets[PAIRS]["insert_rows"], sheets[PAIRS]["unchanged_rows"]) == (3, 1)
    assert sheets[COSTS]["update_rows"] == 2  # 미리보기에서는 ①이 만든 견적 이력에 얹는다
    assert all(s["error_rows"] == 0 and s["warning_rows"] <= 3 for s in sheets.values())
    # 미리보기는 아무것도 넣지 않는다
    for table in ("quote_history", "quote_rates", "quote_work_standards", "cad_drawing_answers"):
        assert _all(test_engine, f"SELECT count(*) AS n FROM {table}")[0]["n"] == 0
    assert "금액" in " ".join(sheets[COSTS]["price_headers"]) or sheets[COSTS]["price_headers"]

    confirmed = _confirm(client, batch["id"], SHEET_ORDER)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "completed"

    history = {
        r["source_file_name"]: r
        for r in _all(test_engine, "SELECT * FROM quote_history ORDER BY quote_date")
    }
    assert len(history) == 3  # 답이 없는 4번 견적은 만들지 않는다
    first = history["가상 견적서 VQ-R-01.pdf"]
    assert first["quote_no"] == "VQ-R-01" and first["quote_amount"] == Decimal("30000000")
    assert first["is_final"] is True and first["is_ordered"] is True
    assert first["actual_cost"] == Decimal("23000000")
    assert first["actual_labor_cost"] == Decimal("11000000")
    second = history["가상 견적서 VQ-R-02.pdf"]
    assert second["actual_cost"] == Decimal("35000000") and second["actual_material_cost"] is None
    assert second["remarks"] == "가상 메모" and second["is_ordered"] is False
    # 견적 번호가 없는 견적은 파일 이름에서 만든 번호로 들어간다
    assert history["가상 견적서 VQ-R-03.pdf"]["quote_no"].startswith("REQ-")
    drawings = _all(test_engine, "SELECT file_name FROM quote_history_drawings ORDER BY id")
    assert [d["file_name"] for d in drawings] == [
        "가상-조립도-01.dwg",
        "가상-부품-01.dwg",
        "가상-조립도-02.dwg",
    ]

    rates = _all(test_engine, "SELECT * FROM quote_rates ORDER BY target_code")
    assert [(r["target_code"], r["unit_price"], r["price_unit"]) for r in rates] == [
        ("가상 판재 6T", Decimal("260000"), "원/장"),
        ("가상 판재 8T", Decimal("3100"), "원/kg"),
    ]
    assert rates[0]["valid_from"] == date(2026, 8, 1) and rates[0]["basis"] == "자료 요청 표"

    work = _all(test_engine, "SELECT * FROM quote_work_standards ORDER BY id")
    assert len(work) == 4 and all(w["is_active"] is False for w in work)
    assert all(w["source_quote_history_id"] is not None for w in work)
    assert (work[2]["work_type_name"], work[2]["persons"], work[2]["days"]) == (
        "연마",
        Decimal("1"),
        Decimal("0.5"),
    )

    options = _all(test_engine, "SELECT * FROM quote_option_prices ORDER BY amount")
    assert [(o["category"], o["amount"], o["is_active"]) for o in options] == [
        ("control_panel", Decimal("1500000"), True),
        ("option", Decimal("2800000"), False),  # "지금은 다른 금액" → 쓰지 않음
    ]

    answers = _all(test_engine, "SELECT * FROM cad_drawing_answers ORDER BY id")
    assert [(a["feature_label"], a["correct_side"], a["correct_value"]) for a in answers] == [
        ("재질", "rule", None),
        ("내경", "both", None),
        ("두께", "neither", "7"),
    ]

    # 화면: 견적 이력과 정확도 집계에 바로 잡힌다(도면이 시스템에 없어 비교는 못 한다)
    accuracy = client.get("/qte/quote-accuracy").json()["summary"]
    assert accuracy["answer_count"] == 2 and accuracy["excluded"] == {"no_drawing": 2}
    # 학습 데이터관리의 도면 확인표 정답
    # (이 종류는 자료 요청 표 양식이 있는 회사에만 있다. 양식 엔진 테스트는 회사 조건을 열어 두고
    # 도므로, 이 확인만 그 양식이 있는 회사 프로필로 한다)
    with override_settings(company=_company_with_request_table()):
        kinds = {k["key"]: k for k in client.get("/hub/training-data").json()["kinds"]}
    assert kinds["drawing_answers"]["ready_count"] == 3

    uploaded = audit_rows(test_engine, "request_import.uploaded")[0]["after"]
    assert uploaded["sent_file_compared"] is True and uploaded["prefill_changed_rows"] == 0
    assert audit_rows(test_engine, "request_import.confirmed")[0]["after"]["sheets"][COSTS] == {
        "insert": 0,
        "update": 2,
        "unchanged": 2,
        "excluded": 0,
    }
    assert not audit_holds_number(test_engine, "23000000")

    # 기초데이터 양식의 업로드 이력에는 섞이지 않는다
    assert client.get("/hub/baseline-imports").json()["total"] == 0
    assert client.get(f"/hub/baseline-imports/{batch['id']}").status_code == 404
    assert client.get("/hub/request-imports").json()["total"] == 1


def test_second_upload_updates_instead_of_duplicating(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-01: 고쳐서 다시 올리면 같은 줄을 고친다(쌓지 않는다). 빈 칸은 기존 값을 지우지 않는다."""
    client = admin_client(make_client, test_engine)
    # 같은 파일 = 같은 바이트. 엑셀에는 만든 시각이 들어가므로 두 번 만들면 다른 파일이다
    content = filled_workbook()
    first = _upload(client, content).json()
    assert first["sent_file_compared"] is False
    assert _confirm(client, first["id"], SHEET_ORDER).status_code == 200
    # 같은 파일을 그대로 다시 올릴 수 없다
    assert _upload(client, content).status_code == 409

    rows = filled_rows()
    rows[PAIRS][0].update(is_ordered="아니요", drawings=None)  # 도면 칸을 비웠다
    rows[RATES][0]["price"] = 270_000
    rows[WORK][1]["W-WELD:days"] = 7
    rows[COSTS][1].update(total=36_000_000)
    rows[ANSWERS][0]["side"] = "AI"
    second = _upload(client, build_workbook(rows), name="again.xlsx").json()
    sheets = _sheets(second)
    assert (sheets[PAIRS]["insert_rows"], sheets[PAIRS]["update_rows"]) == (0, 1)
    assert sheets[RATES]["update_rows"] == 1 and sheets[ANSWERS]["update_rows"] == 1
    changed = _rows(client, second["id"], COSTS, filter="changed")
    assert changed[0]["changes"]["실제 원가 합계"] == {"before": "35000000", "after": "36000000"}
    assert _confirm(client, second["id"], SHEET_ORDER).status_code == 200

    history = _all(test_engine, "SELECT * FROM quote_history ORDER BY quote_date")
    assert len(history) == 3 and history[0]["is_ordered"] is False
    assert history[1]["actual_cost"] == Decimal("36000000")
    links = "SELECT count(*) AS n FROM quote_history_drawings"
    assert _all(test_engine, links)[0]["n"] == 3  # 빈 칸으로 도면 연결을 지우지 않는다
    assert _all(test_engine, "SELECT count(*) AS n FROM quote_rates")[0]["n"] == 2
    standards = _all(test_engine, "SELECT days FROM quote_work_standards ORDER BY id")
    assert len(standards) == 4 and standards[3]["days"] == Decimal("7")
    assert _all(test_engine, "SELECT correct_side FROM cad_drawing_answers ORDER BY id")[0] == {
        "correct_side": "vision"
    }


def test_error_rows_block_confirm_unless_excluded(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-01: 오류 줄이 있는 시트는 확정하지 않는다. 오류 줄을 빼고 확정하면 나머지만 들어간다."""
    client = admin_client(make_client, test_engine)
    rows = filled_rows()
    rows[COSTS][0]["material"] = "약 구백만"
    # 견적일도 견적 합계도 없는 견적: 견적 이력을 만들 수 없다
    rows[WORK].append({"file_name": "가상 견적서 없음.pdf", "W-WELD:persons": 1, "W-WELD:days": 1})
    batch = _upload(client, build_workbook(rows)).json()
    sheets = _sheets(batch)
    assert sheets[COSTS]["error_rows"] == 1 and sheets[WORK]["error_rows"] == 1
    errors = _rows(client, batch["id"], WORK, filter="errors")
    assert "견적 이력에 없는 견적" in errors[0]["errors"][0]["message"]

    blocked = _confirm(client, batch["id"], [COSTS])
    assert blocked.status_code == 409 and blocked.json()["code"] == "has_errors"
    assert _all(test_engine, "SELECT count(*) AS n FROM quote_history")[0]["n"] == 0
    assert _confirm(client, batch["id"], ["없는 시트"]).status_code == 404

    done = _confirm(client, batch["id"], [COSTS, WORK], exclude_error_rows=True)
    assert done.status_code == 200, done.text
    after = _sheets(done.json())
    assert after[COSTS]["status"] == "confirmed" and after[COSTS]["excluded_rows"] == 1
    assert after[PAIRS]["status"] == "preview" and done.json()["status"] == "preview"
    history = _all(test_engine, "SELECT * FROM quote_history")
    # ⑤의 오류 줄(1번 견적)은 들어가지 않았다. 1번 견적 이력은 ③이 만들었지만 실제 원가는 비어 있다
    by_file = {h["source_file_name"]: h for h in history}
    assert by_file["가상 견적서 VQ-R-01.pdf"]["actual_cost"] is None
    assert by_file["가상 견적서 VQ-R-02.pdf"]["actual_cost"] == Decimal("35000000")
    assert _confirm(client, batch["id"], [COSTS]).status_code == 409  # 이미 확정한 시트

    cancelled = client.post(f"/hub/request-imports/{batch['id']}/cancel", headers=CSRF)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "completed"
    assert _sheets(cancelled.json())[PAIRS]["status"] == "cancelled"


def test_confirm_rechecks_and_rejects_when_data_changed(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """HUB-01: 미리보기 뒤에 자료가 바뀌어 넣을 수 없게 된 줄이 있으면 아무것도 넣지 않는다."""
    client = admin_client(make_client, test_engine)
    batch = _upload(client, filled_workbook()).json()
    # 그 사이 같은 견적 파일 이름의 견적 이력이 두 건 생겼다(어느 건인지 정할 수 없다)
    with test_engine.begin() as connection:
        for number in ("X-1", "X-2"):
            connection.execute(
                text(
                    "INSERT INTO quote_history (quote_no, quote_date, quote_amount, "
                    "source_file_name, data_source) VALUES (:n, '2026-01-01', 1, :f, 'synthetic')"
                ),
                {"n": number, "f": "가상 견적서 VQ-R-02.pdf"},
            )
    rejected = _confirm(client, batch["id"], [PAIRS, COSTS])
    assert rejected.status_code == 409
    body = rejected.json()
    assert body["code"] == "revalidation_failed" and body["sheet"] == PAIRS
    assert body["new_error_rows"] == 1
    assert _all(test_engine, "SELECT count(*) AS n FROM quote_history")[0]["n"] == 2
    assert _all(test_engine, "SELECT count(*) AS n FROM quote_history_drawings")[0]["n"] == 0
    errors = _rows(client, batch["id"], PAIRS, filter="errors")
    assert len(errors) == 1 and "여러 건" in errors[0]["errors"][0]["message"]
    assert audit_rows(test_engine, "request_import.confirm_rejected")[0]["after"]["sheet"] == PAIRS


def test_upload_rejections_and_permissions(make_client: MakeClient, test_engine: Engine) -> None:
    """HUB-01: 표가 아닌 파일·다른 환경·권한 없는 역할은 거부한다. 금액 열은 권한 없이 못 본다."""
    client = admin_client(make_client, test_engine)
    assert _upload(client, b"not excel").status_code == 400
    assert audit_rows(test_engine, "request_import.rejected")[0]["after"]["reason"]
    wrong_env = client.post(
        "/hub/request-imports",
        files={"file": ("a.xlsx", filled_workbook(), XLSX_MIME)},
        data={"data_source": "real"},
        headers=CSRF,
    )
    assert wrong_env.status_code == 400
    assert _upload(client, filled_workbook(), b"broken sent file").status_code == 400
    no_csrf = client.post(
        "/hub/request-imports",
        files={"file": ("a.xlsx", filled_workbook(), XLSX_MIME)},
        data={"data_source": "synthetic"},
    )
    assert no_csrf.status_code == 403
    batch = _upload(client, filled_workbook()).json()

    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert _upload(viewer, filled_workbook()).status_code == 403
    assert _confirm(viewer, batch["id"], [PAIRS]).status_code == 403
    assert (
        viewer.post(f"/hub/request-imports/{batch['id']}/cancel", headers=CSRF).status_code == 403
    )
    seen = viewer.get(f"/hub/request-imports/{batch['id']}")
    if seen.status_code == 200:  # HUB 읽기 역할: 금액 열은 가려져 있다
        costs = _rows(viewer, batch["id"], COSTS)
        assert costs[0]["raw_values"]["견적 합계(원)"] == "(권한 없음)"
        assert costs[0]["raw_values"]["✎ 자재비(원)"] == "(권한 없음)"
        assert all(row["changes"] is None for row in costs)
    assert make_client().get("/hub/request-imports").status_code == 401
    assert _all(test_engine, "SELECT count(*) AS n FROM quote_history")[0]["n"] == 0


def test_rate_uses_item_code_when_name_matches(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03: 자재 이름이 품목 이름과 같으면 그 품목 코드의 단가로 들어간다(계산에 쓰인다)."""
    client = admin_client(make_client, test_engine)
    with test_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO items (item_code, item_name, default_unit, data_source) "
                "VALUES ('VI-PLATE-6', '가상 판재 6T', 'EA', 'synthetic')"
            )
        )
    rows = {RATES: filled_rows()[RATES]}
    batch = _upload(client, build_workbook(rows)).json()
    assert [s["sheet_name"] for s in batch["sheets"]] == [RATES]
    preview = _rows(client, batch["id"], RATES)
    assert preview[0]["warnings"] == [] and "품목" in preview[1]["warnings"][0]["message"]
    assert _confirm(client, batch["id"], [RATES]).status_code == 200
    codes = [r["target_code"] for r in _all(test_engine, "SELECT * FROM quote_rates ORDER BY id")]
    assert codes == ["VI-PLATE-6", "가상 판재 8T"]


def test_synthetic_tables_are_deterministic() -> None:
    """HUB-01: 가상 표는 실행할 때마다 같은 줄을 만든다."""
    assert sent_rows() == sent_rows() and filled_rows() == filled_rows()
    assert filled_rows(["a.dxf"])[PAIRS][0]["drawings"].startswith("a.dxf")
