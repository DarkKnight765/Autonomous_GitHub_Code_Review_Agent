"""Select tests through imports and derive small regression cases from existing calls.

Only parse source here. The resulting pytest file is data for the offline worker.
"""

from __future__ import annotations

import ast
import re
from collections import deque
from pathlib import PurePosixPath


def module(path):
    return path.removeprefix("src/").removesuffix(".py").replace("/", ".").removesuffix(".__init__")


def parse(source):
    if len(source) > 300000:
        return None
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return None


def imports(path, tree):
    """Resolve absolute and package-relative imports without importing any modules."""
    package = module(path).split(".")
    if not path.endswith("/__init__.py"):
        package = package[:-1]
    for n in tree.body:
        if isinstance(n, ast.Import):
            for a in n.names:
                yield a.name, "", a.asname or a.name
        elif isinstance(n, ast.ImportFrom):
            if n.level > len(package):
                continue
            relative = package[: len(package) - n.level + 1] if n.level else []
            base = ".".join([*relative, *([n.module] if n.module else [])])
            for a in n.names:
                yield base, a.name, a.asname or a.name


def links(files, path, limit=3):
    """Shortest reverse import paths from the edited module to possible callers."""
    graph = {}
    for name, body in files.items():
        tree = parse(body)
        if tree is None:
            continue
        for parent, item, _ in imports(name, tree):
            if "src/__init__.py" in files:
                parent = parent.removeprefix("src.")
            graph.setdefault(parent, set()).add(name)
            if item:
                graph.setdefault(parent + "." + item, set()).add(name)
    routes = {path: [path]}
    pending = deque([path])
    while pending:
        cur = pending.popleft()
        if len(routes[cur]) > limit:
            continue
        for nxt in sorted(graph.get(module(cur), ())):
            if nxt not in routes:
                routes[nxt] = [*routes[cur], nxt]
                pending.append(nxt)
    return routes


def is_test(path):
    name = PurePosixPath(path).name
    return (name.startswith("test_") or name.endswith("_test.py")) and name.endswith(".py")


def literal(n):
    if sum(1 for _ in ast.walk(n)) > 90:
        raise ValueError
    x = ast.literal_eval(n)

    def supported(v, depth):
        if depth > 4:
            return False
        if type(v) in (tuple, list):
            return len(v) <= 16 and all(supported(y, depth + 1) for y in v)
        if type(v) is dict:
            return len(v) <= 12 and all(
                type(k) in (str, int) and supported(y, depth + 1) for k, y in v.items()
            )
        if type(v) is int:
            return abs(v) <= 100000
        if type(v) is float:
            return abs(v) <= 100000
        if type(v) is str:
            return len(v) <= 100
        return type(v) in (bool, type(None))

    if not supported(x, 0) or len(repr(x)) > 560:
        raise ValueError
    return x


def literal_calls(tree, names):
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or len(node.args) + len(node.keywords) > 6:
            continue
        head = node.func
        if isinstance(head, ast.Name):
            key = head.id
        elif isinstance(head, ast.Attribute) and isinstance(head.value, ast.Name):
            key = head.value.id + "." + head.attr
        else:
            continue
        if key not in names or not all(k.arg for k in node.keywords):
            continue
        try:
            args = [literal(a) for a in node.args]
            kwargs = {k.arg: literal(k.value) for k in node.keywords}
        except (ValueError, RecursionError, SyntaxError, TypeError, OverflowError):
            continue
        yield names[key], args, kwargs


def affected(tree, added):
    """Include direct wrappers in the same module as well as edited functions."""
    defs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    names = {k for k, n in defs.items() if any(n.lineno <= i <= n.end_lineno for i in added)}
    for _ in range(2):
        names |= {
            k
            for k, n in defs.items()
            if any(
                isinstance(t, ast.Call) and isinstance(t.func, ast.Name) and t.func.id in names
                for t in ast.walk(n)
            )
        }
    return {
        k: n
        for k, n in defs.items()
        if k in names and not k.startswith("_") and n.end_lineno - n.lineno <= 250
    }


def seeds(path, defs, files, tests):
    for t in tests:
        tree = parse(files.get(t, ""))
        if tree is None:
            continue
        names = {}
        for base, symbol, local in imports(t, tree):
            if "src/__init__.py" in files:
                base = base.removeprefix("src.")
            if base == module(path) and symbol in defs:
                names[local] = symbol
            if (base == module(path) and not symbol) or base + "." + symbol == module(path):
                names.update({local + "." + k: k for k in defs})
        yield from literal_calls(tree, names)
    for key, n in defs.items():
        for line in (ast.get_docstring(n) or "").splitlines()[:100]:
            if not line.strip().startswith(">>> ") or len(line) > 400:
                continue
            tree = parse(line.strip()[4:])
            if tree:
                yield from literal_calls(tree, {key: key})


def transformations(fn, args, kwargs):
    """Input transformations with an independently checkable relation."""
    doc = (ast.get_docstring(fn) or "").lower()
    constrained = re.search(
        r"positive|non.?zero|non.?empty|greater than|at least|minimum length|must be|only accepts",
        doc,
    )
    for i, seq in enumerate(args):
        if not constrained:
            if type(seq) in (float, int) and seq != 0:
                yield "zero", i, None, None
            if type(seq) in (tuple, list, str) and seq:
                yield "empty", i, None, None
        if type(seq) not in (list, tuple) or not seq:
            continue
        if "iterable" in doc and not re.search(
            r"indexable|re-iterable|reiterable|reversible|mutable sequence|"
            r"must be a list|requires.*sequence",
            doc,
        ):
            yield "iterator", i, None, None
        # A field selector and a table of records can be renamed consistently.
        if len(seq) >= 2 and all(type(x) is dict for x in seq):
            for label, val in kwargs.items():
                if type(val) not in (str, int) or not all(val in row for row in seq):
                    continue
                if any(any(val == v for v in row.values()) for row in seq):
                    continue
                for replacement in ("field_1", "", 0):
                    if any(replacement in row for row in seq):
                        continue
                    yield "field", i, label, replacement
        # A non-empty sequence can be reduced to a single sample. Report only a
        # concrete crash after success on the old revision and on the ordinary seed.
        if len(seq) > 1 and not re.search(
            r"at least|minimum length|two or more|must contain|pairwise|same length", doc
        ):
            yield "singleton", i, None, None


PREAMBLE = """import importlib
from collections.abc import Iterator
from itertools import islice
import pytest

def material(value):
    if isinstance(value, Iterator):
        value = list(islice(value, 65))
        if len(value) > 64:
            pytest.skip("large result")
    return value

def rename(v, before, after):
    if type(v) is dict:
        return {after if k == before else k: rename(x,before,after) for k,x in v.items()}
    if type(v) in (tuple,list):
        return type(v)(rename(x,before,after) for x in v)
    return v

def check(mod, name, seed, options, rule, index, keyword, replacement):
    from copy import deepcopy
    try:
        target = getattr(importlib.import_module(mod),name)
        expected = material(target(*deepcopy(seed),**deepcopy(options)))
    except Exception:
        pytest.skip("unsupported ordinary example")
    if expected is None:
        pytest.skip("no observable result")
    if rule == "iterator":
        seed[index] = iter(seed[index])
    elif rule == "field":
        original = options[keyword]
        seed[index] = rename(seed[index],original,replacement)
        options[keyword] = replacement
        expected = rename(expected,original,replacement)
    elif rule == "singleton":
        seed[index] = seed[index][:1]
    elif rule == "empty":
        seed[index] = seed[index][:0]
    elif rule == "zero":
        seed[index] = type(seed[index])(0)
    try:
        actual = material(target(*seed,**options))
    except (ZeroDivisionError, IndexError, UnboundLocalError):
        raise
    except TypeError:
        if rule in ("iterator","field"):
            raise
        pytest.skip("unsupported boundary")
    except Exception:
        pytest.skip("not a supported contract")
    if rule in ("iterator","field"):
        assert actual == expected
"""


def generate(files, path, added, tests):
    """Return reproducible test text and metadata. Never execute a string here."""
    tree = parse(files.get(path, ""))
    if not tree:
        return "", {}
    defs = affected(tree, added)
    if not defs:
        return "", {}
    examples = {}
    text = [PREAMBLE]
    used = set()
    for name, args, kwargs in seeds(path, defs, files, tests):
        for variant in transformations(defs[name], args, kwargs):
            target = module(path)
            if "src/__init__.py" in files and path.startswith("src/"):
                target = "src." + target
            key = repr((target, name, args, kwargs, *variant))
            if key in used:
                continue
            used.add(key)
            ident = f"test_{variant[0]}_{len(used)}"
            text.append(f"def {ident}():\n    check{key}\n")
            examples[ident] = dict(function=name, rule=variant[0])
            if len(used) >= 24:
                break
        if len(used) >= 24:
            break
    return ("\n".join(text) if examples else ""), examples
