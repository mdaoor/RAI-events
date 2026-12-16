"""The safe expression language of control rules: the same one the RAI server uses for scan pass rules (decided Dec 16).

Only comparisons, boolean operators, literals and dotted paths into a context dict are allowed; no calls, no
attribute access on Python objects, no arbitrary code. Examples:

    summary.critical > 0
    status == 'failed'
    risk_tier == "high" and role in ["provider", "both"]
    not (summary.match == true)
"""
from __future__ import annotations

import ast
import operator
from functools import lru_cache
from typing import Any

_CMP = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
        ast.GtE: operator.ge}
_NAMES = {"true": True, "false": False, "null": None, "none": None, "True": True, "False": False, "None": None}


class _Path:
    """A dotted path, resolved against the context at evaluation time."""
    __slots__ = ("parts",)

    def __init__(self, parts):
        self.parts = parts


def _check(node: ast.AST) -> Any:
    """Turn the parsed tree into a small, inert structure; refuse anything not on the allow-list."""
    if isinstance(node, ast.Expression):
        return _check(node.body)
    if isinstance(node, ast.BoolOp) and isinstance(node.op, (ast.And, ast.Or)):
        return ("and" if isinstance(node.op, ast.And) else "or", [_check(v) for v in node.values])
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return ("not", _check(node.operand))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        inner = _check(node.operand)
        if isinstance(inner, tuple) and inner[0] == "const" and isinstance(inner[1], (int, float)) and not isinstance(inner[1], bool):
            return ("const", -inner[1])
        raise ValueError("unary minus only applies to numbers")
    if isinstance(node, ast.Compare):
        ops = []
        for op in node.ops:
            if type(op) in _CMP:
                ops.append(type(op).__name__)
            elif isinstance(op, ast.In):
                ops.append("In")
            elif isinstance(op, ast.NotIn):
                ops.append("NotIn")
            else:
                raise ValueError(f"operator {type(op).__name__} is not allowed")
        return ("cmp", _check(node.left), ops, [_check(c) for c in node.comparators])
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (str, int, float, bool)) or node.value is None:
            return ("const", node.value)
        raise ValueError("only string, number and boolean literals are allowed")
    if isinstance(node, (ast.List, ast.Tuple)):
        items = [_check(e) for e in node.elts]
        if not all(i[0] == "const" for i in items):
            raise ValueError("lists may only hold literals")
        return ("const", [i[1] for i in items])
    if isinstance(node, ast.Name):
        if node.id in _NAMES:
            return ("const", _NAMES[node.id])
        return ("path", [node.id])
    if isinstance(node, ast.Attribute):
        base = _check(node.value)
        if base[0] != "path" or node.attr.startswith("_"):
            raise ValueError("attributes are only allowed as dotted paths")
        return ("path", base[1] + [node.attr])
    if isinstance(node, ast.Subscript):
        base = _check(node.value)
        idx = node.slice
        if base[0] != "path" or not isinstance(idx, ast.Constant) or not isinstance(idx.value, (int, str)):
            raise ValueError("subscripts must be a constant index on a path")
        return ("path", base[1] + [idx.value])
    raise ValueError(f"{type(node).__name__} is not allowed in an expression")


@lru_cache(maxsize=512)
def compile_expr(expr: str):
    if not isinstance(expr, str) or not expr.strip():
        raise ValueError("empty expression")
    if len(expr) > 1000:
        raise ValueError("expression too long")
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except SyntaxError as e:
        raise ValueError(f"syntax error: {e.msg}")
    return _check(tree)


def is_valid(expr: str) -> bool:
    try:
        compile_expr(expr)
        return True
    except ValueError:
        return False


def _resolve(parts: list, ctx: Any) -> Any:
    cur = ctx
    for p in parts:
        if isinstance(cur, dict):
            cur = cur.get(p) if p in cur else cur.get(str(p))
        elif isinstance(cur, list) and isinstance(p, int) or (isinstance(cur, list) and str(p).isdigit()):
            i = int(p)
            cur = cur[i] if -len(cur) <= i < len(cur) else None
        else:
            return None
        if cur is None:
            return None
    return cur


def _num(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        try:
            return float(v) if any(c in v for c in ".eE") else int(v)
        except ValueError:
            return v
    return v


def _compare(op: str, a: Any, b: Any) -> bool:
    if op in ("In", "NotIn"):
        if b is None:
            return False
        try:
            r = a in b if not isinstance(b, str) else (str(a) in b)
        except TypeError:
            return False
        return r if op == "In" else not r
    if a is None or b is None:
        return False
    # numeric strings compare as numbers when the other side is a number
    if isinstance(a, (int, float)) and not isinstance(a, bool) and isinstance(b, str):
        b = _num(b)
    elif isinstance(b, (int, float)) and not isinstance(b, bool) and isinstance(a, str):
        a = _num(a)
    try:
        return bool(_CMP[getattr(ast, op)](a, b))
    except TypeError:
        return False


def _eval(node, ctx) -> Any:
    kind = node[0]
    if kind == "const":
        return node[1]
    if kind == "path":
        return _resolve(node[1], ctx)
    if kind == "not":
        return not _truth(_eval(node[1], ctx))
    if kind == "and":
        return all(_truth(_eval(v, ctx)) for v in node[1])
    if kind == "or":
        return any(_truth(_eval(v, ctx)) for v in node[1])
    if kind == "cmp":
        left = _eval(node[1], ctx)
        for op, right_node in zip(node[2], node[3]):
            right = _eval(right_node, ctx)
            if not _compare(op, left, right):
                return False
            left = right
        return True
    raise ValueError("bad expression")


def _truth(v) -> bool:
    return bool(v)


def evaluate(expr: str, ctx: dict) -> bool:
    """Evaluate an expression against a context. Raises ValueError for anything outside the allowed language."""
    return _truth(_eval(compile_expr(expr), ctx or {}))
