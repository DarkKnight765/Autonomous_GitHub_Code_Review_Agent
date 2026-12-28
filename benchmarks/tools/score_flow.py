"""Audit the paired deterministic benchmark. No model calls or publishing."""

from __future__ import annotations

import argparse
import json
import os

from benchmarks.tools.provenance import matches_archive
from benchmarks.tools.replay_flow import DIR, inputs, paired
from benchmarks.tools.replay_history import reviewer_version
from benchmarks.tools.replay_recall import digest
from benchmarks.tools.score_history import rate, read
from src.review.control_flow import before

# Changes, prespecified positives, minimum target hits, maximum false alerts.
LIMITS = {
    "cases": (120, 16, 3, 0),
    "holdout": (175, 8, 6, 0),
    "confirmation": (124, 12, 0, 0),
    "extension": (111, 7, 0, 0),
    "targeted": (5, 4, 3, 0),
}
COMB = "38dbaef5f547819d8ebdd9456f4ad61a82f31e04"


def target(c):
    return bool(c.get("fix") or c.get("failure") or c.get("kind") in ("behavior", "redundant"))


def score(cases, rows, previous=False):
    selected = {c["sha"] for c in cases if target(c)}
    if len(rows) != len(cases) or set(rows) != {c["sha"] for c in cases}:
        raise ValueError("Incomplete or duplicated benchmark inputs")
    hits, false, extra = set(), set(), set()
    for sha, row in rows.items():
        for f in row["findings"]:
            if previous and f["reviewer"] == "flow":
                continue
            verdict = f["verdict"]
            if verdict == "target" and sha in selected:
                hits.add(sha)
            elif verdict == "false":
                false.add(sha)
            elif verdict == "other" and sha == COMB:
                extra.add(sha)
            else:
                raise ValueError(f"Missing or inconsistent decision on {sha}")
    return {
        "changes": len(cases),
        "recall": rate(len(hits), len(selected)),
        "comparison_false_alerts": rate(len(false - selected), len(cases) - len(selected)),
        "all_false_alert_changes": len(false),
        "additional_valid_changes": len(extra),
        "analyzed_changes": sum(bool(row["coverage"].get("functions")) for row in rows.values()),
        "executed_changes": sum(bool(row["coverage"].get("executed")) for row in rows.values()),
        "executions": sum(row["coverage"].get("executed", 0) for row in rows.values()),
    }


def replay(cases, rows, fetch, oracle):
    states = inputs(cases, fetch)
    samples, expected = [], []
    for c, state in zip(cases, states):
        row = rows[c["sha"]]
        old, current, coverage = paired(state)
        predictions = [{k: f[k] for k in ("reviewer", "title", "line", "body")} for f in current]
        archived = [{k: v for k, v in f.items() if k != "verdict"} for f in row["findings"]]
        if (
            old != [f for f in current if f["reviewer"] != "flow"]
            or predictions != archived
            or coverage != row["coverage"]
        ):
            raise ValueError(f"Decisions or coverage changed for {c['sha']}")
        if not oracle or "checks" not in c:
            continue
        from benchmarks.tools.check_oracle import sample

        head = state["file_contents"][c["path"]]
        base = before(state["diff_chunks"][0], head.splitlines())
        if base is None:
            raise ValueError("Incomplete patch")
        item = sample(base, head, c["name"])
        samples.append(item)
        expected.append({k: c[k] for k in ("kind", "checks", "failure")})
        if c["sha"] == COMB:
            # Independent post-review check. Keep it out of the original recall denominator.
            keys = [6, 1, 2, 3, 4, 5, 0]
            samples.append(dict(item, extra_sort=keys))
            expected.append(
                dict(
                    kind="sorted",
                    checks=1,
                    failure=dict(
                        args=[keys], expected=sorted(keys), observed="[0, 2, 1, 3, 4, 5, 6]"
                    ),
                )
            )
    if samples:
        from benchmarks.tools.check_oracle import run

        results = run(samples)
        for i, (actual, want) in enumerate(zip(results, expected, strict=True)):
            if actual != want:
                raise ValueError(
                    f"Reference results differ for {samples[i]['name']} at index {i}: {actual} vs {want}"
                )


def audit(check=False, rerun=False, fetch=False, oracle=False):
    ledger = read(DIR / "decisions.json")
    first = read(DIR / "initial.json")
    if (
        digest(first) != ledger["initial"]
        or first["manifest"] != ledger["sets"]["holdout"]["manifest"]
    ):
        raise ValueError("Original blind results do not match")
    if not matches_archive(ledger["reviewer"], reviewer_version()) or ledger["threshold"] != 0.8:
        raise ValueError("Reviewer changed. Replay and audit the new decisions.")
    seen = set()
    summary = {}
    for name, (size, positive, hits, limit) in LIMITS.items():
        cases = read(DIR / (name + ".json"))
        record = ledger["sets"][name]
        rows = record["rows"]
        if digest(cases) != record["manifest"] or len(cases) != size:
            raise ValueError(f"Changed manifest for {name}")
        for c in cases:
            if c["sha"] in seen:
                raise ValueError("Reused revision")
            seen.add(c["sha"])
        if rerun or fetch or oracle:
            replay(cases, rows, fetch, oracle)
        baseline = score(cases, rows, previous=True)
        candidate = score(cases, rows)
        summary[name] = dict(
            previous_recall=baseline["recall"],
            previous_false_alerts=baseline["comparison_false_alerts"],
            **candidate,
        )
        if check and (
            candidate["recall"]["d"] != positive
            or candidate["recall"]["n"] < max(hits, baseline["recall"]["n"])
            or candidate["all_false_alert_changes"]
            > min(limit, baseline["all_false_alert_changes"])
        ):
            raise ValueError(f"Regression on {name}")
        if name == "holdout":
            blind = {c["sha"]: {"coverage": {}, "findings": []} for c in cases}
            for row in first["alerts"]:
                blind[row["sha"]]["findings"].extend(row["predictions"])
            metrics = score(cases, blind)
            summary["original_blind"] = {
                k: metrics[k]
                for k in ("recall", "comparison_false_alerts", "additional_valid_changes")
            }
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Enforce the archived recall and false-alarm limits"
    )
    parser.add_argument("--replay", action="store_true", help="Replay cached Git patches")
    parser.add_argument(
        "--fetch", action="store_true", help="Fetch and replay pinned public revisions"
    )
    parser.add_argument(
        "--oracle",
        action="store_true",
        help="Replay and run the restricted reference tests in Docker",
    )
    args = parser.parse_args()
    os.environ["MIN_CONFIDENCE"] = "0.8"
    print(json.dumps(audit(args.check, args.replay, args.fetch, args.oracle), indent=2))


if __name__ == "__main__":
    main()
