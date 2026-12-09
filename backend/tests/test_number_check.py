"""테스트 도우미 holds_number 테스트 (HUB-04, QTE-03의 "금액이 남지 않는다" 확인에 쓴다).

전체 글자에서 숫자 글자를 찾지 않고 칸의 값만 본다(id·시각의 숫자와 우연히 겹치지 않게).
"""

from decimal import Decimal

from sqlalchemy import Engine

from tests.helpers import audit_holds_number, execute, holds_number


def test_holds_number_finds_the_value_in_any_field() -> None:
    """숫자 칸, 글자 칸, 문장 속 금액(자릿수 쉼표 포함), 깊이 든 칸에서 찾는다."""
    assert holds_number({"amount": 4200}, "4200")
    assert holds_number({"amount": "4200.00"}, Decimal("4200"))
    assert holds_number({"lines": [{"note": "단가 4,200원/kg"}]}, 4200)
    assert holds_number(["a", {"b": [None, "1100.5"]}], "1100.5")


def test_holds_number_ignores_digits_inside_other_values() -> None:
    """실패 경로: 다른 값의 일부로 든 숫자 글자, 칸 이름, 참·거짓은 그 숫자로 보지 않는다."""
    assert not holds_number({"occurred_at": "2026-12-09T01:07:04.420000+09:00"}, "4200")
    assert not holds_number({"id": 14200, "lot_no": "RM-261209-042001"}, "4200")
    assert not holds_number({"4200": "x", "flag": True, "count": 1}, "4200")
    assert not holds_number({"flag": True}, 1)
    assert not holds_number(None, "0")


def test_audit_holds_number_reads_only_content_fields(test_engine: Engine) -> None:
    """감사 로그는 내용 칸(before, after)만 본다. 번호·시각 칸의 숫자는 보지 않는다."""
    execute(
        test_engine,
        "INSERT INTO audit_logs (action, target_type, target_id, after, request_id) "
        "VALUES ('test.number', 'test', '4200', CAST(:after AS jsonb), 'r-4200')",
        after='{"row_count": 3, "note": "합계 7,654,321원"}',
    )
    assert audit_holds_number(test_engine, "7654321")
    assert audit_holds_number(test_engine, 3)
    assert not audit_holds_number(test_engine, "4200")
