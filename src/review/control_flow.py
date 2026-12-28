"""Find new control-flow errors with concrete, bounded Python counterexamples."""

from __future__ import annotations

import ast
import re
from itertools import chain, islice, product

from src.review.execution import OPAQUE, Unknown, bounded, execute


def before(chunk, head):
    """Reverse complete hunks, checking coordinates and text against the head."""
    base = []
    cursor = 0
    for h in chunk["hunks"]:
        old = [l["content"] for l in h["lines"] if l["line_type"] != "add"]
        new = [l["content"] for l in h["lines"] if l["line_type"] != "remove"]
        start = h["new_start"] - bool(new)
        if start < cursor or head[start : start + len(new)] != new:
            return None
        base.extend(head[cursor:start])
        if len(base) != h["old_start"] - bool(old):
            return None
        base.extend(old)
        cursor = start + len(new)
    return "\n".join(base + head[cursor:])


def functions(source):
    tree = ast.parse(source)
    hidden = set()
    for x in ast.walk(tree):
        if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
            hidden.add(x.id)
        elif isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            hidden.add(x.name)
        elif isinstance(x, ast.arg):
            hidden.add(x.arg)
        elif isinstance(x, ast.alias):
            if x.name == "*":
                raise Unknown()
            hidden.add(x.asname or x.name.split(".")[0])
    found = {}
    for fn in tree.body:
        if isinstance(fn, ast.FunctionDef):
            found[fn.name] = fn if fn.name not in found else None
        elif isinstance(fn, ast.ClassDef):
            for method in fn.body:
                if isinstance(method, ast.FunctionDef):
                    key = fn.name + "." + method.name
                    found[key] = method if key not in found else None
    # Standalone literal assertions in the same revision are independent oracles.
    checks = {}
    for stmt in tree.body:
        body = [stmt]
        if (
            isinstance(stmt, ast.If)
            and isinstance(stmt.test, ast.Compare)
            and isinstance(stmt.test.left, ast.Name)
            and stmt.test.left.id == "__name__"
        ):
            body = stmt.body
        for assertion in body:
            if not isinstance(assertion, ast.Assert):
                continue
            test = assertion.test
            if not (
                isinstance(test, ast.Compare)
                and len(test.ops) == 1
                and isinstance(test.ops[0], ast.Eq)
            ):
                continue
            call = test.left
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and not call.keywords:
                try:
                    args = [literal(x) for x in call.args]
                    expected = literal(test.comparators[0])
                    if expected is not None:
                        checks.setdefault(call.func.id, []).append(
                            (args, expected, assertion.lineno)
                        )
                except Unknown:
                    continue
    return found, hidden, checks


def eligible(fn):
    if not fn or fn.decorator_list or fn.end_lineno - fn.lineno > 150:
        return False
    a = fn.args
    if a.vararg or a.kwarg or a.kwonlyargs or len(a.args + a.posonlyargs) > 4:
        return False
    return not any(
        isinstance(n, (ast.Yield, ast.YieldFrom, ast.Global, ast.Nonlocal, ast.NamedExpr))
        for n in ast.walk(fn)
    )


def literal(n):
    if isinstance(n, (ast.List, ast.Tuple)):
        v = [literal(i) for i in n.elts]
        return bounded(tuple(v) if isinstance(n, ast.Tuple) else v)
    if isinstance(n, ast.Constant):
        return bounded(n.value)
    if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
        x = literal(n.operand)
        if type(x) in (int, float):
            return bounded(-x if isinstance(n.op, ast.USub) else x)
    raise Unknown()


def examples(fn):
    """Use only self-contained, single-line examples in this function's docstring."""
    doc = ast.get_docstring(fn, clean=False)
    if not doc:
        return
    lines = doc.splitlines()
    for offset, (a, b) in enumerate(zip(lines, lines[1:])):
        if not a.strip().startswith(">>> ") or not b.strip() or len(a) + len(b) > 360:
            continue
        try:
            call = ast.parse(a.strip()[4:], mode="eval").body
            if not (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Name)
                and call.func.id == fn.name
                and all(
                    k.arg == p.arg for k, p in zip(call.keywords, fn.args.args[len(call.args) :])
                )
                and len(call.keywords) <= len(fn.args.args) - len(call.args)
                and (not call.keywords or not fn.args.posonlyargs)
            ):
                continue
            inputs = [literal(x) for x in call.args]
            inputs.extend(literal(k.value) for k in call.keywords)
            total = len(fn.args.posonlyargs + fn.args.args)
            missing = total - len(inputs)
            if not 0 <= missing <= len(fn.args.defaults):
                continue
            if missing:
                inputs.extend(literal(x) for x in fn.args.defaults[-missing:])
            answer = literal(ast.parse(b.strip(), mode="eval").body)
            if answer is None or "# doctest" in a:
                continue
            yield inputs, answer, fn.body[0].lineno + offset
        except (Unknown, SyntaxError, ValueError, RecursionError):
            continue


def boundaries(fn, examples):
    """Vary one input at a time around thresholds and representative values."""
    args = fn.args.posonlyargs + fn.args.args
    if not args:
        yield []
        return
    seeds = [1, 0, -1, 2, -2]
    inferred = {}
    defaults = {}
    for arg, default in zip(reversed(args), reversed(fn.args.defaults)):
        try:
            defaults[arg.arg] = literal(default)
        except Unknown:
            pass
    for n in ast.walk(fn):
        if isinstance(n, ast.Compare):
            if isinstance(n.left, ast.Name) and len(n.comparators) == 1:
                try:
                    constant = literal(n.comparators[0])
                    if type(constant) in (int, str, float, bool):
                        inferred.setdefault(n.left.id, set()).add(type(constant).__name__)
                except Unknown:
                    pass
            for x in [n.left, *n.comparators]:
                try:
                    k = literal(x)
                except Unknown:
                    continue
                if type(k) == int and abs(k) <= 10000:
                    seeds.extend([k, k - 1, k + 1])
    probes = []
    for i, arg in enumerate(args):
        kind = arg.annotation
        if isinstance(kind, ast.Subscript):
            kind = kind.value
        name = kind.id if isinstance(kind, ast.Name) else ""
        sample = next((v[i] for v, _, _ in examples if v[i] is not None), None)
        if not name or name not in (
            "int",
            "float",
            "bool",
            "list",
            "str",
            "List",
            "Sequence",
            "tuple",
            "Tuple",
        ):
            name = type(sample).__name__
        if name == "NoneType" and not arg.annotation:
            hints = inferred.get(arg.arg, set())
            if defaults.get(arg.arg) is not None:
                name = type(defaults[arg.arg]).__name__
            elif len(hints) == 1:
                name = next(iter(hints))
        if name in ("int", "float"):
            values = list(dict.fromkeys(seeds))[:16]
            if name == "float":
                values = [float(k) for k in values] + [-0.5, 0.5]
        elif name in ("list", "List", "Sequence", "tuple", "Tuple"):
            values = [[1], [], [0], [1, 2], [2, 1], [1, 1], [-1, 0, 1]]
            if name.lower() == "tuple":
                values = [tuple(v) for v in values]
        elif name == "str":
            values = ["a", "", "ab", "0", " "]
        elif name == "bool":
            values = [True, False]
        elif arg.arg in defaults:
            values = [defaults[arg.arg]]
        else:
            values = [OPAQUE]
        if arg.arg in defaults and defaults[arg.arg] not in values:
            values.insert(0, defaults[arg.arg])
        probes.append(values)
    if all(v[0] is OPAQUE for v in probes):
        return
    baseline = list(examples[0][0]) if examples else [v[0] for v in probes]
    for i, values in enumerate(probes):
        for v in values:
            yield [*baseline[:i], v, *baseline[i + 1 :]]
    yield from (list(v) for v in product(*(p[:3] for p in probes)))


def terminal(stmts, added, loop=False):
    """Return a changed, unreachable statement or the terminating line, if proven."""
    end = None
    for s in stmts:
        if end:
            if not isinstance(s, (ast.Pass, ast.Expr)) and (s.lineno in added or end in added):
                return (s.lineno if s.lineno in added else end, end, s.lineno), None
            continue
        if isinstance(s, (ast.Return, ast.Raise)):
            end = s.lineno
        elif loop and isinstance(s, (ast.Break, ast.Continue)):
            end = s.lineno
        elif isinstance(s, (ast.For, ast.While, ast.AsyncFor)):
            # An exit ends the current iteration only. It says nothing about the
            # path following the loop (including a loop with zero iterations).
            hit, _ = terminal(s.body, added, True)
            if hit:
                return hit, None
        elif isinstance(s, ast.If):
            left, lt = terminal(s.body, added, loop)
            right, rt = terminal(s.orelse, added, loop)
            if left or right:
                return left or right, None
            if lt and rt:
                end = s.lineno
        elif isinstance(s, ast.Try) and not s.finalbody and not s.orelse:
            exits = [
                terminal(block, added, loop) for block in [s.body, *[h.body for h in s.handlers]]
            ]
            for hit, _ in exits:
                if hit:
                    return hit, None
            if all(t for _, t in exits):
                end = s.lineno
    return None, end


def display(x):
    if type(x) in (list, tuple) and any(item is OPAQUE for item in x):
        return "(" + ", ".join("…" if item is OPAQUE else display(item) for item in x) + ")"
    return repr(x)[:100].replace(chr(96), "'").replace("@", "＠")


def contracts(fn):
    """Only common, unambiguous public operations with a reference implementation."""
    name = fn.name.lower()
    doc = (ast.get_docstring(fn) or "").lower()
    args = fn.args.posonlyargs + fn.args.args
    if (
        len(args) == 2
        and "search" in name
        and "search" in doc
        and "index" in doc
        and not re.search(r"tree|rotated|matrix|bitonic|descending|decreasing|substring", doc)
    ):
        # Only successful searches for values present exactly once in sorted input.
        yield (
            "search index",
            list.index,
            [([1, 3, 5], 3), ([1, 2, 3], 1), ([1, 2, 3], 3), ([1], 1), ([0, 1], 0), ([0, 1], 1)],
            None,
        )
    if (
        len(args) == 2
        and name in ("split", "join")
        and doc
        and not re.search("strip|non.empty|skip|discard|whitespace|collapse|ignore", doc)
    ):
        if name == "split" and "split" in doc:
            yield (
                "field splitting",
                str.split,
                [("a,b", ","), ("a:b:c", ":"), ("a:", ":"), (",a", ","), ("a,,b", ",")],
                None,
            )
        if name == "join" and len(list(examples(fn))) >= 2:
            yield (
                "string joining",
                str.join,
                [
                    (",", ["a", "b"]),
                    (":", ["a", "b", "c"]),
                    (":", ["", "a"]),
                    (",", ["a", ""]),
                    (",", ["", ""]),
                ],
                None,
            )
    if not args or len(args) - len(fn.args.defaults) > 1 or name.startswith("_"):
        return
    try:
        defaults = (
            [literal(d) for d in fn.args.defaults[-(len(args) - 1) :]] if len(args) > 1 else []
        )
    except Unknown:
        return
    if re.search(
        r"descending|decreasing|unique|distinct|strictly|permutation|no duplicates|reverse order|nonempty|non-empty|length at least|partial order|special case|"
        r"\b(?:from|between)\s+\d+\s+(?:to|and)\s+\w+|\brange\s*[\[\(]",
        doc,
    ):
        return
    if (
        re.search(r"(^|_)sort($|_)", name)
        and re.search(r"sort|ascending", doc)
        and not re.search(
            r"topological|lexicographic|colors|binary array|wave|three.way|in.place only|alternate|zig.zag",
            doc,
        )
    ):
        # Verify the inferred ascending order on non-trivial examples first.
        trials = [
            [3, 1, 2],
            [2, 1],
            [2, 2, 1],
            [10, 1, 2],
            [2, 3, 1],
            [4, 3, 2, 1],
            [3, 1, 3, 1],
            [2, 4, 1, 5, 3, 0],
            [0, 2, 3, 4, 5, 6, 1],
            [6, 1, 2, 3, 4, 5, 0],
            [],
        ]
        yield "ascending sort", sorted, trials, defaults
    if (
        "palindrome" in name
        and re.search(r"palindrome", doc)
        and not re.search("longest|substring|partition|subsequence|permutation", name)
    ):
        yield (
            "palindrome",
            lambda s: s == s[::-1],
            ["aba", "abc", "ab", "a", "aa", "aaba", "abba"],
            defaults,
        )
    if (
        name in ("factorial", "factorial_recursive", "factorial_iterative")
        and "factorial" in doc
        and not re.search("positive|greater than zero|strictly", doc)
    ):
        from math import factorial

        yield "factorial", factorial, [3, 5, 0, 1, 2, 4, 6], defaults
    if name in ("upper", "lower", "swap_case", "swapcase", "capitalize", "title") and doc:
        standard = {
            "upper": str.upper,
            "lower": str.lower,
            "swap_case": str.swapcase,
            "swapcase": str.swapcase,
            "capitalize": str.capitalize,
            "title": str.title,
        }[name]
        yield "case conversion", standard, ["aB", "Abc", "A", "Z", "z", "a", "a b", ""], defaults
    if (
        name
        in ("minimum", "maximum", "find_min", "find_max", "average", "mean", "median", "sum_list")
        and doc
    ):
        import statistics

        standard = {
            "minimum": min,
            "maximum": max,
            "find_min": min,
            "find_max": max,
            "mean": statistics.mean,
            "average": statistics.mean,
            "median": statistics.median,
            "sum_list": sum,
        }[name]
        yield (
            "numeric reduction",
            standard,
            [[3, 2, 1], [1, 2, 3], [1], [2, 2], [1, 3, 2, 3], [0, 1]],
            defaults,
        )


def property_failure(fn, prior, added, hidden, old_hidden, run):
    for rule, reference, inputs, defaults in contracts(fn):
        if prior and not any(r[0] == rule for r in contracts(prior)):
            continue
        for i, x in enumerate(inputs):
            expected = reference(x) if defaults is not None else reference(*x)
            args = [x, *defaults] if defaults is not None else list(x)
            out = run(fn, args, hidden)
            if (
                out
                and not out.error
                and type(out.result) is type(expected)
                and out.result == expected
            ):
                continue
            if i < 2:
                break
            if not prior and not x and out and out.error:
                continue
            if not out or (not out.error and type(out.result) != type(expected)):
                continue
            if prior:
                if ast.dump(prior.args) != ast.dump(fn.args):
                    continue
                old = run(prior, args, old_hidden)
                if not old or old.error or old.result != expected:
                    continue
            lines = [n for n in out.path if n in added]
            if not lines:
                continue
            if out.error == "Cycle":
                continue
            result = out.error or display(out.result)
            return (
                lines[-1],
                "Boundary case breaks " + rule,
                (
                    f"{fn.name}({', '.join(display(arg) for arg in args)}) gives {result}. Expected {display(expected)} for {rule}. "
                    "Check this input alongside the ordinary cases."
                ),
                f"Both ordinary examples match the reference. Execution diverges at {display(x)}.",
            )


def diagnose(
    fn, prior, added, hidden, old_hidden, coverage=None, checks=(), helpers=None, old_helpers=None
):
    def run(func, args, names):
        out = execute(func, args, names, helpers if func is fn else old_helpers)
        if coverage is not None:
            key = "executed" if out else "unsupported"
            coverage[key] = coverage.get(key, 0) + 1
        return out

    unreachable, _ = terminal(fn.body, added)
    if unreachable:
        anchor, stop, dead = unreachable
        return (
            anchor,
            "Statement is unreachable",
            (
                f"Every path through line {stop} leaves this block of {fn.name} before line {dead}. "
                "Move the unreachable statement before the exit or correct its indentation."
            ),
            f"All branches terminate at line {stop}. No path reaches line {dead}.",
        )
    samples = list(
        islice(
            chain(
                examples(fn),
                (x for x in checks if len(x[0]) == len(fn.args.posonlyargs + fn.args.args)),
            ),
            12,
        )
    )
    unchanged = prior and ast.dump(fn.args) == ast.dump(prior.args)
    for args, expected, example in samples:
        result = run(fn, args, hidden)
        if not result or (not result.error and result.result == expected):
            continue
        # Only report faithful literal examples. Ignore floats rounded for presentation.
        if not result.error and (isinstance(expected, float) or isinstance(result.result, float)):
            continue
        edited = [n for n in (example, example + 1) if n in added]
        previous = run(prior, args, old_hidden) if unchanged else None
        if prior and not edited and (not previous or previous.error or previous.result != expected):
            continue
        hit = [n for n in result.path if n in added] or edited
        if hit:
            actual = result.error or display(result.result)
            return (
                hit[-1],
                "Implementation disagrees with its example",
                (
                    f"The example on line {example} expects {display(expected)} for {fn.name}{display(tuple(args))}. "
                    f"This path produces {actual}. Reconcile the implementation and example."
                ),
                f"Example at line {example}, execution reached line {result.line}.",
            )
    discrepancy = property_failure(fn, prior, added, hidden, old_hidden, run)
    if discrepancy:
        return discrepancy
    if not prior:
        # Accept zero only when an explicit lower bound includes it.
        parameters = fn.args.posonlyargs + fn.args.args
        if len(parameters) == 1 and re.search(
            r"\bnon[- ]?negative (?:int(?:eger)?|number)s?\b", ast.get_docstring(fn) or "", re.I
        ):
            result = run(fn, [0], hidden)
            if result and result.error:
                hit = [n for n in result.path if n in added]
                if hit:
                    return (
                        hit[-1],
                        "Documented lower bound fails",
                        (
                            f"{fn.name}(0) reaches {result.error} at line {result.line}. "
                            "The documented non-negative domain includes zero. Handle that boundary explicitly."
                        ),
                        "Execution at the inclusive lower bound reaches a failing path.",
                    )
        return None
    if not unchanged or ast.get_docstring(fn) != ast.get_docstring(prior):
        return None
    seen = set()
    for args in islice(boundaries(fn, samples), 48):
        key = display(args)
        if key in seen:
            continue
        seen.add(key)
        new = run(fn, args, hidden)
        if not new:
            continue
        missing_return = (
            not new.error
            and new.result is None
            and isinstance(fn.returns, ast.Name)
            and fn.returns.id in ("int", "float", "bool", "str", "list", "tuple")
            and prior.returns is not None
            and ast.dump(fn.returns) == ast.dump(prior.returns)
        )
        if not new.error and not missing_return:
            continue
        hit = [n for n in new.path if n in added]
        if not hit:
            continue
        old = run(prior, args, old_hidden)
        if not old or old.error or old.result is None:
            continue
        if any(v is OPAQUE for v in args) and not any(v is not OPAQUE for v in args):
            continue
        # Do not extrapolate from coercions or invalid input strings.
        if any(type(v) == str and v for v in args):
            continue
        failure = (
            "returns None despite its return annotation"
            if missing_return
            else "repeats the same loop state"
            if new.error == "Cycle"
            else f"raises {new.error}"
        )
        return (
            hit[-1],
            "Boundary input no longer completes",
            (
                f"{fn.name}{display(tuple(args))} previously returned {display(old.result)}. "
                f"The changed path {failure} at line {new.line}. Check the guard for this input."
            ),
            f"Same input on both revisions. Head trace ends at lines {', '.join(map(str, new.path[-8:]))}.",
        )
    return None


def flow_findings(state, coverage=None):
    """At most one proof per function, with bounded aggregate work per review."""
    left = 60
    for chunk in state.get("diff_chunks", []):
        path = chunk["file_path"]
        source = state.get("file_contents", {}).get(path, "")
        if not path.endswith(".py") or not source or len(source) > 250000:
            continue
        lines = source.splitlines()
        try:
            previous = before(chunk, lines)
            if previous is None:
                continue
            current, hidden, tests = functions(source)
            old, old_hidden, _ = functions(previous)
            helpers = {k: v for k, v in current.items() if "." not in k and eligible(v)}
            old_helpers = {k: v for k, v in old.items() if "." not in k and eligible(v)}
            changes = [l for h in chunk["hunks"] for l in h["lines"]]
            removed = {l["content"] for l in changes if l["line_type"] == "remove"}
            added = {
                l["new_line_number"]: l["diff_position"]
                for l in changes
                if l["line_type"] == "add" and l["content"] not in removed
            }
            for name, fn in current.items():
                if not fn or not any(fn.lineno <= i <= fn.end_lineno for i in added):
                    continue
                if not eligible(fn) or (name in old and not eligible(old[name])):
                    # Structural reachability does not require executing a callable.
                    if not terminal(fn.body, added)[0]:
                        continue
                left -= 1
                if left < 0:
                    return
                if coverage is not None:
                    coverage["functions"] = coverage.get("functions", 0) + 1
                finding = diagnose(
                    fn,
                    old.get(name),
                    added,
                    hidden,
                    old_hidden,
                    coverage,
                    tests.get(name, ()),
                    helpers,
                    old_helpers,
                )
                if finding:
                    line, title, body, evidence = finding
                    yield dict(
                        file=path,
                        line=line,
                        position=added[line],
                        source_line=lines[line - 1].strip(),
                        reviewer="flow",
                        confidence=0.9,
                        severity="medium",
                        category="bug",
                        title=title,
                        body=body,
                        evidence=evidence,
                    )
        except (SyntaxError, RecursionError, ValueError, Unknown, OverflowError):
            continue
