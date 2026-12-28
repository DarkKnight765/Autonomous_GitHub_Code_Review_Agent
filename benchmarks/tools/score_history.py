"""Audit historical review results offline. No inference or GitHub credentials."""

import argparse
import hashlib
import json
from math import sqrt
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "benchmarks/regressions.json"
RUNS = ROOT / "benchmarks/runs"
LABELS = {"target", "other", "false", "uncertain", "duplicate"}


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def manifest_hash(manifest=MANIFEST):
    return hashlib.sha256(manifest.read_text(encoding="utf8").encode()).hexdigest()


def rate(n, d):
    """Wilson score interval for a proportion. No denominator means unknown."""
    if not d:
        return {"n": n, "d": 0, "value": None, "interval": None}
    z = 1.95996398454
    p = n / d
    scale = 1 + z * z / d
    center = (p + z * z / (2 * d)) / scale
    delta = z * sqrt((p * (1 - p) + z * z / (4 * d)) / d) / scale
    return {
        "n": n,
        "d": d,
        "value": p,
        "interval": [max(0, center - delta), min(1, center + delta)],
    }


def planned(cases, side):
    if side not in ("both", "defect", "fix"):
        raise ValueError("Invalid evaluation scope")
    return {
        c["id"] + "-" + t: (c[t], t)
        for c in cases
        for t in ("defect", "fix")
        if side in ("both", t) and t in c
    }


def score(run, cases, *, verified=True):
    expected = planned(cases, run.get("side", "both"))
    seen = set()
    counts = {k: 0 for k in sorted(LABELS)}
    missing = set(expected)
    failed = []
    detected = []
    false_alarms = []
    inconclusive = []
    positive = negative = 0
    for row in run["rows"]:
        key = row["id"]
        if key not in expected or key in seen or row["sha"] != expected[key][0]:
            raise ValueError(f"Unexpected, duplicate or changed patch: {key}")
        seen.add(key)
        missing.remove(key)
        if "error" in row:
            if row.get("findings"):
                raise ValueError("Incomplete review cannot contain scored findings")
            failed.append(key)
            continue
        labels = []
        for i, f in enumerate(row["findings"]):
            label = f.get("label")
            if (
                label not in LABELS
                or not f.get("evidence", "").strip()
                or type(f["kept"]) is not bool
                or f["id"] != i
                or type(f["line"]) is not int
                or f["line"] <= 0
            ):
                raise ValueError(f"Unadjudicated or malformed finding: {key}/{i}")
            if label == "target" and expected[key][1] != "defect":
                raise ValueError("An agreed correction cannot be a target defect")
            if not verified or f["kept"]:
                labels.append(label)
                counts[label] += 1
        if expected[key][1] == "defect":
            positive += 1
            if "target" in labels:
                detected.append(key)
        elif "false" in labels:
            negative += 1
            false_alarms.append(key)
        elif "uncertain" in labels:
            inconclusive.append(key)
        else:
            negative += 1
    correct = counts["target"] + counts["other"]
    wrong = counts["false"]
    return {
        "completed": len(seen) - len(failed),
        "planned": len(expected),
        "failed": failed,
        "missing": sorted(missing),
        "inconclusive_fixes": inconclusive,
        "counts": counts,
        "target_hits": detected,
        "false_alarm_fixes": false_alarms,
        "recall": rate(len(detected), positive),
        "fix_false_positive_rate": rate(len(false_alarms), negative),
        "precision": rate(correct, correct + wrong),
        "false_discovery_share": rate(wrong, correct + wrong),
    }


def annotate(run, labels):
    """Create a ledger without copying patch text or generated code into Git."""
    output = {k: v for k, v in run.items() if k not in ("rows", "failed_attempts")}
    output["rows"] = []
    consumed = set()
    for row in run["rows"]:
        public = {k: v for k, v in row.items() if k != "findings"}
        if "error" not in row:
            public["findings"] = []
            for f in row["findings"]:
                key = f"{row['id']}/{f['id']}"
                label, evidence = labels[key]
                consumed.add(key)
                public["findings"].append(
                    {
                        **{
                            k: f[k]
                            for k in ("id", "line", "title", "severity", "kept", "verdict")
                            if k in f
                        },
                        "body_sha256": hashlib.sha256(f["body"].encode()).hexdigest(),
                        "label": label,
                        "evidence": evidence,
                    }
                )
        output["rows"].append(public)
    output["failed_attempts"] = [
        {
            k: attempt[k]
            for k in ("id", "sha", "input_digest", "error", "seconds", "calls", "tokens")
            if k in attempt
        }
        for attempt in run.get("failed_attempts", [])
    ]
    if consumed != set(labels):
        raise ValueError("Extraneous annotations")
    return output


def checked(run):
    manifest = MANIFEST.with_name("holdout.json") if run.get("dataset") == "holdout" else MANIFEST
    if run["manifest"] != manifest_hash(manifest):
        raise ValueError("Source manifest has changed")
    return {
        stage: score(run, read(manifest), verified=stage == "verified")
        for stage in ("raw", "verified")
    }


def percentage(metric):
    return f"{metric['n']}/{metric['d']} ({100 * metric['value']:.1f}%)" if metric["d"] else "—"


def report():
    lines = [
        "# Historical review results",
        "",
        "Generated offline with python -m benchmarks.tools.score_history --write. See [method and limitations](README.md).",
        "",
        "| Run | Stage | Completed | Target recall | Fix false-positive rate | False share of decided comments | Uncertain comments |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    detail = []
    for path in sorted(RUNS.glob("*.json")):
        run = read(path)
        for stage, result in checked(run).items():
            cells = [
                f"[{path.stem}](runs/{path.name})",
                stage,
                f"{result['completed']}/{result['planned']}",
                percentage(result["recall"]),
                percentage(result["fix_false_positive_rate"]),
                percentage(result["false_discovery_share"]),
                str(result["counts"]["uncertain"]),
            ]
            lines.append("| " + " | ".join(cells) + " |")
        detail.extend(
            [
                "",
                f"## {path.stem}",
                "",
                f"Groq {run['model']} · {run['profile']} · {run['started'][:10]} UTC",
                "",
                "Target defects caught after verification — "
                + (", ".join(result["target_hits"]) or "none measured"),
                "",
                "Fixes with a confirmed false alarm — "
                + (", ".join(result["false_alarm_fixes"]) or "none measured"),
            ]
        )
        interval = result["fix_false_positive_rate"]["interval"]
        if interval:
            detail += [
                "",
                f"95% Wilson interval for the observed fix false-positive rate — {100 * interval[0]:.1f}% to {100 * interval[1]:.1f}%.",
            ]
        for field in ("failed", "missing", "inconclusive_fixes"):
            if result[field]:
                detail += [
                    "",
                    field.replace("_", " ").capitalize() + " — " + ", ".join(result[field]),
                ]
    return "\n".join(lines + detail) + "\n"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", type=Path, help="Replay or annotated ledger")
    p.add_argument("--labels", type=Path, help="Map patch/id to [label, evidence]")
    p.add_argument("--export", type=Path, help="Save a source-free annotated ledger")
    p.add_argument("--write", action="store_true", help="Regenerate the committed Markdown tables")
    p.add_argument("--check", action="store_true", help="Fail if the committed results are stale")
    args = p.parse_args()
    if args.run:
        run = read(args.run)
        if args.labels:
            run = annotate(run, read(args.labels))
        results = checked(run)
        if args.export:
            with args.export.open("x", encoding="utf8", newline="\n") as file:
                json.dump(run, file, indent=2, ensure_ascii=False)
                file.write("\n")
        print(json.dumps(results, indent=2))
        return
    body = report()
    target = ROOT / "benchmarks/RESULTS.md"
    if args.check:
        if not list(RUNS.glob("*.json")) or target.read_text(encoding="utf8") != body:
            raise SystemExit("Regenerate historical results with --write")
    elif args.write:
        target.write_text(body, encoding="utf8", newline="\n")
    else:
        print(body)


if __name__ == "__main__":
    main()
