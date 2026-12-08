"""시스템 설정이 견적서에 적용되는지 (ADM-04, QTE-03). 가상 도면·견적 흐름으로 본다."""

from collections.abc import Callable
from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.companies.kyungdong.test_quote_flow import generate
from tests.helpers import CSRF
from tests.order_helpers import admin_client
from tests.trace_helpers import scalar

MakeClient = Callable[[], TestClient]
URL = "/adm/system-settings"


def test_adm04_quote_validity_uses_changed_value(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """견적 유효 기간을 바꾸면 새로 만드는 견적서의 유효기한에 적용된다 (ADM-04, QTE-03)."""
    client = admin_client(make_client, test_engine)
    assert (
        client.patch(f"{URL}/qte_quote_valid_days", json={"value": "45"}, headers=CSRF).status_code
        == 200
    )
    generate(client, test_engine, 1)
    valid_until, created = scalar(
        test_engine,
        "SELECT valid_until::text || '|' || (created_at AT TIME ZONE 'Asia/Seoul')::date::text"
        " FROM quote_documents",
    ).split("|")
    assert date.fromisoformat(valid_until) - date.fromisoformat(created) == timedelta(days=45)
