"""Positive counterexamples and near misses for the live Python specialist."""

import json
from dataclasses import asdict
from textwrap import dedent

import pytest

from benchmarks.tools.replay_history import evaluate
from src.github_client.diff_parser import DiffParser, format_diff_for_review
from src.review import specialists


def state(source, *, start=1, removed=None):
    source = dedent(source).lstrip()
    lines = source.splitlines()
    changes = [" " + line for line in lines[: start - 1]]
    if removed:
        changes.append("-" + removed)
    changes.extend("+" + line for line in lines[start - 1 :])
    patch = f"@@ -1,{start - 1 + int(bool(removed))} +1,{len(lines)} @@\n" + "\n".join(changes)
    parsed = DiffParser().parse(patch, file_path="util.py")
    chunk = asdict(parsed)
    chunk["formatted"] = format_diff_for_review(parsed)
    return {"public": True, "file_contents": {"util.py": source}, "diff_chunks": [chunk]}


MAP = """
def render(items, *, transform=None):
    return map(transform, items) if transform else items
"""
CALL = """
class Box:
    def __init__(self, check=None):
        self.pred = check or (lambda item: True)
    def valid(self, item):
        return self.pred(item)
"""
RAISE = """
def empty(problem=None, /):
    raise problem or ValueError("empty")
"""
DELEGATE = """
def flatten(item):
    try:
        yield from item
    except TypeError:
        yield item
"""


@pytest.mark.parametrize(
    "code,line,word",
    [
        (MAP, 2, "callback"),
        (CALL, 3, "callback"),
        (RAISE, 2, "exception"),
        (DELEGATE, 3, "Iteration"),
    ],
)
def test_new_findings_reach_the_verifier_and_replay(monkeypatch, code, line, word):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "offline-test")
    monkeypatch.setenv("MIN_CONFIDENCE", "0.8")
    inp = state(code)
    (finding,) = specialists.verify(inp, complete=lambda **kw: pytest.fail("unexpected inference"))[
        "findings"
    ]
    assert finding["line"] == line and word in finding["title"] and finding["position"] > 0
    assert (
        finding["evidence"]
        and finding["source_line"] == inp["file_contents"]["util.py"].splitlines()[line - 1].strip()
    )
    (recorded,) = evaluate(inp, lambda **kwargs: '{"findings":[]}')
    assert recorded["line"] == line and recorded["kept"]


@pytest.mark.parametrize(
    "code",
    [
        MAP.replace("if transform", "if transform is not None"),
        MAP.replace("transform=None", "transform=False"),
        MAP.replace("transform=None", "transform: bool | None=None"),
        MAP.replace("else items", "else []"),
        MAP.replace("    return", "    transform = str\n    return"),
        MAP.replace("    return", '    """A falsey transform disables mapping."""\n    return'),
        "map = custom\n" + MAP,
        CALL.replace("self.pred(item)", "self.other(item)"),
        CALL.replace("check or", "check if check is not None else"),
        RAISE.replace("problem or", "problem if problem is not None else"),
        RAISE.replace("problem=None", "problem=ValueError"),
        DELEGATE.replace("yield item", "raise"),
        DELEGATE.replace("yield item", "yield None"),
        DELEGATE.replace("except TypeError", "except ValueError"),
        DELEGATE.replace("yield from item", "it = iter(item)").replace(
            "yield item", "yield item\n    else:\n        yield from it"
        ),
        "TypeError = Custom\n" + DELEGATE,
        "def broken(",
    ],
)
def test_near_misses_are_silent(code):
    assert specialists.verify(state(code))["findings"] == []


def test_anchor_removed_unchanged_or_mismatched():
    assert not specialists.verify(state(MAP + "    pass\n", start=3))["findings"]
    assert not specialists.verify(state(MAP, start=2, removed=MAP.splitlines()[-1].strip()))[
        "findings"
    ]
    inp = state(MAP)
    inp["file_contents"]["util.py"] = inp["file_contents"]["util.py"].replace("return ", "return  ")
    assert not specialists.verify(inp)["findings"]


def test_previous_diagnosis_wins_and_confidence_floor_still_applies(monkeypatch):
    inp = state(MAP)
    item = dict(
        file="util.py",
        line=2,
        title="Existing",
        body="Check the callback",
        severity="high",
        reviewer="logic",
        source_line=MAP.splitlines()[-1].strip(),
    )
    answer = json.dumps(dict(keep=True, confidence=0.98, reason="Valid callback is skipped"))
    result = specialists.verify({**inp, "candidates": [item]}, complete=lambda **kw: answer)
    assert [f["title"] for f in result["findings"]] == ["Existing"]
    monkeypatch.setenv("MIN_CONFIDENCE", "0.95")
    assert not specialists.verify(inp)["findings"]
