"""Build comparable test batches from immutable Git objects, without a worktree."""

from __future__ import annotations

import hashlib
import re
from functools import partial
from pathlib import PurePosixPath

from isolated_worker.generated import generate, is_test, links
from isolated_worker.isolated_tests import SAFE_PATH, compare, files_at, isolated
from isolated_worker.patches import git

GENERATED = "test_agcra_derived.py"


def changes(repo, base, head, path):
    diff = git(
        repo, "diff", "--no-ext-diff", "--no-textconv", "--no-color", "-U0", base, head, "--", path
    )
    lines = set()
    for start, count in re.findall(r"^@@ -[\d,]+ \+(\d+)(?:,(\d+))? @@", diff, re.M):
        start = int(start)
        lines.update(range(start, start + int(count or 1)))
    return lines


def candidates(repo, rev, path, existing):
    names = []
    module = PurePosixPath(path).stem
    for row in git(repo, "ls-tree", "-rl", rev).splitlines():
        detail, _, candidate = row.partition("\t")
        mode, _, _, size = detail.split()
        if (
            mode in ("100644", "100755")
            and SAFE_PATH.fullmatch(candidate)
            and is_test(candidate)
            and candidate not in existing
            and int(size) < 125000
            and not re.search(
                r"(^|/)bench/|benchmark|performance|network|subprocess|shell|auth|security|"
                r"password|stress|fuzz|pickle|socket|command|crypto|cipher|token|url|"
                r"secret|vuln|webhook|deploy|_io|http|debug|mypy|timeit|sphinx",
                candidate,
                re.I,
            )
        ):
            names.append(candidate)
    return sorted(names, key=lambda n: (module not in n, len(n), n))[:28]


def empty():
    return dict(paired=0, covered=0, multiple=0, regressions={})


def analyze(repo, case, package, *, base=None, prior=None, export=None):
    """Hold each head test suite constant across revisions, including generated tests."""
    path, head, tests = case["path"], case["sha"], case["tests"]
    base = base or head + "^1"
    if (
        not SAFE_PATH.fullmatch(path)
        or not re.fullmatch("[a-f0-9]{40}", head)
        or not re.fullmatch(r"[a-f0-9]{40}(?:\^1)?", base)
    ):
        raise ValueError("Invalid revision or source")
    added = changes(repo, base, head, path)
    if not added:
        raise ValueError("No added lines")
    more = candidates(repo, head, path, tests)
    scan = files_at(repo, head, package, tests + more)
    if path not in scan:
        raise ValueError("Missing source")
    routes = links(scan, path)
    extra = sorted((p for p in more if p in routes), key=lambda p: (len(routes[p]), p))[:3]
    run = partial(isolated, legacy=case.get("legacy", False))

    def suite(paths, generated=None):
        if not paths and not generated:
            return empty()
        old = files_at(repo, base, package, paths)
        new = files_at(repo, head, package, paths)
        if path not in old:
            return empty()
        if generated:
            if GENERATED in new or GENERATED in old:
                raise ValueError("Fixture name occupied")
            new[GENERATED] = generated
            paths = [GENERATED]
        return compare(old, new, paths, path, added, run)

    original = prior if prior is not None else suite(tests)
    linked = suite(extra)
    code, seeds = generate(scan, path, added, [*tests, *extra])
    generated = suite([], code)
    if export and code:
        export.write_text(code, encoding="utf8")
    return dict(
        original=original,
        linked=linked,
        generated=generated,
        routes={t: routes[t] for t in [*tests, *extra] if t in routes},
        additional=extra,
        probes=seeds,
        source=hashlib.sha256(code.encode()).hexdigest(),
    )


def alerts(report):
    """Use verified anchors from the runner only. Never transmit source or test output."""
    seen = set()
    for stage in ("original", "linked", "generated"):
        for test, line in sorted(report[stage]["regressions"].items()):
            if line in seen:
                continue
            if stage == "generated":
                key = test.partition("::")[2]
                if key not in report["probes"]:
                    raise ValueError("Unknown generated test")
                kind = report["probes"][key]["rule"]
            else:
                kind = stage
            seen.add(line)
            yield dict(line=line, kind=kind)
