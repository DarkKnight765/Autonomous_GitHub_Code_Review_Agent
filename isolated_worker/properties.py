"""Infer bounded, executable contracts from declarations and literal examples.

The controller only parses Python. A disposable test process interprets each plan.
"""

from __future__ import annotations

import ast
import re

from isolated_worker.generated import literal, parse

LIMIT = 12
FUNCTION = ast.FunctionDef
CLASS = ast.ClassDef


def examples(node):
    """Accept a single call with literal arguments and a literal expected value."""
    lines = (ast.get_docstring(node) or "").splitlines()[:120]
    seen = set()
    for command, output in zip(lines, lines[1:]):
        if not command.strip().startswith(">>> ") or max(len(command), len(output)) > 400:
            continue
        try:
            expr = ast.parse(command.strip()[4:], mode="eval").body
            wrapper = ""
            if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
                if expr.func.id in ("list", "tuple") and len(expr.args) == 1 and not expr.keywords:
                    wrapper = expr.func.id
                    expr = expr.args[0]
            if not (
                isinstance(expr, ast.Call)
                and isinstance(expr.func, ast.Name)
                and expr.func.id == node.name
                and len(expr.args) + len(expr.keywords) <= 6
                and all(k.arg for k in expr.keywords)
            ):
                continue
            args = [literal(x) for x in expr.args]
            kwargs = {k.arg: literal(k.value) for k in expr.keywords}
            result = literal(ast.parse(output.strip(), mode="eval").body)
            if result is None or repr((args, kwargs)) in seen:
                continue
            seen.add(repr((args, kwargs)))
            yield args, kwargs, result, wrapper
            if len(seen) >= 8:
                return
        except (ValueError, TypeError, OverflowError, SyntaxError, RecursionError):
            continue


def binds(tree, name):
    """An import, alias, dynamic lookup or old definition rules out a new top-level API."""
    for n in ast.walk(tree):
        if isinstance(n, (CLASS, FUNCTION, ast.AsyncFunctionDef)) and n.name in (
            name,
            "__getattr__",
        ):
            return True
        if isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Store):
            return True
        if isinstance(n, ast.alias) and (
            n.name == "*" or (n.asname or n.name.split(".")[0]) == name
        ):
            return True
    return False


def touched(node, lines):
    return any(node.lineno <= line <= node.end_lineno for line in lines)


def class_rules(node, added):
    methods = {m.name: m for m in node.body if isinstance(m, FUNCTION)}
    changed = {name for name, m in methods.items() if touched(m, added)}
    doc = (ast.get_docstring(node) or "").lower()
    for key, m in methods.items():
        if key in changed:
            doc += " " + (ast.get_docstring(m) or "").lower()
    if {"seek", "relative_seek", "__next__"} <= methods.keys() and "relative" in doc:
        if changed & {"relative_seek", "seek", "__next__", "__init__"}:
            yield "cursor", "relative_seek"
    if {"split_cells", "cell_length"} <= methods.keys() and "cell" in doc:
        if changed & {"split_cells", "_split_cells", "cell_length"}:
            yield "width", "split_cells"
    for put, take, rule, term in (
        ("push", "pop", "stack", "stack|lifo"),
        ("enqueue", "dequeue", "queue", "queue|fifo"),
    ):
        if (
            {put, take} <= methods.keys()
            and changed & {put, take, "__init__"}
            and re.search(term, node.name.lower() + " " + doc)
            and not re.search(
                "priority|sorted|monotonic|random|unique", node.name.lower() + " " + doc
            )
        ):
            yield rule, put if put in changed else take
    required = {"__setitem__", "__getitem__", "__delitem__", "__len__"}
    if (
        required <= methods.keys()
        and required & changed
        and re.search("mapping|dictionary|dict", doc)
    ):
        yield "mapping", sorted(required & changed)[0]


def function_rules(node):
    doc = (ast.get_docstring(node) or "").lower()
    name = node.name.lower()
    params = {a.arg for a in node.args.kwonlyargs + node.args.args}
    seeds = list(examples(node))
    if (
        "strict" in params
        and "strict" in doc
        and "zip" in name
        and re.search(r"different lengths|unequal|same length|lengths? differ", doc)
    ):
        yield "strict_zip", []
    if re.search(r"(^|_)sort$|sort$|^sort_", name) and re.search(r"sort|ascending", doc):
        if not re.search(
            r"descending order only|descending by default|decreasing order only|distinct|unique|"
            r"power of (two|2)|fixed.size|random|shuffle|sleep|parallel|thread|file path|"
            r"positive only|only positive|[a-z]sort the (?:string|characters)",
            doc,
        ) and not re.search(
            r"bogo|sleep|random|parallel|bitonic|strand|pigeon|cycle_sort|network", name
        ):
            yield "ordering", []
    if (
        "search" in name
        and re.search(r"\b(index|position)\b", doc)
        and re.search(
            r"binary|linear|sequential|ternary|jump|exponential|interpolation|fibonacci", name
        )
        and not re.search("1-based|one.based|approximate|closest", doc)
    ):
        yield "search", []
    if name in ("chunked", "chunks", "chunk", "grouper") and re.search("chunk|groups of", doc):
        yield "chunks", []
    if name in ("unique_everseen", "unique", "uniq", "distinct") and re.search(
        r"preserv.*order|order.*preserv|first occurrence", doc
    ):
        yield "distinct", []
    if len(seeds) >= 2:
        yield "examples", seeds
    if "iterable" in doc and not re.search(
        "re-?iterable|reversible|indexable|only sequences|requires a sequence|multiple passes|"
        "must be a list|random",
        doc,
    ):
        for seed in seeds:
            args, kwargs, result, wrapper = seed
            if (
                args
                and type(args[0]) in (tuple, list)
                and len(args[0]) >= 2
                and type(result) in (dict, list, tuple)
                and result
            ):
                yield "iteration", [seed]


def iterator_contract(source, name):
    """Only treat an iterator as valid when the first input has an affirmative contract."""
    tree = parse(source)
    if not tree:
        return False
    matches = [n for n in tree.body if isinstance(n, FUNCTION) and n.name == name]
    if len(matches) != 1:
        return False
    node = matches[0]
    args = node.args.posonlyargs + node.args.args
    if not args:
        return False
    doc = (ast.get_docstring(node) or "").lower()
    if re.search(
        r"sliceable|subscriptable|indexable|re-?iterable|reversible|"
        r"non[- ]?iterator|needs? (?:a )?sequence|must (?:have|support) .{0,12}len",
        doc,
    ):
        return False
    param = args[0].arg.lower()
    if args[0].annotation:
        hint = ast.get_source_segment(source, args[0].annotation) or ""
        if re.search(r"\b(Sequence|List|Tuple|list|tuple)\b", hint):
            return False
        if re.search(r"\b(Iterable|Iterator)\b", hint):
            return True
    clean = re.sub(r"[*\x60]", "", doc.split(">>>", 1)[0])
    if param in ("iterable", "iterator") and re.search(r"\b(iterable|iterator)\b", clean):
        return True
    key = re.escape(param)
    return bool(
        re.search(
            rf"\b{key}\s+(?:is\s+(?:an?\s+)?)?(?:iterable|iterator)\b|"
            rf"\b(?:iterable|iterator)\s+{key}\b|"
            rf"\b{key}\s*[:(]\s*(?:an?\s+)?(?:iterable|iterator)\b",
            clean,
        )
    )


def plans(before, after, added):
    """Exclude ambiguous declarations and preserve a parent requirement for existing APIs."""
    tree = parse(after)
    old = parse(before if before is not None else "")
    if tree is None or old is None or not added:
        return []
    previous = {n.name: n for n in old.body if isinstance(n, (FUNCTION, CLASS))}
    result = []
    for node in tree.body:
        if (
            not isinstance(node, (FUNCTION, CLASS))
            or node.name.startswith("_")
            or not touched(node, added)
            or len(node.name) > 80
        ):
            continue
        original = previous.get(node.name)
        fresh = original is None and not binds(old, node.name)
        if isinstance(node, CLASS):
            for rule, method in class_rules(node, added):
                new_method = (
                    isinstance(original, CLASS)
                    and not binds(original, method)
                    and method
                    in {"relative_seek", "split_cells", "push", "pop", "enqueue", "dequeue"}
                    and not original.bases
                )
                result.append(
                    dict(
                        symbol=node.name,
                        rule=rule,
                        basis="new" if fresh or new_method else "paired",
                        seeds=[],
                    )
                )
        else:
            for rule, seeds in function_rules(node):
                basis = "new" if fresh else "paired"
                # A newly documented mode on an existing API needs an exact new literal example.
                if rule == "iteration" and isinstance(original, FUNCTION):
                    _, kwargs, _, _ = seeds[0]
                    doc = (ast.get_docstring(node) or "").lower()
                    old_doc = (ast.get_docstring(original) or "").lower()
                    if any(
                        type(v) is list
                        and re.search(
                            r"\b"
                            + re.escape(k)
                            + r"\b\*?\s+(?:is|can be|accepts)\s+(?:a\s+)?list\b",
                            doc,
                        )
                        and not re.search(
                            r"\b"
                            + re.escape(k)
                            + r"\b\*?\s+(?:is|can be|accepts)\s+(?:a\s+)?list\b",
                            old_doc,
                        )
                        for k, v in kwargs.items()
                    ) and seeds[0] not in list(examples(original)):
                        basis = "extended"
                result.append(dict(symbol=node.name, rule=rule, basis=basis, seeds=seeds))
        if len(result) >= LIMIT:
            break
    return result[:LIMIT]
