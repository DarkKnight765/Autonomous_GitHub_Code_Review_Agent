"""Paired audit for the Python contract checker. Upstream tests run only with --replay."""

from __future__ import annotations

import argparse
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from benchmarks.tools.provenance import matches_archive
from benchmarks.tools.replay_history import ROOT, git
from benchmarks.tools.replay_recall import digest
from benchmarks.tools.score_cloud import version as previous_version
from benchmarks.tools.score_history import rate, read
from benchmarks.tools.score_regressions import CACHE, PACKAGES, fetch
from isolated_worker.cloud_suite import alerts, analyze
from isolated_worker.cloud_worker import retry_project_suites
from isolated_worker.isolated_tests import files_at, isolated, review
from isolated_worker.property_suite import TEST, evaluate

DIR = ROOT / "benchmarks/properties"
PROJECTS = {
    **PACKAGES,
    "grantjenks/python-sortedcontainers": "sortedcontainers",
    "jab/bidict": "bidict",
    "keon/algorithms": "algorithms",
    "TheAlgorithms/Python": "",
    "OmkarPathak/pygorithm": "pygorithm",
}


def measure(case, export=None):
    """Mirror automatic PR suite selection. Neither adjudication nor later tests enter review."""
    repo = CACHE / case["repo"]
    head, path, package = case["sha"], case["path"], case["package"]
    base = head + "^1"
    inputs = dict(sha=head, path=path, tests=[])
    prior = analyze(repo, inputs, package, base=base)
    retry_project_suites(repo, package, base, head, path, prior, float("inf"))
    initial = review(repo, inputs, package, archive=prior["original"])
    old = [
        {"rule": f["reviewer"], "line": f["line"], "title": f["title"]} for f in initial["findings"]
    ]
    old.extend({"rule": a["kind"], "line": a["line"]} for a in alerts(prior))
    properties = evaluate(repo, package, base, head, path, export=export)
    return {
        "before": old,
        "paired": sum(prior[k]["paired"] for k in ("linked", "generated")),
        "covered": sum(prior[k]["covered"] for k in ("linked", "generated")),
        "suites": prior["additional"],
        "original_source": prior["source"],
        "properties": properties,
    }


def implementation():
    from inspect import getsource

    return digest(
        [
            previous_version(),
            getsource(retry_project_suites),
            *(
                sha256((ROOT / p).read_text(encoding="utf8").encode()).hexdigest()
                for p in (
                    "isolated_worker/properties.py",
                    "isolated_worker/property_suite.py",
                    "isolated_worker/property_runtime.py",
                )
            ),
        ]
    )


def validate(cases):
    revisions = set()
    patches = set()
    for source in DIR.parent.rglob("*.json"):
        if DIR in source.parents:
            continue
        text = source.read_text(encoding="utf8")
        revisions.update(re.findall(r"\b[a-f0-9]{40}\b", text))
        patches.update(re.findall(r"\b[a-f0-9]{64}\b", text))
    fixes = {c["fix"] for c in cases if "fix" in c}
    for c in cases:
        path, repo, h = c["path"], c["repo"], c["sha"]
        if (
            repo not in PROJECTS
            or c["sample"] not in ("libraries", "exercises", "eligible")
            or not re.fullmatch(r"[A-Za-z_][\w/]*\.py", path)
            or c["package"] != (PROJECTS[repo] or path.partition("/")[0])
            or not re.fullmatch(r"[a-zA-Z_]\w*", c["package"])
            or h in revisions | fixes
            or not re.fullmatch(r"[a-f0-9]{40}", h)
            or c["patch"] in patches
            or not re.fullmatch(r"[0-9a-f]{64}", c["patch"])
            or (
                "fix" in c
                and (not c.get("contract") or not re.fullmatch(r"[a-f0-9]{40}", c["fix"]))
            )
        ):
            raise ValueError(f"Invalid or reused benchmark source {h}")
        revisions.add(h)
        patches.add(c["patch"])


def decisions(row):
    """One adjudication per unique line and rule, with existing anchors taking priority."""
    previous = {(f["rule"], f["line"]) for f in row["before"]}
    anchors = {line for _, line in previous}
    extra = set()
    properties = row["properties"]
    for i, j in properties["checks"]:
        if not (0 <= i < len(properties["plans"]) and 0 <= j < 20):
            raise ValueError("Unknown contract variant")
    for f in properties["confirmed"]:
        if [f["index"], f["sample"]] not in properties["checks"]:
            raise ValueError("Missing exercised counterexample")
        plan = properties["plans"][f["index"]]
        if f["basis"] != plan["basis"] or f["rule"] != plan["rule"] or f["line"] <= 0:
            raise ValueError("Inconsistent property evidence")
        if f["line"] not in anchors:
            extra.add((f["rule"], f["line"]))
            anchors.add(f["line"])
    return previous, extra


def summarize(cases, rows, labels):
    ids = {c["sha"] for c in cases}
    if ids != set(rows) or len(cases) != len(ids):
        raise ValueError("Missing results")
    scored = set()

    def group(subset):
        keys = {c["sha"] for c in subset}
        targets = {c["sha"] for c in subset if "fix" in c}
        counts = {}
        for name in ("baseline", "enhanced"):
            correct, wrong, other = set(), set(), set()
            for h in keys:
                base, extra = decisions(rows[h])
                for rule, line in base if name == "baseline" else base | extra:
                    tag = f"{h}/{rule}/{line}"
                    scored.add(tag)
                    label = labels.get(tag, {})
                    verdict = label.get("verdict")
                    if not label.get("reason"):
                        raise ValueError(f"Unclassified finding {tag}")
                    if verdict == "target" and h in targets:
                        correct.add(h)
                    elif verdict == "false":
                        wrong.add(h)
                    elif verdict == "other":
                        other.add(h)
                    else:
                        raise ValueError("Invalid verdict")
            counts[name] = dict(
                recall=rate(len(correct), len(targets)),
                false_alerts=rate(len(wrong - targets), len(keys - targets)),
                all_false_changes=len(wrong),
                other_valid_changes=len(other),
                exercised=sum(
                    bool(
                        rows[h]["covered"]
                        or (name == "enhanced" and rows[h]["properties"]["checks"])
                    )
                    for h in keys
                ),
            )
        return dict(
            changes=len(keys),
            repositories=len({c["repo"] for c in subset}),
            new_files=sum(c["created"] for c in subset),
            plans=sum(len(rows[h]["properties"]["plans"]) for h in keys),
            variants_exercised=sum(len(rows[h]["properties"]["checks"]) for h in keys),
            property_changes=sum(bool(rows[h]["properties"]["checks"]) for h in keys),
            target_changes_with_properties=sum(
                bool(rows[h]["properties"]["checks"]) for h in targets
            ),
            withheld_changes=sum(bool(rows[h]["properties"].get("withheld")) for h in keys),
            added_false_findings=sum(
                labels[f"{h}/{rule}/{line}"]["verdict"] == "false"
                for h in keys
                for rule, line in decisions(rows[h])[1]
            ),
            **counts,
        )

    output = {
        s: group([c for c in cases if c["sample"] == s])
        for s in ("libraries", "exercises", "eligible")
    }
    if set(labels) != scored:
        raise ValueError("Unused labels")
    return output


def rerun(case, archived):
    h, repo = case["sha"], CACHE / case["repo"]
    patch = git(
        repo,
        "diff",
        "--no-textconv",
        "--no-ext-diff",
        "--no-renames",
        "-U0",
        h + "^1",
        h,
        "--",
        case["path"],
    )
    if (
        sha256("".join(re.findall("^[+-][^+-].*$", patch, re.M)).encode()).hexdigest()
        != case["patch"]
    ):
        raise ValueError("Source digest mismatch")
    actual = measure({k: case[k] for k in ("sha", "repo", "path", "package")})
    for key in ("before", "suites", "original_source", "properties"):
        if actual[key] != archived[key]:
            raise ValueError(f"Review changed for {h} in {key}")
    if archived["paired"] and not actual["paired"]:
        raise ValueError(f"Lost all comparable tests at {h}")
    return actual != archived


def verify_development(download=False, execute=False):
    import tempfile

    prior = read(ROOT / "benchmarks/cloud/cases.json")
    known = [
        dict(c, package=PROJECTS[c["repo"]])
        for c in prior
        if c["cohort"] == "frozen" and "fix" in c
    ]
    if download:
        fetch(known)
    if not execute:
        return
    for case in known:
        h, path, package = case["sha"], case["path"], case["package"]
        repo = CACHE / case["repo"]
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / "examples.py"
            result = evaluate(repo, package, h + "^1", h, path, export=dest)
            if not result["confirmed"]:
                raise ValueError(f"Missed development fixture {h}")
            repaired = files_at(repo, case["fix"], package, [])
            repaired[TEST] = dest.read_text(encoding="utf8")
            checks = isolated(repaired, [TEST], path, set())
            if not checks or any(r[0] != "passed" for r in checks.values()):
                raise ValueError(f"Upstream repair disagrees at {h}")
            print("Confirmed development fixture", h)


def audit(check=False, replay=False, download=False, shard=None):
    cases, data = read(DIR / "cases.json"), read(DIR / "decisions.json")
    validate(cases)
    if (
        data["manifest"] != digest(cases)
        or not matches_archive(data["implementation"], implementation())
        or data["evidence"] != digest([data["rows"], data["labels"]])
    ):
        raise ValueError("Changed manifest, implementation or decisions")
    report = summarize(cases, data["rows"], data["labels"])
    if check:
        if (
            [v["changes"] for v in report.values()] != [117, 53, 107]
            or [v["baseline"]["recall"]["d"] for v in report.values()] != [10, 3, 0]
            or any(v["added_false_findings"] for v in report.values())
        ):
            raise ValueError("Recheck denominators or false positives")
    if shard is not None:
        if not replay or shard not in range(4):
            raise ValueError("Expected a replay shard from 0 to 3")
        cases = cases[shard::4]
    if download:
        fetch(cases)
    if replay:
        os.environ["MIN_CONFIDENCE"] = "0.8"
        with ThreadPoolExecutor(3) as pool:
            drift = list(pool.map(lambda c: rerun(c, data["rows"][c["sha"]]), cases))
        print("Replay results", json.dumps({"changes": len(cases), "coverage_drift": sum(drift)}))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--replay", action="store_true")
    parser.add_argument(
        "--development", action="store_true", help="Separate prior fixtures and fixes"
    )
    parser.add_argument("--shard", type=int, choices=range(4))
    args = parser.parse_args()
    if args.development:
        verify_development(args.fetch, args.replay)
    else:
        print(json.dumps(audit(args.check, args.replay, args.fetch, args.shard), indent=2))
