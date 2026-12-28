"""The evaluation runs without production credentials and never publishes a review."""

from __future__ import annotations

import json

import pytest

from benchmarks.tools import replay_history as replay
from benchmarks.tools.score_history import annotate, rate, score
from src.config import Settings
from src.review import context, suggestions
from src.review import specialists as reviewers

CASES = [{"id": "a", "defect": "aaa", "fix": "bbb"}, {"id": "b", "defect": "ccc", "fix": "ddd"}]


def finding(label, kept=True, index=0):
    return dict(id=index, label=label, title="Test", evidence="Upstream test", line=1, kept=kept)


def test_targets_false_alarms_and_comment_precision_have_different_denominators():
    run = {
        "rows": [
            dict(id="a-defect", sha="aaa", findings=[finding("target"), finding("other", index=1)]),
            dict(id="a-fix", sha="bbb", findings=[finding("false"), finding("false", index=1)]),
            dict(id="b-defect", sha="ccc", findings=[finding("target", False)]),
            dict(id="b-fix", sha="ddd", findings=[finding("other")]),
        ]
    }
    stats = score(run, CASES)
    assert stats["fix_false_positive_rate"]["value"] == 0.5
    assert stats["false_discovery_share"]["value"] == 0.4
    assert stats["precision"]["value"] == 0.6
    assert stats["recall"]["value"] == 0.5
    assert score(run, CASES, verified=False)["recall"]["value"] == 1


def test_incomplete_and_unresolved_cannot_look_clean():
    run = {
        "rows": [
            dict(id="a-fix", sha="bbb", findings=[finding("uncertain")]),
            dict(id="b-fix", sha="ddd", error="Timed out"),
        ]
    }
    stats = score(run, CASES)
    assert stats["fix_false_positive_rate"]["value"] is None
    assert stats["recall"]["value"] is None and stats["precision"]["value"] is None
    assert stats["completed"] == 1 and stats["failed"] == ["b-fix"]
    assert stats["missing"] == ["a-defect", "b-defect"]
    assert stats["inconclusive_fixes"] == ["a-fix"]
    assert rate(0, 8)["interval"][1] == pytest.approx(0.3244, abs=0.0001)


@pytest.mark.parametrize(
    "problem", ["duplicate", "unknown", "unlabeled", "wrong_sha", "wrong_side"]
)
def test_scoring_rejects_corrupt_ledger(problem):
    row = dict(id="a-fix", sha="bbb", findings=[finding("false")])
    if problem == "unknown":
        row["id"] = "unexpected"
    if problem == "unlabeled":
        row["findings"][0].pop("label")
    if problem == "wrong_sha":
        row["sha"] = "aaa"
    if problem == "wrong_side":
        row["findings"][0]["label"] = "target"
    with pytest.raises(ValueError):
        score({"rows": [row] * (2 if problem == "duplicate" else 1)}, CASES)


def test_public_ledger_omits_raw_output():
    row = dict(
        id="a-fix",
        sha="bbb",
        findings=[
            dict(id=0, line=3, title="Test", severity="medium", body="private text", kept=False)
        ],
    )
    out = annotate({"rows": [row]}, {"a-fix/0": ["false", "Evidence"]})
    assert "private text" not in json.dumps(out)
    assert score(out, CASES)["counts"]["false"] == 0


def test_inference_cap_prevents_next_request(monkeypatch):
    calls = []
    monkeypatch.setattr(replay.nodes, "call_llm", lambda **kw: calls.append(kw))
    b = replay.Budget(1)
    b("system", "user")
    with pytest.raises(RuntimeError):
        b("system", "user")
    assert len(calls) == 1


def test_resume_is_bound_to_reviewer_and_data():
    run = {
        "side": "both",
        "model": "test",
        "profile": "logic",
        "threshold": 0.8,
        "manifest": "abc",
        "reviewer": "123",
    }
    replay.validate_resume(run, run)
    for field in run:
        with pytest.raises(ValueError):
            replay.validate_resume(run, {**run, field: "different"})


def test_blind_replay_keeps_evidence_out_of_prompt(monkeypatch):
    case = {
        "repo": "org/name",
        "defect": "aaa",
        "path": "sample.py",
        "contract": "SECRET_LABEL",
        "test": "SECRET_TEST",
    }

    def git(directory, *args):
        if args[0] == "diff":
            return "diff --git a/sample.py b/sample.py\n@@ -1 +1 @@\n-old()\n+new()\n"
        return "new()\n"

    monkeypatch.setattr("isolated_worker.patches.git", git)
    state = replay.review_input(None, case, "defect")
    assert "SECRET" not in json.dumps(state)
    assert state["dry_run"] and state["public"]
    monkeypatch.setattr(replay.nodes, "load_settings", lambda **_: Settings())

    def complete(system, user):
        assert "SECRET" not in user and "+L1 | new()" in user
        return '{"findings":[]}'

    assert replay.evaluate(state, complete) == []


def test_source_window_uses_actual_line_and_resolves_local_calls():
    code = "\n".join(
        ["# filler"] * 3000
        + [
            "class Example:",
            "    def changed(self):",
            "        return self.lookup()",
            "    def lookup(self):",
            "        return self.normalize()",
            "    def normalize(self):",
            "        return 17",
            "class Different:",
            "    def lookup(self):",
            "        return 8",
        ]
    )
    snippet = context.source_context(code, 3003, 32)
    assert "return self.lookup()" in snippet
    assert len(context.encoding().encode_ordinary(snippet)) <= 32
    methods = context.local_helpers(code, 3003, "- self.lookup()")
    assert "return 17" in methods and "return 8" not in methods
    assert not context.local_helpers("invalid syntax", 1, "self.test()")


def test_matching_tests_are_limited_to_same_module():
    chunks = [
        {"file_path": "tests/test_wrong.py", "formatted": "wrong"},
        {"file_path": "tests/test_price.py", "formatted": "new contract " * 900},
    ]
    assert context.matching_tests(chunks, "src/price.py").startswith("new contract")
    assert (
        len(context.encoding().encode_ordinary(context.matching_tests(chunks, "src/price.py")))
        <= 480
    )
    assert not context.matching_tests(chunks, "src/missing.py")
    assert not context.matching_tests(chunks, "tests/test_price.py")


def test_verifier_sees_the_actual_hunk():
    item = dict(
        file="p.py",
        line=2,
        title="Bug",
        body="Behavior changed",
        source_line="return n",
        severity="high",
        reviewer="logic",
    )
    state = dict(
        candidates=[item],
        file_contents={"p.py": "def f(n):\n    return n"},
        diff_chunks=[
            {"file_path": "p.py", "formatted": "- | return n * 2\n+L2 | return n", "hunks": []}
        ],
    )

    def complete(system, user):
        data = json.loads(user)
        assert "return n * 2" in data["diff"] and "def f(n)" in data["surrounding_code"]
        return '{"keep":false,"confidence":0.95,"reason":"Insufficient evidence"}'

    assert reviewers.verify(state, complete=complete)["findings"] == []
    state["diff_chunks"].append(
        dict(file_path="tests/test_p.py", formatted="expected output", hunks=[])
    )

    def with_tests(system, user):
        assert json.loads(user)["changed_tests"] == "expected output"
        return complete(system, user)

    assert reviewers.verify(state, complete=with_tests)["findings"] == []


@pytest.mark.parametrize(
    "before,after,same",
    [
        ("return a if flag else b", "return b if not flag else a", True),
        ("x = a if k in data else b", "x=b if k not in data else a", True),
        ("return x if flag else y", "return y if flag else x", False),
        ("return a == b", "return not a != b", False),
        ("return q", "return q\nprint(q)", False),
        ("a =", "a =", False),
    ],
)
def test_only_proven_equivalent_statements_match(before, after, same):
    assert suggestions.equivalent(before, after) == same


def test_noop_at_a_cited_call_site_does_not_reach_model():
    before = "for x in values if fn is None else map(fn, values):"
    after = "for x in map(fn, values) if fn is not None else values:"
    item = dict(
        file="sample.py",
        line=1,
        title="Mapping",
        body=f"Suggested edit\n\x60\x60\x60diff\n-{before}\n+{after}\n\x60\x60\x60",
        source_line=before,
    )
    assert suggestions.no_op_suggestion(item)
    assert not suggestions.no_op_suggestion({**item, "file": "sample.js"})
    assert not suggestions.no_op_suggestion({**item, "source_line": "for x in values:"})
    assert (
        reviewers.verify(
            {"candidates": [item]}, complete=lambda **_: pytest.fail("unnecessary call")
        )["findings"]
        == []
    )
