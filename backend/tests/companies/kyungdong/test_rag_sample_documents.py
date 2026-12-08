"""이 회사의 가상 문서 묶음과 문서 평가 문항 (INB-05, SHP-05). 내용은 모두 지어낸 가상 문서다.

확인의 본문은 공통 테스트 파일 tests/test_rag_documents.py에 있다(check_*).
"""

from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests import test_rag_documents as rag_checks

MakeClient = Callable[[], TestClient]
COMPANY = "kyungdong"


def test_inb05_sample_documents_seed_is_idempotent_and_synthetic_only(test_engine: Engine) -> None:
    """가상 문서 묶음을 넣고 색인한다. 다시 돌려도 늘지 않는다 (INB-05)."""
    rag_checks.check_sample_documents_seed_is_idempotent_and_synthetic_only(COMPANY, test_engine)


def test_inb05_other_company_documents_are_not_loaded_or_searched(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """회사 분리: 다른 회사 설정에서는 이 회사의 가상 문서를 넣지도 찾지도 못한다 (INB-05)."""
    rag_checks.check_other_company_documents_are_not_loaded_or_searched(
        COMPANY, make_client, test_engine
    )


def test_inb05_shp05_scopes_include_document_search_and_examples(
    make_client: MakeClient, test_engine: Engine
) -> None:
    """문서가 있으면 입고·출하 Agent 화면에 예시 질문이 생긴다 (INB-05, SHP-05)."""
    rag_checks.check_scopes_show_document_examples(COMPANY, make_client, test_engine)


def test_inb05_document_eval_cases_and_judge() -> None:
    """평가 문항 10문항 이상, 지어낸 답은 통과하지 못한다 (INB-05)."""
    rag_checks.check_document_eval_cases_and_judge(COMPANY)
