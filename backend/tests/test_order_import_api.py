"""수주 엑셀 업로드·미리보기·확정·취소 API 테스트 (HUB-01). 데이터는 synthetic(고정 시드)."""

import hashlib
from collections.abc import Callable
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from app.order_excel import HEADERS, TEXT_CODE_MESSAGE, XLSX_ONLY_DETAIL
from simulator.orders import (
    ITEMS,
    OLE_SAMPLE,
    UNKNOWN_ITEM_CODE,
    case_duplicate_rows,
    case_header_whitespace,
    case_invalid_date,
    case_missing_required_column,
    case_negative_quantity,
    case_no_order_sheet,
    case_normal,
    case_numeric_code_cell,
    case_other_batch_key,
    case_unit_mismatch,
    case_unknown_item_code,
    case_wrong_date_format,
    many_rows,
    normal_rows,
    workbook_bytes,
)
from tests.helpers import CSRF, audit_rows, audit_text, execute
from tests.order_helpers import (
    admin_client,
    confirm,
    count,
    error_messages,
    override_settings,
    role_client,
    rows,
    seed_master,
    upload,
    upload_ok,
)


@pytest.fixture
def admin(make_client: Callable[[], TestClient], test_engine: Engine) -> TestClient:
    seed_master(test_engine)
    return admin_client(make_client, test_engine)


def _fields(messages: dict[int, list[tuple[str | None, str]]], row: int) -> set[str | None]:
    return {field for field, _ in messages[row]}


# ---------------------------------------------------------------- 정상 경로


def test_hub01_upload_normal_file_creates_preview(admin: TestClient, test_engine: Engine) -> None:
    content = case_normal()
    batch = upload_ok(admin, content, file_name="가상_수주.xlsx")

    assert batch["status"] == "preview"
    assert (batch["total_rows"], batch["valid_rows"], batch["error_rows"]) == (30, 30, 0)
    assert batch["sheet_name"] == "수주"
    assert batch["data_source"] == "synthetic"
    assert batch["file_name"] == "가상_수주.xlsx"
    assert batch["file_sha256"] == hashlib.sha256(content).hexdigest()
    assert batch["uploaded_by_login_id"] == "admin1"
    # 미리보기 단계에서는 수주가 저장되지 않는다.
    assert count(test_engine, "sales_orders") == 0
    preview = rows(admin, batch["id"])
    assert len(preview) == 30 and all(r["is_valid"] for r in preview)
    assert preview[0]["row_number"] == 2
    assert set(preview[0]["raw_values"]) == set(HEADERS)
    # 원본 파일은 DB에 그대로 저장된다.
    with test_engine.connect() as connection:
        stored = connection.execute(text("SELECT content FROM order_import_files")).scalar_one()
    assert bytes(stored) == content
    log = audit_rows(test_engine, "order_import.uploaded")
    assert len(log) == 1 and log[0]["after"]["file_sha256"] == batch["file_sha256"]


def test_hub01_confirm_saves_sales_orders(admin: TestClient, test_engine: Engine) -> None:
    batch = upload_ok(admin, case_normal())
    response = confirm(admin, batch["id"])
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "confirmed"
    assert response.json()["confirmed_by_login_id"] == "admin1"
    assert count(test_engine, "sales_orders") == 30

    expected = normal_rows()
    units = {code: unit for code, _, unit in ITEMS}
    with test_engine.connect() as connection:
        saved = connection.execute(
            text(
                "SELECT s.order_no, s.line_no, s.quantity, s.unit, s.unit_price, s.order_date, "
                "s.due_date, s.source_row_number, s.data_source, i.item_code, c.customer_code "
                "FROM sales_orders s JOIN items i ON i.id = s.item_id "
                "JOIN customers c ON c.id = s.customer_id ORDER BY s.source_row_number"
            )
        ).all()
    for index, (row, values) in enumerate(zip(saved, expected, strict=True)):
        cells = dict(zip(HEADERS, values, strict=True))
        assert row.source_row_number == index + 2
        assert (row.order_no, row.line_no) == (cells["수주번호"], cells["행번호"])
        assert row.quantity == Decimal(str(cells["수량"]))  # Decimal 정확 일치
        assert row.unit_price == Decimal(str(cells["단가"]))
        assert row.order_date == cells["수주일자"] and row.due_date == cells["납기일"]
        assert (row.item_code, row.customer_code) == (cells["품목코드"], cells["거래처코드"])
        # 단위가 비어 있던 행은 품목 기본 단위
        assert row.unit == (cells["단위"] or units[cells["품목코드"]])
        assert row.data_source == "synthetic"
    assert any(v[HEADERS.index("단위")] is None for v in expected)  # 테스트 전제
    log = audit_rows(test_engine, "order_import.confirmed")
    assert len(log) == 1 and log[0]["after"]["saved_rows"] == 30


def test_hub01_cancel_preview(admin: TestClient, test_engine: Engine) -> None:
    batch = upload_ok(admin, case_normal())
    response = admin.post(f"/hub/order-imports/{batch['id']}/cancel", headers=CSRF)
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert response.json()["cancelled_by_login_id"] == "admin1"
    assert confirm(admin, batch["id"]).status_code == 409
    assert count(test_engine, "sales_orders") == 0
    assert len(audit_rows(test_engine, "order_import.cancelled")) == 1


def test_hub01_history_lists_latest_first(admin: TestClient, test_engine: Engine) -> None:
    first = upload_ok(admin, case_normal())
    second = upload_ok(admin, case_no_order_sheet())
    # 업로드 시각을 여기서 정한다(뒤에 올린 묶음이 하루 늦다). 두 요청 사이에 컴퓨터 시계가
    # 뒤로 보정되어도 "최신 먼저" 순서가 달라지지 않는다.
    times = ((first, "2026-01-01T00:00:00+00"), (second, "2026-01-02T00:00:00+00"))
    for batch, uploaded_at in times:
        execute(
            test_engine,
            "UPDATE order_import_batches SET uploaded_at = :at WHERE id = :id",
            at=uploaded_at,
            id=batch["id"],
        )
    history = admin.get("/hub/order-imports").json()
    assert history["total"] == 2
    assert [b["id"] for b in history["items"]] == [second["id"], first["id"]]
    assert history["items"][0]["sheet_name"] == "Sheet1"
    filtered = admin.get("/hub/order-imports", params={"status": "confirmed"}).json()
    assert filtered["total"] == 0
    assert admin.get(f"/hub/order-imports/{first['id']}").json()["id"] == first["id"]
    assert admin.get("/hub/order-imports/9999").status_code == 404


def test_hub01_header_whitespace_file_ok(admin: TestClient) -> None:
    batch = upload_ok(admin, case_header_whitespace())
    assert batch["error_rows"] == 0


def test_hub01_no_order_sheet_reads_first_sheet(admin: TestClient) -> None:
    batch = upload_ok(admin, case_no_order_sheet())
    assert batch["sheet_name"] == "Sheet1"
    assert batch["error_rows"] == 0


# ---------------------------------------------------------------- 파일 전체 거부


def test_hub01_missing_required_column_rejected(admin: TestClient, test_engine: Engine) -> None:
    response = upload(admin, case_missing_required_column())
    assert response.status_code == 400
    assert "필수 컬럼 없음: 수량" in response.json()["detail"]
    assert count(test_engine, "order_import_batches") == 0
    log = audit_rows(test_engine, "order_import.rejected")
    assert len(log) == 1 and "수량" in log[0]["after"]["reason"]


@pytest.mark.parametrize(
    ("file_name", "content"),
    [
        ("old.xls", OLE_SAMPLE),
        ("macro.xlsm", None),
        ("renamed.xlsx", OLE_SAMPLE),  # 확장자만 바꾼 .xls
    ],
)
def test_hub01_xls_and_xlsm_ask_for_xlsx(
    admin: TestClient, test_engine: Engine, file_name: str, content: bytes | None
) -> None:
    response = upload(admin, content or case_normal(), file_name=file_name)
    assert response.status_code == 400
    assert response.json()["detail"] == XLSX_ONLY_DETAIL
    assert count(test_engine, "order_import_batches") == 0


def test_hub01_file_size_limit(admin: TestClient, test_engine: Engine) -> None:
    content = case_normal()
    with override_settings(order_upload_max_file_bytes=len(content)):
        assert upload(admin, content).status_code == 201
    with override_settings(order_upload_max_file_bytes=len(content) - 1):
        response = upload(admin, content)
        assert response.status_code == 413
    assert count(test_engine, "order_import_batches") == 1


def test_hub01_row_limit_from_settings(admin: TestClient, test_engine: Engine) -> None:
    with override_settings(order_upload_max_rows=5):
        assert upload(admin, workbook_bytes(many_rows(5))).status_code == 201
        response = upload(admin, workbook_bytes(many_rows(6)))
    assert response.status_code == 400
    assert "상한(5행)" in response.json()["detail"]
    assert count(test_engine, "order_import_batches") == 1


def test_hub01_same_file_reupload_detected_until_cancelled(
    admin: TestClient, test_engine: Engine
) -> None:
    content = case_normal()
    first = upload_ok(admin, content)
    again = upload(admin, content, file_name="다른이름.xlsx")
    assert again.status_code == 409
    assert f"배치 #{first['id']}" in again.json()["detail"]
    # 취소된 배치의 파일은 다시 올릴 수 있다.
    admin.post(f"/hub/order-imports/{first['id']}/cancel", headers=CSRF)
    assert upload(admin, content).status_code == 201
    assert count(test_engine, "order_import_batches") == 2


def test_hub01_confirmed_file_reupload_rejected(admin: TestClient) -> None:
    content = case_normal()
    batch = upload_ok(admin, content)
    assert confirm(admin, batch["id"]).status_code == 200
    assert upload(admin, content).status_code == 409


# ---------------------------------------------------------------- 행 오류


def test_hub01_invalid_date_rows(admin: TestClient) -> None:
    batch = upload_ok(admin, case_invalid_date())
    messages = error_messages(admin, batch["id"])
    assert set(messages) == {2, 3}
    assert ("수주일자", "존재하지 않는 날짜입니다.") in messages[2]
    assert batch["error_rows"] == 2 and batch["valid_rows"] == 3


def test_hub01_wrong_date_format_rows(admin: TestClient) -> None:
    batch = upload_ok(admin, case_wrong_date_format())
    messages = error_messages(admin, batch["id"])
    assert set(messages) == {2, 3, 4}
    assert all("YYYY-MM-DD" in m for row in messages.values() for _, m in row)
    assert _fields(messages, 4) == {"납기일"}


def test_hub01_negative_quantity_rows(admin: TestClient) -> None:
    batch = upload_ok(admin, case_negative_quantity())
    messages = error_messages(admin, batch["id"])
    assert messages == {
        2: [("수량", "수량은 0보다 커야 합니다.")],
        3: [("수량", "수량은 0보다 커야 합니다.")],
    }


def test_hub01_unknown_item_code_row(admin: TestClient) -> None:
    batch = upload_ok(admin, case_unknown_item_code())
    assert error_messages(admin, batch["id"]) == {
        2: [("품목코드", f"등록되지 않은 품목코드입니다: {UNKNOWN_ITEM_CODE}")]
    }


def test_hub01_unknown_customer_code_row(admin: TestClient) -> None:
    data = normal_rows(2)
    data[1][HEADERS.index("거래처코드")] = "C-9999"
    batch = upload_ok(admin, workbook_bytes(data))
    assert error_messages(admin, batch["id"]) == {
        3: [("거래처코드", "등록되지 않은 거래처코드입니다: C-9999")]
    }


def test_hub01_duplicate_rows_in_file(admin: TestClient) -> None:
    batch = upload_ok(admin, case_duplicate_rows())
    messages = error_messages(admin, batch["id"])
    assert set(messages) == {2, 7}
    assert "엑셀 행 2, 7" in messages[2][0][1]
    assert confirm(admin, batch["id"]).status_code == 409


def test_hub01_numeric_code_cells(admin: TestClient) -> None:
    batch = upload_ok(admin, case_numeric_code_cell())
    messages = error_messages(admin, batch["id"])
    assert messages[2] == [("거래처코드", TEXT_CODE_MESSAGE)]
    assert messages[3] == [("품목코드", TEXT_CODE_MESSAGE)]


def test_hub01_unit_mismatch_row(admin: TestClient) -> None:
    batch = upload_ok(admin, case_unit_mismatch())
    messages = error_messages(admin, batch["id"])
    assert set(messages) == {2}
    field, message = messages[2][0]
    assert field == "단위" and "품목 기본 단위(KG)" in message


def test_hub01_inactive_item_at_upload(admin: TestClient, test_engine: Engine) -> None:
    execute(test_engine, "UPDATE items SET is_active = false WHERE item_code = 'ITM-0003'")
    data = normal_rows(1)
    data[0][HEADERS.index("품목코드")] = "ITM-0003"
    data[0][HEADERS.index("단위")] = None
    batch = upload_ok(admin, workbook_bytes(data))
    assert error_messages(admin, batch["id"]) == {
        2: [("품목코드", "사용 중지된 품목코드입니다: ITM-0003")]
    }


def test_hub01_master_data_of_other_source_rejected(
    make_client: Callable[[], TestClient], test_engine: Engine
) -> None:
    """출처 등급이 다른 기준정보는 참조하지 않는다(등급 혼합 금지)."""
    seed_master(test_engine, data_source="real")
    admin = admin_client(make_client, test_engine)
    batch = upload_ok(admin, workbook_bytes(normal_rows(1)))
    fields = {f for f, _ in error_messages(admin, batch["id"])[2]}
    assert fields == {"거래처코드", "품목코드"}


def test_hub01_confirm_with_error_rows_refused(admin: TestClient, test_engine: Engine) -> None:
    batch = upload_ok(admin, case_unknown_item_code())
    response = confirm(admin, batch["id"])
    assert response.status_code == 409
    assert "오류 행이 있어 확정할 수 없습니다" in response.json()["detail"]
    assert count(test_engine, "sales_orders") == 0
    assert admin.get(f"/hub/order-imports/{batch['id']}").json()["status"] == "preview"


def test_hub01_errors_only_filter(admin: TestClient) -> None:
    batch = upload_ok(admin, case_invalid_date())
    assert len(rows(admin, batch["id"])) == 5
    assert [r["row_number"] for r in rows(admin, batch["id"], errors_only=True)] == [2, 3]


# ---------------------------------------------------------------- 다른 배치와 키 중복, 확정 재검증


def test_hub01_key_already_confirmed_in_other_batch(admin: TestClient) -> None:
    assert confirm(admin, upload_ok(admin, case_normal())["id"]).status_code == 200
    batch = upload_ok(admin, case_other_batch_key())
    messages = error_messages(admin, batch["id"])
    assert set(messages) == {2, 3}
    assert all("이미 확정된 수주입니다" in m for row in messages.values() for _, m in row)
    assert batch["valid_rows"] == 1


def test_hub01_second_batch_with_same_keys_rejected_at_confirm(
    admin: TestClient, test_engine: Engine
) -> None:
    """규칙 8·10: 같은 키의 두 배치가 모두 미리보기일 때 순서대로 확정하면 두 번째는 거부된다."""
    first = upload_ok(admin, case_normal())
    second = upload_ok(admin, case_other_batch_key())
    assert first["error_rows"] == 0 and second["error_rows"] == 0  # 미리보기 시점에는 오류 없음

    assert confirm(admin, first["id"]).status_code == 200
    response = confirm(admin, second["id"])
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "revalidation_failed"
    assert body["new_error_rows"] == 2
    assert "재검증" in body["detail"]

    after = admin.get(f"/hub/order-imports/{second['id']}").json()
    assert after["status"] == "preview"
    assert (after["valid_rows"], after["error_rows"]) == (1, 2)
    messages = error_messages(admin, second["id"])
    assert set(messages) == {2, 3}
    assert all("이미 확정된 수주입니다" in m for row in messages.values() for _, m in row)
    # 두 번째 배치의 행(겹치지 않는 3번째 행 포함)은 하나도 저장되지 않는다.
    with test_engine.connect() as connection:
        saved = connection.execute(
            text("SELECT count(*) FROM sales_orders WHERE batch_id = :b"), {"b": second["id"]}
        ).scalar_one()
    assert saved == 0
    assert count(test_engine, "sales_orders") == 30
    assert len(audit_rows(test_engine, "order_import.confirm_rejected")) == 1
    # 오류가 기록된 배치는 다시 확정할 수 없다.
    assert "오류 행이 있어" in confirm(admin, second["id"]).json()["detail"]


def test_hub01_item_deactivated_after_preview_rejected_at_confirm(
    admin: TestClient, test_engine: Engine
) -> None:
    """규칙 8·10: 미리보기 후 품목을 비활성화하고 확정하면 거부된다."""
    batch = upload_ok(admin, case_normal())
    used = rows(admin, batch["id"])[0]["raw_values"]["품목코드"]
    item_id = admin.get("/mst/items").json()["items"]
    target = next(i["id"] for i in item_id if i["item_code"] == used)
    off = admin.patch(f"/mst/items/{target}", json={"is_active": False}, headers=CSRF)
    assert off.status_code == 200

    response = confirm(admin, batch["id"])
    assert response.status_code == 409
    assert response.json()["code"] == "revalidation_failed"
    assert count(test_engine, "sales_orders") == 0
    after = admin.get(f"/hub/order-imports/{batch['id']}").json()
    assert after["status"] == "preview" and after["error_rows"] > 0
    messages = error_messages(admin, batch["id"])
    assert all(
        ("품목코드", f"사용 중지된 품목코드입니다: {used}") in row for row in messages.values()
    )
    expected_rows = sum(1 for r in normal_rows() if r[HEADERS.index("품목코드")] == used)
    assert after["error_rows"] == expected_rows


def test_hub01_customer_deactivated_after_preview_rejected_at_confirm(
    admin: TestClient, test_engine: Engine
) -> None:
    batch = upload_ok(admin, case_normal())
    execute(test_engine, "UPDATE customers SET is_active = false WHERE customer_code = '0071'")
    response = confirm(admin, batch["id"])
    assert response.status_code == 409
    assert count(test_engine, "sales_orders") == 0
    messages = error_messages(admin, batch["id"])
    assert messages and all(
        ("거래처코드", "사용 중지된 거래처코드입니다: 0071") in r for r in messages.values()
    )


def test_hub01_sales_orders_unique_key_constraint(admin: TestClient, test_engine: Engine) -> None:
    """규칙 9: (order_no, line_no) DB 고유 제약."""
    assert confirm(admin, upload_ok(admin, case_normal())["id"]).status_code == 200
    with pytest.raises(IntegrityError, match="uq_sales_orders_order_no"):
        execute(
            test_engine,
            "INSERT INTO sales_orders (order_no, line_no, order_date, customer_id, item_id, "
            "quantity, unit, batch_id, source_row_number, data_source) "
            "SELECT order_no, line_no, order_date, customer_id, item_id, quantity, unit, "
            "batch_id, 99, data_source FROM sales_orders ORDER BY id LIMIT 1",
        )


def test_hub01_confirm_twice_and_cancel_confirmed_refused(admin: TestClient) -> None:
    batch = upload_ok(admin, case_normal())
    assert confirm(admin, batch["id"]).status_code == 200
    again = confirm(admin, batch["id"])
    assert again.status_code == 409
    assert "미리보기 상태인 배치만" in again.json()["detail"]
    cancel = admin.post(f"/hub/order-imports/{batch['id']}/cancel", headers=CSRF)
    assert cancel.status_code == 409
    assert confirm(admin, 9999).status_code == 404


# ---------------------------------------------------------------- 출처 등급·권한


def test_hub01_real_rejected_in_synthetic_environment(
    admin: TestClient, test_engine: Engine
) -> None:
    response = upload(admin, case_normal(), data_source="real")
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert "실제 데이터 등급" in detail
    # 2026-12-23 PM 결정: 오류 문구에도 "가상"·"synthetic"을 쓰지 않는다
    assert "가상" not in detail and "synthetic" not in detail.lower()
    assert count(test_engine, "order_import_batches") == 0


@pytest.mark.parametrize(
    "data_source",
    ["reference", "onetouch", "", "production"],  # branch-scope: 옛 값
)
def test_hub01_data_source_must_be_synthetic_or_real(admin: TestClient, data_source: str) -> None:
    assert upload(admin, case_normal(), data_source=data_source).status_code == 422


def test_hub01_data_source_required(admin: TestClient) -> None:
    response = admin.post(
        "/hub/order-imports",
        files={"file": ("a.xlsx", case_normal(), "application/octet-stream")},
        headers=CSRF,
    )
    assert response.status_code == 422


def test_hub01_estimator_can_upload_and_confirm(
    make_client: Callable[[], TestClient], test_engine: Engine, admin: TestClient
) -> None:
    """HUB-01: 수주 엑셀 올리기·확정은 관리자와 견적 담당이 한다(사용자 결정 2026-12-08)."""
    client = role_client(make_client, test_engine, "est1", "estimator")
    assert client.get("/auth/me").json()["actions"] == ["drawing.approve", "order_import.write"]
    batch = upload_ok(client, case_normal())
    assert confirm(client, batch["id"]).status_code == 200
    assert count(test_engine, "sales_orders") > 0


@pytest.mark.parametrize("role", ["viewer", "production", "logistics"])
def test_hub01_other_roles_cannot_upload_confirm_cancel(
    make_client: Callable[[], TestClient], test_engine: Engine, admin: TestClient, role: str
) -> None:
    """부정 테스트(HUB-01): 수주 올리기는 관리자와 견적 담당만. 읽기는 모든 역할."""
    batch = upload_ok(admin, case_normal())
    client = role_client(make_client, test_engine, f"{role}1", role)
    assert upload(client, case_no_order_sheet()).status_code == 403
    assert confirm(client, batch["id"]).status_code == 403
    cancel = client.post(f"/hub/order-imports/{batch['id']}/cancel", headers=CSRF)
    assert cancel.status_code == 403
    assert client.get("/hub/order-imports").status_code == 200
    assert client.get(f"/hub/order-imports/{batch['id']}/rows").status_code == 200
    assert count(test_engine, "order_import_batches") == 1
    assert count(test_engine, "sales_orders") == 0


def test_hub01_requires_login_and_csrf(client: TestClient, admin: TestClient) -> None:
    assert upload(client, case_normal()).status_code == 401
    assert client.get("/hub/order-imports").status_code == 401
    assert upload(admin, case_normal(), headers={}).status_code == 403


def test_hub01_audit_and_logs_have_no_file_content(
    admin: TestClient, test_engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    content = case_normal()
    batch = upload_ok(admin, content)
    confirm(admin, batch["id"])
    upload(admin, b"PK\x03\x04broken", file_name="broken.xlsx")
    first_order_no = str(normal_rows(1)[0][0])
    assert first_order_no not in audit_text(test_engine)
    assert first_order_no not in caplog.text
