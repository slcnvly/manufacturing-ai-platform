"""kg 단가표 엑셀 올리기 테스트 (QTE-03). 값은 모두 가상 값이다.

- 정상 경로: 미리보기는 저장하지 않고 줄마다 값·오류를 돌려준다. 오류가 없으면 확정이
  모든 줄을 넣는다(일반 단가와 거래처 단가). 감사 로그에는 줄 수만 남는다.
- 실패 경로: 오류가 한 줄이라도 있으면 확정이 아무것도 넣지 않는다(409), 머리글이 다르면 400,
  xlsx가 아니면 400, 금액 권한 없는 역할 403, 다른 구조의 회사 404, 로그인 안 함 401.
"""

import io
from collections.abc import Callable, Iterator
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import Engine

from app.qte_rate_import_api import HEADERS
from tests.companies.onetouch.test_qte_site_api import _company, _customers, _post, _spec
from tests.helpers import CSRF, audit_holds_number, audit_rows
from tests.order_helpers import admin_client, override_settings, role_client

MakeClient = Callable[[], TestClient]
PATH = "/qte/weight-rates/import"


@pytest.fixture
def site_company() -> Iterator[None]:
    with override_settings(company=_company(True)):
        yield


def _book(rows: list[tuple[Any, ...]], headers: tuple[str, ...] = HEADERS) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.append(list(headers))
    for row in rows:
        sheet.append(list(row))
    stream = io.BytesIO()
    workbook.save(stream)
    return stream.getvalue()


def _send(client: TestClient, content: bytes, mode: str, name: str = "가상_단가표.xlsx") -> Any:
    return client.post(
        PATH,
        files={"file": (name, content, "application/octet-stream")},
        data={"mode": mode},
        headers=CSRF,
    )


def _good(first: str) -> list[tuple[Any, ...]]:
    return [
        ("가상C-얇음", None, date(2026, 1, 1), None, 1000, 300, None),
        ("가상C-얇음", first, "2026-03-01", date(2026, 6, 30), 950, 300, -50),
        ("가상C-두꺼움", None, date(2026, 1, 1), None, 1100.5, 300, 0),
    ]


def _specs(client: TestClient) -> None:
    _post(client, "/qte/member-specs", _spec("가상C-두꺼움", "2.5", "4.5"))
    _post(client, "/qte/member-specs", _spec("가상C-얇음", "2.0", "4.0"))


def test_qte03_rate_import_preview_then_confirm(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03: 미리보기는 저장하지 않고, 확정은 오류가 없을 때 모든 줄을 넣는다."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _specs(client)
    content = _book(_good(first))
    preview = _send(client, content, "preview")
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert (body["row_count"], body["error_row_count"], body["saved_count"]) == (3, 0, 0)
    assert body["rows"][1]["values"]["거래처 코드"] == first
    assert body["rows"][1]["values"]["적용 종료일"] == "2026-06-30"
    assert client.get("/qte/weight-rates").json()["items"] == []
    done = _send(client, content, "confirm")
    assert done.status_code == 200 and done.json()["saved_count"] == 3
    rates = client.get("/qte/weight-rates").json()["items"]
    assert len(rates) == 3
    negotiated = next(r for r in rates if r["customer_code"] == first)
    assert (negotiated["material_cost_per_kg"], negotiated["adjustment_per_kg"]) == ("950", "-50")
    assert [r["after"] for r in audit_rows(test_engine, "weight_rate.imported")] == [
        {"row_count": 3}
    ]
    assert not audit_holds_number(test_engine, "1100.5")
    # 같은 파일을 다시 올리면 모두 "이미 있음"이고 확정은 거부된다
    again = _send(client, content, "preview").json()
    assert again["error_row_count"] == 3
    assert "이미 있습니다" in again["rows"][0]["errors"][0]
    assert _send(client, content, "confirm").status_code == 409
    assert len(client.get("/qte/weight-rates").json()["items"]) == 3


def test_qte03_rate_import_reports_row_errors_and_saves_nothing(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03 실패 경로: 줄마다 오류를 알리고, 한 줄이라도 틀리면 아무것도 넣지 않는다."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _specs(client)
    rows = [
        *_good(first)[:1],
        ("없는규격", None, date(2026, 1, 1), None, 1000, 300, None),
        ("가상C-얇음", "없는거래처", date(2026, 2, 1), None, 1000, 300, None),
        ("가상C-얇음", None, "2026/02/01", None, "천원", 300, None),
        ("가상C-얇음", None, date(2026, 5, 1), date(2026, 4, 1), 1000, 300, None),
        ("가상C-얇음", None, date(2026, 1, 1), None, 1000, 300, None),
        (None, None, date(2026, 1, 1), None, None, 300, None),
        ("가상C-얇음", None, date(2026, 7, 1), None, -1, 300, None),
    ]
    body = _send(client, _book(rows), "preview").json()
    assert (body["row_count"], body["error_row_count"]) == (8, 7)
    errors = [" / ".join(r["errors"]) for r in body["rows"]]
    assert errors[0] == ""
    assert "등록되지 않은 규격" in errors[1] and "등록되지 않은 거래처" in errors[2]
    assert "적용 시작일" in errors[3] and "kg당 자재원가" in errors[3]
    assert "종료일이 시작일보다" in errors[4]
    assert "파일에 두 번" in errors[5]
    assert "규격 코드: 필수" in errors[6] and "kg당 자재원가: 필수" in errors[6]
    assert errors[7] != ""
    assert [r["row_no"] for r in body["rows"]] == list(range(2, 10))
    assert _send(client, _book(rows), "confirm").status_code == 409
    assert client.get("/qte/weight-rates").json()["items"] == []
    assert audit_rows(test_engine, "weight_rate.imported") == []


def test_qte03_rate_import_rejects_wrong_files_and_roles(
    make_client: MakeClient, test_engine: Engine, site_company: None
) -> None:
    """QTE-03 실패 경로: 양식이 아닌 파일, 권한 없는 역할, 로그인 안 함."""
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    _specs(client)
    good = _book(_good(first))
    wrong_header = _book(_good(first), ("규격", *HEADERS[1:]))
    assert _send(client, wrong_header, "preview").status_code == 400
    assert _send(client, b"not excel", "preview").status_code == 400
    assert _send(client, good, "preview", "단가표.xls").status_code == 400
    assert _send(client, _book([]), "preview").status_code == 400
    assert _send(client, good, "save").status_code == 422
    viewer = role_client(make_client, test_engine, "rate.viewer", "viewer")
    assert _send(viewer, good, "confirm").status_code == 403
    assert make_client().post(PATH, headers=CSRF).status_code == 401
    assert client.get("/qte/weight-rates").json()["items"] == []


def test_qte03_rate_import_is_404_for_company_with_another_structure(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-03 실패 경로: 이 구조를 쓰지 않는 회사에는 단가표 올리기 주소가 없다."""
    client = admin_client(make_client, test_engine)
    with override_settings(company=_company(False)):
        assert _send(client, _book([]), "preview").status_code == 404
