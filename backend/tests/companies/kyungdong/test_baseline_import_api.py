"""기초데이터 양식(여러 시트) 업로드 API 테스트 (HUB-01, MST-03, QTE, KD-1).

데이터는 모두 synthetic(가상) 양식 파일이다(simulator/baseline.py). 실제 경동 데이터는 쓰지 않는다.
"""

from collections.abc import Callable
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.baseline_form import (
    BOM_LINES,
    BOM_TEMPLATES,
    CODE_LIST_SHEET,
    DRAWINGS,
    LOCATIONS,
    MATERIALS,
    MODELS,
    PARTNERS,
    PROCESSES,
    QUOTE_RATES,
    QUOTES,
)
from app.permissions import PRICE_HIDDEN_TEXT
from tests.baseline_helpers import (
    confirm,
    confirm_all,
    issues,
    rows,
    sheets,
    upload,
    upload_ok,
)
from tests.companies.kyungdong.company_generators import normal_rows, rows_with, workbook_bytes
from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, count, override_settings, role_client

MakeClient = Callable[[], TestClient]


def _scalar(engine: Engine, sql: str, **params: Any) -> Any:
    with engine.connect() as connection:
        return connection.execute(text(sql), params).scalar_one()


def _all(engine: Engine, sql: str) -> list[Any]:
    with engine.connect() as connection:
        return list(connection.execute(text(sql)).all())


def test_upload_preview_and_confirm_all_sheets(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """KD-1 정상 경로: 업로드 → 시트별 미리보기 → 전체 확정 → 테이블 저장."""
    client = admin_client(make_client, test_engine)
    batch = upload_ok(client, workbook_bytes())
    by_sheet = sheets(batch)
    assert list(by_sheet) == [
        CODE_LIST_SHEET,
        PARTNERS,
        LOCATIONS,
        PROCESSES,
        MATERIALS,
        MODELS,
        BOM_TEMPLATES,
        BOM_LINES,
        QUOTE_RATES,
        DRAWINGS,
        QUOTES,
    ]
    assert all(s["error_rows"] == 0 for s in by_sheet.values()), by_sheet
    assert by_sheet[PARTNERS]["insert_rows"] == 3
    assert by_sheet[BOM_LINES]["total_rows"] == 4
    skipped = {s["sheet"] for s in batch["skipped_sheets"]}
    assert skipped == {"0_작성안내", "02_사용자"}
    assert batch["can_exclude_error_rows"] is False

    response = confirm_all(client, batch)
    assert response.status_code == 200, response.text
    done = response.json()
    assert done["status"] == "completed"
    assert all(s["status"] == "confirmed" for s in done["sheets"])

    assert count(test_engine, "customers") == 3
    assert count(test_engine, "locations") == 3
    assert count(test_engine, "processes") == 4
    assert count(test_engine, "items") == 4
    assert count(test_engine, "product_models") == 3
    assert count(test_engine, "bom_templates") == 1
    assert count(test_engine, "bom_template_lines") == 4
    assert count(test_engine, "quote_rates") == 6
    assert count(test_engine, "drawings") == 2
    assert count(test_engine, "drawing_revisions") == 2
    assert count(test_engine, "drawing_order_links") == 1
    assert count(test_engine, "quote_history") == 2
    assert _scalar(test_engine, "SELECT count(*) FROM code_values WHERE group_name = '재질'") == 9

    # 값 확인: 외래키 연결, Decimal, 날짜, Y/N
    assert (
        _scalar(
            test_engine,
            "SELECT c.customer_code FROM items i JOIN customers c ON c.id = i.primary_supplier_id "
            "WHERE i.item_code = 'SUS316L-PL-6T'",
        )
        == "VC-002"
    )
    assert (
        str(
            _scalar(
                test_engine, "SELECT standard_hours FROM processes WHERE process_code = 'VP-WELD'"
            )
        )
        == "120.5"
    )
    assert (
        _scalar(test_engine, "SELECT heat_no_managed FROM items WHERE item_code = 'SUS316L-PL-6T'")
        is True
    )
    assert _all(
        test_engine,
        "SELECT q.quote_no, c.customer_code, m.model_code, "
        "q.quote_amount::text, q.actual_cost::text "
        "FROM quote_history q JOIN customers c ON c.id = q.customer_id "
        "JOIN product_models m ON m.id = q.model_id ORDER BY q.quote_no",
    ) == [
        ("VQ-0001", "VC-001", "VM-R1000", "48000000", "41500000"),
        ("VQ-0002", "VC-003", "VM-T500", "12000000", None),
    ]
    # 출처 등급은 현재 환경(synthetic)
    assert _all(test_engine, "SELECT DISTINCT data_source FROM product_models") == [("synthetic",)]
    actions = [r["action"] for r in audit_rows(test_engine)]
    assert "baseline_import.uploaded" in actions and "baseline_import.confirmed" in actions


def test_locations_link_processes_in_two_steps(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """KD-1: 04 위치를 공정 없이 먼저 확정하고, 08 공정 확정 후 연결한다."""
    client = admin_client(make_client, test_engine)
    data = normal_rows()
    first = upload_ok(client, workbook_bytes({LOCATIONS: data[LOCATIONS]}))
    location_rows = rows(client, first["id"], LOCATIONS)
    assert all(r["is_valid"] for r in location_rows)
    # 공정이 아직 없으므로 경고만
    assert all("공정 확정 후 연결" in issues(r, "warnings")[0][1] for r in location_rows)
    assert confirm_all(client, first).status_code == 200
    assert (
        _scalar(test_engine, "SELECT count(*) FROM locations WHERE related_process_id IS NULL") == 3
    )

    second = upload_ok(client, workbook_bytes({PROCESSES: data[PROCESSES]}))
    assert confirm_all(client, second).status_code == 200
    assert _all(
        test_engine,
        "SELECT l.location_code, p.process_code FROM locations l "
        "JOIN processes p ON p.id = l.related_process_id ORDER BY 1",
    ) == [("VL-CUT", "VP-CUT"), ("VL-MAT", "VP-IN"), ("VL-WELD", "VP-WELD")]


def test_reupload_updates_changed_values_with_history(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """KD-1: 재업로드는 바뀐 값만 갱신하고 변경 전후를 행에 기록한다."""
    client = admin_client(make_client, test_engine)
    assert confirm_all(client, upload_ok(client, workbook_bytes())).status_code == 200

    data = normal_rows()
    data[MODELS][0]["모델명"] = "가상 반응기 1,000L (개정)"
    data[MODELS][0]["설계 압력"] = None
    data[QUOTES][1]["견적 금액(원)"] = 12500000
    batch = upload_ok(client, workbook_bytes(data))
    by_sheet = sheets(batch)
    assert by_sheet[MODELS]["update_rows"] == 1
    assert by_sheet[MODELS]["unchanged_rows"] == 2
    assert by_sheet[PARTNERS]["unchanged_rows"] == 3
    assert by_sheet[CODE_LIST_SHEET]["unchanged_rows"] == by_sheet[CODE_LIST_SHEET]["total_rows"]
    changed = rows(client, batch["id"], MODELS, "changed")
    assert changed[0]["changes"] == {
        "모델명": {"before": "가상 반응기 1,000L", "after": "가상 반응기 1,000L (개정)"},
        "설계 압력": {"before": "FV~3.5 kg/cm²G", "after": None},
    }
    assert confirm_all(client, batch).status_code == 200
    assert (
        _scalar(test_engine, "SELECT model_name FROM product_models WHERE model_code = 'VM-R1000'")
        == "가상 반응기 1,000L (개정)"
    )
    assert (
        _scalar(
            test_engine, "SELECT design_pressure FROM product_models WHERE model_code = 'VM-R1000'"
        )
        is None
    )
    assert (
        str(
            _scalar(
                test_engine, "SELECT quote_amount FROM quote_history WHERE quote_no = 'VQ-0002'"
            )
        )
        == "12500000"
    )
    assert count(test_engine, "product_models") == 3
    # 변경 이력은 확정 후에도 남는다
    after = rows(client, batch["id"], MODELS, "changed")
    assert after[0]["action"] == "update" and "모델명" in after[0]["changes"]


def test_validation_errors_and_warnings(make_client: MakeClient, test_engine: Engine) -> None:
    """KD-1 실패 경로: 필수 누락·형식·참조·중복은 오류, 목록 밖 값·조건부 필수는 경고."""
    client = admin_client(make_client, test_engine)
    data = normal_rows()
    data[MATERIALS][1]["두께(mm)"] = None  # 판재 두께 없음 → 경고
    data[MATERIALS][2]["재질"] = "STS304"  # 목록 밖 → 경고
    data[MATERIALS][3]["주 공급 거래처"] = "VC-999"  # 미등록 참조 → 오류
    data[MODELS][2]["모델명"] = None  # 필수 누락 → 오류
    data[MODELS].append(dict(data[MODELS][0]))  # 키 중복 → 오류(두 행 모두)
    data[QUOTES][0]["견적일"] = "2026/03/02"  # 날짜 형식 → 오류
    data[QUOTES][1]["수주 여부"] = "예"  # Y/N 아님 → 오류
    data[QUOTES].append(
        {"견적번호": "VQ-0003", "견적일": "2026-06-01", "수주 여부": "Y", "견적 금액(원)": 1000}
    )  # 수주 Y인데 원가 없음 → 경고
    data[DRAWINGS][1]["수주번호"] = None  # 소프트 필수 → 경고
    data[QUOTE_RATES][0]["유효 종료일"] = "2025-12-31"  # 종료일 < 시작일 → 오류
    batch = upload_ok(client, workbook_bytes(data))
    by_sheet = sheets(batch)

    materials = {r["raw_values"]["자재 코드"]: r for r in rows(client, batch["id"], MATERIALS)}
    assert materials["SUS304-PL-3T"]["is_valid"]
    assert issues(materials["SUS304-PL-3T"], "warnings") == [
        ("두께(mm)", "판재는 두께가 필요합니다.")
    ]
    assert issues(materials["SUS304-PI-50A"], "warnings") == [("재질", "코드목록에 없는 값입니다.")]
    assert issues(materials["VG-MOTOR-5K"]) == [
        ("주 공급 거래처", "03_거래처 시트(정상 행)나 DB에 없는 코드입니다: VC-999")
    ]
    assert by_sheet[MATERIALS]["error_rows"] == 1
    assert by_sheet[MATERIALS]["warning_rows"] == 2

    model_rows = rows(client, batch["id"], MODELS, "errors")
    assert len(model_rows) == 3
    assert ("모델명", "필수 값이 비어 있습니다.") in issues(model_rows[1])
    assert any("키(모델 코드)가 겹칩니다" in m for r in model_rows for _, m in issues(r))

    quotes = {r["raw_values"]["견적번호"]: r for r in rows(client, batch["id"], QUOTES)}
    assert issues(quotes["VQ-0001"])[0][0] == "견적일"
    assert issues(quotes["VQ-0002"]) == [("수주 여부", "Y 또는 N으로 입력해 주세요.")]
    assert quotes["VQ-0003"]["is_valid"]
    assert issues(quotes["VQ-0003"], "warnings")[0][0] == "실제 원가(원)"
    drawing_rows = rows(client, batch["id"], DRAWINGS, "warnings")
    assert issues(drawing_rows[0], "warnings") == [("수주번호", "필수 값이 비어 있습니다.")]
    rate_errors = rows(client, batch["id"], QUOTE_RATES, "errors")
    assert issues(rate_errors[0]) == [("유효 종료일", "유효 종료일이 유효 시작일보다 빠릅니다.")]

    # 오류 시트가 있으면 확정 불가(synthetic은 오류 행 제외 불가)
    response = confirm(client, batch["id"], [MATERIALS])
    assert response.status_code == 409
    assert response.json()["code"] == "has_errors"
    assert count(test_engine, "items") == 0
    # 오류 없는 시트만 시트 단위 확정
    assert confirm(client, batch["id"], [CODE_LIST_SHEET, PARTNERS]).status_code == 200
    assert count(test_engine, "customers") == 3


def test_reference_to_erroneous_row_is_error(make_client: MakeClient, test_engine: Engine) -> None:
    """KD-1: 오류가 있는 대상 행을 참조하면 오류(오류 행은 확정되지 않으므로)."""
    client = admin_client(make_client, test_engine)
    data = normal_rows()
    data[MODELS][0]["운영 상태"] = None  # VM-R1000 오류
    batch = upload_ok(client, workbook_bytes(data))
    template = rows(client, batch["id"], BOM_TEMPLATES)[0]
    assert issues(template) == [
        ("모델 코드", "06_제품모델 시트(정상 행)나 DB에 없는 코드입니다: VM-R1000")
    ]
    lines = rows(client, batch["id"], BOM_LINES, "errors")
    assert len(lines) == 4  # 템플릿이 오류라 상세도 모두 오류


def test_exclude_error_rows_only_in_reference(make_client: MakeClient, test_engine: Engine) -> None:
    """KD-1: 오류 행 제외 확정은 실제 데이터(real) 환경에서만. 제외 행과 사유를 남긴다."""
    client = admin_client(make_client, test_engine)
    data = normal_rows()
    data[QUOTES][1]["견적 금액(원)"] = None
    synthetic = upload_ok(client, workbook_bytes(data))
    response = confirm(client, synthetic["id"], [QUOTES], exclude=True)
    assert response.status_code == 400
    assert "실제 데이터(real)" in response.json()["detail"]

    execute(
        test_engine,
        "TRUNCATE baseline_import_rows, baseline_import_sheets, baseline_import_batches CASCADE",
    )
    with override_settings(data_kind="real"):
        assert upload(client, workbook_bytes(data)).status_code == 400  # synthetic 등급 거부
        batch = upload_ok(client, workbook_bytes(data), data_source="real")
        assert batch["can_exclude_error_rows"] is True
        response = confirm_all(client, batch, exclude=True)
        assert response.status_code == 200, response.text
        quotes = sheets(response.json())[QUOTES]
        assert quotes["excluded_rows"] == 1
        assert quotes["insert_rows"] == 1
        excluded = rows(client, batch["id"], QUOTES, "excluded")
        assert [r["raw_values"]["견적번호"] for r in excluded] == ["VQ-0002"]
        assert issues(excluded[0]) == [("견적 금액(원)", "필수 값이 비어 있습니다.")]
    assert _all(test_engine, "SELECT quote_no, data_source FROM quote_history") == [
        ("VQ-0001", "real")
    ]


def test_confirm_revalidation_failure_keeps_preview(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """KD-1 실패 경로: 미리보기 이후 참조 대상이 사라지면 확정 시 재검증 오류(저장 없음)."""
    client = admin_client(make_client, test_engine)
    data = normal_rows()
    assert (
        confirm_all(client, upload_ok(client, workbook_bytes({MODELS: data[MODELS]}))).status_code
        == 200
    )
    batch = upload_ok(client, workbook_bytes({QUOTES: [data[QUOTES][1]], PARTNERS: data[PARTNERS]}))
    assert sheets(batch)[QUOTES]["error_rows"] == 0
    # 미리보기 후 모델이 다른 출처 등급으로 바뀜(참조 불가)
    execute(
        test_engine,
        "UPDATE product_models SET data_source = 'real' WHERE model_code = 'VM-T500'",
    )
    response = confirm(client, batch["id"], [PARTNERS, QUOTES])
    assert response.status_code == 409
    assert response.json()["code"] == "revalidation_failed"
    assert response.json()["sheet"] == QUOTES
    # 같은 요청의 다른 시트(거래처)도 저장되지 않는다
    assert count(test_engine, "customers") == 0
    assert count(test_engine, "quote_history") == 0
    detail = client.get(f"/hub/baseline-imports/{batch['id']}").json()
    assert sheets(detail)[QUOTES]["status"] == "preview"
    assert sheets(detail)[QUOTES]["error_rows"] == 1
    assert "baseline_import.confirm_rejected" in [r["action"] for r in audit_rows(test_engine)]


def test_prices_hidden_for_roles_without_price_permission(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """KD-1: 단가·견적 금액·원가·비고는 admin·production·estimator에게만 보인다."""
    admin = admin_client(make_client, test_engine)
    batch = upload_ok(admin, workbook_bytes())
    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    estimator = role_client(make_client, test_engine, "est1", "estimator")
    logistics = role_client(make_client, test_engine, "log1", "logistics")

    for client in (viewer, logistics):
        quote = rows(client, batch["id"], QUOTES)[0]["raw_values"]
        assert quote["견적 금액(원)"] == PRICE_HIDDEN_TEXT
        assert quote["실제 원가(원)"] == PRICE_HIDDEN_TEXT
        assert quote["비고"] == PRICE_HIDDEN_TEXT
        assert quote["견적번호"] == "VQ-0001"
        rate = rows(client, batch["id"], QUOTE_RATES)[0]["raw_values"]
        assert rate["단가"] == PRICE_HIDDEN_TEXT
        assert client.get(f"/hub/baseline-imports/{batch['id']}").json()["prices_visible"] is False
    for client in (admin, estimator):
        assert rows(client, batch["id"], QUOTES)[0]["raw_values"]["견적 금액(원)"] == "48000000"
        assert rows(client, batch["id"], QUOTE_RATES)[0]["raw_values"]["단가"] == "6500"


def test_personal_data_columns_and_user_sheet_not_stored(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """KD-1: 담당자명·연락처·이메일과 02 사용자 시트는 저장하지 않는다(원본 파일도 저장 안 함)."""
    client = admin_client(make_client, test_engine)
    batch = upload_ok(client, workbook_bytes())
    assert confirm_all(client, batch).status_code == 200
    with test_engine.connect() as connection:
        dump = "\n".join(
            connection.execute(
                text(
                    "SELECT r::text FROM baseline_import_rows r UNION ALL "
                    "SELECT c::text FROM customers c UNION ALL "
                    "SELECT b::text FROM baseline_import_batches b UNION ALL "
                    "SELECT a::text FROM audit_logs a"
                )
            ).scalars()
        )
    for secret in (
        "가상담당",
        "02-0000-0000",
        "fake@example.invalid",
        "010-0000-0000",
        "fake.user",
    ):
        assert secret not in dump
    partner_headers = sheets(batch)[PARTNERS]["headers"]
    assert partner_headers == ["거래처 코드", "거래처명", "구분", "유형"]


def test_file_rejections(make_client: MakeClient, test_engine: Engine) -> None:
    """KD-1 실패 경로: 헤더 불일치·가져올 시트 없음·같은 파일·환경 불일치·권한."""
    client = admin_client(make_client, test_engine)
    renamed = workbook_bytes(sheet_options={MODELS: {"rename_headers": {"모델명": "모델 이름"}}})
    response = upload(client, renamed)
    assert response.status_code == 400
    assert "06_제품모델 시트 헤더가 양식과 다릅니다" in response.json()["detail"]
    assert "없는 열: 모델명" in response.json()["detail"]
    assert "알 수 없는 열: 모델 이름" in response.json()["detail"]

    empty = workbook_bytes({}, code_lists=None, with_out_of_scope_sheets=True)
    assert "가져올 수 있는 시트가 없습니다" in upload(client, empty).json()["detail"]
    assert upload(client, b"not xlsx", file_name="a.xlsx").status_code == 400
    assert upload(client, workbook_bytes(), file_name="a.xlsm").status_code == 400
    assert upload(client, workbook_bytes(), data_source="real").status_code == 400

    content = workbook_bytes()
    first = upload_ok(client, content)
    assert upload(client, content).status_code == 409
    client.post(f"/hub/baseline-imports/{first['id']}/cancel", headers=CSRF)
    assert upload(client, content).status_code == 201  # 취소한 파일은 다시 올릴 수 있다

    # 같은 초에 만든 파일은 바이트가 같을 수 있어(같은 파일 거부) 내용을 조금 바꾼다.
    many = rows_with({MODELS: [{**r, "비고": "상한 검사"} for r in normal_rows()[MODELS]]})
    with override_settings(order_upload_max_rows=5):
        assert "데이터 행 수가 상한" in upload(client, workbook_bytes(many)).json()["detail"]

    viewer = role_client(make_client, test_engine, "viewer1", "viewer")
    assert upload(viewer, content).status_code == 403
    assert confirm(viewer, first["id"]).status_code == 403
    assert viewer.get("/hub/baseline-imports").status_code == 200


def test_cancel_after_partial_confirm(make_client: MakeClient, test_engine: Engine) -> None:
    """KD-1: 일부 시트 확정 후 취소하면 남은 시트만 취소되고 배치는 완료 상태."""
    client = admin_client(make_client, test_engine)
    batch = upload_ok(client, workbook_bytes())
    assert confirm(client, batch["id"], [PARTNERS]).status_code == 200
    response = client.post(f"/hub/baseline-imports/{batch['id']}/cancel", headers=CSRF)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "completed"
    states = {s["sheet_name"]: s["status"] for s in body["sheets"]}
    assert states[PARTNERS] == "confirmed"
    assert states[MODELS] == "cancelled"
    assert confirm(client, batch["id"], [MODELS]).status_code == 409
    listing = client.get("/hub/baseline-imports").json()
    assert listing["total"] == 1
    assert listing["items"][0]["sheet_count"] == len(body["sheets"])


def test_quote_rate_overlap_warning_and_latest_revision(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """KD-1: 17 단가 기간 겹침은 경고, 20 최신 Rev 둘 이상은 오류, Rev 추가 시 이전 최신 해제."""
    client = admin_client(make_client, test_engine)
    data = normal_rows()
    data[QUOTE_RATES].append(
        {
            "단가 유형": "자재(재질·두께)",
            "대상 코드": "SUS316L-PL-6T",
            "단가": 6800,
            "단가 단위": "원/kg",
            "유효 시작일": "2026-06-01",
        }
    )
    data[DRAWINGS].append({**data[DRAWINGS][1], "Rev": "rev.02"})
    batch = upload_ok(client, workbook_bytes(data))
    warned = rows(client, batch["id"], QUOTE_RATES, "warnings")
    assert len(warned) == 2
    assert "유효 기간이 다른 행과 겹칩니다" in issues(warned[0], "warnings")[0][1]
    latest_errors = rows(client, batch["id"], DRAWINGS, "errors")
    assert len(latest_errors) == 2
    assert issues(latest_errors[0]) == [("최신 Rev", "같은 도면에서 최신 Rev가 둘 이상입니다.")]
    client.post(f"/hub/baseline-imports/{batch['id']}/cancel", headers=CSRF)

    assert confirm_all(client, upload_ok(client, workbook_bytes())).status_code == 200
    new_rev = rows_with({DRAWINGS: [{**normal_rows()[DRAWINGS][1], "Rev": "rev.02"}]})
    second = upload_ok(
        client, workbook_bytes({DRAWINGS: new_rev[DRAWINGS], MODELS: new_rev[MODELS]})
    )
    assert confirm_all(client, second).status_code == 200
    assert _all(
        test_engine,
        "SELECT r.revision, r.is_latest FROM drawing_revisions r "
        "JOIN drawings d ON d.id = r.drawing_id "
        "WHERE d.drawing_no = 'VD-0002' ORDER BY r.revision",
    ) == [("rev.01", False), ("rev.02", True)]
