"""AI Agent 모델 호출 인터페이스와 OpenAI 어댑터 (AGT-01).

모델 호출은 ModelClient 하나로 분리한다. 실제 호출은 OpenAIModelClient, 테스트는 가짜 클라이언트
(tests/agent_fakes.py, 테스트 전용)를 주입한다.

- OpenAI Responses API, store=false. 이전 응답 저장에 기대지 않고
  매 요청에 필요한 항목을 직접 보낸다.
- SDK 자동 재시도는 끈다(max_retries=0). 재시도는 app/agent_runner.py가 1회만 한다.
- 예외 메시지 원문(키 일부가 마스킹되어 들어갈 수 있음)은 쓰지 않고 오류 종류 코드만 남긴다.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import openai

# 과금·한도 소진 429. 재시도해도 복구되지 않는다(OpenAI error-codes 문서).
QUOTA_ERROR_CODES = frozenset(
    {
        "insufficient_quota",
        "credit_balance_exhausted",
        "organization_spend_limit_exceeded",
        "project_spend_limit_exceeded",
        "organization_usage_limit_exceeded",
        "project_usage_limit_exceeded",
    }
)
# 1회 재시도하는 서버 오류(사용자 승인 2026-11-10)
RETRYABLE_HTTP_STATUSES = frozenset({500, 502, 503})


@dataclass(frozen=True)
class ModelRequest:
    model: str
    instructions: str
    # 질문 + 지금까지의 output 항목 + function_call_output (OpenAI input 항목 형식의 dict)
    input_items: Sequence[dict[str, Any]]
    tools: Sequence[dict[str, Any]]
    max_output_tokens: int
    reasoning_effort: str


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int


@dataclass(frozen=True)
class FunctionCall:
    call_id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class ModelResult:
    # completed / incomplete / failed 등 응답 status
    status: str
    # output 항목 원본(다음 요청에 순서·필드 그대로 되돌려 보낸다)
    output_items: list[dict[str, Any]]
    function_calls: list[FunctionCall] = field(default_factory=list)
    text: str = ""
    refusal: bool = False
    incomplete_reason: str | None = None
    # 응답 status가 failed일 때의 error.code(메시지는 쓰지 않음)
    error_code: str | None = None
    usage: Usage | None = None


class ModelCallError(Exception):
    """모델 호출 실패. kind만 기록·판단에 쓴다(원문 메시지 없음)."""

    def __init__(self, kind: str, *, retryable: bool) -> None:
        super().__init__(kind)
        self.kind = kind
        self.retryable = retryable


class ModelClient(Protocol):
    def create(self, request: ModelRequest, *, timeout: float) -> ModelResult: ...


def classify_openai_error(exc: Exception) -> ModelCallError:
    """SDK 예외 → 오류 종류. 재시도 대상: 500·502·503, 네트워크 오류, 429 rate limit."""
    if isinstance(exc, openai.APITimeoutError):
        return ModelCallError("timeout", retryable=False)
    if isinstance(exc, openai.APIConnectionError):
        return ModelCallError("network", retryable=True)
    if isinstance(exc, openai.RateLimitError):
        if exc.type == "insufficient_quota" or (exc.code or "") in QUOTA_ERROR_CODES:
            return ModelCallError("quota_exhausted", retryable=False)
        return ModelCallError("rate_limited", retryable=True)
    if isinstance(exc, openai.APIStatusError):
        status = exc.status_code
        return ModelCallError(f"http_{status}", retryable=status in RETRYABLE_HTTP_STATUSES)
    return ModelCallError("unexpected", retryable=False)


def _to_result(response: Any) -> ModelResult:
    items: list[dict[str, Any]] = [item.to_dict(mode="json") for item in response.output]
    calls = [
        FunctionCall(call_id=i["call_id"], name=str(i.get("name", "")), arguments=i["arguments"])
        for i in items
        if i.get("type") == "function_call"
    ]
    refusal = any(
        c.get("type") == "refusal"
        for i in items
        if i.get("type") == "message"
        for c in i.get("content") or []
    )
    usage = None
    if response.usage is not None:
        u = response.usage
        usage = Usage(
            input_tokens=u.input_tokens,
            cached_input_tokens=u.input_tokens_details.cached_tokens,
            output_tokens=u.output_tokens,
            reasoning_tokens=u.output_tokens_details.reasoning_tokens,
        )
    incomplete = response.incomplete_details
    error = response.error
    return ModelResult(
        status=str(response.status or ""),
        output_items=items,
        function_calls=calls,
        text=response.output_text,
        refusal=refusal,
        incomplete_reason=None if incomplete is None else incomplete.reason,
        error_code=None if error is None else str(error.code),
        usage=usage,
    )


class OpenAIModelClient:
    """OpenAI Responses API 어댑터. 키는 생성자에서만 받고 저장·출력하지 않는다."""

    def __init__(self, api_key: str, *, base_url: str | None = None) -> None:
        self._client = openai.OpenAI(api_key=api_key, base_url=base_url, max_retries=0)

    def create(self, request: ModelRequest, *, timeout: float) -> ModelResult:
        # 입력 항목은 이전 응답의 output을 그대로 되돌려 보내는 dict라 SDK의 TypedDict와 정적으로
        # 맞출 수 없다. 요청 본문은 여기 한 곳에서만 만든다.
        params: dict[str, Any] = {
            "model": request.model,
            "instructions": request.instructions,
            "input": list(request.input_items),
            "tools": list(request.tools),
            "tool_choice": "auto",
            "parallel_tool_calls": False,
            "store": False,
            "max_output_tokens": request.max_output_tokens,
            "reasoning": {"effort": request.reasoning_effort},
            "include": ["reasoning.encrypted_content"],
        }
        try:
            response = self._client.with_options(timeout=timeout).responses.create(**params)
        except openai.OpenAIError as exc:
            # 원래 예외(메시지에 키 일부가 들어갈 수 있음)를 연결하지 않는다.
            raise classify_openai_error(exc) from None
        return _to_result(response)
