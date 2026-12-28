"""Run property and state-machine checks inside the existing isolated Python image."""

from __future__ import annotations

from hashlib import sha256
from itertools import product
from pathlib import Path

from isolated_worker.cloud_suite import changes
from isolated_worker.generated import module
from isolated_worker.isolated_tests import files_at, isolated
from isolated_worker.properties import iterator_contract, plans

TEST = "test_agcra_contract_cases.py"
TEMPLATE = Path(__file__).with_name("property_runtime.py")


def variants(plan):
    if plan["rule"] == "width":
        return list(product((1, 2, 4, 8), (1, 2, 4, 8, 16)))
    if plan["rule"] == "ordering":
        return list(range(2, 6))
    return [None]


def render(target, rules):
    source = [TEMPLATE.read_text(encoding="utf8")]
    for i, plan in enumerate(rules):
        source.append(f"def test_control_{i}():\n    check({target!r}, {plan!r}, True)\n")
        for j, sample in enumerate(variants(plan)):
            source.append(
                f"def test_law_{i}_{j}():\n    check({target!r}, {plan!r}, False, {sample!r})\n"
            )
    return "\n".join(source)


def passed(rows, node):
    return rows.get(node, [None])[0] == "passed"


def assess(rules, old, head, added, run):
    """Only a passing control and a repeatable failing law can establish a finding."""
    result = {"checks": [], "confirmed": []}
    if not rules or not added:
        return result
    need_parent = any(p["basis"] != "new" for p in rules)

    def once():
        parent = run(old, set()) if need_parent else {}
        current = run(head, added)
        if current is None:
            return [], []
        checked, failed = [], []
        for i, plan in enumerate(rules):
            control = f"{TEST}::test_control_{i}"
            if not passed(current, control):
                continue
            if plan["basis"] == "paired":
                if not parent or not passed(parent, control):
                    continue
            elif plan["basis"] == "extended":
                if not parent or parent.get(control, [None])[0] != "skipped":
                    continue
            elif plan["basis"] != "new":
                continue
            for j, _ in enumerate(variants(plan)):
                test = f"{TEST}::test_law_{i}_{j}"
                if plan["basis"] == "paired" and not passed(parent, test):
                    continue
                status, line, _ = current.get(test, (None, None, None))
                if status not in ("passed", "failed") or type(line) is not int or line not in added:
                    continue
                checked.append([i, j])
                if status == "failed":
                    failed.append(
                        dict(index=i, sample=j, line=line, rule=plan["rule"], basis=plan["basis"])
                    )
        return checked, failed

    result["checks"], suspect = once()
    if suspect:
        _, repeat = once()
        result["confirmed"] = [item for item in suspect if item in repeat]
    return result


def evaluate(repo, package, base, head, path, *, export=None):
    added = changes(repo, base, head, path)
    old = files_at(repo, base, package, [])
    new = files_at(repo, head, package, [])
    if TEST in old or TEST in new or path not in new:
        raise ValueError("Unavailable test namespace or module")
    rules = plans(old.get(path), new[path], added)
    target = module(path)
    if path.startswith("src/") and "src/__init__.py" in new:
        target = "src." + target
    body = render(target, rules) if rules else ""
    if export is not None and body:
        export.write_text(body, encoding="utf8")
    if rules:
        old[TEST] = new[TEST] = body

    def run(files, lines):
        return isolated(files, [TEST], path, lines)

    result = assess(rules, old, new, added, run)
    # A mention in a cross-reference cannot establish support for a one-shot input.
    rejected = [
        item
        for item in result["confirmed"]
        if item["rule"] == "iteration"
        and not iterator_contract(new[path], rules[item["index"]]["symbol"])
    ]
    if rejected:
        result["withheld"] = rejected
        result["confirmed"] = [item for item in result["confirmed"] if item not in rejected]
    result["source"] = sha256(body.encode()).hexdigest()
    result["plans"] = [{k: plan[k] for k in ("symbol", "rule", "basis")} for plan in rules]
    return result
