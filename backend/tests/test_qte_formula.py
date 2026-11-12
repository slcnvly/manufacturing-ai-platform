"""BOM 시스템용 산식 계산기 테스트 (QTE-04)."""

from decimal import Decimal

import pytest

from app.qte_formula import PI, FormulaError, MissingVariables, evaluate, parse

VARS = {"D": Decimal("1100"), "H": Decimal("1400"), "t": Decimal("6"), "W": Decimal("1219")}
MAX = 200


@pytest.mark.parametrize(
    ("formula", "expected"),
    [
        ("D + H", Decimal("2500")),
        ("(D + 2 * t) / 2", Decimal("556")),
        ("-t + 10", Decimal("4")),
        ("ceil(pi * D / W)", Decimal("3")),
        ("round(2.5)", Decimal("3")),  # ROUND_HALF_UP(은행가 반올림 아님)
        ("round(D / 7, 2)", Decimal("157.14")),
        ("min(D, H, 1000)", Decimal("1000")),
        ("max(D, H)", Decimal("1400")),
        ("0.1 + 0.2", Decimal("0.3")),  # float를 거치지 않는다
        ("1_000 * 2", Decimal("2000")),
    ],
)
def test_qte04_formula_evaluates(formula: str, expected: Decimal) -> None:
    """QTE-04: 허용 목록 안의 산식은 Decimal로 정확히 계산한다."""
    assert evaluate(formula, VARS, MAX) == expected


def test_qte04_pi_value() -> None:
    """QTE-04: pi는 Decimal 상수다."""
    assert evaluate("pi", VARS, MAX) == PI
    assert str(PI).startswith("3.14159265358979")


@pytest.mark.parametrize(
    ("formula", "message"),
    [
        ("D ** 2", "거듭제곱"),
        ("D % 7", "사칙연산"),
        ("D // 7", "사칙연산"),
        ("~t", "사칙연산"),
        ("D < H", "허용하지 않는"),
        ("D if H else t", "허용하지 않는"),
        ("abs(D)", "ceil·round·min·max만"),
        ("__import__('os')", "ceil·round·min·max만"),
        ("D.real", "속성 접근"),
        ("math.ceil(D)", "ceil·round·min·max만"),
        ("(D,)[0]", "인덱싱"),
        ("[D][0]", "인덱싱"),
        ("(lambda: 1)()", "ceil·round·min·max만"),
        ("lambda: 1", "lambda"),
        ("'abc'", "문자열"),
        ("True + 1", "문자열"),
        ("X + 1", "쓸 수 없는 이름"),
        ("ceil + 1", "함수로만"),
        ("pi(1)", "ceil·round·min·max만"),
        ("ceil(D, H)", "인자 1개"),
        ("round(D, 1.5)", "자릿수"),
        ("round(D, 7)", "자릿수"),
        ("min(D)", "2개 이상"),
        ("ceil(x=D)", "이름을 붙일"),
        ("max(*[D, H])", "ceil·round·min·max만"),
        ("D +", "형식이 올바르지"),
        ("", "비어 있습니다"),
        ("   ", "비어 있습니다"),
        ("1e999999 + 1", "숫자를 읽을 수 없습니다"),
        ("0x10", "숫자를 읽을 수 없습니다"),
    ],
)
def test_qte04_formula_rejected(formula: str, message: str) -> None:
    """QTE-04 실패 경로: 허용 목록 밖 구문은 계산 전에 거부한다."""
    with pytest.raises(FormulaError, match=message):
        evaluate(formula, VARS, MAX)


def test_qte04_formula_length_limit() -> None:
    """QTE-04: 산식 길이 상한(경계 ±1)."""
    exact = "1" + " + 1" * 49  # 197자
    assert len(exact) == 197
    assert evaluate(exact, VARS, 197) == Decimal("50")
    with pytest.raises(FormulaError, match="너무 깁니다"):
        evaluate(exact, VARS, 196)


def test_qte04_formula_division_by_zero() -> None:
    """QTE-04: 0으로 나누기는 오류다(무한대·NaN을 만들지 않는다)."""
    with pytest.raises(FormulaError, match="0으로 나눌 수 없습니다"):
        evaluate("D / 0", VARS, MAX)
    with pytest.raises(FormulaError, match="0으로 나눌 수 없습니다"):
        evaluate("D / (t - 6)", VARS, MAX)


def test_qte04_formula_missing_variable() -> None:
    """QTE-04: 값이 없는 변수는 빠진 입력값으로 알린다."""
    with pytest.raises(MissingVariables) as info:
        evaluate("ceil(pi * D / W) + H", {**VARS, "D": None, "H": None}, MAX)
    assert info.value.names == ["D", "H"]


def test_qte04_parse_only_validation() -> None:
    """QTE-04: 저장 전 검증(parse)은 값 없이 허용 변수 목록만으로 한다."""
    parse("ceil(pi * D / W)", frozenset({"D", "W"}), MAX)
    with pytest.raises(FormulaError):
        parse("ceil(pi * D / W)", frozenset({"D"}), MAX)
