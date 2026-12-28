"""Audit AGCRA's paired cloud execution study. Only --replay executes upstream code."""

from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from benchmarks.tools.provenance import matches_archive
from benchmarks.tools.replay_history import ROOT, git
from benchmarks.tools.replay_recall import digest
from benchmarks.tools.score_history import rate, read
from benchmarks.tools.score_regressions import CACHE, PACKAGES, fetch, fingerprint, validate
from isolated_worker.cloud_suite import GENERATED, alerts, analyze
from isolated_worker.isolated_tests import files_at, isolated, review

DIR = ROOT / "benchmarks/cloud"
STAGES = ("original", "linked", "generated")
SHARDS = 4


def version():
    return digest(
        [
            fingerprint(),
            *(
                sha256((ROOT / p).read_text(encoding="utf8").encode()).hexdigest()
                for p in ("isolated_worker/cloud_suite.py", "isolated_worker/generated.py")
            ),
        ]
    )


def sources(cases):
    validate(cases)
    prior = read(ROOT / "benchmarks/regressions/cases.json")
    revisions = set(
        re.findall(
            r'"([0-9a-f]{40})"', (ROOT / "benchmarks/holdout.json").read_text(encoding="utf8")
        )
    )
    revisions.update(c[k] for c in prior for k in ("sha", "fix") if k in c)
    patches = {c["patch"] for c in prior}
    for c in cases:
        if (
            c["sha"] in revisions
            or c["patch"] in patches
            or not re.fullmatch("[0-9a-f]{64}", c["patch"])
            or c["cohort"] not in {"development", "frozen"}
            or ("fix" in c and not (c.get("contract") and c.get("reference")))
        ):
            raise ValueError("Overlapping or incomplete source")


def findings(row, previous):
    """Require repeated evidence for each historical test alert before adding new checks."""
    for stage in STAGES:
        s = row[stage]
        if not (
            0 <= s["multiple"] <= s["covered"] <= s["paired"]
            and len(s["regressions"]) <= s["covered"]
        ):
            raise ValueError("Impossible coverage")
    if row["generated"]["paired"] > len(row["probes"]) or len(row["probes"]) > 24:
        raise ValueError("Invalid probe count")
    old = {(f["reviewer"], f["line"]) for f in previous}
    if {line for source, line in old if source == "pytest"} != set(
        row["original"]["regressions"].values()
    ):
        raise ValueError("Original test alerts changed")
    extra = {(a["kind"], a["line"]) for a in alerts(row) if a["kind"] != "original"}
    return old, extra


def score(cases, data):
    ids = {c["sha"] for c in cases}
    rows = data["rows"]
    if len(ids) != len(cases) or ids != set(rows) or ids != set(data["previous"]):
        raise ValueError("Incomplete evidence")
    targets = {c["sha"] for c in cases if "fix" in c}
    decisions = {}
    for h in ids:
        old, extra = findings(rows[h], data["previous"][h])
        for source, line in old | extra:
            key = f"{h}/{source}/{line}"
            label = data["labels"].get(key, {})
            v = label.get("verdict")
            if (
                v not in {"target", "false", "other"}
                or not label.get("reason")
                or (v == "target" and h not in targets)
            ):
                raise ValueError(f"Unclassified or conflicting finding on {key}")
            decisions[key] = (h, v, (source, line) in extra)
    if set(decisions) != set(data["labels"]):
        raise ValueError("Unused labels")

    def cohort(subset):
        matches = targets & subset
        result = dict(
            changes=len(subset), repositories=len({c["repo"] for c in cases if c["sha"] in subset})
        )
        for arm in ("baseline", "enhanced"):
            seen = {"target": set(), "false": set(), "other": set()}
            for h, v, new in decisions.values():
                if h in subset and (not new or arm == "enhanced"):
                    seen[v].add(h)
            result[arm] = dict(
                recall=rate(len(seen["target"]), len(matches)),
                false_alerts=rate(len(seen["false"] - matches), len(subset - matches)),
                all_false_changes=len(seen["false"]),
                other_valid_changes=len(seen["other"]),
            )
        for name, stages in (("baseline", STAGES[:1]), ("enhanced", STAGES)):
            result[name]["comparable_changes"] = sum(
                any(rows[h][s]["paired"] for s in stages) for h in subset
            )
            result[name]["reached_changes"] = sum(
                any(rows[h][s]["covered"] for s in stages) for h in subset
            )
        result["new_false_findings"] = sum(
            h in subset and new and v == "false" for h, v, new in decisions.values()
        )
        result["probes"] = sum(len(rows[h]["probes"]) for h in subset)
        result["additional_suites_on_changes"] = sum(bool(rows[h]["additional"]) for h in subset)
        result["multi_module_sample"] = sum(
            c.get("modules", 1) > 1 for c in cases if c["sha"] in subset
        )
        for s in STAGES:
            result[s] = {k: sum(rows[h][s][k] for h in subset) for k in ("paired", "covered")}
            result[s]["failures"] = sum(len(rows[h][s]["regressions"]) for h in subset)
        return result

    return {
        name: cohort({c["sha"] for c in cases if c["cohort"] == name})
        for name in ("development", "frozen")
    }


def replay(c, data):
    """Compare every decision, including abstentions. Never send label fields to the runner."""
    h, repo = c["sha"], CACHE / c["repo"]
    package = PACKAGES[c["repo"]]
    patch = git(repo, "diff", "--no-textconv", "--no-ext-diff", "-U0", h + "^1", h, "--", c["path"])
    if sha256("".join(re.findall("^[+-][^+-].*$", patch, re.M)).encode()).hexdigest() != c["patch"]:
        raise ValueError(f"Patch changed on {h}")
    inputs = {k: c[k] for k in ("sha", "path", "tests", "legacy") if k in c}
    with tempfile.TemporaryDirectory() as temp:
        output = Path(temp) / "generated.py"
        row = analyze(repo, inputs, package, export=output)
        old = review(repo, inputs, package, archive=row["original"])
        previous = [{k: f[k] for k in ("reviewer", "title", "line")} for f in old["findings"]]
        expected = data["rows"][h]
        if previous != data["previous"][h]:
            raise ValueError(f"Baseline drift on {h}")
        for key in ("source", "probes", "additional", "routes"):
            if row[key] != expected[key]:
                raise ValueError(f"Generated inputs or routing changed on {h}")
        for s in STAGES:
            if row[s]["regressions"] != expected[s]["regressions"]:
                raise ValueError(f"Repeated failures changed in {s} on {h}")
            if expected[s]["paired"] and not row[s]["paired"]:
                raise ValueError(f"Lost all comparable tests in {s} on {h}")
        # A later patch can corroborate a failure only after the paired decision is complete.
        failures = row["generated"]["regressions"]
        if failures and "fix" in c:
            fixed = files_at(repo, c["fix"], package, [])
            fixed[GENERATED] = output.read_text(encoding="utf8")
            outcome = isolated(fixed, [GENERATED], c["path"], set(), legacy=c.get("legacy", False))
            if not outcome or any(outcome.get(k, [None])[0] != "passed" for k in failures):
                raise ValueError("The later repair did not restore generated tests")
    return row


def audit(check=False, rerun=False, download=False, shard=None):
    cases = read(DIR / "cases.json")
    data = read(DIR / "decisions.json")
    sources(cases)
    if (
        data["manifest"] != digest(cases)
        or not matches_archive(data["version"], version())
        or data["evidence"] != digest([data[k] for k in ("rows", "previous", "labels")])
    ):
        raise ValueError("Changed inputs, decisions or implementation. Recheck the replay.")
    result = score(cases, data)
    if check:
        initial, frozen = result["development"], result["frozen"]
        if (
            initial["changes"] != 172
            or initial["multi_module_sample"] != 50
            or initial["enhanced"]["recall"]["d"] != 10
            or initial["enhanced"]["recall"]["n"] < 1
            or initial["baseline"]["false_alerts"]["n"] != 1
            or initial["enhanced"]["comparable_changes"] < 126
            or frozen["changes"] != 111
            or frozen["enhanced"]["recall"]["d"] != 4
            or frozen["enhanced"]["comparable_changes"] < 82
            or frozen["enhanced"]["reached_changes"] < 57
            or frozen["enhanced"]["all_false_changes"]
            or any(group["new_false_findings"] for group in result.values())
        ):
            raise ValueError("Cloud regression study gate failed")
    if shard is not None:
        if not rerun or shard not in range(SHARDS):
            raise ValueError("Select a replay shard between 0 and 3")
        cases = cases[shard::SHARDS]
    if download:
        fetch(cases)
    if rerun:
        os.environ["MIN_CONFIDENCE"] = "0.8"
        with ThreadPoolExecutor(3) as pool:
            actual = list(pool.map(lambda c: replay(c, data), cases))
        result["replayed"] = dict(
            changes=len(cases),
            comparable_changes=sum(any(r[s]["paired"] for s in STAGES) for r in actual),
            paired=sum(r[s]["paired"] for r in actual for s in STAGES),
            changed_coverage=sum(r != data["rows"][c["sha"]] for c, r in zip(cases, actual)),
        )
        for c, row in zip(cases, actual):
            archived = data["rows"][c["sha"]]
            for stage in STAGES:
                if archived[stage] != row[stage]:
                    counts = {k: [archived[stage][k], row[stage][k]] for k in ("paired", "covered")}
                    print("Coverage drift", c["cohort"], c["sha"], stage, json.dumps(counts))
        for name in result.keys() - {"replayed"}:
            group = [r for c, r in zip(cases, actual) if c["cohort"] == name]
            counts = {
                arm: [
                    sum(any(r[s][k] for s in stages) for r in group) for k in ("paired", "covered")
                ]
                for arm, stages in (("baseline", STAGES[:1]), ("enhanced", STAGES))
            }
            print("Replayed cohort", name, json.dumps(counts))
        print("Replayed shard metrics", json.dumps(result["replayed"]), flush=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--fetch", action="store_true", help="Fetch pinned public revisions")
    parser.add_argument(
        "--replay", action="store_true", help="Execute tests in isolated containers"
    )
    parser.add_argument("--shard", type=int, choices=range(SHARDS))
    args = parser.parse_args()
    print(json.dumps(audit(args.check, args.replay, args.fetch, args.shard), indent=2))
