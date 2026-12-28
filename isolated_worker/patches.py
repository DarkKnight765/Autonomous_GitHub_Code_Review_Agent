"""Read pinned Git objects and produce review inputs without checking out a tree."""

import os
import subprocess
from dataclasses import asdict

from src.github_client.diff_parser import DiffParser, format_diff_for_review


def git(path, *args):
    return subprocess.check_output(
        ["git", "-c", "credential.helper=", "-C", str(path), *args],
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        timeout=120,
    ).decode("utf8")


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
