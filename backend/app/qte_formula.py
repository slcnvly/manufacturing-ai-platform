"""BOM 수량 시스템용 산식 계산기 (QTE-04). eval을 쓰지 않는다.

허용: 숫자, 허용 변수 이름, + - * /, 단항 + -, 괄호, ceil·round·min·max 호출, pi.
거부: 거듭제곱(**), 그 밖의 연산자, 다른 이름 호출, 속성 접근, 인덱싱, lambda, 문자열·bool 등.
계산은 Decimal로 한다(숫자는 산식 원문 글자에서 바로 Decimal로 만든다. float를 거치지 않는다).

- round(x) / round(x, n): ROUND_HALF_UP [가정, docs/decisions.md]. n은 0~6 정수 상수.
- ceil(x): 올림(정수).
- 0으로 나누기, 허용 목록 밖 구문, 길이 상한 초과는 FormulaError(사용자에게 보여주는 고정 문구).
- 변수 값이 없으면(None) MissingVariables(빠진 변수 이름 목록).
"""

import ast
import re
from collections.abc import Mapping
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, DivisionByZero, InvalidOperation
from decimal import localcontext as decimal_context

# π (Decimal 28자리)
PI = Decimal("3.141592653589793238462643383")
FUNCTIONS = frozenset({"ceil", "round", "min", "max"})
RESERVED = frozenset({"pi"}) | FUNCTIONS
MAX_ROUND_DIGITS = 6
# 산식 안 노드 수 상한(길이 상한과 함께 깊은 중첩·큰 식을 막는다)
MAX_NODES = 200
PLAIN_NUMBER = re.compile(r"\d+(?:_\d+)*(?:\.\d+)?")


class FormulaError(ValueError):
    """산식이 허용 목록 밖이거나 계산할 수 없음. 메시지는 고정 문구."""


class MissingVariables(Exception):
    def __init__(self, names: list[str]) -> None:
        super().__init__(", ".join(names))
        self.names = names


def _number(source: str, node: ast.Constant) -> Decimal:
    value = node.value
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise FormulaError("숫자와 허용 변수만 쓸 수 있습니다(문자열 등은 쓸 수 없습니다).")
    segment = ast.get_source_segment(source, node)
    # 지수 표기(1e9)·16진수 등은 받지 않는다(아주 큰 값으로 계산 자원을 쓰지 않게)
    if segment is None or not PLAIN_NUMBER.fullmatch(segment):
        raise FormulaError("숫자를 읽을 수 없습니다(1234.5 형식만 씁니다).")
    try:
        number = Decimal(segment.replace("_", ""))
    except InvalidOperation as exc:
        raise FormulaError("숫자를 읽을 수 없습니다.") from exc
    if not number.is_finite():
        raise FormulaError("숫자를 읽을 수 없습니다.")
    return number


def parse(formula: str, allowed_variables: frozenset[str], max_length: int) -> ast.Expression:
    """허용 목록 검사까지 한 구문 트리. 저장 전 검증에도 쓴다."""
    text = formula.strip()
    if not text:
        raise FormulaError("산식이 비어 있습니다.")
    if len(text) > max_length:
        raise FormulaError(f"산식이 너무 깁니다(최대 {max_length}자).")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise FormulaError("산식 형식이 올바르지 않습니다.") from exc
    nodes = list(ast.walk(tree))
    if len(nodes) > MAX_NODES:
        raise FormulaError("산식이 너무 복잡합니다.")
    for node in nodes:
        if isinstance(node, ast.Expression | ast.Load):
            continue
        if isinstance(node, ast.BinOp):
            if isinstance(node.op, ast.Pow):
                raise FormulaError("거듭제곱(**)은 쓸 수 없습니다. 곱셈으로 쓰세요.")
            if not isinstance(node.op, ast.Add | ast.Sub | ast.Mult | ast.Div):
                raise FormulaError("사칙연산(+ - * /)만 쓸 수 있습니다.")
        elif isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, ast.UAdd | ast.USub):
                raise FormulaError("사칙연산(+ - * /)만 쓸 수 있습니다.")
        elif isinstance(node, ast.Add | ast.Sub | ast.Mult | ast.Div | ast.UAdd | ast.USub):
            continue
        elif isinstance(node, ast.Constant):
            _number(text, node)
        elif isinstance(node, ast.Name):
            if node.id not in allowed_variables and node.id not in RESERVED:
                raise FormulaError(f"쓸 수 없는 이름입니다: {node.id[:30]}")
        elif isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCTIONS:
                raise FormulaError("ceil·round·min·max만 호출할 수 있습니다.")
            if node.keywords:
                raise FormulaError("함수 인자에 이름을 붙일 수 없습니다.")
            if any(isinstance(arg, ast.Starred) for arg in node.args):
                raise FormulaError("ceil·round·min·max만 호출할 수 있습니다.")
            _check_arity(node)
        elif isinstance(node, ast.Attribute):
            raise FormulaError("속성 접근(.)은 쓸 수 없습니다.")
        elif isinstance(node, ast.Subscript):
            raise FormulaError("인덱싱([])은 쓸 수 없습니다.")
        elif isinstance(node, ast.Lambda):
            raise FormulaError("lambda는 쓸 수 없습니다.")
        else:
            raise FormulaError("허용하지 않는 구문입니다.")
    # 함수 이름을 값으로 쓰는 경우(예: "ceil + 1")와 pi 호출(예: "pi(1)")
    for node in nodes:
        if isinstance(node, ast.Call):
            continue
        if isinstance(node, ast.Name) and node.id in FUNCTIONS and not _is_callee(tree, node):
            raise FormulaError(f"{node.id}는 함수로만 쓸 수 있습니다.")
    return tree


def _is_callee(tree: ast.AST, name: ast.Name) -> bool:
    return any(isinstance(n, ast.Call) and n.func is name for n in ast.walk(tree))


def _check_arity(node: ast.Call) -> None:
    assert isinstance(node.func, ast.Name)
    count = len(node.args)
    name = node.func.id
    if name == "ceil" and count != 1:
        raise FormulaError("ceil은 인자 1개를 받습니다.")
    if name == "round":
        if count not in (1, 2):
            raise FormulaError("round는 인자 1~2개를 받습니다.")
        if count == 2:
            digits = node.args[1]
            if not (
                isinstance(digits, ast.Constant)
                and isinstance(digits.value, int)
                and not isinstance(digits.value, bool)
                and 0 <= digits.value <= MAX_ROUND_DIGITS
            ):
                raise FormulaError(f"round의 자릿수는 0~{MAX_ROUND_DIGITS} 정수여야 합니다.")
    if name in ("min", "max") and count < 2:
        raise FormulaError(f"{name}는 인자 2개 이상을 받습니다.")


def required_variables(tree: ast.Expression) -> list[str]:
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id not in RESERVED}
    return sorted(names)


def evaluate(
    formula: str,
    variables: Mapping[str, Decimal | None],
    max_length: int,
) -> Decimal:
    """산식 계산. 변수 이름은 variables의 키만 허용한다."""
    tree = parse(formula, frozenset(variables), max_length)
    missing = [n for n in required_variables(tree) if variables.get(n) is None]
    if missing:
        raise MissingVariables(missing)
    source = formula.strip()
    with decimal_context() as ctx:
        ctx.prec = 28
        ctx.traps[DivisionByZero] = True
        ctx.traps[InvalidOperation] = True
        try:
            return _eval(source, tree.body, variables)
        except (DivisionByZero, ZeroDivisionError) as exc:
            raise FormulaError("0으로 나눌 수 없습니다.") from exc
        except InvalidOperation as exc:
            raise FormulaError("계산할 수 없는 산식입니다(0으로 나누기 등).") from exc


def _eval(source: str, node: ast.expr, variables: Mapping[str, Decimal | None]) -> Decimal:
    if isinstance(node, ast.Constant):
        return _number(source, node)
    if isinstance(node, ast.Name):
        if node.id == "pi":
            return PI
        value = variables[node.id]
        assert value is not None
        return value
    if isinstance(node, ast.UnaryOp):
        operand = _eval(source, node.operand, variables)
        return -operand if isinstance(node.op, ast.USub) else operand
    if isinstance(node, ast.BinOp):
        left = _eval(source, node.left, variables)
        right = _eval(source, node.right, variables)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if right == 0:
            raise FormulaError("0으로 나눌 수 없습니다.")
        return left / right
    if isinstance(node, ast.Call):
        assert isinstance(node.func, ast.Name)
        name = node.func.id
        if name == "round" and len(node.args) == 2:
            digits = node.args[1]
            assert isinstance(digits, ast.Constant) and isinstance(digits.value, int)
            value = _eval(source, node.args[0], variables)
            return value.quantize(Decimal(1).scaleb(-digits.value), rounding=ROUND_HALF_UP)
        args = [_eval(source, a, variables) for a in node.args]
        if name == "ceil":
            return args[0].to_integral_value(rounding=ROUND_CEILING)
        if name == "round":
            return args[0].to_integral_value(rounding=ROUND_HALF_UP)
        if name == "min":
            return min(args)
        return max(args)
    raise FormulaError("허용하지 않는 구문입니다.")
