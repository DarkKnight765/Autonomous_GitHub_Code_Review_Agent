"""Integrity checks for the paired logic benchmark. No model or Git network access."""

import json

import pytest

from benchmarks.tools import replay_recall as replay
from benchmarks.tools import score_recall as scoring


def run():
    cases = [
        dict(
            repo="pallets/click",
            path="cli.py",
            test="test_cli.py",
            sha="a" * 40,
            fix="b" * 40,
            contract="Do not drop a supplied exception",
        ),
        dict(repo="pallets/click", path="cli.py", test="test_cli.py", sha="b" * 40),
    ]
    finding = dict(reviewer="python", title="Incorrect fallback", line=3, body="private body")
    raw = dict(
        manifest=replay.manifest_hash(replay.CASES),
        raw={"0": {"0": []}},
        rows={
            c["sha"]: dict(input_digest="digest", findings=[finding] if "fix" in c else [])
            for c in cases
        },
    )
    labels = {"aaaaaaaaaa/0": ["target", "A false-valued exception reaches the fallback."]}
    return cases, scoring.publish(raw, labels)


def test_additions_preserve_the_baseline():
    cases, data = run()
    assert "private body" not in json.dumps(data)
    scored = scoring.compare(data, cases)
    scoring.check(scored)
    assert scored["fresh"]["model"]["recall"]["value"] == 0
    assert scored["fresh"]["combined"]["recall"]["value"] == 1
    assert scored["fresh"]["combined"]["fix_false_positive_rate"]["d"] == 1
    assert scored["fresh"]["model"]["precision"]["value"] is None


@pytest.mark.parametrize("label", ["false", "uncertain"])
def test_gate_blocks_even_one_additional_false_or_unresolved_comment(label):
    cases, data = run()
    new = data["rows"]["a" * 40]["findings"][0]
    data["rows"]["b" * 40]["findings"] = [dict(new, label=label)]
    with pytest.raises(ValueError, match="additional"):
        scoring.check(scoring.compare(data, cases))


@pytest.mark.parametrize(
    "error", ["missing", "duplicate", "failed", "wrong-hash", "bad-label", "wrong-pair"]
)
def test_corrupt_ledger_cannot_pass(error):
    cases, data = run()
    if error == "missing":
        del data["rows"]["b" * 40]
    if error == "duplicate":
        cases.append(cases[1])
    if error == "failed":
        data["rows"]["b" * 40]["error"] = "timeout"
    if error == "wrong-hash":
        data["manifest"] = "changed"
    if error == "bad-label":
        data["rows"]["a" * 40]["findings"][0]["label"] = "unverified"
    if error == "wrong-pair":
        cases[0]["fix"] = "d" * 40
    with pytest.raises(ValueError):
        scoring.compare(data, cases)


def test_prompts_separate_pairs_and_never_expose_labels(monkeypatch):
    cases, _ = run()

    class FakeEncoding:
        def encode_ordinary(self, text):
            return text

    monkeypatch.setattr(replay, "encoding", lambda: FakeEncoding())
    states = [{"diff_chunks": [{"formatted": "only the diff"}]}] * 2
    groups = list(replay.batches(cases, states))
    assert groups == [([0], {"0": "only the diff"}), ([1], {"0": "only the diff"})]


@pytest.mark.parametrize("invalid", ["{}", '{"0":[]}', '{"0":[],"1":{} }', '{"0":[],"1":[{}]}'])
def test_partial_or_malformed_answers_cannot_count_as_clean(invalid):
    with pytest.raises(ValueError):
        replay.decode(invalid, {"0": "first", "1": "second"})


def test_retry_leaves_valid_batches_untouched_and_requires_complete_groups():
    from benchmarks.tools.retry_recall import recover

    run = {"raw": {"0": {"0": []}}}
    plan = [([0], {"0": "completed"}), ([1, 2, 3], {"0": "A", "1": "B", "2": "C"})]
    prompts = []

    def respond(system, user):
        prompts.append(json.loads(user))
        return '{"0":[],"1":[]}' if len(prompts) == 1 else "{}"

    recover(run, plan, respond, lambda: None)
    assert prompts == [{"0": "A", "1": "B"}, {"0": "C"}, {"0": "C"}]
    assert "1" not in run["raw"] and run["pending"]["1"] == {"0": [], "1": []}
    recover(run, plan, lambda system, user: '{"0":[]}', lambda: None)
    assert run["raw"] == {"0": {"0": []}, "1": {"0": [], "1": [], "2": []}}
    assert run["retried_in_pairs"] == [1]


def test_pinned_set_has_unique_forward_commits():
    cases = replay.read(replay.CASES)
    replay.validate_cases(cases)
    assert len(cases) == 114
    assert sum("fix" in c for c in cases) == 18
    assert sum(bool(c.get("targeted")) for c in cases) == 2
    assert len({c["repo"] for c in cases}) == 6
    assert sum(c["sha"] == scoring.OVERLAP for c in cases) == 1
