"""견적 작성·도면 처리 테스트가 함께 쓰는 도우미(회사 폴더가 없어도 쓸 수 있는 것만 둔다)."""

from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.cad_processing import process_job
from app.cad_worker import claim_next_job
from app.config import Settings, get_settings
from simulator.flow_api import FlowError
from tests.helpers import CSRF
from tests.test_estimate import _cell, _edit

D = Decimal


def post(client: TestClient, path: str, body: dict[str, Any], expected: int = 201) -> Any:
    response = client.post(path, json=body, headers=CSRF)
    assert response.status_code == expected, response.text
    return response.json()


def run_worker(engine: Engine, settings: Settings | None = None) -> int:
    """대기 작업을 모두 처리한다(worker 한 바퀴씩). 처리한 작업 수."""
    settings = settings or get_settings()
    done = 0
    while (job_id := claim_next_job(engine, "test-worker")) is not None:
        process_job(engine, settings, job_id)
        done += 1
    return done


class ClientCaller:
    """simulator.flow_api.Caller를 TestClient로 구현한 것."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        files: dict[str, tuple[str, bytes, str]] | None = None,
        fields: dict[str, str] | None = None,
        allow: tuple[int, ...] = (),
    ) -> tuple[int, Any]:
        response = self.client.request(
            method,
            path,
            json=body if files is None else None,
            files=files,
            data=fields,
            headers=CSRF,
        )
        if response.status_code >= 400:
            if response.status_code in allow:
                return response.status_code, None
            raise FlowError(f"{method} {path} 가 {response.status_code}로 실패했습니다.")
        return response.status_code, response.json() if response.content else None


def make_estimate(
    client: TestClient, source_type: str, source_id: int, **more: Any
) -> dict[str, Any]:
    body = {"source_type": source_type, "source_id": source_id, "again": True, **more}
    made: dict[str, Any] = post(client, "/qte/estimates", body)
    return made


def lines_of(estimate: dict[str, Any], section: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = next(
        s["lines"] for s in estimate["sections"] if s["key"] == section
    )
    return found


def summary_of(estimate: dict[str, Any]) -> dict[str, Decimal]:
    return {row["key"]: D(row["amount"]) for row in estimate["summary"]}


def finish_estimate(
    client: TestClient, estimate: dict[str, Any], values: dict[tuple[str, str], str]
) -> Any:
    """없음 칸에 값을 넣고(없는 것은 0이 맞음), 추정을 한꺼번에 확인한 뒤 확정한다."""
    url = f"/qte/estimates/{estimate['id']}"
    for (line_key, name), value in values.items():
        assert (
            _edit(client, estimate, _cell(estimate, line_key, name), value=value).status_code == 200
        )
    for item in client.get(url).json()["checklist"]:
        if item["state"] == "missing":
            zero = client.post(f"{url}/values/{item['value_id']}/zero-ok", headers=CSRF)
            assert zero.status_code == 200, zero.text
    assert client.post(f"{url}/accept-estimated", headers=CSRF).status_code == 200
    # 확정에 필요한 머리 칸(받는 곳, 유효기간)이 비어 있으면 채운다
    head = {h["key"]: "가상 값" for h in client.get(url).json()["head_missing"]}
    if head:
        assert client.patch(url, json=head, headers=CSRF).status_code == 200
    return client.post(f"{url}/confirm", headers=CSRF)
