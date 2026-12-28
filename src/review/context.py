"""Line-centered source windows and same-class Python references for patch review."""

from __future__ import annotations

import ast
import re
from functools import lru_cache
from pathlib import PurePosixPath


@lru_cache(maxsize=1)
def encoding():
    import tiktoken

    return tiktoken.get_encoding("cl100k_base")


def trim(value, budget):
    enc = encoding()
    return enc.decode(enc.encode_ordinary(value)[:budget])


def source_context(source, line, budget=650):
    """Center a bounded window on the actual line even in long files."""
    lines = source.splitlines()
    if not 1 <= line <= len(lines):
        return ""
    i = line - 1
    enc = encoding()
    middle = enc.encode_ordinary(lines[i])[:budget]
    left = enc.encode_ordinary("\n".join(lines[max(0, i - 24) : i])[-8000:] + "\n")
    right = enc.encode_ordinary("\n" + "\n".join(lines[i + 1 : i + 25])[:8000])
    remaining = budget - len(middle)
    take = max(remaining // 2, remaining - len(right))
    prefix = left[-take:] if take else []
    return enc.decode(prefix + middle + right[: remaining - len(prefix)])


def matching_tests(chunks, path):
    """Show the verifier tests actually modified alongside a Python module."""
    src = PurePosixPath(path)
    if src.suffix != ".py" or src.name.startswith("test_"):
        return ""
    choices = {"test_" + src.name, src.stem + "_test.py"}
    for chunk in chunks:
        test = PurePosixPath(chunk["file_path"])
        if test.name in choices and chunk.get("formatted"):
            return trim(chunk["formatted"], 480)
    return ""


def local_helpers(source, line, diff):
    """Resolve direct calls to self in either side of a Python hunk without running code."""
    if not source or len(source) > 250000 or "self." not in diff:
        return ""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return ""
    containers = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.lineno <= line <= node.end_lineno
    ]
    if not containers:
        return ""
    owner = min(containers, key=lambda c: c.end_lineno - c.lineno)
    methods = {
        n.name: n for n in owner.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    seen = set()
    lines = source.splitlines()
    parts = []
    pending = [diff]
    while pending and len(parts) < 3:
        for name in re.findall(r"\bself\.(\w+)\s*\(", pending.pop(0)):
            fn = methods.get(name)
            if not fn or name in seen or fn.lineno <= line <= fn.end_lineno:
                continue
            seen.add(name)
            snippet = "\n".join(lines[fn.lineno - 1 : min(fn.end_lineno, fn.lineno + 25)])
            parts.append(snippet)
            pending.append(snippet)
            if len(parts) >= 3:
                break
    return trim("\n\n".join(parts), 420)
