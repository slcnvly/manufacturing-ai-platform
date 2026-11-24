"""테스트 전용 가짜 임베딩 클라이언트 (INB-05, SHP-05). 네트워크를 쓰지 않는다.

글자 두 개씩(bigram)을 해시해 정해진 차원의 벡터를 만든다. 같은 낱말이 많이 겹칠수록 가깝다.
실제 임베딩의 품질과는 무관하고, 저장·검색 흐름을 확인하는 용도다.
"""

import hashlib
import math
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from app.hub_documents import get_embedding_client_factory
from app.main import app
from app.models import EMBEDDING_DIMENSIONS
from app.rag import EmbeddingError, EmbeddingResult

FAKE_EMBEDDING_MODEL = "fake-embedding"
TOKENS_PER_TEXT = 100


def fake_vector(text: str) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    compact = "".join(text.split())
    for i in range(len(compact) - 1):
        digest = hashlib.sha256(compact[i : i + 2].encode("utf-8")).digest()
        vector[int.from_bytes(digest[:4], "big") % EMBEDDING_DIMENSIONS] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


class FakeEmbedder:
    def __init__(self, fail: str | None = None) -> None:
        self.fail = fail
        self.calls: list[list[str]] = []

    def embed(self, model: str, texts: Sequence[str], *, timeout: float) -> EmbeddingResult:
        self.calls.append(list(texts))
        if self.fail is not None:
            raise EmbeddingError(self.fail)
        return EmbeddingResult(
            vectors=[fake_vector(t) for t in texts], input_tokens=TOKENS_PER_TEXT * len(texts)
        )


@contextmanager
def fake_embedder(fail: str | None = None) -> Iterator[FakeEmbedder]:
    """가짜 임베딩 클라이언트를 주입한다. 설정(모델·Agent 켜짐)은 따로 덮어쓴다."""
    embedder = FakeEmbedder(fail)
    app.dependency_overrides[get_embedding_client_factory] = lambda: lambda _s: embedder
    try:
        yield embedder
    finally:
        app.dependency_overrides.pop(get_embedding_client_factory, None)
