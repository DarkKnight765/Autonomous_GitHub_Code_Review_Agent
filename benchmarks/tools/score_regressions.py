"""Audit the isolated Python regression study. Only --replay executes upstream tests."""

from __future__ import annotations

import argparse
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256

from benchmarks.tools.provenance import matches_archive
from benchmarks.tools.replay_history import ROOT, git, reviewer_version
from benchmarks.tools.replay_recall import digest
from benchmarks.tools.score_history import rate, read

FOLDER = ROOT / "benchmarks/regressions"
CACHE = ROOT / "data/paths"
PACKAGES = {
    "tkem/cachetools": "cachetools",
    "python-semver/python-semver": "semver",
    "rbarrois/python-semanticversion": "semantic_version",
    "more-itertools/more-itertools": "more_itertools",
    "pytoolz/toolz": "toolz",
    "mahmoud/boltons": "boltons",
    "dgilland/pydash": "pydash",
    "python-humanize/humanize": "humanize",
    "Textualize/rich": "rich",
}


def fingerprint():
    return digest(
        [
            reviewer_version(),
            *(
                sha256((ROOT / f).read_text(encoding="utf8").encode()).hexdigest()
                for f in (
                    "src/review/regressions.py",
                    "isolated_worker/patches.py",
                    "isolated_worker/isolated_tests.py",
                    "isolated_worker/regression.Dockerfile",
                    "isolated_worker/regression_worker.py",
                )
            ),
        ]
    )


def validate(cases):
    previous = set()
    for path in [
        ROOT / "benchmarks/regressions.json",
        ROOT / "benchmarks/recall/cases.json",
        *(ROOT / "benchmarks/flow").glob("*.json"),
    ]:
        previous.update(re.findall(r'"([0-9a-f]{40})"', path.read_text(encoding="utf8")))
    fixes = {c["fix"] for c in cases if "fix" in c}
    seen = set()
    for case in cases:
        h = case["sha"]
        if (
            case["repo"] not in PACKAGES
            or h in previous | fixes
            or case["patch"] in seen
            or not all(re.fullmatch(r"[a-f0-9]{40}", case[k]) for k in ("sha", "fix") if k in case)
            or not case["tests"]
            or not all(
                re.fullmatch(r"[a-zA-Z_][\w/]*\.py", p) for p in [case["path"], *case["tests"]]
            )
        ):
            raise ValueError("Invalid or overlapping benchmark source")
        seen.add(case["patch"])
        previous.add(h)


def fetch(cases):
    for repo in sorted({c["repo"] for c in cases}):
        path = CACHE / repo
        url = f"https://github.com/{repo}.git"
        if not path.exists():
            path.mkdir(parents=True)
            git(path, "init", "--bare", "--quiet")
            git(path, "remote", "add", "origin", url)
        if git(path, "remote", "get-url", "origin").strip() != url:
            raise ValueError("Mismatched public repository")
        shas = [c[k] for c in cases if c["repo"] == repo for k in ("sha", "fix") if k in c]
        git(path, "fetch", "--quiet", "--depth=2", "--no-tags", url, *shas)


def verify_fix(case, rows):
    """Use the original tests again. This step is never an input to detection."""
    from isolated_worker.isolated_tests import files_at, isolated

    r = case["repo"]
    repo = CACHE / r
    tests = case["tests"]
    original = files_at(repo, case["sha"], PACKAGES[r], tests)
    fixed = files_at(repo, case["fix"], PACKAGES[r], tests)
    for path in tests:
        fixed[path] = original[path]
    evidence = isolated(fixed, tests, case["path"], set(), legacy=case.get("legacy", False))
    if not evidence or any(evidence.get(k, [None])[0] != "passed" for k in rows["regressions"]):
        raise ValueError("The later fix did not confirm this regression")


def replay(case, archived):
    from isolated_worker.isolated_tests import review

    repo = CACHE / case["repo"]
    if (
        "fix" in case
        and not git(
            repo, "diff", "--name-only", case["fix"] + "^1", case["fix"], "--", case["path"]
        ).strip()
    ):
        raise ValueError("Missing upstream correction")
    actual = review(repo, case, PACKAGES[case["repo"]])
    actual["findings"] = [
        {k: f[k] for k in ("reviewer", "title", "line")} for f in actual["findings"]
    ]
    if actual != archived:
        raise ValueError(f"Evidence changed on {case['sha']}. Inspect before updating the archive.")
    if actual["regressions"] and "fix" in case:
        verify_fix(case, actual)


def score(cases, rows, labels):
    targets = {c["sha"] for c in cases if "fix" in c}
    if len(rows) != len(cases) or set(rows) != {c["sha"] for c in cases}:
        raise ValueError("Incomplete evidence")
    reports = {}
    used = set()
    for mode, excluded in (
        ("baseline", {"regression", "pytest"}),
        ("hosted_checks", {"pytest"}),
        ("with_docker", set()),
    ):
        hit, wrong, other = set(), set(), set()
        for case in cases:
            h = case["sha"]
            row = rows[h]
            if not 0 <= row["multiple"] <= row["covered"] <= row["paired"]:
                raise ValueError("Inconsistent test counts")
            for f in row["findings"]:
                if f["reviewer"] in excluded:
                    continue
                if f["reviewer"] == "pytest" and f["line"] not in row["regressions"].values():
                    raise ValueError("Missing repeated failing test")
                key = f"{h}/{f['reviewer']}/{f['line']}"
                used.add(key)
                verdict = labels.get(key, {}).get("verdict")
                if verdict == "target" and h in targets:
                    hit.add(h)
                elif verdict == "false":
                    wrong.add(h)
                elif verdict == "other":
                    other.add(h)
                else:
                    raise ValueError(f"Unclassified or conflicting decision on {h}")
        reports[mode] = dict(
            recall=rate(len(hit), len(targets)),
            comparison_false_alerts=rate(len(wrong - targets), len(cases) - len(targets)),
            all_false_alert_changes=len(wrong),
            other_valid_changes=len(other),
        )
    if used != set(labels):
        raise ValueError("Stale adjudication")
    return dict(
        changes=len(cases),
        repositories=len({c["repo"] for c in cases}),
        changes_with_tests=sum(bool(r["paired"]) for r in rows.values()),
        changes_exercised=sum(bool(r["covered"]) for r in rows.values()),
        changes_multiple_functions=sum(bool(r["multiple"]) for r in rows.values()),
        paired_tests=sum(r["paired"] for r in rows.values()),
        tests_reaching_edits=sum(r["covered"] for r in rows.values()),
        repeated_failures=sum(len(r["regressions"]) for r in rows.values()),
        **reports,
    )


def audit(check=False, rerun=False, download=False):
    cases = read(FOLDER / "cases.json")
    data = read(FOLDER / "decisions.json")
    validate(cases)
    if (
        data["manifest"] != digest(cases)
        or not matches_archive(data["reviewer"], fingerprint())
        or data["evidence"] != digest(data["rows"])
    ):
        raise ValueError("Reviewer, manifests or evidence changed. Audit a new replay.")
    report = score(cases, data["rows"], data["labels"])
    if check:
        combined = report["with_docker"]
        if (
            len(cases) != 170
            or combined["recall"]["d"] != 12
            or combined["recall"]["n"] < 2
            or combined["all_false_alert_changes"]
            or report["changes_with_tests"] < 100
            or report["repeated_failures"] < 7
            or combined["other_valid_changes"] < 1
        ):
            raise ValueError("Regression study gate failed")
    if download:
        fetch(cases)
    if rerun:
        os.environ["MIN_CONFIDENCE"] = "0.8"
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda c: replay(c, data["rows"][c["sha"]]), cases))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument(
        "--fetch", action="store_true", help="Download pinned revisions into bare Git repositories"
    )
    parser.add_argument(
        "--replay",
        action="store_true",
        help="Run upstream tests in isolated, disposable Docker containers",
    )
    args = parser.parse_args()
    print(json.dumps(audit(args.check, args.replay, args.fetch), indent=2))


if __name__ == "__main__":
    main()
