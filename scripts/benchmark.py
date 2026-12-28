"""Controlled cross-file regression benchmark. No GitHub access or code execution."""

import argparse
import hashlib
import json
import time
from itertools import islice

from src.rag.repository import index_snapshot
from src.review.specialists import FOCUS, analyze, signatures, usage, verify
from src.storage import Store

DOMAINS = {
    "billing": ("quote_total", "price", "currency"),
    "delivery": ("estimate_time", "region", "carrier"),
    "search": ("fetch_results", "query", "limit"),
    "orders": ("reserve_item", "sku", "quantity"),
    "image": ("resize_frame", "width", "height"),
    "storage": ("save_record", "record", "bucket"),
    "mail": ("send_notice", "address", "subject"),
    "catalog": ("list_products", "category", "page"),
    "reports": ("format_date", "date", "zone"),
    "metrics": ("count_events", "event", "interval"),
}


def cases():
    for package, (fn, x, y) in DOMAINS.items():
        # New function signature, call site, alias, import origin, expected break.
        variants = [
            (f"{x}, {y}", "1", False, package, True),
            (f"{x}, {y}=None", "1", False, package, False),
            (f"{x}, *, {y}", "1", False, package, True),
            (f"{x}, *, {y}", f"1, {y}=2", False, package, False),
            (f"{x}, {y}", f"{x}=1", True, package, True),
            (f"{x}, {y}", "1, 2", True, package, False),
            (f"{x}, {y}", f"{y}=2", False, package, True),
            (f"{x}, {y}", "1", False, "external", False),
            (f"{x}, /, {y}", "1", False, package, True),
            (f"{x}, *, {y}=None", "1", True, package, False),
            (f"{x}, {y}", "", True, package, True),
            (f"{x}, {y}", f"{y}=2, {x}=1", False, package, False),
        ]
        for idx, (args, values, alias, origin, broken) in enumerate(variants):
            path = f"{package}/api.py"
            line = 2 + idx % 4
            label = f"{package}-{idx}"
            declaration = f"def {fn}({args}):"
            source = "\n" * (line - 1) + declaration + f"\n    return {x}\n"
            caller = (
                f"from {origin}.api import {fn}"
                + (" as use" if alias else "")
                + f"\n\nresult = {'use' if alias else fn}({values})\n"
            )
            files = {
                path: source,
                "client.py": caller,
                "other.py": f"from another.module import {fn}\n{fn}()\n",
                "helpers.py": "def helper():\n    pass\n",
            }
            chunk = {
                "file_path": path,
                "formatted": f"-L{line} | def {fn}({x}):\n+L{line} | {declaration}",
                "hunks": [
                    {
                        "lines": [
                            {
                                "line_type": "add",
                                "new_line_number": line,
                                "content": declaration,
                                "diff_position": 2,
                            }
                        ]
                    }
                ],
            }
            yield label, files, chunk, broken, line


def benchmark(profile="contracts", limit=120):
    db = Store(":memory:")
    start = time.perf_counter()
    tp = fp = fn = tn = duplicates = anchored = published = errors = 0
    misses = []
    meter = {"requests": [], "fresh": {}, "saved": {}, "hits": 0}
    token = usage.set(meter)
    try:
        for label, files, chunk, expected, line in islice(cases(), limit):
            path = chunk["file_path"]
            tree = [
                (p, hashlib.sha256(code.encode()).hexdigest(), len(code))
                for p, code in files.items()
            ]
            contexts = {}
            if profile != "no-context":
                contexts, _ = index_snapshot("bench/demo", tree, lambda p, _: files[p], db, [chunk])
            state = {
                "diff_chunks": [chunk],
                "file_contents": {path: files[path]},
                "contexts": contexts,
            }
            if profile == "specialists":
                state.update(candidates=[], errors=[])
                for focus in FOCUS:
                    result = analyze(state, focus)
                    state["candidates"].extend(result["candidates"])
                    state["errors"].extend(result["errors"])
                result = verify(state)
                if state["errors"] or result.get("errors"):
                    errors += 1
                    misses.append(label)
                    continue
                findings = result["findings"]
            else:
                findings = signatures(state)
            published += len(findings)
            matches = [
                f
                for f in findings
                if f["line"] == line and f["file"] == path and f["position"] == 2
            ]
            anchored += len(matches)
            duplicates += len(findings) - len({(f["file"], f["line"]) for f in findings})
            # Only a concrete missing-argument diagnosis with the right caller counts.
            detected = any("client.py:3" in f["body"] and "omit" in f["body"] for f in matches)
            tp += int(expected and detected)
            fp += len(findings) - int(expected and detected)
            fn += int(expected and not detected)
            tn += int(not expected and not findings)
            if len(findings) != int(expected) or detected != expected:
                misses.append(label)
    finally:
        usage.reset(token)
    return dict(
        profile=profile,
        cases=limit,
        true_positive=tp,
        false_positive=fp,
        false_negative=fn,
        true_negative=tn,
        duplicates=duplicates,
        errors=errors,
        precision=tp / (tp + fp) if tp + fp else None,
        recall=tp / (tp + fn) if tp + fn else None,
        inline_accuracy=anchored / published if published else None,
        model_calls=len(meter["requests"]),
        seconds=round(time.perf_counter() - start, 3),
        misses=misses,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--profile", choices=["contracts", "no-context", "specialists"], default="contracts"
    )
    parser.add_argument(
        "--limit", type=int, help="Required for specialists, which uses the configured model quota"
    )
    args = parser.parse_args()
    if args.profile == "specialists" and not args.limit:
        parser.error("Provide --limit for real inference")
    if args.limit is not None and not 1 <= args.limit <= 120:
        parser.error("Use a limit between 1 and 120")
    report = benchmark(args.profile, args.limit or 120)
    print(json.dumps(report, indent=2))
    if report["errors"] or (args.profile == "contracts" and report["misses"]):
        raise SystemExit(1)
