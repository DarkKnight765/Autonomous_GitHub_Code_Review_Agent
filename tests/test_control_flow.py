"""Counterexamples, safe failure modes and old/head execution parity."""

import ast
import difflib
from dataclasses import asdict

import pytest

from src.github_client.diff_parser import DiffParser
from src.review.control_flow import before, flow_findings
from src.review.execution import execute
from src.review.specialists import verify


def state(old, new):
    diff = "\n".join(difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm=""))
    chunk = asdict(DiffParser().parse(diff[diff.index("@@ ") :], file_path="demo.py"))
    return {"file_contents": {"demo.py": new}, "diff_chunks": [chunk]}


@pytest.mark.parametrize(
    "old,new,proof",
    [
        (
            "if x == 0: return 0\nreturn 20 // x",
            "if x < 0: return 0\nreturn 20 // x",
            "ZeroDivisionError",
        ),
        (
            "return 1 if x<=8 else 25 // (x-8)",
            "return 1 if x<8 else 25 // (x-8)",
            "ZeroDivisionError",
        ),
        ("return 1", "if x: n=2\nreturn n", "UnboundLocalError"),
        ("return x", "if x: return x", "returns None"),
        ("return x", "while x>0:\n    x=x//1\nreturn x", "loop state"),
        ("return int(x==0 or 8/x)", "return int(x!=0 or 8/x)", "ZeroDivisionError"),
    ],
)
def test_differential(old, new, proof):
    def src(body):
        return "def f(x:int) -> int:\n    " + body.replace("\n", "\n    ")

    inp = state(src(old), src(new))
    result = verify(inp)
    assert not result["errors"]
    (finding,) = result["findings"]
    assert proof in finding["body"] and finding["position"] > 0
    assert finding["reviewer"] == "flow" and finding["line"] > 1
    assert before(inp["diff_chunks"][0], src(new).splitlines()) == src(old)


def test_empty_list_and_prior_guard():
    old = "def front(xs: list[int]):\n    if not xs: return 0\n    return xs[0]"
    new = old.replace("if not xs", "if len(xs)<0")
    (finding,) = flow_findings(state(old, new))
    assert "IndexError" in finding["body"] and "[]" in finding["body"]
    assert not list(flow_findings(state(new, old)))


@pytest.mark.parametrize(
    "source,kind",
    [
        ("def price(x):\n    '''>>> price(3)\n    6\n    '''\n    return x + 2", "example"),
        ("def price(x):\n    return x + 2\nassert price(3) == 6", "example"),
        (
            "def tax(n:int):\n    '''Accepts a non-negative integer.'''\n    return 100/n",
            "lower bound",
        ),
        (
            "def choose(x):\n    if x: return 1\n    else: raise ValueError()\n    return 3",
            "unreachable",
        ),
        (
            "class A:\n    def method(self):\n        try: return self.val\n        except KeyError: return 4\n        def inner(): return 1",
            "unreachable",
        ),
    ],
)
def test_new_guarded_cases(source, kind):
    (finding,) = flow_findings(state("", source))
    assert kind in finding["title"]


@pytest.mark.parametrize(
    "body",
    [
        "return 9 // x",
        "return 4 if x == 0 else 1 // x",
        "if x==0: raise ValueError('bad value')\n    return 4",
        "while x > 0:\n        x -= 1\n    return x",
        "try: return 1 / x\n    except ZeroDivisionError: return 0",
        "return other(x)",
        "return x if x else 5",
        "return 3 ** 999999999",
        "return [1] * (10**14)",
        "return '%.999999999f' % 3",
        "return getattr(x,'value')",
        "return (x for x in [])",
        "return [0 for i in range(10**10)]",
        "return 4 if x else 7",
    ],
)
def test_no_new_failure_never_flags(body):
    inp = state("def f(x:int):\n    return 1 // x", "def f(x:int):\n    " + body)
    assert not list(flow_findings(inp))


def test_rejects_arbitrary_calls_even_in_examples(tmp_path):
    dest = tmp_path / "created"
    code = f"def f(x:int):\n    '''>>> f(0)\n    1\n    '''\n    return open({str(dest)!r}, 'w')"
    assert not list(flow_findings(state("", code)))
    assert not dest.exists()


def test_malformed_patch_threshold_and_unrelated_code(monkeypatch):
    a = "def f(x:int):\n    return 1"
    b = a.replace("1", "1//x")
    inp = state(a, b)
    inp["file_contents"]["demo.py"] = b + "+5"
    assert not list(flow_findings(inp))
    monkeypatch.setenv("MIN_CONFIDENCE", "0.95")
    assert not verify(state(a, b))["findings"]


def test_repeated_state_is_distinct_from_step_limit():
    def run(body):
        return execute(ast.parse("def f(n):\n    " + body).body[0], [4], set())

    assert run("while n:\n        n+=1") is None
    assert run("while n:\n        n=-n").error == "Cycle"
    assert run("return n<3 and 1/0").result is False
    assert run("return 9//0").error == "ZeroDivisionError"


def test_execution_matches_trusted_reference():
    def trusted(x: int):
        total = 0
        for i in range(abs(x)):
            if i % 2:
                total += i
            else:
                total -= i
        return total

    import inspect
    import textwrap

    fn = ast.parse(textwrap.dedent(inspect.getsource(trusted))).body[0]
    for i in range(-10, 11):
        assert execute(fn, [i], set()).result == trusted(i)


def test_untyped_comparison_and_opaque_bound_method():
    old = "class C:\n    def scale(self,x):\n        if x <= 11: return 0\n        return 7//(x-11)"
    new = old.replace("<=", "<")
    (report,) = flow_findings(state(old, new))
    assert "ZeroDivisionError" in report["body"] and "11" in report["body"]
    assert "object at" not in report["body"]
    # Reaching an unknown receiver invalidates the counterexample.
    blocked = new.replace("7//", "self.value//")
    assert not list(flow_findings(state(old, blocked)))


def test_defaults_supply_boundary_inputs():
    old = "def ratio(n=1):\n    return 2"
    (report,) = flow_findings(state(old, old + " // n"))
    assert "ZeroDivisionError" in report["body"]


def test_loop_exit_never_propagates_to_parent_block():
    src = "def f(xs):\n    for n in xs:\n        if n: break\n        else: continue\n    return 0"
    assert not list(flow_findings(state("", src)))
    bad = src.replace("    return 0", "        return 0")
    (report,) = flow_findings(state("", bad))
    assert report["title"] == "Statement is unreachable"


def test_pure_helpers_short_circuit_and_mutation_do_not_leak():
    src = """def visit(x):
    return 1 if x <= 1 else x*visit(x-1)
def f(xs):
    if any(n==0 or 4//n for n in xs):
        xs[0] += visit(3)
        xs.append(2)
        xs.sort()
    return xs"""
    helpers = {n.name: n for n in ast.parse(src).body}
    data = [0, 1]
    assert execute(helpers["f"], [data], set(), helpers).result == [1, 2, 6]
    assert data == [0, 1]


def test_inferred_contract_skips_constrained_domains_and_cycles():
    src = '''def cyclic_sort(xs):
    """Sorts the input list of n integers from 1 to n in-place."""
    if len(xs) > 2 and xs[0]==xs[1]: return xs
    return sorted(xs)'''
    assert not list(flow_findings(state("", src)))
    src = src.replace("of n integers from 1 to n in-place", "in ascending order")
    (report,) = flow_findings(state("", src))
    assert "ascending sort" in report["title"]
    assert not list(
        flow_findings(state("", src.replace(": return xs", ":\n        while True: pass")))
    )


def test_existing_finding_wins_on_the_same_line():
    from src.review.specialists import with_flow_checks

    inp = state("def f(x:int): return 2", "def f(x:int): return 2//x")
    prior = [{"file": "demo.py", "line": 1, "reviewer": "logic"}]
    assert with_flow_checks(inp, prior) == prior


def test_unsupported_recursion_and_helper_side_effects_abstain(tmp_path):
    destination = tmp_path / "should_not_exist"
    src = f"""def store(x):
    return open({str(destination)!r}, "w")
def call(x):
    return store(x)
def again(x):
    return again(x+1)"""
    helpers = {n.name: n for n in ast.parse(src).body}
    for name in ("call", "again"):
        assert execute(helpers[name], [1], set(), helpers) is None
    assert not destination.exists()
