"""주기 실행과 운영 설정 검사 테스트 (ADM-03, ADM-04, INB-05, SHP-05). 데이터는 가상이다."""

from decimal import Decimal
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app import notifications, production_check, rag, scheduler
from app.config import Settings, get_settings
from app.models import RagEmbeddingRequest
from tests.agent_fakes import agent_settings
from tests.order_helpers import count
from tests.rag_fakes import FAKE_EMBEDDING_MODEL, FakeEmbedder
from tests.test_eto_simulator import scenario_company
from tests.trace_helpers import scalar, seed_generated


def _settings(**changes: Any) -> Settings:
    base = {
        "company": scenario_company(),
        "rag_embedding_model": FAKE_EMBEDDING_MODEL,
        "rag_price_embedding_per_mtok": Decimal("0.02"),
    }
    return agent_settings(**{**base, **changes})


def _add_document(engine: Engine, settings: Settings, doc_no: str) -> None:
    with Session(engine) as db:
        rag.add_document(
            db,
            settings,
            doc_no=doc_no,
            doc_type="inspection_standard",
            title="시험 기준서",
            revision="1",
            file_name="t.md",
            content="# 시험\n\n## 1. 압력\n\n시험 압력은 1.5배다.\n",
            content_sha256="0" * 64,
            user_id=None,
        )
        db.commit()


def test_adm03_scheduler_creates_notifications_without_anyone_opening_the_list(
    test_engine: Engine,
) -> None:
    """주기 실행이 알림을 만든다(목록을 열지 않아도). 다시 돌려도 같은 알림은 한 번만 (ADM-03)."""
    settings = _settings()
    seed_generated(test_engine)
    assert count(test_engine, "notifications") == 0
    first = scheduler.run_once(test_engine, settings, None)
    assert first["notifications_created"] > 0 and first["errors"] == 0
    assert count(test_engine, "notifications") == first["notifications_created"]
    again = scheduler.run_once(test_engine, settings, None)
    assert again["notifications_created"] == 0
    assert count(test_engine, "notifications") == first["notifications_created"]


def test_inb05_scheduler_indexes_pending_documents(test_engine: Engine) -> None:
    """색인 대기 문서를 주기 실행이 색인한다. 임베딩을 못 쓰면 건너뛰고 대기로 남는다 (INB-05)."""
    settings = _settings()
    _add_document(test_engine, settings, "T-001")
    _add_document(test_engine, settings, "T-002")
    pending = "SELECT count(*) FROM rag_chunks WHERE embedding IS NULL"
    total = scalar(test_engine, pending)
    assert total > 0
    # 임베딩 클라이언트가 없거나 Agent가 꺼져 있으면 부르지 않는다
    assert scheduler.run_once(test_engine, settings, None)["documents_indexed"] == 0
    off = FakeEmbedder()
    result = scheduler.run_once(test_engine, _settings(agent_enabled=False), off)
    assert result["documents_indexed"] == 0 and off.calls == []
    assert scalar(test_engine, pending) == total
    # 호출이 실패하면 대기로 남고, 실패가 기록되고, 다른 일(알림 점검)은 계속된다
    failed = scheduler.run_once(test_engine, settings, FakeEmbedder(fail="http_503"))
    assert (failed["documents_indexed"], failed["documents_failed"]) == (0, 2)
    assert failed["errors"] == 0 and scalar(test_engine, pending) == total
    assert (
        scalar(test_engine, "SELECT count(*) FROM rag_embedding_requests WHERE status = 'error'")
        == 2
    )
    # 하루 한도를 넘으면 첫 문서에서 멈춘다(더 부르지 않는다)
    limited = FakeEmbedder()
    with Session(test_engine) as db:
        db.add(
            RagEmbeddingRequest(
                purpose="index", model="x", status="ok", input_count=1, input_tokens=10
            )
        )
        db.commit()
    result = scheduler.run_once(test_engine, _settings(rag_daily_embedding_token_limit=5), limited)
    assert result["documents_failed"] == 1 and limited.calls == []
    # 정상: 두 문서 모두 색인되고, 다시 돌리면 할 일이 없다
    embedder = FakeEmbedder()
    done = scheduler.run_once(test_engine, settings, embedder)
    assert (done["documents_indexed"], done["documents_failed"]) == (2, 0)
    assert scalar(test_engine, pending) == 0 and len(embedder.calls) == 2
    assert scheduler.run_once(test_engine, settings, embedder)["documents_indexed"] == 0
    assert len(embedder.calls) == 2


def test_adm03_scheduler_keeps_going_when_one_job_fails(
    test_engine: Engine, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """한 가지 일이 실패해도 다른 일은 돈다. 로그에는 예외 종류만 남는다 (ADM-03)."""
    settings = _settings()
    _add_document(test_engine, settings, "T-001")

    def broken(*_: Any) -> int:
        raise RuntimeError("secret detail must not be logged")

    monkeypatch.setattr(notifications, "scan", broken)
    result = scheduler.run_once(test_engine, settings, FakeEmbedder())
    assert result["errors"] == 1 and result["documents_indexed"] == 1
    assert "RuntimeError" in caplog.text and "secret detail" not in caplog.text


def test_adm03_scheduler_is_off_by_default(capsys: pytest.CaptureFixture[str]) -> None:
    """주기 실행은 기본으로 꺼져 있다(배포 환경에서만 켠다) (ADM-03)."""
    assert get_settings().scheduler_enabled is False
    assert scheduler.main(["--once"]) == 0
    assert "꺼져 있습니다" in capsys.readouterr().out


def test_adm04_production_settings_check() -> None:
    """운영 설정 검사: 안전하지 않은 설정을 찾아낸다. 값은 출력하지 않는다 (ADM-04)."""
    good = get_settings().model_copy(
        update={
            "app_env": "production",
            "session_cookie_secure": True,
            "api_docs_enabled": False,
            "allowed_origins": "https://mes.example.com",
            "trusted_proxy_hops": 1,
            "openai_api_key": SecretStr("sk-test-FAKE"),
        }
    )
    assert production_check.problems(good) == []

    def names(**changes: Any) -> list[str]:
        found = production_check.problems(good.model_copy(update=changes))
        assert all("sk-test-FAKE" not in line and "example.com" not in line for line in found)
        return [line.split(":")[0] for line in found]

    assert names(session_cookie_secure=False) == ["SESSION_COOKIE_SECURE"]
    assert names(api_docs_enabled=True) == ["API_DOCS_ENABLED"]
    assert names(trusted_proxy_hops=0) == ["TRUSTED_PROXY_HOPS"]
    for origins in (
        "",
        "http://mes.example.com",
        "https://localhost",
        "https://mes.example.com,http://127.0.0.1:5173",
        "https://mes.example.com/app",
    ):
        assert names(allowed_origins=origins) == ["ALLOWED_ORIGINS"], origins
    assert names(allowed_origins="https://a.example.com, https://b.example.com") == []
    assert len(names(session_cookie_secure=False, api_docs_enabled=True, allowed_origins="")) == 3
