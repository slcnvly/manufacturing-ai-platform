"""사용자에게 나가는 글에 데이터 종류 표시가 없다 (AGT-01, QTE-05, 2026-12-23 PM 결정).

화면 표시는 없애고 내부 표식(DB 환경 표식, data_source, 번호의 V 접두어)만 유지한다.
"""

import pytest

from app.agent_runner import build_instructions, not_in_documents_answer
from simulator import eto

WORDS = ("가상", "synthetic")


def _clean(text: str) -> bool:
    return not any(word in text.lower() for word in WORDS)


@pytest.mark.parametrize("kind", ["synthetic", "real"])
def test_agt01_instructions_do_not_name_data_kind(kind: str) -> None:
    """Agent 지시문에 데이터 종류가 없고, 답변에 밝히지 말라는 규칙이 있다 (AGT-01)."""
    text = build_instructions("2026-12-23 10:00 (수)", kind)
    assert _clean(text)
    assert "시험용인지 실제인지를 밝히는 말을 붙이지 않는다" in text
    assert _clean(not_in_documents_answer(kind))
    assert not_in_documents_answer(kind).startswith("문서에 없음.")


def test_agt01_instructions_fail_if_label_returns() -> None:
    """검사 자체가 표시를 잡아내는지: 옛 문구가 들어간 글은 통과하지 못한다 (AGT-01)."""
    assert not _clean("이 결과는 가상(synthetic) 데이터 기준입니다.")
    assert not _clean("Synthetic data")


def test_hub02_generated_partner_names_are_plain_and_unique() -> None:
    """생성기의 거래처·검사자 이름에 표시가 없고 서로 겹치지 않는다 (HUB-02).

    생성기 자료의 구분은 이름이 아니라 번호의 접두어(V)다.
    """
    names = [*eto.CUSTOMER_NAMES, *eto.SUPPLIER_NAMES, *eto.VENDOR_NAMES, eto.INSPECTOR_NAME]
    assert all(_clean(name) and name.strip() for name in names)
    assert len(set(names)) == len(names)
    assert eto.KEY_PREFIX == "V"
