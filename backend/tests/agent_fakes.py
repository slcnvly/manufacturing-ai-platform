"""테스트 전용 가짜 모델 클라이언트 (AGT-01). 화면 시연에는 쓰지 않는다.

정해진 순서로 도구 호출·답변·예외를 돌려주고, 받은 요청을 기록한다. 네트워크를 쓰지 않는다.
"""

import json
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

from app.agent_model import FunctionCall, ModelRequest, ModelResult, Usage
from app.agt_agent import get_model_client_factory
from app.config import Settings, get_settings
from app.main import app

# 가짜 키(실제 키 아님). 로그·이력에 남지 않는지 검사하는 데도 쓴다.
FAKE_API_KEY = "sk-test-FAKE-KEY-must-not-leak-0123456789"
FAKE_MODEL = "fake-model"
DEFAULT_USAGE = Usage(
    input_tokens=1000, cached_input_tokens=200, output_tokens=100, reasoning_tokens=40
)

Step = ModelResult | Exception | Callable[[ModelRequest], ModelResult]


def call(name: str, arguments: dict[str, Any] | str, *, call_id: str | None = None) -> ModelResult:
    """도구 호출 하나를 요청하는 응답."""
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)
    cid = call_id or f"call_{name}"
    item = {
        "type": "function_call",
        "call_id": cid,
        "name": name,
        "arguments": raw,
        "id": f"fc_{cid}",
    }
    return ModelResult(
        status="completed",
        output_items=[item],
        function_calls=[FunctionCall(call_id=cid, name=name, arguments=raw)],
        usage=DEFAULT_USAGE,
    )


def answer(text: str) -> ModelResult:
    item = {
        "type": "message",
        "role": "assistant",
        "phase": "final_answer",
        "content": [{"type": "output_text", "text": text}],
    }
    return ModelResult(status="completed", output_items=[item], text=text, usage=DEFAULT_USAGE)


class FakeModelClient:
    def __init__(self, steps: Sequence[Any]) -> None:
        self.steps: list[Step] = list(steps)
        self.requests: list[ModelRequest] = []
        self.timeouts: list[float] = []

    def create(self, request: ModelRequest, *, timeout: float) -> ModelResult:
        self.requests.append(request)
        self.timeouts.append(timeout)
        if not self.steps:
            raise AssertionError("가짜 모델: 준비된 응답보다 많이 호출됨")
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        if isinstance(step, ModelResult):
            return step
        return step(request)

    def outputs_sent(self, index: int) -> list[dict[str, Any]]:
        """index번째 요청에 들어간 function_call_output의 결과(JSON 해석)."""
        return [
            json.loads(i["output"])
            for i in self.requests[index].input_items
            if i.get("type") == "function_call_output"
        ]


def agent_settings(**changes: Any) -> Settings:
    base: dict[str, Any] = {
        "agent_enabled": True,
        "openai_api_key": FAKE_API_KEY,
        "openai_model": FAKE_MODEL,
        "agent_price_input_per_mtok": Decimal("0.10"),
        "agent_price_cached_input_per_mtok": Decimal("0.01"),
        "agent_price_output_per_mtok": Decimal("0.50"),
    }
    base |= changes
    settings = get_settings().model_copy(update=base)
    # model_copy는 검증을 다시 하지 않으므로 SecretStr로 직접 감싼다.
    from pydantic import SecretStr

    if isinstance(settings.openai_api_key, str):
        settings = settings.model_copy(
            update={"openai_api_key": SecretStr(settings.openai_api_key)}
        )
    return settings


@contextmanager
def fake_agent(steps: Sequence[Any], **setting_changes: Any) -> Iterator[FakeModelClient]:
    """Agent 설정을 켜고 가짜 모델을 주입한다(테스트가 끝나면 원래대로)."""
    client = FakeModelClient(steps)
    settings = agent_settings(**setting_changes)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_model_client_factory] = lambda: lambda _s: client
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_settings, None)
        app.dependency_overrides.pop(get_model_client_factory, None)
