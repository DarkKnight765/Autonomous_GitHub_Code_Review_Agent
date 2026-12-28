"""Replay pinned public Python patches with AGCRA's logic reviewer. No publishing path."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import time
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from src.github_client.diff_parser import DiffParser, format_diff_for_review
from src.review import nodes, specialists

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "benchmarks/regressions.json"
WORK = ROOT / "data/field"
SOURCES = {
    "arrow-py/arrow",
    "python-humanize/humanize",
    "python-babel/babel",
    "more-itertools/more-itertools",
}


def git(path, *args):
    return subprocess.check_output(
        ["git", "-c", "credential.helper=", "-C", str(path), *args],
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        timeout=120,
    ).decode("utf8")


def prepare(case, fetch=False):
    repo = case["repo"]
    if repo not in SOURCES or not re.fullmatch(r"[\w/]+\.py", case["path"]):
        raise ValueError("Unsupported source")
    directory = WORK / "repos" / repo.split("/")[1]
    url = f"https://github.com/{repo}.git"
    if not directory.exists() and fetch:
        directory.mkdir(parents=True)
        git(directory, "init", "--bare", "--quiet")
        git(directory, "remote", "add", "origin", url)
    if not directory.exists() or git(directory, "remote", "get-url", "origin").strip() != url:
        raise ValueError(
            f"Missing or mismatched source for {repo}. Use --fetch to populate the cache."
        )
    for side in ("defect", "fix"):
        if side not in case:
            continue
        rev = case[side]
        if not re.fullmatch("[0-9a-f]{40}", rev):
            raise ValueError("Expected a full commit SHA")
        try:
            git(directory, "rev-parse", "--verify", "--quiet", rev + "^1")
        except subprocess.CalledProcessError:
            if not fetch:
                raise ValueError(f"Missing {rev}. Run with --fetch.") from None
            git(directory, "fetch", "--quiet", "--no-tags", "--depth=2", url, rev)
    proof = git(
        directory, "diff", "--name-only", case["fix"] + "^1", case["fix"], "--", case["test"]
    )
    if case["test"] not in proof.splitlines():
        raise ValueError("Expected regression-test evidence is missing")
    return directory


def review_input(directory, case, side):
    """Only expose one source patch and its head context. No titles, tests, or labels."""
    rev, path = case[side], case["path"]
    diff = git(
        directory,
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "-U3",
        rev + "^1",
        rev,
        "--",
        path,
    )
    patch = diff[diff.index("@@ ") :]
    parsed = DiffParser().parse(patch, file_path=path)
    source = git(directory, "show", rev + ":" + path)
    lines = source.splitlines()
    added = [line for h in parsed.hunks for line in h.added_lines]
    if not added or any(lines[l.new_line_number - 1] != l.content for l in added):
        raise ValueError("Diff does not match pinned head")
    chunk = asdict(parsed)
    chunk["formatted"] = format_diff_for_review(parsed)
    return {
        "public": True,
        "dry_run": True,
        "file_contents": {path: source[:1_000_000]},
        "diff_chunks": [chunk],
        "rules": {"min_severity": "low"},
    }


class Budget:
    def __init__(self, cap):
        self.cap = cap
        self.calls = 0

    def __call__(self, system, user):
        if self.calls >= self.cap:
            raise RuntimeError("Inference budget reached")
        self.calls += 1
        return nodes.call_llm(system=system, user=user)


def evaluate(state, complete):
    raw = specialists.analyze(state, "logic", complete=complete)
    if raw["errors"]:
        raise ValueError(raw["errors"][0])
    verdicts = {}

    def inspect(system, user):
        response = complete(system=system, user=user)
        finding = json.loads(user)["finding"]
        decision = specialists.Verdict.model_validate(specialists.parse(response))
        verdicts[(finding["line"], finding["title"])] = dict(
            accepted=decision.keep, confidence=decision.confidence
        )
        return response

    result = specialists.verify({**state, **raw}, complete=inspect)
    if result.get("errors"):
        raise ValueError(result["errors"][0])
    kept = nodes.aggregate_findings({**state, **result})["findings"]
    return [
        dict(
            id=i,
            line=c["line"],
            title=c["title"],
            body=c["body"],
            severity=c["severity"],
            kept=any(all(c[k] == f.get(k) for k in c) for f in kept),
            verdict=verdicts.get((c["line"], c["title"])),
        )
        for i, c in enumerate(
            raw["candidates"]
            + [f for f in result["findings"] if f.get("reviewer") in ("python", "flow")]
        )
    ]


def capture(case, side, state, budget):
    meter = {"requests": [], "saved": {}, "hits": 0, "fresh": {}}
    start = time.monotonic()
    token = specialists.usage.set(meter)
    before = budget.calls
    try:
        row = {
            "id": case["id"] + "-" + side,
            "sha": case[side],
            "input_digest": sha256(json.dumps(state, sort_keys=True).encode()).hexdigest(),
        }
        try:
            row["findings"] = evaluate(state, budget)
        except ValueError as e:
            row["error"] = str(e)
        row.update(
            seconds=round(time.monotonic() - start, 2),
            calls=budget.calls - before,
            tokens=sum(r["input"] + r["output"] for r in meter["requests"]),
        )
        return row
    finally:
        specialists.usage.reset(token)


def reviewer_version():
    package = ROOT / "src/review"
    return sha256(
        b"".join(
            (package / name).read_text(encoding="utf8").encode()
            for name in (
                "specialists.py",
                "context.py",
                "nodes.py",
                "prompts.py",
                "suggestions.py",
                "python_checks.py",
                "control_flow.py",
                "execution.py",
            )
        )
    ).hexdigest()


def validate_resume(saved, run):
    if saved.get("side", "both") != run["side"]:
        raise ValueError("Cannot change the planned cases")
    for k in ("model", "profile", "threshold", "manifest", "reviewer"):
        if saved.get(k) != run[k]:
            raise ValueError(f"Cannot resume after a change to {k}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="Fetch missing commits into bare Git repos"
    )
    parser.add_argument(
        "--budget", type=int, default=0, help="Max logical Groq calls. Zero checks inputs only."
    )
    parser.add_argument("--name", default="initial", help="Local output name under data/field/")
    parser.add_argument("--model", help="Optional Groq model ID for this run only")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Retry only unavailable patches from a matching report",
    )
    parser.add_argument(
        "--side",
        choices=["both", "defect", "fix"],
        default="both",
        help="Select a planned set before inference",
    )
    parser.add_argument(
        "--holdout", action="store_true", help="Run the separate set of corrected changes only"
    )
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", args.name) or args.budget < 0:
        parser.error("Invalid run name or budget")
    manifest = MANIFEST.with_name("holdout.json") if args.holdout else MANIFEST
    if args.holdout:
        args.side = "fix"
    cases = json.loads(manifest.read_text(encoding="utf8"))
    inputs = []
    for case in cases:
        directory = prepare(case, args.fetch)
        for side in ("defect", "fix"):
            if args.side not in ("both", side):
                continue
            inputs.append((case, side, review_input(directory, case, side)))
    print(f"Checked {len(inputs)} pinned source patches.", flush=True)
    if not args.budget:
        return
    os.environ.update(
        LLM_PROVIDER="groq",
        GROQ_FALLBACK_MODEL="",
        MIN_CONFIDENCE="0.8",
        MIN_SEVERITY="low",
        MAX_FINDINGS_PER_PR="20",
    )
    if args.model:
        os.environ["REVIEW_MODEL"] = args.model
    model = nodes.load_settings(public=True).review_model
    output = WORK / (args.name + ".json")
    run = {
        "model": model,
        "profile": "logic",
        "side": args.side,
        "threshold": 0.8,
        "manifest": sha256(manifest.read_text(encoding="utf8").encode()).hexdigest(),
        "dataset": manifest.stem,
        "reviewer": reviewer_version(),
        "started": datetime.now(timezone.utc).isoformat(),
        "rows": [],
    }
    if args.resume:
        saved = json.loads(output.read_text(encoding="utf8"))
        validate_resume(saved, run)
        run = saved
    else:
        with output.open("x", encoding="utf8") as f:
            json.dump(run, f)
    budget = Budget(args.budget)
    for case, side, state in inputs:
        if budget.calls >= budget.cap:
            break
        previous = next((r for r in run["rows"] if r["id"] == case["id"] + "-" + side), None)
        if previous and "error" not in previous:
            continue
        row = capture(case, side, state, budget)
        if previous:
            run.setdefault("failed_attempts", []).append(previous)
            run["rows"].remove(previous)
        run["rows"].append(row)
        tmp = output.with_suffix(".tmp")
        tmp.write_text(json.dumps(run, indent=2) + "\n", encoding="utf8")
        tmp.replace(output)
        print(
            row["id"],
            row.get("error", "ok"),
            len(row.get("findings", [])),
            "candidates",
            budget.calls,
            "calls used",
            flush=True,
        )
        if "RateLimitError" in row.get("error", ""):
            break
    if len(run["rows"]) != len(inputs) or any("error" in row for row in run["rows"]):
        raise SystemExit("Incomplete run. Missing or failed cases must be reported separately.")


if __name__ == "__main__":
    main()
