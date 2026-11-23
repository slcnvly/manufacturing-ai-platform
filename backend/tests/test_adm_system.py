"""시스템 설정 API 테스트 (ADM-04). 데이터는 모두 synthetic(가상)이다."""

import tomllib
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app import business_settings
from app.adm_system import APP_VERSION, LIMITS
from app.business_settings import SPEC_BY_KEY, SPECS, InvalidSetting
from app.config import Settings, get_settings
from tests.helpers import CSRF, audit_rows, execute
from tests.order_helpers import admin_client, count, role_client
from tests.trace_helpers import make_order, scalar

MakeClient = Callable[[], TestClient]
URL = "/adm/system-settings"
SECRET_WORDS = ("password", "secret", "api_key", "database_url", "postgresql", "sk-")


def _item(body: dict[str, Any], key: str) -> dict[str, Any]:
    (found,) = [e for e in body["editable"] if e["key"] == key]
    return dict(found)


def test_adm04_shows_environment_limits_and_no_secrets(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """회사·데이터 종류·버전·한도를 보여 주고, 비밀값은 어디에도 없다 (ADM-04)."""
    client = admin_client(make_client, test_engine)
    response = client.get(URL)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data_kind"] == "synthetic" and body["company_name"]
    project = tomllib.loads(Path("pyproject.toml").read_text("utf-8"))["project"]
    assert body["app_version"] == APP_VERSION == project["version"]
    assert body["db_revision"] == scalar(test_engine, "SELECT version_num FROM alembic_version")
    assert len(body["limits"]) == len(LIMITS)
    settings = get_settings()
    shown = {(x["group"], x["name"]): x["value"] for x in body["limits"]}
    assert shown[("로그인", "유휴 만료")] == str(settings.session_idle_timeout_minutes)
    assert shown[("AI Agent", "사용")] in ("켜짐", "꺼짐")
    # 보여 주는 한도는 Settings의 필드이고, 비밀값 필드는 목록에 없다
    for _group, _name, field, _unit in LIMITS:
        assert field in Settings.model_fields
        assert Settings.model_fields[field].annotation is not SecretStr
        assert field not in ("database_url", "openai_api_key", "allowed_origins")
    lowered = response.text.lower()
    assert not any(word in lowered for word in SECRET_WORDS)
    assert settings.openai_api_key.get_secret_value() == "" or (
        settings.openai_api_key.get_secret_value() not in response.text
    )
    assert [e["key"] for e in body["editable"]] == [s.key for s in SPECS]
    for item in body["editable"]:
        assert item["overridden"] is False and item["value"] == item["default"]
        assert item["updated_at"] is None and item["updated_by"] is None


def test_adm04_change_applies_and_reset_restores_default(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """바꾼 값이 실제 화면 계산에 적용되고, 비우면 기본값으로 돌아간다. 감사 로그 (ADM-04)."""
    client = admin_client(make_client, test_engine)
    default_days = get_settings().delivery_soon_days
    # 납기가 10일 뒤인 미출하 건: 기본(7일)에서는 "가까운 납기"가 아니다
    today = scalar(test_engine, "SELECT (now() AT TIME ZONE 'Asia/Seoul')::date")
    make_order(test_engine, "VSO-T-0001", due_date=today + timedelta(days=default_days + 3))
    assert client.get("/dsh/shipping").json()["due_soon_count"] == 0

    changed = client.patch(
        f"{URL}/delivery_soon_days", json={"value": str(default_days + 5)}, headers=CSRF
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["value"] == str(default_days + 5) and changed.json()["overridden"] is True
    assert changed.json()["updated_by"] and changed.json()["default"] == str(default_days)
    shipping = client.get("/dsh/shipping").json()
    assert shipping["soon_days"] == default_days + 5 and shipping["due_soon_count"] == 1
    (log,) = audit_rows(test_engine, "system_setting.updated")
    assert log["target_id"] == "delivery_soon_days"
    assert log["before"] == {"value": str(default_days), "overridden": False}
    assert log["after"] == {"value": str(default_days + 5), "overridden": True}
    # 같은 값으로 다시 저장하면 기록을 더 남기지 않는다
    client.patch(f"{URL}/delivery_soon_days", json={"value": str(default_days + 5)}, headers=CSRF)
    assert len(audit_rows(test_engine, "system_setting.updated")) == 1

    reset = client.patch(f"{URL}/delivery_soon_days", json={"value": None}, headers=CSRF)
    assert reset.status_code == 200 and reset.json()["overridden"] is False
    assert reset.json()["value"] == str(default_days)
    assert client.get("/dsh/shipping").json()["due_soon_count"] == 0
    assert count(test_engine, "system_settings") == 0
    assert len(audit_rows(test_engine, "system_setting.updated")) == 2
    # 이미 기본값이면 되돌리기는 아무 일도 하지 않는다
    client.patch(f"{URL}/delivery_soon_days", json={"value": ""}, headers=CSRF)
    assert len(audit_rows(test_engine, "system_setting.updated")) == 2

    decimal = client.patch(f"{URL}/work_deviation_percent", json={"value": "12.5"}, headers=CSRF)
    assert decimal.status_code == 200 and Decimal(decimal.json()["value"]) == Decimal("12.5")
    with Session(test_engine) as db:
        assert business_settings.decimal_value(
            db, get_settings(), "work_deviation_percent"
        ) == Decimal("12.5")
        assert business_settings.int_value(db, get_settings(), "qte_quote_valid_days") == (
            get_settings().qte_quote_valid_days
        )


@pytest.mark.parametrize(
    ("key", "value", "status_code"),
    [
        ("delivery_soon_days", "-1", 422),
        ("delivery_soon_days", "366", 422),
        ("delivery_soon_days", "3.5", 422),  # 정수만
        ("delivery_soon_days", "일주일", 422),
        ("qte_quote_valid_days", "0", 422),
        ("work_deviation_percent", "0", 422),
        ("work_deviation_percent", "NaN", 422),
        ("openai_api_key", "x", 404),  # 목록에 없는 설정(비밀값 포함)은 바꿀 수 없다
        ("database_url", "x", 404),
        ("material_lot_prefix", "ZZ", 404),
    ],
)
def test_adm04_rejects_invalid_values_and_unknown_keys(
    make_client: MakeClient, test_engine: Engine, key: str, value: str, status_code: int
) -> None:
    """범위 밖·형식 오류·목록에 없는 키는 거부하고 아무것도 저장하지 않는다 (ADM-04)."""
    client = admin_client(make_client, test_engine)
    response = client.patch(f"{URL}/{key}", json={"value": value}, headers=CSRF)
    assert response.status_code == status_code, response.text
    assert count(test_engine, "system_settings") == 0
    assert audit_rows(test_engine, "system_setting.updated") == []


def test_adm04_broken_stored_value_falls_back_to_default(test_engine: Engine) -> None:
    """저장된 값이 범위 밖이면(직접 고쳐진 경우) 기본값을 쓴다. 0으로 계산하지 않는다 (ADM-04)."""
    execute(
        test_engine, "INSERT INTO system_settings (key, value) VALUES ('delivery_soon_days', '999')"
    )
    with Session(test_engine) as db:
        assert business_settings.int_value(db, get_settings(), "delivery_soon_days") == (
            get_settings().delivery_soon_days
        )
    with pytest.raises(InvalidSetting):
        business_settings.parse(SPEC_BY_KEY["delivery_soon_days"], "999")


def test_adm04_quote_validity_uses_changed_value(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """견적 유효 기간을 바꾸면 새로 만드는 견적서의 유효기한에 적용된다 (ADM-04, QTE-03)."""
    from tests.test_quote_flow import generate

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


def test_adm04_permissions(make_client: MakeClient, test_engine: Engine) -> None:
    """관리자만 보고 바꾼다. 로그인·CSRF 필요 (ADM-04)."""
    assert make_client().get(URL).status_code == 401
    admin = admin_client(make_client, test_engine)
    assert admin.patch(f"{URL}/delivery_soon_days", json={"value": "9"}).status_code == 403
    for login, role in (("viewer1", "viewer"), ("prod1", "production"), ("logi1", "logistics")):
        client = role_client(make_client, test_engine, login, role)
        assert client.get(URL).status_code == 403, role
        assert (
            client.patch(f"{URL}/delivery_soon_days", json={"value": "9"}, headers=CSRF).status_code
            == 403
        )
    assert count(test_engine, "system_settings") == 0
