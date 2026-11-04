"""Bounded decimal arithmetic with dimensions; never evaluates Python code."""

import ast
from decimal import Decimal, DecimalException, localcontext

from workbench.errors import DomainError

UNITS = {
    "数": ({}, 1),
    "%": ({}, Decimal(".01")),
    "套": ({"sets": 1}, 1),
    "人": ({"people": 1}, 1),
    "组": ({"groups": 1}, 1),
    "元": ({"currency": 1}, 1),
    "元/套": ({"currency": 1, "sets": -1}, 1),
    "分钟": ({"time": 1}, 1),
    "小时": ({"time": 1}, 60),
}


def evaluate(parameters, checks):
    by_key = {p.key: p for p in parameters}
    values, visiting = {}, set()

    def bounded(value):
        if not value.is_finite() or abs(value) > Decimal("1e24"):
            raise ValueError("数值超出核算范围")
        return value

    def expression(text, literal_unit=None):
        tree = ast.parse(text, mode="eval")
        if len(list(ast.walk(tree))) > 60:
            raise ValueError("表达式过长")

        def walk(node):
            if isinstance(node, ast.Name):
                return resolve(node.id)
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                return bounded(Decimal(ast.get_source_segment(text, node))), {}
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
                n, unit = walk(node.operand)
                return bounded(-n if isinstance(node.op, ast.USub) else n), unit
            if isinstance(node, ast.BinOp) and isinstance(
                node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)
            ):
                a, au = walk(node.left)
                b, bu = walk(node.right)
                if isinstance(node.op, (ast.Add, ast.Sub)):
                    if au != bu:

                        def label(dimensions):
                            return next(
                                (name for name, (dims, _) in UNITS.items() if dims == dimensions),
                                str(dimensions),
                            )

                        raise ValueError(
                            f"表达式 {ast.get_source_segment(text, node)} 相加减的单位不一致"
                            f"（{label(au)} 与 {label(bu)}）。单价先乘带单位的数量参数；"
                            "金额、时间等常数参与加减时请先声明有单位的参数"
                        )
                    return bounded(a + b if isinstance(node.op, ast.Add) else a - b), au
                dims = dict(au)
                for key, power in bu.items():
                    dims[key] = dims.get(key, 0) + power * (
                        -1 if isinstance(node.op, ast.Div) else 1
                    )
                return bounded(a / b if isinstance(node.op, ast.Div) else a * b), {
                    k: v for k, v in dims.items() if v
                }
            raise ValueError("只支持参数名称、数字和加减乘除")

        number, unit = walk(tree.body)
        if literal_unit is not None and not any(isinstance(n, ast.Name) for n in ast.walk(tree)):
            unit, scale = UNITS[literal_unit]
            number = bounded(number * scale)
        return number, unit

    def resolve(key):
        if key in values:
            return values[key]
        if key not in by_key or key in visiting:
            raise ValueError("参数缺失或存在循环依赖：" + key)
        visiting.add(key)
        p = by_key[key]
        unit, scale = UNITS[p.unit]
        if p.expression:
            number, actual = expression(p.expression)
            if actual != unit:
                raise ValueError("派生参数的单位不一致：" + key)
        else:
            number, actual = bounded(Decimal(p.value) * scale), unit
        values[key] = number, actual
        visiting.remove(key)
        return values[key]

    try:
        with localcontext() as ctx:
            ctx.prec = 28
            rows = []
            for p in parameters:
                value, _ = resolve(p.key)
                rows.append(
                    {
                        **p.model_dump(),
                        "computed": str(value / UNITS[p.unit][1]),
                        "validation": "关系已核算；参数来源尚需审查",
                    }
                )
            results = []
            for check in checks:
                try:
                    a, au = expression(check.left, check.unit)
                    b, bu = expression(check.right, check.unit)
                except ValueError as exc:
                    raise ValueError(f"核算关系 {check.key}：{exc}") from exc
                unit, scale = UNITS[check.unit]
                if au != bu or au != unit:
                    raise ValueError("检查两侧或显示单位不一致：" + check.key)
                passed = (
                    a == b
                    if check.operator == "eq"
                    else a <= b
                    if check.operator == "le"
                    else a >= b
                )
                results.append(
                    {
                        **check.model_dump(),
                        "left_value": str(a / scale),
                        "right_value": str(b / scale),
                        "passed": passed,
                    }
                )
            return {
                "parameters": rows,
                "checks": results,
                "unit_policy": "参数按自身单位核算；不含参数的数字式按检查声明的单位解释",
                "scope": "只验证给定参数上的关系，不证明现实参数为真",
            }
    except (ValueError, SyntaxError, DecimalException, RecursionError) as exc:
        raise DomainError("calculation_invalid", str(exc)[:300] or "核算表达式无效") from exc
