"""Rebuild public Python patches and isolate the incremental deterministic checks."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

from benchmarks.tools.replay_history import ROOT, git, review_input
from src.review import specialists

DIR = ROOT / "benchmarks/flow"
WORK = ROOT / "data/paths"
REPOS = set(
    [
        "TheAlgorithms/Python",
        "keon/algorithms",
        "OmkarPathak/pygorithm",
        "dgilland/pydash",
        "pytoolz/toolz",
        "mahmoud/boltons",
        "networkx/networkx",
        "tqdm/tqdm",
        "Textualize/rich",
        "python-attrs/attrs",
        "pytest-dev/pytest",
        "matplotlib/matplotlib",
        "python-pillow/Pillow",
        "pandas-dev/pandas",
    ]
)


def inputs(cases, fetch=False):
    groups = {}
    if len({c["sha"] for c in cases}) != len(cases):
        raise ValueError("Duplicate source revision")
    for c in cases:
        if (
            c["repo"] not in REPOS
            or not re.fullmatch(r"\w[\w/]*\.py", c["path"])
            or not all(re.fullmatch("[a-f0-9]{40}", c[k]) for k in ("sha", "fix") if k in c)
        ):
            raise ValueError("Invalid public source")
        groups.setdefault(c["repo"], []).extend(c[k] for k in ("sha", "fix") if k in c)
    for repo, shas in groups.items():
        path = WORK / repo
        url = f"https://github.com/{repo}.git"
        if fetch and not path.exists():
            path.mkdir(parents=True)
            git(path, "init", "--bare", "--quiet")
            git(path, "remote", "add", "origin", url)
        if git(path, "remote", "get-url", "origin").strip() != url:
            raise ValueError("Mismatched Git source")
        if fetch:
            git(path, "fetch", "--quiet", "--no-tags", "--depth=2", url, *shas)

    def one(c):
        path = WORK / c["repo"]
        if (
            "fix" in c
            and not git(
                path, "diff", "--name-only", c["fix"] + "^1", c["fix"], "--", c["path"]
            ).strip()
        ):
            raise ValueError("Missing reference correction")
        if "test" in c and (
            not re.fullmatch(r"\w[\w/]*\.py", c["test"])
            or not git(
                path, "diff", "--name-only", c["fix"] + "^1", c["fix"], "--", c["test"]
            ).strip()
        ):
            raise ValueError("Missing reference test change")
        return review_input(path, c, "sha")

    with ThreadPoolExecutor(6) as pool:
        return list(pool.map(one, cases))


def paired(state):
    """Use the same baseline in both arms, without any inference or publication."""
    prior = specialists.with_python_checks(state, [])
    coverage = {}
    after = specialists.with_flow_checks(state, prior, coverage)
    return prior, after, coverage
