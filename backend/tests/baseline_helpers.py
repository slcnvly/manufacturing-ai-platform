"""기초데이터 양식 업로드 테스트 도우미 (HUB-01, KD-1). 데이터는 모두 synthetic(가상)이다."""

from typing import Any

from fastapi.testclient import TestClient
from httpx2 import Response

from app.baseline_form import SHEET_ORDER
from tests.helpers import CSRF
from tests.order_helpers import XLSX_MIME


def upload(
    client: TestClient,
    content: bytes,
    *,
    file_name: str = "baseline.xlsx",
    data_source: str = "synthetic",
) -> Response:
    response: Response = client.post(
        "/hub/baseline-imports",
        files={"file": (file_name, content, XLSX_MIME)},
        data={"data_source": data_source},
        headers=CSRF,
    )
    return response


def upload_ok(client: TestClient, content: bytes, **kwargs: Any) -> dict[str, Any]:
    response = upload(client, content, **kwargs)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def sheets(batch: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {s["sheet_name"]: s for s in batch["sheets"]}


def confirm(
    client: TestClient,
    batch_id: int,
    sheet_names: list[str] | None = None,
    *,
    exclude: bool = False,
) -> Response:
    response: Response = client.post(
        f"/hub/baseline-imports/{batch_id}/confirm",
        json={"sheets": sheet_names or list(SHEET_ORDER), "exclude_error_rows": exclude},
        headers=CSRF,
    )
    return response


def confirm_all(client: TestClient, batch: dict[str, Any], **kwargs: Any) -> Response:
    return confirm(client, batch["id"], [s["sheet_name"] for s in batch["sheets"]], **kwargs)


def rows(
    client: TestClient, batch_id: int, sheet: str, row_filter: str = "all"
) -> list[dict[str, Any]]:
    response = client.get(
        f"/hub/baseline-imports/{batch_id}/rows",
        params={"sheet": sheet, "filter": row_filter, "page_size": 200},
    )
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


def issues(row: dict[str, Any], kind: str = "errors") -> list[tuple[str | None, str]]:
    return [(i["field"], i["message"]) for i in row[kind]]
