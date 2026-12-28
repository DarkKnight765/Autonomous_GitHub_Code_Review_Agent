import pytest

from scripts.score_flow import audit, score


def test_counts_changes_and_preserves_abstentions():
    cases = [{"sha": "a", "fix": "z"}, {"sha": "b"}, {"sha": "c", "fix": "y"}]
    rows = {c["sha"]: {"coverage": {}, "findings": []} for c in cases}
    rows["a"]["findings"] = [{"reviewer": "flow", "verdict": "target"}] * 2
    rows["b"]["findings"] = [{"reviewer": "flow", "verdict": "false"}]
    assert score(cases, rows, previous=True)["recall"]["n"] == 0
    result = score(cases, rows)
    assert result["recall"]["value"] == 0.5
    assert result["comparison_false_alerts"]["value"] == 1
    rows["b"]["findings"][0]["verdict"] = "unknown"
    with pytest.raises(ValueError):
        score(cases, rows)
    del rows["b"]
    with pytest.raises(ValueError):
        score(cases, rows)


def test_flow_archive_includes_failed_blind_run():
    report = audit(check=True)
    assert report["original_blind"]["comparison_false_alerts"]["n"] == 1
    assert report["holdout"]["comparison_false_alerts"]["n"] == 0
    assert report["extension"]["recall"]["d"] == 7
    assert report["confirmation"]["changes"] == 124
