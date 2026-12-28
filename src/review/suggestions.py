"""Conservative equivalence checks on proposed single-line Python replacements."""

from __future__ import annotations

import ast
import re

# Python identity and membership negations have complementary semantics. Equality
# and ordering cannot be treated this way for arbitrary user-defined operators.
NEGATIVE = {ast.IsNot: ast.Is, ast.NotIn: ast.In}


def _positive(test):
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return test.operand
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and type(test.ops[0]) in NEGATIVE:
        return ast.Compare(
            left=test.left, ops=[NEGATIVE[type(test.ops[0])]()], comparators=test.comparators
        )
    return None


def _canonical(statement):
    """Normalize conditionals only where a predicate is evaluated for truth."""
    for node in ast.walk(statement):
        if isinstance(node, (ast.If, ast.IfExp)):
            while (positive := _positive(node.test)) is not None:
                node.test = positive
                node.body, node.orelse = node.orelse, node.body
    return ast.dump(statement, include_attributes=False)


def equivalent(source, replacement):
    """Compare one statement or a loop header. Do not execute contributor code."""

    def parse(line):
        line = line.strip()
        if not line or "\n" in line or len(line) > 3000:
            return None
        if line.startswith("for ") and line.endswith(":"):
            line += "\n    pass"
        tree = ast.parse(line)
        if len(tree.body) == 1 and not isinstance(tree.body[0], (ast.If, ast.Try)):
            return _canonical(tree)
        return None

    try:
        original = parse(source)
        return original is not None and original == parse(replacement)
    except (ValueError, SyntaxError, RecursionError):
        return False


def no_op_suggestion(item):
    """Reject only an explicit replacement for the cited line, never generic prose."""
    if not item["file"].endswith(".py"):
        return False
    source = item["source_line"].strip()
    fix = (item.get("suggested_fix") or "").strip()
    # An explicit replacement takes precedence over supporting illustrations.
    if fix and "\n" not in fix:
        return equivalent(source, fix)
    for block in re.findall(r"```(?:diff|python|py)?\s*\n(.*?)\n```", item["body"], re.S):
        lines = block.splitlines()
        if (
            len(lines) == 2
            and lines[0].startswith("-")
            and lines[1].startswith("+")
            and lines[0][1:].strip() == source
            and equivalent(source, lines[1][1:])
        ):
            return True
    return False
