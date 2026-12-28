"""Protect the separation of the two cohorts and the unit of scoring."""

import pytest

from benchmarks.tools.score_cloud import DIR, audit, read, score


def test_frozen_cohort_counts_every_abstention():
    report = audit(check=True)
    frozen = report["frozen"]
    assert frozen["changes"] == 111
    for arm in ("baseline", "enhanced"):
        assert frozen[arm]["recall"]["d"] == 4
        assert frozen[arm]["false_alerts"]["d"] == 107
    assert frozen["enhanced"]["comparable_changes"] < frozen["changes"]


def test_score_distinguishes_generated_tests_from_independent_defects():
    study = audit()["development"]
    assert study["generated"]["failures"] == 4
    assert study["enhanced"]["recall"]["n"] == 1
    for arm in ("baseline", "enhanced"):
        assert study[arm]["other_valid_changes"] == 1
        assert study[arm]["false_alerts"]["n"] == 1


def test_missing_evidence_or_unknown_alert_cannot_be_scored():
    cases = read(DIR / "cases.json")
    data = read(DIR / "decisions.json")
    key = next(iter(data["labels"]))
    del data["labels"][key]
    with pytest.raises(ValueError, match="Unclassified"):
        score(cases, data)
    data["rows"].popitem()
    with pytest.raises(ValueError, match="Incomplete"):
        score(cases, data)


def test_a_reported_failure_needs_a_real_probe():
    cases = read(DIR / "cases.json")
    data = read(DIR / "decisions.json")
    generated = next(row for row in data["rows"].values() if row["generated"]["regressions"])
    generated["generated"]["regressions"]["test_agcra_derived.py::test_made_up"] = 9
    with pytest.raises(ValueError, match="Unknown generated test"):
        score(cases, data)
