"""시연 자료 다시 넣기 명령(simulator/demo_reset.py, field_today.py) 테스트 (ADM-04, PRC-01).

테스트 전용 회사(testplant)에 현장 화면 설정을 붙여 쓴다. 값은 모두 지어낸 것이다.
"""

import importlib
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.config import Settings, get_settings
from app.models import Base
from app.trace import TIME_ZONE
from simulator import demo_reset
from simulator.eto import last_cutoff
from simulator.flow_api import Api
from tests.flow_helpers import ClientCaller
from tests.helpers import execute
from tests.order_helpers import admin_client, count, override_settings, role_client
from tests.test_field_screens import use_profile
from tests.trace_helpers import scalar

MakeClient = Callable[[], TestClient]
COMPANY = "testplant"


def _settings(**changes: Any) -> Settings:
    return get_settings().model_copy(
        update={"company": COMPANY, "data_kind": "synthetic"} | changes
    )


@pytest.fixture
def plant(monkeypatch: pytest.MonkeyPatch, test_engine: Engine) -> Iterator[None]:
    """시나리오와 현장 화면이 있는 회사의 가상 자료 DB."""
    use_profile(monkeypatch)
    module = importlib.import_module(f"app.companies.{COMPANY}.eto_scenario")
    monkeypatch.setattr(module, "SCENARIO", replace(module.SCENARIO, late_open_orders=2))
    # 표식은 테스트마다 비워진다(conftest). 이 회사의 가상 자료 DB로 적어 둔다
    execute(
        test_engine,
        "INSERT INTO system_environment (id, company, data_kind) VALUES (1, :c, 'synthetic')",
        c=COMPANY,
    )
    with override_settings(company=COMPANY):
        yield


def _fill(client: TestClient, engine: Engine) -> tuple[list[str], list[str]]:
    now = datetime.now(UTC).astimezone(ZoneInfo(TIME_ZONE))
    demo_reset.clear(engine)
    made = demo_reset.fill(ClientCaller(client), engine, _settings(), now)
    return made, demo_reset.report(engine, _settings())


def test_adm04_every_table_is_either_cleared_or_kept() -> None:
    """ADM-04: 모든 표가 비울 것이나 남길 것 가운데 한 곳에만 있다. 계정과 기록은 남긴다."""
    assert set(Base.metadata.tables) == demo_reset.CLEARED | demo_reset.KEPT
    assert not demo_reset.CLEARED & demo_reset.KEPT
    assert {"users", "sessions", "audit_logs", "system_environment", "customers"} <= demo_reset.KEPT


def test_adm04_fill_twice_gives_the_same_data_and_keeps_accounts(
    make_client: MakeClient, test_engine: Engine, plant: None
) -> None:
    """ADM-04·PRC-01: 두 번 이어서 돌려도 자료의 수가 같고, 계정은 그대로다."""
    admin = admin_client(make_client, test_engine)
    role_client(make_client, test_engine, "prod1", "production")
    demo_reset.check(test_engine, _settings(), COMPANY)
    accounts = demo_reset.account_line(test_engine)
    audits = count(test_engine, "audit_logs")
    first = _fill(admin, test_engine)
    assert first == _fill(admin, test_engine)
    assert demo_reset.account_line(test_engine) == accounts and "계정 2개" in accounts
    assert count(test_engine, "audit_logs") > audits
    assert first[1][1] == "납기 지난 수주: 2건"
    home = {s["key"]: s for s in admin.get("/flow/home").json()["sections"]}
    assert home["overdue"]["total"] == 2
    # 현장 화면: 처음 열리는 공정에 작업 중·중지와 오늘 완료가 있고 대기도 있다
    today = admin.get("/field/today", params={"process_code": "005"}).json()
    assert len(today["in_progress"]) == 2 and len(today["done"]) == 1 and today["waiting"]
    states = {
        admin.get(f"/field/jobs/{card['job_id']}").json()["my_state"]
        for card in today["in_progress"]
    }
    assert states == {"work", "pause"}
    assert "오늘 완료 1건" in first[0][-1]
    # 앞날의 시각이 적힌 실적은 없다
    late = "SELECT count(*) FROM process_results WHERE started_at > now() OR ended_at > now()"
    assert scalar(test_engine, late) == 0


@pytest.mark.parametrize(
    ("now", "expected"), [("2026-11-02T08:59", "2026-11-01"), ("2026-11-02T09:00", "2026-11-02")]
)
def test_adm04_cutoff_is_never_in_the_future(now: str, expected: str) -> None:
    """ADM-04: 저녁이 되기 전에 넣으면 전날 저녁까지의 일만 만든다."""
    cutoff = last_cutoff(datetime.fromisoformat(now).replace(tzinfo=UTC))
    assert cutoff.isoformat() == f"{expected}T09:00:00+00:00"


@pytest.mark.parametrize(
    ("company", "changes", "words"),
    [
        ("다른곳", {}, "회사와 다릅니다"),
        ("", {}, "회사와 다릅니다"),
        (COMPANY, {"data_kind": "real"}, "실제 자료 환경"),
        ("testco", {"company": "testco"}, "표식이"),
    ],
)
def test_adm04_refuses_wrong_place(
    test_engine: Engine, plant: None, company: str, changes: dict[str, str], words: str
) -> None:
    """ADM-04 실패 경로: 회사 이름이 다르거나 실제 자료 환경이면 거부한다."""
    with pytest.raises(demo_reset.Refused, match=words):
        demo_reset.check(test_engine, _settings(**changes), company)


def test_adm04_refuses_when_a_table_is_not_decided(
    test_engine: Engine, plant: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADM-04 실패 경로: 비울지 남길지 정하지 않은 표가 있으면 거부한다."""
    monkeypatch.setattr(demo_reset, "KEPT", demo_reset.KEPT - {"customers"})
    with pytest.raises(demo_reset.Refused, match="정하지 않은 표"):
        demo_reset.check(test_engine, _settings(), COMPANY)


def test_adm04_command_changes_nothing_without_login(
    make_client: MakeClient,
    test_engine: Engine,
    plant: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """ADM-04 실패 경로: 로그인 값이 없으면 아무것도 비우지 않는다. 미리 보기는 세기만 한다."""
    _fill(admin_client(make_client, test_engine), test_engine)
    before = count(test_engine, "production_orders")
    monkeypatch.setattr(demo_reset, "get_settings", _settings)
    monkeypatch.setattr(demo_reset, "get_engine", lambda: test_engine)
    monkeypatch.delenv("E2E_PASSWORD", raising=False)
    assert demo_reset.main(["fill", "--company", COMPANY]) == 2
    assert demo_reset.main(["preview", "--company", COMPANY]) == 0
    assert demo_reset.main(["preview", "--company", "other"]) == 2
    assert f"작업지시 {before:,}" in capsys.readouterr().out
    assert count(test_engine, "production_orders") == before > 0


@pytest.mark.parametrize(
    ("url", "sent"),
    [("http://127.0.0.1:8000", True), ("http://mes.example", False), ("https://mes.example", True)],
)
def test_adm04_secure_cookie_goes_only_to_https_or_loopback(url: str, sent: bool) -> None:
    """ADM-04: HTTPS 전용 세션 쿠키는 같은 컨테이너 안의 주소가 아니면 http로 보내지 않는다."""
    import urllib.request
    from http.client import HTTPMessage

    class Reply:
        def info(self) -> HTTPMessage:
            message = HTTPMessage()
            message["Set-Cookie"] = "session=x; Path=/; Secure; HttpOnly"
            return message

    jar = next(
        handler.cookiejar
        for handler in Api(url).opener.handlers  # type: ignore[attr-defined]
        if isinstance(handler, urllib.request.HTTPCookieProcessor)
    )
    assert isinstance(jar, CookieJar)
    request = urllib.request.Request(url + "/a")  # noqa: S310 (보내지 않는다)
    jar.extract_cookies(Reply(), request)  # type: ignore[arg-type]
    again = urllib.request.Request(url + "/b")  # noqa: S310 (보내지 않는다)
    jar.add_cookie_header(again)
    assert again.has_header("Cookie") is sent


def test_adm04_script_asks_for_the_company_name() -> None:
    """ADM-04: 셸 스크립트는 회사 이름을 직접 입력받고, 실제 환경을 거부하고, 백업을 먼저 한다."""
    path = Path(__file__).resolve().parents[2] / "scripts" / "demo_reset.sh"
    if not path.exists():
        pytest.skip("백엔드 폴더만 있는 컨테이너에서는 스크립트가 보이지 않는다")
    body = path.read_text(encoding="utf-8")
    assert body.index("read -r -p") < body.index("pg_dump") < body.index("reset_py fill")
    assert '!= "synthetic"' in body and "volume" not in body
