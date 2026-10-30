"""Small exact arithmetic for user-marked calculations, never Python eval."""

import ast
from decimal import Decimal, DivisionByZero, InvalidOperation, localcontext

from workbench.errors import DomainError


def calculate(expression):
    try:
        tree = ast.parse(expression, mode="eval")
        nodes = list(ast.walk(tree))
        if len(nodes) > 50:
            raise ValueError()

        def visit(node):
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                raw = ast.get_source_segment(expression, node)
                if not raw or len(raw) > 40:
                    raise ValueError()
                value = Decimal(raw)
                if not value.is_finite() or abs(value) > Decimal("1e30"):
                    raise ValueError()
                return value
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                return visit(node.operand) * (-1 if isinstance(node.op, ast.USub) else 1)
            if isinstance(node, ast.BinOp) and isinstance(
                node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)
            ):
                left, right = visit(node.left), visit(node.right)
                if isinstance(node.op, ast.Add):
                    return left + right
                if isinstance(node.op, ast.Sub):
                    return left - right
                if isinstance(node.op, ast.Mult):
                    return left * right
                return left / right
            raise ValueError()

        with localcontext() as context:
            context.prec = 28
            result = visit(tree.body)
        if not result.is_finite() or abs(result) > Decimal("1e60"):
            raise ValueError()
        return {"expression": expression, "result": str(result), "scope": "arithmetic_only"}
    except (
        ValueError,
        SyntaxError,
        DivisionByZero,
        InvalidOperation,
        OverflowError,
        RecursionError,
    ) as exc:
        raise DomainError(
            "invalid_calculation", "仅支持有界数字与加减乘除、括号，不能除以零"
        ) from exc
