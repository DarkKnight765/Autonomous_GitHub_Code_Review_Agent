import json
import subprocess

import pytest

from benchmarks.tools.score_regressions import audit, score
from isolated_worker import isolated_tests as isolation


def scenario(rows):
    seen = []
    old = {"pkg/item.py": "old", "tests/test_item.py": "old assertion"}
    new = {"pkg/item.py": "new", "tests/test_item.py": "new assertion"}

    def run(files, tests, path, lines):
        assert files["tests/test_item.py"] == "new assertion"
        seen.append(files[path])
        return rows[len(seen) - 1]

    return isolation.compare(old, new, ["tests/test_item.py"], "pkg/item.py", {3, 4}, run), seen


PASS = {"case": ["passed", None, 0]}
FAIL = {"case": ["failed", 3, 2]}


def test_repeats_both_arms_and_uses_matching_added_line():
    report, seen = scenario([PASS, FAIL, PASS, FAIL])
    assert seen == ["old", "new", "old", "new"]
    assert report == dict(paired=1, covered=1, multiple=1, regressions={"case": 3})


@pytest.mark.parametrize(
    "rows",
    [
        [PASS, FAIL, PASS, PASS],
        [PASS, FAIL, PASS, {"case": ["failed", 4, 1]}],
        [FAIL, FAIL],
        [PASS, {"case": ["failed", None, 1]}],
        [PASS, {"case": ["failed", 5, 1]}],
        [PASS, {"case": ["skipped", 3, 2]}],
        [PASS, {"other": ["failed", 3, 1]}],
        [None, FAIL],
        [PASS, FAIL, None, None],
    ],
)
def test_abstains_on_unstable_unrelated_and_missing_results(rows):
    result, _ = scenario(rows)
    assert not result["regressions"]


def test_runner_has_no_credentials_network_or_host_mounts(monkeypatch):
    def run(cmd, **kwargs):
        for switch in [
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--user=65534:65534",
            "--pull=never",
            "--security-opt=no-new-privileges",
            "--cpus=1",
            "--memory=256m",
        ]:
            assert switch in cmd
        assert not set(cmd) & {"-v", "--mount", "--volume", "--env", "-e", "--privileged"}
        assert (
            kwargs["timeout"] <= 30
            and "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=56m,mode=1777" in cmd
        )
        assert "fake-credential" not in kwargs["input"].decode()
        return subprocess.CompletedProcess(
            cmd,
            0,
            json.dumps({"status": 1, "rows": {"elsewhere.py::case": ["failed", 1, 2]}}).encode(),
        )

    monkeypatch.setenv("GROQ_API_KEY", "fake-credential")
    monkeypatch.setattr(isolation.subprocess, "run", run)
    assert isolation.isolated({}, ["tests/test_a.py"], "a.py", {1}) is None


def test_archive_guard():
    report = audit(check=True)
    assert report["changes"] == 170
    assert report["with_docker"]["recall"]["n"] == 2
    assert report["hosted_checks"]["recall"]["n"] == 0
    assert report["with_docker"]["comparison_false_alerts"]["n"] == 0


def test_no_silent_new_alerts_in_benchmark():
    row = dict(
        paired=2,
        covered=1,
        multiple=1,
        regressions={},
        findings=[dict(reviewer="regression", line=2)],
    )
    with pytest.raises(ValueError, match="Unclassified"):
        score([{"sha": "new"}], {"new": row}, {})
