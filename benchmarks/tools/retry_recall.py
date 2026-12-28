"""Recover missing candidate responses or explicitly finish unavailable verdicts."""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path

from benchmarks.tools import replay_recall as replay


def split(payload):
    """Use contiguous, local identifiers as in the initial pass."""
    items = list(payload)
    for start in range(0, len(items), 2):
        keys = items[start : start + 2]
        yield keys, {str(j): payload[key] for j, key in enumerate(keys)}


REMINDER = 'The previous response failed schema validation. Only keys "0" and "1" are permitted and both are mandatory. Use {"0":[],"1":[]} when both are clean. A nonempty list must contain one object with ALL six fields: line, source_line, title, body, severity, category. Set severity to "medium" or "high" and category to "bug". Use an integer for line and one exact source line for source_line. Keep the body under 150 characters.'


def recover(run, plan, budget, save, reminder=False):
    for batch, (_, payload) in enumerate(plan):
        key = str(batch)
        if key in run["raw"]:
            continue
        pending = run.setdefault("pending", {}).setdefault(key, {})
        for ids, part in split(payload):
            if all(i in pending for i in ids):
                continue
            for _ in range(2):
                try:
                    prompt = replay.PROMPT
                    if reminder and len(part) == 2:
                        prompt += "\n" + REMINDER
                        run.setdefault("schema_retry", []).append(key)
                    answer = budget(prompt, json.dumps(part, ensure_ascii=False))
                    decoded = replay.decode(answer, part)
                except ValueError:
                    continue
                pending.update({i: decoded[str(j)] for j, i in enumerate(ids)})
                save()
                break
        if set(pending) == set(payload):
            run["raw"][key] = run["pending"].pop(key)
            run.setdefault("retried_in_pairs", []).append(batch)
            print("Recovered batch", batch, flush=True)
            save()


def finish(run, plan, states, cases, budget, save):
    """Use only accepted candidates. Never retry a completed decision or resample a patch."""
    if len(run["raw"]) != len(plan):
        raise ValueError("First recover all missing candidate responses.")
    os.environ["MIN_CONFIDENCE"] = str(run["threshold"])
    for batch, (group, _) in enumerate(plan):
        for j, i in enumerate(group):
            sha = cases[i]["sha"]
            if sha in run["rows"]:
                continue
            state = states[i]
            chunk = state["diff_chunks"][0]
            items = run["raw"][str(batch)][str(j)]
            candidates = []
            for f in items:
                anchor = replay.nodes._find_added_line(chunk, f["line"], f["source_line"])
                if anchor:
                    candidates.append(
                        {
                            **f,
                            "file": chunk["file_path"],
                            "line": anchor["new_line_number"],
                            "position": anchor["diff_position"],
                            "reviewer": "logic",
                        }
                    )
            result = replay.specialists.verify({**state, "candidates": candidates}, complete=budget)
            if result.get("errors"):
                if not budget.limit:
                    break
                continue
            kept = replay.nodes.aggregate_findings({**state, **result})["findings"]
            row = dict(
                input_digest=replay.digest(state),
                batch=batch,
                unanchored=len(items) - len(candidates),
                findings=kept,
            )
            if candidates:
                row["verifier_model"] = budget.model
                print("Completed verification", sha[:10], flush=True)
            run["rows"][sha] = row
            save()
    if len(run["rows"]) != len(cases):
        raise SystemExit("Outstanding verdicts remain.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True)
    parser.add_argument("--budget", type=int, required=True)
    parser.add_argument(
        "--reminder", action="store_true", help="Repeat the output schema on failed pairs"
    )
    parser.add_argument("--verifier", help="Explicit Groq model for outstanding verdicts only")
    args = parser.parse_args()
    if not re.fullmatch(r"[\w-]+", args.name) or args.budget <= 0:
        parser.error("Specify an existing run and a positive maximum request count.")
    out = replay.WORK / (args.name + ".json")
    run = replay.read(out)
    cases = replay.read(replay.CASES)
    states = replay.inputs(cases)
    plan = list(replay.batches(cases, states))
    script = replay.manifest_hash(Path(__file__))
    if (
        run["manifest"] != replay.manifest_hash(replay.CASES)
        or run["runner"] != replay.manifest_hash(Path(replay.__file__))
        or run["plan"] != replay.digest(plan)
        or run["reviewer"] != replay.reviewer_version()
        or run.get("recovery", script) != script
    ):
        raise ValueError("Cannot recover across benchmark versions")
    run["recovery"] = script

    def save():
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps(run, indent=2), encoding="utf8")
        tmp.replace(out)

    try:
        budget = replay.Budget(args.verifier or run["model"], args.budget, run)
        if args.verifier:
            finish(run, plan, states, cases, budget, save)
        else:
            recover(run, plan, budget, save, args.reminder)
    finally:
        save()
        print(len(run["raw"]), "batches and", len(run["rows"]), "verdicts available.")


if __name__ == "__main__":
    main()
