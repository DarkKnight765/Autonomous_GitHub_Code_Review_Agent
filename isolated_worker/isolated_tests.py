"""Compare pinned Git revisions with the same upstream pytest suite in disposable containers."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import uuid
from pathlib import Path

from isolated_worker.patches import git, review_input

IMAGE = "agcra-regression:2"
WORKER = Path(__file__).with_name("regression_worker.py")
SAFE_PATH = re.compile(r"[A-Za-z_][\w/]*\.py")


def files_at(repo, rev, package, tests):
    """Read regular Python blobs only. No checkout, filters, Git hooks or archive extraction."""
    if not re.fullmatch("[a-f0-9]{40}(?:\\^1)?", rev) or not re.fullmatch(r"[a-zA-Z_]\w*", package):
        raise ValueError("Expected a full Git SHA and importable package")
    dirs = {""}
    for test in tests:
        if not SAFE_PATH.fullmatch(test):
            raise ValueError("Invalid test path")
        dirs.update(p.as_posix() + "/" for p in Path(test).parents if p != Path("."))
    entries = git(repo, "ls-tree", "-rl", rev)
    blobs = {}
    budget = 6000000
    for line in entries.splitlines():
        detail, _, path = line.partition("\t")
        if not SAFE_PATH.fullmatch(path):
            continue
        mode, kind, sha, size = detail.split()
        if mode not in ("100644", "100755") or kind != "blob":
            continue
        if not (
            path in tests
            or path in (package + ".py", "src/" + package + ".py")
            or path.startswith((package + "/", "src/" + package + "/"))
            or any(path == d + "conftest.py" or path == d + "__init__.py" for d in dirs)
            or (path.startswith(("tests/", "test/")) and not Path(path).name.startswith("test"))
        ):
            continue
        budget -= int(size)
        if budget < 0 or len(blobs) > 650:
            raise ValueError("Package exceeds the bounded runner")
        blobs[path] = sha
    payload = "".join(h + "\n" for h in blobs.values()).encode("ascii")
    data = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "--batch"],
        input=payload,
        stdout=subprocess.PIPE,
        check=True,
        timeout=25,
    ).stdout
    pos = 0
    files = {}
    for path, sha in blobs.items():
        end = data.index(b"\n", pos)
        key, kind, size = data[pos:end].split()
        if key.decode() != sha or kind != b"blob":
            raise ValueError("Malformed Git batch")
        pos = end + 1
        files[path] = data[pos : pos + int(size)].decode("utf8")
        pos += int(size) + 1
    return files


def isolated(files, tests, path, lines, *, legacy=False):
    name = "agcra-test-" + uuid.uuid4().hex
    command = [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=65534:65534",
        "--pids-limit=32",
        "--memory=256m",
        "--memory-swap=256m",
        "--cpus=1",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=56m,mode=1777",
        "-i",
        "agcra-regression:legacy" if legacy else IMAGE,
        "python",
        "-I",
        "-B",
        "-c",
        WORKER.read_text(encoding="utf8"),
        "--offline-worker",
    ]
    package = path.removeprefix("src/").split("/")[0].removesuffix(".py")
    payload = json.dumps(
        dict(files=files, tests=tests, path=path, lines=sorted(lines), package=package)
    ).encode()
    try:
        result = subprocess.run(command, input=payload, capture_output=True, timeout=25)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=10)
        return None
    if result.returncode or len(result.stdout) > 2500000:
        return None
    try:
        reply = json.loads(result.stdout)
        if reply.get("status") not in (0, 1):
            return None
        rows = reply["rows"]
        for node, (status, anchor, count) in rows.items():
            if (
                len(node) > 1500
                or node.split("::")[0] not in tests
                or status not in ("passed", "failed", "skipped", "error")
                or anchor is not None
                and anchor not in lines
                or type(count) is not int
            ):
                return None
        return rows
    except (ValueError, AttributeError, KeyError, TypeError, RecursionError):
        return None


def compare(old, new, tests, path, added, runner=isolated):
    if not tests or not all(p in new for p in tests):
        raise ValueError("Missing pinned test files")
    parent = dict(old)
    # Hold head assertions and their fixtures fixed across the two arms.
    for name in old.keys() | new.keys():
        if (
            name in tests
            or name.startswith(("tests/", "test/"))
            or name.split("/")[-1] == "conftest.py"
        ):
            if name in new:
                parent[name] = new[name]
            else:
                parent.pop(name, None)

    def once():
        baseline = runner(parent, tests, path, set())
        after = runner(new, tests, path, set(added))
        if baseline is None or after is None:
            return None
        common = {
            k
            for k, v in baseline.items()
            if v[0] == "passed" and k in after and after[k][0] in ("passed", "failed")
        }
        failures = {
            k: v[1] for k, v in after.items() if k in common and v[0] == "failed" and v[1] in added
        }
        return dict(
            paired=len(common),
            covered=sum(after[k][1] is not None for k in common),
            multiple=sum(after[k][1] is not None and after[k][2] > 1 for k in common),
            regressions=failures,
        )

    result = once()
    if not result or not result["paired"]:
        return dict(paired=0, covered=0, multiple=0, regressions={})
    if result["regressions"]:
        repeat = once()
        if not repeat:
            result["regressions"] = {}
        else:
            result["regressions"] = {
                k: v for k, v in result["regressions"].items() if repeat["regressions"].get(k) == v
            }
    return result


def evaluate(repo, case, package, state=None):
    if state is None:
        state = review_input(repo, case, "sha")
    chunk = state["diff_chunks"][0]
    added = {
        change["new_line_number"]
        for h in chunk["hunks"]
        for change in h["lines"]
        if change["line_type"] == "add"
    }
    sha = case["sha"]
    path = case["path"]
    tests = case["tests"]
    old = files_at(repo, sha + "^1", package, tests)
    head = files_at(repo, sha, package, tests)
    if path not in head or path not in old:
        raise ValueError("Module outside selected package")
    from functools import partial

    return compare(
        old, head, tests, path, added, partial(isolated, legacy=case.get("legacy", False))
    )


def review(repo, case, package, *, archive=None):
    """Paired dry run. The optional evidence archive is only for offline scoring."""
    from src.review import specialists
    from src.review.regressions import finding, regression_findings

    state = review_input(repo, case, "sha")
    head = files_at(repo, case["sha"], package, case["tests"])
    state["file_contents"].update({test: head[test] for test in case["tests"]})
    prior = specialists.with_python_checks(state, specialists.signatures(state))
    previous = specialists.with_flow_checks(state, prior)
    coverage = {}
    static = specialists._append_checks(previous, regression_findings(state, coverage))
    result = archive if archive is not None else evaluate(repo, case, package, state)
    chunk = state["diff_chunks"][0]
    added = {
        line["new_line_number"]: line["diff_position"]
        for h in chunk["hunks"]
        for line in h["lines"]
        if line["line_type"] == "add"
    }
    groups = {}
    for node, line in sorted(result["regressions"].items()):
        if line not in added or node.partition("::")[0] not in case["tests"]:
            raise ValueError("Invalid test evidence")
        groups.setdefault(line, []).append(node)
    reports = []
    path = case["path"]
    for line, nodes in groups.items():
        # Strip fixture representations and any non-identifier text.
        test = re.sub(r"[^\w./: -]", "", nodes[0].partition("[")[0])[:175]
        body = (
            f"{test} passed on the parent and failed on the head in two independent runs. "
            "The failing test reached this changed line. Reproduce with the same head tests "
            "on both revisions."
        )
        entry = finding(
            path, head[path], added, line, "Reproducible upstream test regression", body
        )
        reports.append(dict(entry, reviewer="pytest"))
    combined = specialists._append_checks(static, reports)
    return dict(**result, probes=coverage, findings=combined)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("sha")
    parser.add_argument("package")
    parser.add_argument("path")
    parser.add_argument("tests", nargs="+")
    parser.add_argument(
        "--legacy", action="store_true", help="Use the separately built Python 3.9 image"
    )
    args = parser.parse_args()
    if not re.fullmatch(r"[a-f0-9]{40}", args.sha) or not SAFE_PATH.fullmatch(args.path):
        parser.error("Expected a full Git SHA and a Python source path")
    report = review(args.repo, vars(args), args.package)
    print(json.dumps(report, indent=2))
    if report["findings"] or report["regressions"]:
        raise SystemExit(1)
    if not report["paired"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
