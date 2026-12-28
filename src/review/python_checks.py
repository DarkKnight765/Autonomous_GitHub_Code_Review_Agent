"""Small, local Python counterexamples for the specialist reviewer.

Only consider added expressions whose complete source is available. Never
evaluate code in a pull request. Skip ambiguous bindings and nested scopes.
"""

from __future__ import annotations

import ast
import re

FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
SCOPES = (
    *FUNCTION,
    ast.ClassDef,
    ast.Lambda,
    ast.GeneratorExp,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
)


def _local_nodes(fn):
    stack = list(reversed(fn.body))
    while stack:
        node = stack.pop()
        if not isinstance(node, SCOPES):
            yield node
            stack.extend(reversed(list(ast.iter_child_nodes(node))))


def _named(node, name):
    return isinstance(node, ast.Name) and node.id == name


def _parameters(fn):
    a = fn.args
    positional = a.posonlyargs + a.args
    pairs = zip(
        positional[len(positional) - len(a.defaults) :] + a.kwonlyargs, a.defaults + a.kw_defaults
    )
    return {
        p.arg
        for p, default in pairs
        if isinstance(default, ast.Constant) and default.value is None and p.annotation is None
    }


def _fallback(node, params):
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or) and len(node.values) == 2:
        arg, default = node.values
        if isinstance(arg, ast.Name) and arg.id in params:
            return arg, default
    return None, None


def _callback(node, params, called_attrs, bound):
    if isinstance(node, ast.IfExp) and isinstance(node.test, ast.Name) and node.test.id in params:
        call = node.body
        if (
            isinstance(call, ast.Call)
            and _named(call.func, "map")
            and "map" not in bound
            and len(call.args) == 2
            and not call.keywords
            and _named(call.args[0], node.test.id)
            and isinstance(node.orelse, ast.Name)
            and _named(call.args[1], node.orelse.id)
        ):
            return node.test
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target = node.targets[0]
        if (
            isinstance(target, ast.Attribute)
            and _named(target.value, "self")
            and target.attr in called_attrs
        ):
            arg, default = _fallback(node.value, params)
            if isinstance(default, ast.Lambda):
                return arg
    return None


def _delegation(node):
    if (
        not isinstance(node, ast.Try)
        or len(node.body) != 1
        or len(node.handlers) != 1
        or node.finalbody
        or node.orelse
    ):
        return None
    handler = node.handlers[0]
    if not _named(handler.type, "TypeError") or handler.name or len(handler.body) != 1:
        return None
    first, second = node.body[0], handler.body[0]
    if (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.YieldFrom)
        and isinstance(first.value.value, ast.Name)
        and isinstance(second, ast.Expr)
        and isinstance(second.value, ast.Yield)
        and _named(second.value.value, first.value.value.id)
    ):
        return first.value
    return None


def _issues(fn, called_attrs, bound, adds):
    params = _parameters(fn)
    nodes = list(_local_nodes(fn))
    params -= {n.id for n in nodes if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)}
    # Explicit opt-outs are a different contract.
    if re.search(
        r"\b(fals(?:e?y)|truthy|disabled?|if false|false disables)\b",
        ast.get_docstring(fn) or "",
        re.I,
    ):
        params.clear()
    for node in nodes:
        if isinstance(node, ast.Try) and "TypeError" not in bound:
            expr = _delegation(node)
            if expr and expr.lineno in adds and node.handlers[0].lineno in adds:
                name = expr.value.id
                yield (
                    expr.lineno,
                    "Iteration errors are mistaken for non-iterable input",
                    (
                        f"If `{name}` yields an item and then raises `TypeError`, this handler "
                        "emits the iterator itself as another item and hides the failure. "
                        f"Catch `TypeError` only around `iter({name})` and delegate in the `else` block."
                    ),
                    "The TypeError handler covers the whole delegation and yields the same object.",
                )
        if not params:
            continue
        arg = _callback(node, params, called_attrs, bound)
        if arg and arg.lineno in adds:
            yield (
                arg.lineno,
                "A supplied callback can be silently skipped",
                (
                    f"`{arg.id}` defaults to `None`, but a callable object whose `__bool__` returns "
                    f"`False` also takes the fallback branch. Check `{arg.id} is not None` "
                    "to preserve that callback."
                ),
                f"{fn.name} tests the truth value of the optional callable {arg.id}.",
            )
        if isinstance(node, ast.Raise):
            arg, default = _fallback(node.exc, params)
            if (
                arg
                and arg.lineno in adds
                and isinstance(default, ast.Call)
                and isinstance(default.func, ast.Name)
                and default.func.id in {"ValueError", "TypeError", "RuntimeError"}
                and default.func.id not in bound
            ):
                yield (
                    arg.lineno,
                    "A supplied exception can be replaced by the default",
                    (
                        f"An exception instance passed as `{arg.id}` can return `False` from "
                        f"`__bool__`. This raises `{default.func.id}` instead. Use an explicit "
                        f"`{arg.id} is not None` check before constructing the default."
                    ),
                    f"{fn.name} uses boolean or on an exception argument with a None default.",
                )


def _scan(source, adds):
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return
    bound = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            bound.add(n.id)
        elif isinstance(n, ast.arg):
            bound.add(n.arg)
        elif isinstance(n, (*FUNCTION, ast.ClassDef)):
            bound.add(n.name)
        elif isinstance(n, ast.alias):
            bound.add(n.asname or n.name)
    for node in tree.body:
        if isinstance(node, FUNCTION):
            functions, calls = [node], set()
        elif isinstance(node, ast.ClassDef):
            functions = [m for m in node.body if isinstance(m, FUNCTION)]
            calls = {
                c.func.attr
                for m in functions
                for c in _local_nodes(m)
                if isinstance(c, ast.Call)
                and isinstance(c.func, ast.Attribute)
                and _named(c.func.value, "self")
            }
        else:
            continue
        for fn in functions:
            if any(fn.lineno <= n <= fn.end_lineno for n in adds):
                yield from _issues(fn, calls, bound, adds)


def python_findings(state):
    for chunk in state.get("diff_chunks", []):
        path = chunk["file_path"]
        source = state.get("file_contents", {}).get(path, "")
        if not path.endswith(".py") or not source or len(source) > 1_000_000:
            continue
        lines = source.splitlines()
        changed = [line for h in chunk["hunks"] for line in h["lines"]]
        removed = {"".join(l["content"].split()) for l in changed if l["line_type"] == "remove"}
        adds = {
            l["new_line_number"]: l["diff_position"]
            for l in changed
            if l["line_type"] == "add"
            and 0 < l["new_line_number"] <= len(lines)
            and lines[l["new_line_number"] - 1] == l["content"]
            and "".join(l["content"].split()) not in removed
        }
        if adds:
            for line, title, body, proof in _scan(source, adds):
                yield dict(
                    file=path,
                    line=line,
                    position=adds[line],
                    source_line=lines[line - 1].strip(),
                    category="bug",
                    confidence=0.9,
                    severity="medium",
                    reviewer="python",
                    title=title,
                    body=body,
                    evidence=proof,
                )
