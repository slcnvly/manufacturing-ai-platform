"""실제 자료 환경의 규칙(이 회사): 금액을 보는 역할, 납기 비율 숨기기, Agent가 읽는 것, 납기 양식.

(ADM-02, ADM-04, AGT-01, HUB-01) 값과 이름은 모두 지은 것이다.
"""

import pytest

from app.agent_tools import TOOL_NAMES
from app.company import load_profile
from app.config import get_settings
from app.order_delivery import headers
from app.permissions import can_view_prices

CODE = "onetouch"


def test_adm02_only_owner_and_estimator_see_prices(monkeypatch: pytest.MonkeyPatch) -> None:
    """ADM-02: 단가와 원가는 관리자(대표)와 견적 담당만 본다. 생산·현장·조회 역할은 못 본다."""
    settings = get_settings().model_copy(update={"company": CODE})
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    assert can_view_prices("admin") and can_view_prices("estimator")
    for role in ("production", "logistics", "viewer"):
        assert not can_view_prices(role), role


def test_agt01_real_data_agent_reads_only_delivery_and_shipping() -> None:
    """AGT-01: 실제 자료에서는 납기·출하 도구만 쓴다(보내는 내용은 test_dsh_charts.py가 본다)."""
    allowed = load_profile(CODE).agent_real_tools
    assert allowed is not None
    assert sorted(allowed) == ["get_lead_time_kpis", "get_shipping_status", "list_delivery_risks"]
    assert allowed <= set(TOOL_NAMES)


def test_adm04_delivery_rate_starts_hidden_on_real_data() -> None:
    """ADM-04: 납기 지킨 비율은 실제 자료에서 숨긴 채로 시작하고, 추천 질문에도 없다."""
    profile = load_profile(CODE)
    assert profile.hide_real_delivery_rate
    for example in profile.agent_examples:
        if "비율" in example.question or "준수율" in example.question:
            assert example.delivery_rate, example.question


def test_hub01_delivery_form_headers() -> None:
    """HUB-01: 받은 납기·출하일 엑셀의 머리글과 같다."""
    form = load_profile(CODE).delivery_form
    assert form is not None
    expected = ("수주번호", "거래처", "현장", "처음 잡은 납기", "실제 출하일", "중량(kg)")
    assert headers(form) == expected
    assert form.ignored == ("차이(일)",)
