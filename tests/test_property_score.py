"""Keep development, natural and applicability samples distinct."""

import pytest

from benchmarks.tools.score_properties import DIR, audit, read, summarize, validate


def test_separate_denominators_and_no_implicit_positives():
    result = audit(check=True)
    libraries = result["libraries"]
    assert libraries["baseline"]["false_alerts"]["n"] == 1
    assert libraries["enhanced"]["false_alerts"]["d"] == 107
    assert libraries["enhanced"]["recall"]["d"] == 10
    assert result["exercises"]["enhanced"]["recall"]["d"] == 3
    assert result["eligible"]["enhanced"]["recall"]["value"] is None
    assert result["eligible"]["enhanced"]["other_valid_changes"] >= 1
    assert result["eligible"]["withheld_changes"] >= 1


def test_overlaps_missing_evidence_and_unclassified_findings_fail():
    cases = read(DIR / "cases.json")
    data = read(DIR / "decisions.json")
    with pytest.raises(ValueError, match="reused"):
        validate([cases[0], cases[0]])
    with pytest.raises(ValueError, match="reused"):
        validate([dict(cases[0], sha=read(DIR.parent / "cloud/cases.json")[0]["sha"])])
    with pytest.raises(ValueError, match="Missing results"):
        summarize(cases, {}, data["labels"])
    with pytest.raises(ValueError, match="Unclassified"):
        summarize(cases, data["rows"], {})


def test_only_a_reached_counterexample_can_count():
    cases = read(DIR / "cases.json")
    data = read(DIR / "decisions.json")
    prop = next(
        row["properties"] for row in data["rows"].values() if row["properties"]["confirmed"]
    )
    prop["checks"] = []
    with pytest.raises(ValueError, match="Missing exercised"):
        summarize(cases, data["rows"], data["labels"])
