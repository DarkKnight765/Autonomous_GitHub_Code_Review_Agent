"""Run only in the offline container created by isolated_worker.isolated_tests."""

import json
import os
import sys
from pathlib import Path


def run(request):
    import pytest

    work = Path("/tmp/case")
    work.mkdir()
    os.chdir(work)
    for path, body in request["files"].items():
        p = Path(path)
        if p.is_absolute() or ".." in p.parts or p.suffix != ".py":
            raise ValueError("Bad path")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf8")
    # Keep import-time version lookups offline without invoking a package build.
    package = request["package"]
    if not package.isidentifier():
        raise ValueError("Invalid package")
    info = work / (package + "-0+local.dist-info")
    info.mkdir()
    (info / "METADATA").write_text(f"Name: {package}\nVersion: 0+local\n")
    sys.path[:0] = [str(work / "src"), str(work)]
    filename = str(work / request["path"])
    added = set(request["lines"])
    rows = {}
    trace = []
    calls = set()

    def line(frame, event, arg):
        if event == "line" and frame.f_lineno in added:
            if len(trace) < 800 and (not trace or trace[-1] != frame.f_lineno):
                trace.append(frame.f_lineno)
        elif event == "call" and len(calls) < 100:
            calls.add(frame.f_code.co_name)
        return line

    def visit(frame, event, arg):
        if event == "call" and frame.f_code.co_filename == filename:
            return line(frame, event, arg)

    class Reports:
        @pytest.hookimpl(hookwrapper=True)
        def pytest_runtest_call(self, item):
            trace.clear()
            calls.clear()
            if added:
                sys.settrace(visit)
            try:
                yield
            finally:
                sys.settrace(None)

        def pytest_runtest_logreport(self, report):
            if report.when == "call" and not hasattr(report, "wasxfail") and len(rows) < 6000:
                rows[report.nodeid] = [report.outcome, trace[-1] if trace else None, len(calls)]
            elif report.when != "call" and report.failed:
                rows[report.nodeid] = ["error", None, 0]

    status = pytest.main(
        [
            "-c",
            "/dev/null",
            "--rootdir=/tmp/case",
            "--disable-warnings",
            *(
                ["--import-mode=importlib"]
                if len({Path(t).name for t in request["tests"]}) < len(request["tests"])
                else []
            ),
            "--tb=no",
            "-p",
            "no:cacheprovider",
            "-p",
            "no:faulthandler",
            "-q",
            *request["tests"],
        ],
        plugins=[Reports()],
    )
    return {"status": int(status), "rows": rows}


if __name__ == "__main__" and sys.argv[1:] == ["--offline-worker"]:
    import resource

    resource.setrlimit(resource.RLIMIT_FSIZE, (12000000, 12000000))
    resource.setrlimit(resource.RLIMIT_CPU, (16, 18))
    request = json.load(sys.stdin)
    # Never publish pytest stdout, tracebacks, fixtures, or reprs.
    output = os.dup(1)
    with open(os.devnull, "wb") as null:
        os.dup2(null.fileno(), 1)
        os.dup2(null.fileno(), 2)
    data = json.dumps(run(request), separators=(",", ":")).encode()
    with os.fdopen(output, "wb") as stream:
        stream.write(data)
