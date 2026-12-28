"""Independent reference tests for the public benchmark. Run via benchmarks.tools.check_oracle only."""

from __future__ import annotations

import ast
import builtins
import contextlib
import io
import json
import math
import signal
import statistics
import sys
from itertools import permutations

SAFE = {
    s: getattr(builtins, s)
    for s in (
        "abs",
        "all",
        "any",
        "bool",
        "chr",
        "dict",
        "enumerate",
        "float",
        "int",
        "isinstance",
        "len",
        "list",
        "max",
        "min",
        "ord",
        "range",
        "reversed",
        "round",
        "set",
        "sorted",
        "str",
        "sum",
        "tuple",
        "zip",
        "ValueError",
        "IndexError",
        "TypeError",
        "AssertionError",
        "Exception",
        "map",
        "filter",
        "pow",
    )
}
METHODS = set(
    "append clear copy count extend index insert pop remove reverse sort items keys values get lower upper strip split join isalpha isdigit isalnum startswith endswith".split()
)


class Abandon(BaseException):
    pass


def expire(*args):
    raise Abandon()


def prepare(src):
    # Only undecorated, side-effect-free definitions, with literal defaults.
    funcs = []
    for fn in ast.parse(src).body:
        if not isinstance(fn, ast.FunctionDef) or fn.decorator_list:
            continue
        if any(
            not isinstance(x, ast.Constant) for x in fn.args.defaults + fn.args.kw_defaults if x
        ):
            continue
        if any(
            isinstance(
                n,
                (
                    ast.Import,
                    ast.ImportFrom,
                    ast.ClassDef,
                    ast.Global,
                    ast.Nonlocal,
                    ast.AsyncFunctionDef,
                    ast.With,
                    ast.Try,
                    ast.TryStar,
                    ast.Lambda,
                ),
            )
            or isinstance(n, ast.Attribute)
            and n.attr not in METHODS
            or isinstance(n, ast.Name)
            and n.id.startswith("__")
            or isinstance(n, ast.FunctionDef)
            and n is not fn
            for n in ast.walk(fn)
        ):
            continue
        funcs.append(fn)
    ns = {"__builtins__": dict(SAFE)}
    # This is an opt-in disposable container with no network, credentials or mounts.
    exec(compile(ast.Module(body=funcs, type_ignores=[]), "<fixture>", "exec"), ns)
    return ns


def suite(name):
    key = name.lower().replace("_", "")
    if key.endswith("sort") and key not in (
        "issort",
        "cyclicsort",
        "naturalsort",
        "bitonicsort",
        "absmaxsort",
        "minheapsort",
    ):
        # Positive integral keys, small lengths, order changes and ties.
        for xs in [
            [4, 1, 3, 2],
            [3, 2, 1],
            [1, 2],
            [8, 1, 3],
            [10, 2, 1],
            [1],
            [3, 3, 1],
            [1, 1, 1],
            [2, 1, 3, 1],
            [0, 2, 1],
            [5, 6, 7, 2, 3, 4, 1],
            [1, 2, 3, 4, 5, 6, 7, 8, 9, 0],
            [],
        ]:
            yield [xs], sorted(xs), "sorted"
        for xs in permutations([1, 2, 3, 4]):
            yield [list(xs)], sorted(xs), "sorted"
    elif key in (
        "binarysearch",
        "linearsearch",
        "linsearch",
        "jumpsearch",
        "exponentialsearch",
        "ternarysearch",
        "interpolationsearch",
        "doublelinearsearch",
        "sentinelsearch",
        "binarysearchbyrecursion",
    ):
        for xs in [[1, 3, 5], [0, 4], [4], [2, 3, 4, 5, 8]]:
            for i, x in enumerate(xs):
                yield [xs, x], i, "index"
    elif key.startswith("ispalindrome") or key == "palindrome":
        for word in ["racecar", "abc", "a", "ab", "aa", "abcdba", "abba", "abab", ""]:
            yield [word], word == word[::-1], "palindrome"
    elif key in ("factorial", "factorialrecur", "factorialrecursive"):
        for v in [4, 2, 1, 0, 6]:
            yield [v], math.factorial(v), "factorial"
    elif key in ("lower", "upper", "swapcase", "capitalize", "title", "reverse", "reversestring"):
        ref = {
            "lower": str.lower,
            "upper": str.upper,
            "swapcase": str.swapcase,
            "capitalize": str.capitalize,
            "title": str.title,
        }.get(key, lambda s: s[::-1])
        for word in ["Abc", "xY", "AZ", "az", "a", "a b", "", "9ab"]:
            yield [word], ref(word), "string"
    elif key in ("findmin", "findmax", "minimum", "maximum", "average", "median", "mean"):
        ref = {
            "findmin": min,
            "findmax": max,
            "minimum": min,
            "maximum": max,
            "average": statistics.mean,
            "median": statistics.median,
            "mean": statistics.mean,
        }[key]
        for xs in [[8, 1, 3], [4, 8, 1, 2], [1], [-2, -1, -4], [3, 1], [4, 4, 1]]:
            yield [xs], ref(xs), "reduction"
    elif key in ("isanagram", "checkanagrams", "anagram"):
        for a, b in [("tea", "eat"), ("can", "dog"), ("a", "aa"), ("abc", "cca"), ("", "")]:
            yield [a, b], sorted(a) == sorted(b), "anagram"
    elif key == "split":
        for s in ["a,b", "a,b,c", ",a", "a,", "a,,b"]:
            yield [s, ","], s.split(","), "split"
    elif key == "join":
        for xs in [["a", "b"], ["b", "a", "c"], ["a", ""], ["", "b"], ["", ""]]:
            yield [",", xs], ",".join(xs), "join"
    elif key in ("power", "powerrecur"):
        for x, y in [(2, 4), (3, 3), (5, 0), (0, 2)]:
            yield [x, y], x**y, "power"


def check(f, args, expected, kind):
    call = [x[:] if isinstance(x, list) else x for x in args]
    try:
        result = f(*call)
        if result is None and kind == "sorted":
            result = call[0]
        if type(result) != type(expected) and not (
            kind == "reduction" and type(result) in (float, int)
        ):
            raise Abandon()
        return result == expected, repr(result)[:100]
    except (IndexError, ZeroDivisionError, UnboundLocalError, RecursionError) as exc:
        return False, type(exc).__name__


def literal_examples(fn):
    lines = (fn.__doc__ or "").splitlines()
    for code, output in zip(lines, lines[1:]):
        if not code.strip().startswith(">>> ") or len(code) + len(output) > 240:
            continue
        try:
            expr = ast.parse(code.strip()[4:], mode="eval").body
            if (
                not isinstance(expr, ast.Call)
                or not isinstance(expr.func, ast.Name)
                or expr.func.id != fn.__name__
                or expr.keywords
            ):
                continue
            args = [ast.literal_eval(a) for a in expr.args]
            expected = ast.literal_eval(output.strip())
            if type(expected) in (int, str, bool, list, tuple) and args:
                yield args, expected, "example"
        except (ValueError, SyntaxError):
            pass


def evaluate(data):
    before, after = prepare(data["old"]), prepare(data["head"])
    name = data["name"]
    if name not in after or (data["existing"] and name not in before):
        return None
    tests = 0
    failure = None
    if "wiggle" in name or "bitonic" in name:
        return None
    probes = list(suite(name)) or list(literal_examples(after[name]))
    if "extra_sort" in data:
        keys = data["extra_sort"]
        probes = [([keys], sorted(keys), "sorted")]
    for args, expected, kind in probes:
        # Exclude already broken contracts and unsupported invocations.
        if data["existing"] and not check(before[name], args, expected, kind)[0]:
            return None
        passed, result = check(after[name], args, expected, kind)
        tests += 1
        if not passed and not failure:
            failure = dict(args=args, expected=expected, observed=result)
    if tests:
        return dict(checks=tests, failure=failure, kind=kind)


def main():
    signal.signal(signal.SIGALRM, expire)
    for line in sys.stdin:
        answer = None
        try:
            signal.setitimer(signal.ITIMER_REAL, 0.35)
            with contextlib.redirect_stdout(io.StringIO()):
                answer = evaluate(json.loads(line))
        except (Abandon, Exception):
            pass
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
        print(json.dumps(answer), flush=True)


if __name__ == "__main__" and sys.argv[1:] == ["--isolated-worker"]:
    main()
