"""Trusted main-branch entry point for the public AGCRA GitHub Actions worker."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path

import httpx

from isolated_worker.cloud_suite import GENERATED, alerts, analyze, changes
from isolated_worker.generated import is_test
from isolated_worker.isolated_tests import SAFE_PATH, compare, files_at, isolated
from isolated_worker.patches import git
from isolated_worker.property_suite import TEST, evaluate
from src.execution_bridge import ENDPOINT, REPO, SERVICE, Anchor, Receipt, audience


def fetch(directory, repo, revisions):
    """Only the two pinned public repositories. Never check out a PR or invoke its scripts."""
    if repo not in (REPO, "pytoolz/toolz", "more-itertools/more-itertools") or not all(
        re.fullmatch(r"[0-9a-f]{40}", r) for r in revisions
    ):
        raise ValueError("Unexpected public source")
    git(directory, "init", "--bare", "--quiet")
    git(
        directory,
        "fetch",
        "--quiet",
        "--no-tags",
        "--depth=2",
        f"https://github.com/{repo}.git",
        *revisions,
    )


def public_pr(event):
    run = event["workflow_run"]
    head = run["head_sha"]
    if run["event"] != "pull_request" or not re.fullmatch("[0-9a-f]{40}", head):
        return None
    headers = {"Authorization": "Bearer " + os.environ["GH_TOKEN"]}
    with httpx.Client(
        base_url=f"https://api.github.com/repos/{REPO}/", headers=headers, timeout=15
    ) as client:
        response = client.get(f"commits/{head}/pulls")
        response.raise_for_status()
        for pr in response.json():
            if (
                pr["state"] != "open"
                or pr.get("draft")
                or pr["base"]["ref"] != "main"
                or pr["head"]["sha"] != head
                or pr["base"]["repo"]["full_name"] != REPO
            ):
                continue
            base = pr["base"]["sha"]
            response = client.get(f"compare/{base}...{head}")
            response.raise_for_status()
            return pr["number"], base, head, response.json()["merge_base_commit"]["sha"]
    return None


def summary(receipt, path, report):
    receipt.tested += 1
    receipt.generated += len(report["probes"])
    receipt.paired += sum(report[s]["paired"] for s in ("original", "linked", "generated"))
    signals = list(alerts(report))
    evidence = report.get("properties", {})
    checked = len(evidence.get("checks", []))
    receipt.property_plans += len(evidence.get("plans", []))
    receipt.checked_properties += checked
    seen = {a["line"] for a in signals}
    for item in evidence.get("confirmed", []):
        if item["line"] not in seen:
            signals.append(dict(line=item["line"], kind=item["rule"], basis=item["basis"]))
            seen.add(item["line"])
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as output:
        print(f"### {path}", file=output)
        print(
            f"Checked {len(report['additional'])} dependent suites "
            f"and generated {len(report['probes'])} tests.",
            file=output,
        )
        if evidence.get("plans"):
            print(f"Property variants reaching edited lines {checked}.", file=output)
            for item in evidence["confirmed"]:
                print(
                    f"- Reproduced {item['rule']} ({item['basis']}) in "
                    f"test_law_{item['index']}_{item['sample']}.",
                    file=output,
                )
        for signal in signals:
            print(f"- Repeated failure on line {signal['line']} ({signal['kind']})", file=output)
            if len(receipt.findings) < 10:
                receipt.findings.append(Anchor(file=path, **signal))
        if not signals:
            if not checked and not any(
                report[s]["paired"] for s in ("original", "linked", "generated")
            ):
                print("No comparable tests. This module was not verified.", file=output)
            else:
                print("No repeated failure on a changed line.", file=output)


def smoke(directory, run_id):
    # Public bug and its repair. The fix is only used after the worker has made its decision.
    head = "bf54b0dcb1ad762a9c1770e53512da0cc199beec"
    fix = "dd87e4f20f6ef591a57f3d28f43c1d1eb1318794"
    path = "toolz/itertoolz.py"
    fetch(directory, "pytoolz/toolz", [head, fix])
    # Exercise automatic suite selection just as a live pull request does.
    case = dict(sha=head, path=path, tests=[])
    target = directory / "derived.py"
    report = analyze(directory, case, "toolz", export=target)
    failures = report["generated"]["regressions"]
    if len(failures) != 4 or "toolz/tests/test_itertoolz.py" not in report["additional"]:
        raise RuntimeError("Worker self-test missed its known regression or import edge")
    fixed = files_at(directory, fix, "toolz", [])
    fixed[GENERATED] = target.read_text(encoding="utf8")
    confirmation = isolated(fixed, [GENERATED], path, set())
    if not confirmation or any(confirmation.get(k, [None])[0] != "passed" for k in failures):
        raise RuntimeError("Reference correction did not resolve all failures")
    revision = os.environ["GITHUB_SHA"]
    project_tests = ["tests/test_github_client.py", "tests/test_regressions.py"]
    project = files_at(Path.cwd(), revision, "src", project_tests)
    results = isolated(project, project_tests, "src/review/regressions.py", set())
    if (
        not results
        or any(
            not any(
                node.startswith(t + "::") and row[0] == "passed" for node, row in results.items()
            )
            for t in project_tests
        )
        or any(row[0] in ("failed", "error") for row in results.values())
    ):
        raise RuntimeError("The isolated image could not run AGCRA project tests")
    receipt = Receipt(
        pr=0, head=revision, base=revision, run=run_id, tested=0, paired=0, generated=0, findings=[]
    )
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as output:
        print(
            "## Self-test on a known historical regression\n\n"
            "All four failing probes passed on the upstream correction.\n\n"
            f"Offline AGCRA checks passed: {sum(r[0] == 'passed' for r in results.values())}.",
            file=output,
        )
    summary(receipt, path, report)
    # A new method has no successful parent call. Check an independent state model.
    workspace = directory / "cursor"
    workspace.mkdir()
    cursor = "b63055332f8af7c907c83e12c3eabf5e189faf47"
    repair = "080fb1397fc06cb6e0f84a769ef5adec8d47c869"
    fetch(workspace, "more-itertools/more-itertools", [cursor, repair])
    path = "more_itertools/more.py"
    checks = evaluate(workspace, "more_itertools", cursor + "^1", cursor, path, export=target)
    if not any(c["rule"] == "cursor" and c["basis"] == "new" for c in checks["confirmed"]):
        raise RuntimeError("Missing new API counterexample")
    fixed = files_at(workspace, repair, "more_itertools", [])
    fixed[TEST] = target.read_text(encoding="utf8")
    rows = isolated(fixed, [TEST], path, set())
    if not rows or any(row[0] != "passed" for row in rows.values()):
        raise RuntimeError("State model disagreed with the upstream repair")
    from isolated_worker.cloud_suite import empty

    summary(
        receipt,
        path,
        dict(
            properties=checks,
            original=empty(),
            linked=empty(),
            generated=empty(),
            probes={},
            additional=[],
        ),
    )
    receipt.findings.clear()
    return receipt


def retry_project_suites(directory, package, parent, head, path, report, deadline):
    """One missing application dependency can prevent a whole pytest batch collecting."""
    tests = report["additional"]
    linked = report["linked"]
    if len(tests) < 2 or linked["paired"]:
        return
    added = changes(directory, parent, head, path)
    for test in tests:
        if time.monotonic() >= deadline:
            return
        group = [test]
        old = files_at(directory, parent, package, group)
        if path not in old:
            continue
        new = files_at(directory, head, package, group)
        result = compare(old, new, group, path, added)
        for key in ("paired", "covered", "multiple"):
            linked[key] += result[key]
        linked["regressions"].update(result["regressions"])


def review_pr(directory, event, run_id):
    info = public_pr(event)
    if not info:
        return None
    number, base, head, parent = info
    fetch(directory, REPO, [parent, head])
    receipt = Receipt(
        pr=number, head=head, base=base, run=run_id, tested=0, paired=0, generated=0, findings=[]
    )
    paths = git(
        directory,
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--diff-filter=AM",
        "--name-only",
        parent,
        head,
        "--",
        "*.py",
    ).splitlines()
    deadline = time.monotonic() + 90
    for path in paths:
        if receipt.tested >= 3 or time.monotonic() > deadline:
            break
        if not SAFE_PATH.fullmatch(path) or is_test(path) or len(path) > 220:
            continue
        package = path.partition("/")[0].removesuffix(".py")
        if path.startswith("src/") and "src/__init__.py" not in git(
            directory, "ls-tree", "-r", "--name-only", head, "--", "src/__init__.py"
        ):
            package = path.split("/")[1].removesuffix(".py")
        try:
            report = analyze(directory, dict(path=path, sha=head, tests=[]), package, base=parent)
            retry_project_suites(directory, package, parent, head, path, report, deadline)
        except (ValueError, UnicodeError, RecursionError):
            continue
        if time.monotonic() < deadline:
            try:
                report["properties"] = evaluate(directory, package, parent, head, path)
            except (ValueError, UnicodeError, RecursionError):
                pass
        summary(receipt, path, report)
    return receipt


def publish(receipt):
    """GitHub signs an audience containing the hash of the exact report."""
    with httpx.Client(timeout=20) as client:
        if receipt.pr == 0:
            for _ in range(24):
                try:
                    page = client.get(SERVICE + "/health")
                    if page.status_code == 200 and page.json().get("revision") == receipt.head[:12]:
                        break
                except (ValueError, httpx.HTTPError):
                    pass
                time.sleep(6)
            else:
                raise RuntimeError("Render did not finish deploying the tested revision")
        body = receipt.model_dump_json().encode()
        url = httpx.URL(os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"]).copy_add_param(
            "audience", audience(body)
        )
        token = client.get(
            url, headers={"Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]}
        )
        if token.status_code != 200:
            raise RuntimeError("Missing workflow identity")
        response = client.post(
            SERVICE + ENDPOINT,
            content=body,
            headers={
                "Authorization": "Bearer " + token.json()["value"],
                "Content-Type": "application/json",
            },
        )
        if response.status_code != 200 or response.json().get("run") != receipt.run:
            raise RuntimeError(
                f"Render did not accept the signed report (HTTP {response.status_code})"
            )
    print(f"Render acknowledged run {receipt.run} with {receipt.paired} comparable tests.")


def main():
    if os.environ["GITHUB_REPOSITORY"] != REPO or os.environ["GITHUB_REF"] != "refs/heads/main":
        raise ValueError("Expected the trusted project branch")
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf8"))
    run_id = int(os.environ["GITHUB_RUN_ID"])
    with tempfile.TemporaryDirectory() as temp:
        if os.environ["GITHUB_EVENT_NAME"] == "workflow_run":
            receipt = review_pr(Path(temp), event, run_id)
        else:
            receipt = smoke(Path(temp), run_id)
    if receipt:
        publish(receipt)


if __name__ == "__main__":
    main()
