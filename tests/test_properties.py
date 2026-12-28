"""False-alert gates and behavior of the executable test templates."""

import pytest

from isolated_worker.properties import iterator_contract, plans
from isolated_worker.property_runtime import check
from isolated_worker.property_suite import TEST, assess, render
from src import execution_bridge as bridge


@pytest.mark.parametrize(
    "desc,valid",
    [
        ("Slice a sequence. For other iterable inputs see another function.", False),
        ("Count values in the *src* iterable.", True),
        ("Copy iterable src.", True),
        ("Accept an iterable src only if it is sliceable.", False),
        ("Another iterable parameter can be supplied.", False),
    ],
)
def test_iterator_contract_requires_a_parameter_specific_promise(desc, valid):
    assert iterator_contract(f'def f(src):\n    """{desc}"""', "f") is valid


def test_declarations_do_not_replace_working_parent_evidence():
    source = 'def chunked(xs, n):\n    """Yield chunks."""\n    return [xs]\n'
    assert plans(None, source, {1})[0]["basis"] == "new"
    for before in ("from base import chunked", source, "chunked = old", "from base import *"):
        assert plans(before, source, {3})[0]["basis"] == "paired"
    assert not plans("(", source, {1})
    assert not plans(None, source, {4})


def test_docstrings_accept_only_literal_examples(tmp_path):
    path = tmp_path / "unexpected"
    source = f'''def clone(xs):
    """Copy an iterable.
    >>> clone(open({str(path)!r}, "w"))
    [3]
    >>> clone([3, 4])
    [3, 4]
    >>> clone([9])
    [9]
    """
    return list(xs)
'''
    rules = plans(None, source, {1})
    assert {r["rule"] for r in rules} == {"examples", "iteration"}
    body = render("pkg", rules)
    assert "unexpected" not in body and not path.exists()
    assert body == render("pkg", rules)


def test_unrelated_changes_and_ambiguous_methods_are_excluded():
    old = "class Cache(Base):\n    pass"
    source = '''class Cache(Base):
    """Seek relative to the active position."""
    def __next__(self): pass
    def seek(self, index): pass
    def relative_seek(self, n): pass
'''
    assert plans(old, source, {5})[0]["basis"] == "paired"
    assert not plans(old, source, {2})


def outcome(status="failed", line=9, control="passed"):
    return {
        TEST + "::test_control_0": [control, 8, 1],
        TEST + "::test_law_0_0": [status, line, 1],
    }


def assess_sequence(basis, *runs):
    stream = iter(runs)
    return assess(
        [{"basis": basis, "rule": "cursor"}], {}, {}, {9, 10}, lambda files, lines: next(stream)
    )["confirmed"]


def test_new_api_requires_positive_controls_and_same_repeated_line():
    assert assess_sequence("new", outcome(), outcome())
    for bad in (None, {}, outcome(line=10), outcome("passed"), outcome(control="skipped")):
        assert not assess_sequence("new", outcome(), bad)
    assert not assess_sequence("new", outcome(line=11))
    assert not assess_sequence("new", outcome("skipped"))


def test_existing_and_extended_apis_have_distinct_gates():
    good = outcome("passed")
    bad = outcome()
    assert assess_sequence("paired", good, bad, good, bad)
    assert not assess_sequence("paired", bad, bad)
    assert not assess_sequence("paired", good, bad, None, bad)
    assert not assess_sequence("extended", None, bad)
    assert not assess_sequence("extended", good, bad)
    unsupported = outcome("skipped", control="skipped")
    assert assess_sequence("extended", unsupported, bad, unsupported, bad)


class BrokenStack:
    def __init__(self):
        self.items = []
        self.removed = False

    def push(self, value):
        self.items.append(value + int(self.removed))

    def pop(self):
        self.removed = True
        return self.items.pop()


def broken_sort(values):
    return sorted(set(values)) if len(values) == 5 else sorted(values)


@pytest.mark.parametrize(
    "symbol,rule,sample", [("BrokenStack", "stack", None), ("broken_sort", "ordering", 5)]
)
def test_models_distinguish_ordinary_inputs_from_counterexamples(symbol, rule, sample):
    plan = {"symbol": symbol, "rule": rule, "seeds": []}
    check(__name__, plan, True)
    with pytest.raises(AssertionError):
        check(__name__, plan, False, sample)


def test_new_api_evidence_does_not_claim_a_working_parent(monkeypatch):
    monkeypatch.setenv("MIN_CONFIDENCE", "0.8")
    anchor = bridge.Anchor(file="pkg.py", line=4, kind="cursor", basis="new")
    receipt = bridge.Receipt(
        pr=1,
        run=5,
        head="b" * 40,
        base="a" * 40,
        paired=0,
        tested=1,
        generated=0,
        findings=[anchor],
        property_plans=1,
        checked_properties=1,
    )
    line = dict(line_type="add", new_line_number=4, diff_position=2, content="    self.seek(i)")
    state = dict(
        pr_number=1,
        expected_head=receipt.head,
        repo=bridge.REPO,
        pr_metadata=dict(base_sha=receipt.base, head_sha=receipt.head),
        diff_chunks=[dict(file_path="pkg.py", hunks=[dict(lines=[line])])],
    )
    (finding,) = bridge.incorporate(state, receipt)["findings"]
    assert "new" in finding["body"] and "merge base" not in finding["body"]
    receipt.checked_properties = 0
    assert not bridge.incorporate(state, receipt)["findings"]
