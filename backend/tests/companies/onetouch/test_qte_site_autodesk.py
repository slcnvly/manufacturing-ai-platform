"""현장 도면을 두 방식으로 읽어 견주기 테스트 (QTE-01, QTE-02). 도면과 값은 모두 지어낸 것이다.

Autodesk에는 접속하지 않는다. 흉내 응답이 돌려준 DXF를 실제 추출 프로그램과 부재 규칙이 읽는다.

- 정상 경로: 같은 내용의 DXF면 두 방식의 부재 줄이 똑같고, 최종 견적서와 견준 점수도 같다.
  Autodesk 쪽 DXF에서 부재가 빠지면 그만큼만 점수가 낮다.
- 실패 경로: 실제 자료 환경에서는 키가 있어도 부르지 않는다.
"""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app import cad_autodesk
from app.models import CadExtraction, CadJob
from tests import test_cad_autodesk as aps
from tests.companies.onetouch.test_qte_site_api import _customers, _post
from tests.companies.onetouch.test_qte_site_drawing import CODE, _add, rules, site_cad
from tests.companies.onetouch.test_qte_site_quote_api import _site
from tests.helpers import CSRF
from tests.order_helpers import admin_client, override_settings

MakeClient = Callable[[], TestClient]
KEYS = {
    "company": CODE,
    "aps_enabled": True,
    "aps_client_id": "Test-Client",
    "aps_client_secret": aps.aps_settings().aps_client_secret,
}


@pytest.fixture
def connected() -> Iterator[None]:
    with override_settings(**KEYS):
        yield


def _read_now(engine: Engine, file_id: int, doc: Any) -> None:
    """지금 방식의 처리가 끝난 것으로 둔다(테스트 컨테이너에는 DWG 변환기가 없다)."""
    with Session(engine) as db:
        job = db.query(CadJob).filter(CadJob.file_id == file_id).one()
        job.status = "succeeded"
        db.add(
            CadExtraction(
                file_id=file_id,
                entity_counts={},
                text_count=0,
                dimension_count=0,
                layer_count=0,
                warnings=[],
                member_lines=rules.member_lines(doc),
                member_rule_version=rules.MEMBER_RULE_VERSION,
            )
        )
        db.commit()


def _final_quote(client: TestClient, site_id: int) -> None:
    """도면의 부재 줄 그대로 확정한 목록으로 최종 견적을 만든다."""
    made = client.post(f"/qte/sites/{site_id}/member-lists/draft", headers=CSRF)
    assert made.status_code == 201, made.text
    list_id = made.json()["id"]
    done = client.post(f"/qte/member-lists/{list_id}/confirm", headers=CSRF)
    assert done.status_code == 200, done.text
    body = {"quote_date": "2026-04-07", "member_list_id": list_id}
    quote = _post(client, f"/qte/sites/{site_id}/quotes", body)
    final = client.post(f"/qte/site-quotes/{quote['id']}/final", headers=CSRF)
    assert final.status_code == 200, final.text


@pytest.mark.parametrize("missing", [0, 2])
def test_qte02_both_methods_use_same_rules_and_same_answers(
    make_client: MakeClient,
    test_engine: Engine,
    connected: None,
    monkeypatch: pytest.MonkeyPatch,
    missing: int,
) -> None:
    """QTE-02: 도면 읽기만 다르고 부재 규칙과 정답이 같다. 빠진 부재만큼만 점수가 다르다."""
    members = site_cad.DEMO_MEMBERS
    client = admin_client(make_client, test_engine)
    first, _ = _customers(client, test_engine)
    site = _site(client, first)
    drawing = _add(client, site["id"], aps.CONTENT, "A동_부재표.dwg")
    _read_now(test_engine, drawing["cad_file_id"], site_cad.table_document())
    _final_quote(client, site["id"])
    path = f"/qte/sites/{site['id']}/autodesk"
    assert client.get(path).json()["state"] == "not_read"

    asked = client.post(path, headers=CSRF)
    assert asked.status_code == 202, asked.text
    seen = site_cad.table_dxf_bytes(members[: len(members) - missing])
    monkeypatch.setattr(aps, "result_dxf", lambda: seen)
    fake = aps.FakeAps()
    assert aps.run_next(test_engine, fake, company=CODE) is True
    # 올린 도면과 결과는 지웠고, 파일 이름은 보내지 않았다
    assert fake.objects == {} and "부재표" not in str([fake.calls, fake.bodies])

    body = client.get(path).json()
    assert body["state"] == "ready", body
    assert body["quote_lines"] == body["current"]["matched"] == len(members)
    assert body["autodesk"]["matched"] == len(members) - missing
    for row in body["rows"]:
        if row["autodesk"] is not None:
            assert row["autodesk"] == row["current"]
    assert sum(r["autodesk"] is None for r in body["rows"]) == missing
    summary = client.get("/qte/site-autodesk/summary").json()
    assert summary["all"]["autodesk"]["matched"] == len(members) - missing


def test_qte01_real_drawings_are_not_sent_before_permission(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """QTE-01 실패 경로: 실제 자료 환경은 키가 있어도 막혀 있고, 아무것도 부르지 않는다."""
    settings = aps.aps_settings(company=CODE, data_kind="real")
    assert cad_autodesk.availability(settings) == "real_not_approved"
    fake = aps.FakeAps()
    assert aps.run_next(test_engine, fake, company=CODE, data_kind="real") is False
    assert fake.calls == []
