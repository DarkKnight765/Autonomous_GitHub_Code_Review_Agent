"""Audit paired decisions without inference, or verify their public Git inputs."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from benchmarks.tools.replay_history import WORK, review_input, reviewer_version
from benchmarks.tools.replay_recall import CASES, FOLDER, batches, digest, inputs, validate_cases
from benchmarks.tools.score_history import manifest_hash, read, score

# The exception correction was also merged as b2f3aff in the earlier study.
# Keep the review visible but count neither copy in the fresh control rate.
OVERLAP = "def2dabea858b6ecb84ee0c52e6e07929f2c409c"
LEDGER = FOLDER / "decisions.json"


def publish(run, labels):
    """Omit code, model prose and raw responses. Retain decision fingerprints."""
    rows = {}
    used = set()
    for sha, row in run["rows"].items():
        findings = []
        for i, f in enumerate(row["findings"]):
            key = f"{sha[:10]}/{i}"
            label, evidence = labels[key]
            used.add(key)
            findings.append(
                dict(
                    id=i,
                    kept=True,
                    reviewer=f["reviewer"],
                    line=f["line"],
                    title=f["title"],
                    fingerprint=digest(f),
                    label=label,
                    evidence=evidence,
                )
            )
        rows[sha] = {**row, "findings": findings}
    if used != set(labels):
        raise ValueError("Unused judgments")
    return {
        **{k: v for k, v in run.items() if k not in ("raw", "rows", "pending")},
        "candidates": sum(len(v) for b in run["raw"].values() for v in b.values()),
        "rows": rows,
    }


def stats(cases, rows, include_checks):
    expected = []
    actual = []
    for c in cases:
        sha = c["sha"]
        key = sha
        side = "defect" if "fix" in c else "fix"
        expected.append({"id": key, side: sha})
        fs = rows[sha]["findings"]
        items = [f for f in fs if include_checks or f["reviewer"] != "python"]
        actual.append(
            dict(
                id=key + "-" + side, sha=sha, findings=[dict(f, id=i) for i, f in enumerate(items)]
            )
        )
    return score({"rows": actual}, expected)


def compare(run, cases):
    validate_cases(cases)
    rows = run["rows"]
    if run["manifest"] != manifest_hash(CASES) or set(rows) != {c["sha"] for c in cases}:
        raise ValueError("Incomplete or mismatched run")
    for sha, row in rows.items():
        if (
            row.get("error")
            or not row.get("input_digest")
            or any(
                f["reviewer"] not in {"logic", "python"}
                or f["id"] != i
                or f["kept"] is not True
                or not f["fingerprint"]
                for i, f in enumerate(row["findings"])
            )
        ):
            raise ValueError(f"Incomplete or invalid decision for {sha}")
    fresh = [c for c in cases if c["sha"] != OVERLAP]
    ordinary = [c for c in fresh if not c.get("targeted")]
    same_model = [c for c in fresh if not rows[c["sha"]].get("verifier_model")]
    return {
        scope: {
            k: stats(subset, rows, active) for k, active in [("model", False), ("combined", True)]
        }
        for scope, subset in [
            ("fresh", fresh),
            ("excluding_probes", ordinary),
            ("single_model", same_model),
            ("all", cases),
        ]
    }


def check(results):
    """One extra false diagnosis anywhere fails the release gate."""
    a, b = results["all"]["model"], results["all"]["combined"]
    if (
        a["counts"]["false"] != b["counts"]["false"]
        or a["counts"]["uncertain"] != b["counts"]["uncertain"]
        or a["false_alarm_fixes"] != b["false_alarm_fixes"]
        or not set(a["target_hits"]) < set(b["target_hits"])
    ):
        raise ValueError(
            "Expected additional target hits without additional false or uncertain findings"
        )


def development():
    """Hold previously published model decisions fixed. Give rules the current head context."""
    from src.review.specialists import with_python_checks

    os.environ["MIN_CONFIDENCE"] = "0.8"
    for manifest, ledger, limit in (
        ("regressions", "primary-original", 15000),
        ("holdout", "holdout", 1_000_000),
    ):
        cases = read(FOLDER.parent / (manifest + ".json"))
        original = read(FOLDER.parent / "runs" / (ledger + ".json"))
        before = score(original, cases)
        additions = []
        for row in original["rows"]:
            case = next(
                c
                for c in cases
                if row["id"].startswith(c["id"] + "-") and row["sha"] in (c.get("defect"), c["fix"])
            )
            state = review_input(
                WORK / "repos" / case["repo"].split("/")[1], case, row["id"].rsplit("-", 1)[1]
            )
            path = case["path"]
            previous = {**state, "file_contents": {path: state["file_contents"][path][:limit]}}
            if digest(previous) != row["input_digest"]:
                raise ValueError("Development input changed")
            fs = row["findings"]
            base = [dict(file=path, line=f["line"]) for f in fs if f["kept"]]
            for f in with_python_checks(state, base)[len(base) :]:
                key = (row["id"], f["line"])
                if key not in {
                    ("unique-defect", 3476),
                    ("bucket-defect", 642),
                    ("chain-defect", 3590),
                }:
                    raise ValueError(f"Unjudged new development finding at {key}")
                additions.append(key)
                fs.append(dict(f, id=len(fs), kept=True, label="target"))
        after = score(original, cases)
        if manifest == "regressions" and len(additions) != 3:
            raise ValueError("Lost a previously demonstrated defect")
        report({manifest: {"archived": before, "with_rules": after}})


def verify_inputs(run, cases):
    """Replay deterministic additions against the exact archived model positions."""
    from src.review.specialists import with_python_checks

    os.environ["MIN_CONFIDENCE"] = str(run["threshold"])
    states = inputs(cases)
    if (
        (
            "recovery" in run
            and manifest_hash(Path(__file__).with_name("retry_recall.py")) != run["recovery"]
        )
        or reviewer_version() != run["reviewer"]
        or digest(list(batches(cases, states))) != run["plan"]
        or run["runner"] != manifest_hash(Path(__file__).with_name("replay_recall.py"))
    ):
        raise ValueError("Reviewer, prompt, or batch plan changed")
    for c, state in zip(cases, states, strict=True):
        row = run["rows"][c["sha"]]
        base = [
            dict(file=c["path"], line=f["line"])
            for f in row["findings"]
            if f["reviewer"] == "logic"
        ]
        added = with_python_checks(state, base)[len(base) :]
        expected = [f["fingerprint"] for f in row["findings"] if f["reviewer"] == "python"]
        if digest(state) != row["input_digest"] or [digest(f) for f in added] != expected:
            raise ValueError("Replay differs for " + c["sha"])


def report(results):
    for scope, comparison in results.items():
        for arm, stats in comparison.items():

            def value(metric):
                r = stats[metric]
                return f"{r['n']}/{r['d']}" if r["d"] else "undefined"

            print(
                scope,
                arm,
                "reviewed",
                stats["completed"],
                "recall",
                value("recall"),
                "control FPR",
                value("fix_false_positive_rate"),
                "precision",
                value("precision"),
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--development",
        action="store_true",
        help="Replay rules against the earlier 32 cases in the local Git cache",
    )
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--verify-inputs", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--run", type=Path, help="Local raw JSON run to score with --labels")
    parser.add_argument(
        "--labels", type=Path, help="JSON mapping sha_prefix/index to [label, evidence]"
    )
    parser.add_argument("--export", type=Path, help="New sanitized ledger path")
    args = parser.parse_args()
    if args.development:
        development()
        raise SystemExit(0)
    cases = read(CASES)
    if args.run:
        if not args.labels:
            parser.error("--run requires --labels")
        run = publish(read(args.run), read(args.labels))
    else:
        run = read(LEDGER)
    result = compare(run, cases)
    if args.verify_inputs:
        verify_inputs(run, cases)
    if args.check:
        check(result)
    if args.export:
        with args.export.open("x", encoding="utf8") as out:
            json.dump(run, out, indent=2)
            out.write("\n")
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        report(result)
