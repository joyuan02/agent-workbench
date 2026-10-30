"""A bounded Python-shaped data language, not Python eval/exec or a host shell."""

import ast
import asyncio
import json
import math
import operator

from pydantic import Field

from workbench.common import StrictModel
from workbench.errors import DomainError


class ProgramArgs(StrictModel):
    code: str = Field(min_length=1, max_length=10000)
    data: dict = Field(default_factory=dict)
    allowed_functions: list[str] = Field(default_factory=list, max_length=4)


class DataProgram:
    def __init__(self, args, host=None):
        self.variables = {"data": args.data}
        self.code, self.host = args.code, host
        self.allowed = set(args.allowed_functions)
        if self.allowed - {"read_context", "calculate", "search_web", "read_web"}:
            raise DomainError("program_function", "程序声明了未支持的宿主函数")
        self.steps, self.calls = 0, []
        self.check(args.data)

    def tick(self):
        self.steps += 1
        if self.steps > 10000:
            raise DomainError("program_budget", "程序执行超过10000个解释步骤")

    def check(self, value):
        if len(json.dumps(value, ensure_ascii=False, allow_nan=False)) > 64000:
            raise DomainError("program_size", "程序中间结果超过64000字符")
        if isinstance(value, (int, float)) and (not math.isfinite(value) or abs(value) > 10**30):
            raise DomainError("program_number", "程序数值超出允许范围")
        return value

    async def run(self):
        try:
            tree = ast.parse(self.code)
            if len(list(ast.walk(tree))) > 1000:
                raise DomainError("program_ast", "程序语法节点超过1000")
            result = None
            for statement in tree.body:
                result = await self.statement(statement)
            return {
                "result": result,
                "interpreter_steps": self.steps,
                "host_calls": self.calls,
                "language": "workbench-data-python/1",
                "filesystem": False,
                "network": "only_explicit_host_tools",
            }
        except (
            SyntaxError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            ZeroDivisionError,
            OverflowError,
        ) as exc:
            raise DomainError(
                "program_invalid", "程序包含不支持的表达式或无效数据：" + type(exc).__name__
            ) from None

    async def statement(self, node):
        self.tick()
        if self.steps % 64 == 0:
            await asyncio.sleep(0)
        if isinstance(node, ast.Expr):
            return await self.expression(node.value)
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            name = node.targets[0].id
            if name.startswith("_") or name == "data":
                raise DomainError("program_assignment", "保留变量不可赋值")
            self.variables[name] = await self.expression(node.value)
            return self.variables[name]
        if isinstance(node, ast.If):
            result = None
            for statement in node.body if await self.expression(node.test) else node.orelse:
                result = await self.statement(statement)
            return result
        if isinstance(node, ast.For) and isinstance(node.target, ast.Name) and not node.orelse:
            if node.target.id.startswith("_") or node.target.id == "data":
                raise DomainError("program_assignment", "保留变量不可赋值")
            sequence = await self.expression(node.iter)
            if not isinstance(sequence, (list, tuple, dict, str)) or len(sequence) > 1000:
                raise DomainError("program_loop", "循环输入必须是最多1000项的数据集合")
            for value in sequence:
                self.variables[node.target.id] = value
                for statement in node.body:
                    await self.statement(statement)
            return None
        raise DomainError(
            "program_syntax", "不支持此语法；仅允许赋值、条件、有限for循环和数据表达式"
        )

    async def expression(self, node):
        self.tick()
        if self.steps % 64 == 0:
            await asyncio.sleep(0)
        if isinstance(node, ast.Constant) and isinstance(
            node.value, (str, int, float, bool, type(None))
        ):
            return self.check(node.value)
        if isinstance(node, ast.Name) and node.id in self.variables:
            return self.variables[node.id]
        if isinstance(node, (ast.List, ast.Tuple)):
            return self.check([await self.expression(e) for e in node.elts])
        if isinstance(node, ast.Dict) and all(k is not None for k in node.keys):
            result = {}
            for key, value in zip(node.keys, node.values, strict=True):
                result[await self.expression(key)] = await self.expression(value)
            return self.check(result)
        if isinstance(node, ast.Subscript):
            value = await self.expression(node.value)
            if not isinstance(value, (dict, list, str)):
                raise DomainError("program_index", "只能索引数据集合")
            return self.check(value[await self.expression(node.slice)])
        if isinstance(node, ast.UnaryOp):
            value = await self.expression(node.operand)
            if isinstance(node.op, ast.Not):
                return not value
            if isinstance(node.op, (ast.UAdd, ast.USub)) and type(value) in (int, float):
                return self.check(value if isinstance(node.op, ast.UAdd) else -value)
        if isinstance(node, ast.BinOp):
            left, right = await self.expression(node.left), await self.expression(node.right)
            operations = {
                ast.Add: operator.add,
                ast.Sub: operator.sub,
                ast.Mult: operator.mul,
                ast.Div: operator.truediv,
                ast.FloorDiv: operator.floordiv,
                ast.Mod: operator.mod,
                ast.Pow: operator.pow,
            }
            if type(node.op) not in operations:
                raise DomainError("program_operator", "运算符不支持")
            if isinstance(node.op, ast.Pow) and (
                type(right) not in (int, float) or abs(right) > 16
            ):
                raise DomainError("program_number", "指数不能超过16")
            if isinstance(node.op, ast.Mult):
                for sequence, count in ((left, right), (right, left)):
                    if isinstance(sequence, (str, list)) and (
                        type(count) is not int or len(sequence) * max(0, count) > 10000
                    ):
                        raise DomainError("program_size", "禁止生成过大集合")
            if (
                not (type(left) in (int, float) and type(right) in (int, float))
                and not (
                    isinstance(node.op, ast.Add)
                    and isinstance(left, (str, list))
                    and type(left) is type(right)
                )
                and not (
                    isinstance(node.op, ast.Mult)
                    and (isinstance(left, (str, list)) or isinstance(right, (str, list)))
                )
            ):
                raise DomainError("program_operator", "只允许数值运算和有界数据拼接")
            return self.check(operations[type(node.op)](left, right))
        if isinstance(node, ast.Compare):
            left = await self.expression(node.left)
            operations = {
                ast.Eq: operator.eq,
                ast.NotEq: operator.ne,
                ast.Lt: operator.lt,
                ast.LtE: operator.le,
                ast.Gt: operator.gt,
                ast.GtE: operator.ge,
                ast.In: lambda a, b: a in b,
                ast.NotIn: lambda a, b: a not in b,
            }
            for op, item in zip(node.ops, node.comparators, strict=True):
                right = await self.expression(item)
                if type(op) not in operations or not operations[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.BoolOp):
            value = None
            for part in node.values:
                value = await self.expression(part)
                if (isinstance(node.op, ast.And) and not value) or (
                    isinstance(node.op, ast.Or) and value
                ):
                    break
            return value
        if isinstance(node, ast.IfExp):
            return await self.expression(
                node.body if await self.expression(node.test) else node.orelse
            )
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            name = node.func.id
            args = [await self.expression(a) for a in node.args]
            functions = {
                "sum": sum,
                "len": len,
                "min": min,
                "max": max,
                "abs": abs,
                "round": round,
                "sorted": sorted,
            }
            if name in functions:
                return self.check(functions[name](*args))
            if name == "range" and all(type(a) is int and abs(a) <= 10000 for a in args):
                values = range(*args)
                if len(values) > 1000:
                    raise DomainError("program_loop", "range最多1000项")
                return list(values)
            if (
                name in self.allowed
                and self.host is not None
                and len(args) == 1
                and isinstance(args[0], dict)
            ):
                if len(self.calls) >= 8:
                    raise DomainError("program_host_budget", "程序最多调用8次宿主工具")
                result = await self.host(name, args[0], len(self.calls))
                self.calls.append(
                    {"function": name, "index": len(self.calls), "status": result.get("status")}
                )
                return self.check(result)
        raise DomainError("program_syntax", "不支持属性、导入、自定义函数、系统调用或此表达式")


async def execute_program(args, context):
    from workbench.resources.invocations import require_services

    return await DataProgram(args, require_services(context).program_host).run()
