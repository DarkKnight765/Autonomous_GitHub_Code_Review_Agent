"""Independently run reference cases in local, disposable, offline Docker workers."""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path


def run(items):
    worker = Path(__file__).with_name("flow_oracle.py").read_text(encoding="utf8")
    command = [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--pids-limit=16",
        "--memory=160m",
        "--cpus=1",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=65534:65534",
        "-i",
        "python:3.12-slim",
        "python",
        "-I",
        "-S",
        "-B",
        "-c",
        worker,
        "--isolated-worker",
    ]
    payload = "".join(json.dumps(x) + "\n" for x in items)
    result = subprocess.run(
        command, input=payload, text=True, capture_output=True, timeout=210, encoding="utf8"
    )
    if result.returncode:
        raise RuntimeError(f"Isolated worker failed: {result.returncode}")
    rows = [json.loads(l) for l in result.stdout.splitlines()]
    if len(rows) != len(items):
        raise ValueError("Missing reference outcomes")
    return rows


def sample(old, head, name):
    return dict(
        old=old,
        head=head,
        name=name,
        existing=any(
            isinstance(n, ast.FunctionDef) and n.name == name for n in ast.parse(old).body
        ),
    )
