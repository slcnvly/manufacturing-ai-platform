"""모델 어댑터·네트워크 차단·숫자 대조 단위 테스트 (AGT-01). 외부 네트워크를 쓰지 않는다."""

import os
import socket
from typing import Any

import httpx2
import openai
import pytest

from app.agent_model import ModelCallError, ModelRequest, OpenAIModelClient, classify_openai_error
from app.agent_numbers import Evidence, normalize_number, unverified_numbers
from app.agent_runner import availability
from app.config import get_settings
from tests import network_guard

REQUEST = ModelRequest(
    model="gpt-test",
    instructions="테스트",
    input_items=[{"role": "user", "content": "가상 질문"}],
    tools=[],
    max_output_tokens=16,
    reasoning_effort="low",
)


# ---------------------------------------------------------------- 실제 키·네트워크 차단


def test_agt01_tests_never_see_real_openai_key() -> None:
    """compose가 backend 컨테이너에 넘긴 실제 키를 테스트가 읽지 않는다."""
    assert not any(name.startswith("OPENAI_") for name in os.environ)
    settings = get_settings()
    assert settings.openai_api_key.get_secret_value() == ""
    assert settings.agent_enabled is False
    assert availability(settings) == "disabled"


def test_agt01_socket_connect_is_blocked() -> None:
    before = len(network_guard.blocked_attempts)
    with pytest.raises(network_guard.NetworkBlockedError):
        socket.create_connection(("api.openai.com", 443), timeout=1)
    with (
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
        pytest.raises(network_guard.NetworkBlockedError),
    ):
        sock.connect(("192.0.2.1", 443))
    assert len(network_guard.blocked_attempts) >= before + 2


def test_agt01_loopback_switch_is_off_outside_iot_tests() -> None:
    """이 컴퓨터 안 연결 허용은 기본이 꺼짐이고 수집 테스트 파일에서만 켠다 (AGT-01, KD-IOT-01)."""
    from pathlib import Path

    assert network_guard._loopback_allowed is False
    before = len(network_guard.blocked_attempts)
    with socket.socket() as sock, pytest.raises(network_guard.NetworkBlockedError):
        sock.connect(("127.0.0.1", 9))
    assert len(network_guard.blocked_attempts) == before + 1

    tests_dir = Path(__file__).parent
    users = sorted(
        path.name
        for path in tests_dir.rglob("*.py")
        if "allow_loopback(" in path.read_text(encoding="utf-8")
        and path.name not in {"network_guard.py", Path(__file__).name}
    )
    assert users == ["test_iot_pipeline.py"]


def test_agt01_real_openai_adapter_cannot_reach_network() -> None:
    """실제 OpenAI 어댑터로 호출을 시도하면 소켓 차단에 막혀 네트워크 오류로 실패한다."""
    before = len(network_guard.blocked_attempts)
    client = OpenAIModelClient("sk-test-not-a-real-key")
    with pytest.raises(ModelCallError) as exc_info:
        client.create(REQUEST, timeout=2)
    assert exc_info.value.kind == "network"
    assert len(network_guard.blocked_attempts) > before
    # 키가 예외 문자열에 들어가지 않는다
    assert "sk-test-not-a-real-key" not in str(exc_info.value)
    assert exc_info.value.__cause__ is None


# ---------------------------------------------------------------- SDK 오류 분류


def _response(status: int) -> httpx2.Response:
    return httpx2.Response(status, request=httpx2.Request("POST", "https://example.invalid/v1"))


@pytest.mark.parametrize(
    ("exc", "kind", "retryable"),
    [
        (
            openai.RateLimitError(
                "x", response=_response(429), body={"type": "rate_limit_error", "code": None}
            ),
            "rate_limited",
            True,
        ),
        (
            openai.RateLimitError(
                "x", response=_response(429), body={"type": "insufficient_quota", "code": None}
            ),
            "quota_exhausted",
            False,
        ),
        (
            openai.RateLimitError(
                "x",
                response=_response(429),
                body={"type": "rate_limit_error", "code": "credit_balance_exhausted"},
            ),
            "quota_exhausted",
            False,
        ),
        (openai.InternalServerError("x", response=_response(500), body=None), "http_500", True),
        (openai.InternalServerError("x", response=_response(502), body=None), "http_502", True),
        (openai.InternalServerError("x", response=_response(503), body=None), "http_503", True),
        (openai.InternalServerError("x", response=_response(504), body=None), "http_504", False),
        (openai.AuthenticationError("x", response=_response(401), body=None), "http_401", False),
        (openai.BadRequestError("x", response=_response(400), body=None), "http_400", False),
        (
            openai.APIConnectionError(request=httpx2.Request("POST", "https://example.invalid")),
            "network",
            True,
        ),
        (
            openai.APITimeoutError(request=httpx2.Request("POST", "https://example.invalid")),
            "timeout",
            False,
        ),
    ],
)
def test_agt01_classify_openai_errors(exc: Exception, kind: str, retryable: bool) -> None:
    """재시도: 500·502·503, 네트워크 오류, 429 rate limit만. quota 소진은 재시도하지 않는다."""
    result = classify_openai_error(exc)
    assert (result.kind, result.retryable) == (kind, retryable)


# ---------------------------------------------------------------- 숫자 대조


@pytest.mark.parametrize(
    ("token", "normalized"),
    [("1,234", "1234"), ("1200.50", "1200.5"), ("0071", "71"), ("12.000", "12"), ("0.10", "0.1")],
)
def test_agt01_normalize_number(token: str, normalized: str) -> None:
    assert normalize_number(token) == normalized


def _evidence(output: dict[str, Any], question: str = "") -> Evidence:
    evidence = Evidence()
    evidence.add_text(question)
    evidence.add_tool_output(output)
    return evidence


TOOL_OUTPUT: dict[str, Any] = {
    "count": 3,
    "filters": {"customer_code": "0071", "order_date_from": "2026-11-01", "batch_id": 12},
    "rows": [
        {
            "sales_order_id": 57,
            "order_no": "SO-2610-00041",
            "line_no": 2,
            "order_date": "2026-11-03",
            "customer_code": "0071",
            "quantity": "1200.50",
            "batch_id": 12,
        }
    ],
}


def test_agt01_unverified_numbers_value_fields() -> None:
    """건수·수량·날짜 같은 값 필드와 질문 원문의 숫자는 근거로 인정한다."""
    evidence = _evidence(TOOL_OUTPUT, question="11월 수주는?")
    assert evidence.values >= {"3", "1200.5", "2026", "11", "1"}
    assert unverified_numbers("2026년 11월 3건, 1,200.5 KG입니다.", evidence) == []
    assert unverified_numbers("총 4건, 1,201 KG, 다시 4건", evidence) == ["4", "1201"]
    assert unverified_numbers("데이터가 없습니다.", Evidence()) == []


def test_agt01_identifier_fields_are_not_evidence() -> None:
    """틀린 숫자가 근거 ID(수주 라인 ID·배치 ID·행 번호)와 같아도 근거 없는 숫자로 잡는다."""
    evidence = _evidence(TOOL_OUTPUT)
    assert {"57", "12", "2"} <= evidence.identifiers
    assert "57" not in evidence.values
    assert unverified_numbers("수주는 57건입니다.", evidence) == ["57"]
    assert unverified_numbers("배치 12에서 왔습니다.", evidence) == ["12"]
    # 식별자는 "#번호" 형식으로 언급할 때만 대조에서 뺀다(결과에 있는 식별자일 때만)
    assert unverified_numbers("3건, 배치 #12, 라인 #57입니다.", evidence) == []
    assert unverified_numbers("배치 #99입니다.", evidence) == ["99"]


def test_agt01_code_strings_are_not_evidence_for_values() -> None:
    """코드 안의 숫자("0071", "SO-2610-00041")는 다른 값의 근거가 되지 않는다."""
    evidence = _evidence(TOOL_OUTPUT)
    assert "71" not in evidence.values
    # 코드 문자열을 그대로 쓰면 대조에서 빠진다
    assert unverified_numbers("거래처 0071, 수주 SO-2610-00041은 3건입니다.", evidence) == []
    # 견적번호도 코드다. 그대로 쓰면 빠지고, 금액처럼 말하면 잡는다(QTE-03)
    estimates = _evidence({"count": 1, "rows": [{"estimate_no": "ES-261226-003"}]})
    assert unverified_numbers("최근 견적은 ES-261226-003입니다.", estimates) == []
    assert unverified_numbers("총액은 261,226원입니다.", estimates) == ["261226"]
    # 코드의 숫자를 건수로 말하면 잡는다
    assert unverified_numbers("거래처 0071 수주는 71건입니다.", evidence) == ["71"]
    assert unverified_numbers("수주는 2610건입니다.", evidence) == ["2610"]


def test_agt01_month_keys_and_times_are_values() -> None:
    evidence = _evidence(
        {
            "groups": [{"key": "2026-10", "label": "2026-10", "change_from_previous": []}],
            "rows": [{"uploaded_at": "2026-11-10 09:12", "error_rows": 3}],
        }
    )
    assert unverified_numbers("2026년 10월, 11-10 09:12 업로드, 오류 3행", evidence) == []
