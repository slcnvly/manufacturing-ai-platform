"""모델 어댑터·네트워크 차단·숫자 대조 단위 테스트 (AGT-01). 외부 네트워크를 쓰지 않는다."""

import os
import socket

import httpx2
import openai
import pytest

from app.agent_model import ModelCallError, ModelRequest, OpenAIModelClient, classify_openai_error
from app.agent_numbers import normalize_number, numbers_in, unverified_numbers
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


def test_agt01_unverified_numbers() -> None:
    evidence = [
        '{"count":3,"rows":[{"quantity":"1200.50","order_date":"2026-11-03"}]}',
        "0071 질문",
    ]
    assert numbers_in(evidence[0]) >= {"3", "1200.5", "2026", "11"}
    assert unverified_numbers("2026년 11월 3건, 1,200.5 KG (거래처 0071)", evidence) == []
    assert unverified_numbers("총 4건, 1,201 KG, 다시 4건", evidence) == ["4", "1201"]
    assert unverified_numbers("데이터가 없습니다.", []) == []
