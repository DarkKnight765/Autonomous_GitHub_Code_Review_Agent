"""Replay self-contained tests with data records and bounded, statically resolved calls.

No Python code from a pull request is imported or compiled here. Anything outside
the supported subset (including implicit class behavior) invalidates that probe.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from src.review.control_flow import before, eligible, functions, literal
from src.review.execution import (
    CALLS,
    SCALARS,
    Break,
    Continue,
    Cycle,
    Returned,
    Trace,
    Unknown,
    binary,
    bounded,
    require,
)


@dataclass(eq=False, repr=False)
class Instance:
    owner: str
    fields: dict = field(default_factory=dict)


def plain_class(cls):
    if (
        cls.decorator_list
        or cls.keywords
        or any(not isinstance(b, ast.Name) or b.id != "object" for b in cls.bases)
    ):
        return False
    for stmt in cls.body:
        if isinstance(stmt, (ast.Pass, ast.Expr)) and (
            isinstance(stmt, ast.Pass) or isinstance(stmt.value, ast.Constant)
        ):
            continue
        if (
            not isinstance(stmt, ast.FunctionDef)
            or stmt.decorator_list
            or (stmt.name.startswith("__") and stmt.name != "__init__")
        ):
            return False
    return True


def simple_record(cls, decorators):
    """Model plain dataclass field assignment only, without executing decorators."""
    if cls.bases or cls.keywords or len(cls.decorator_list) != 1:
        return False
    decorator = cls.decorator_list[0]
    if not isinstance(decorator, ast.Name) or decorator.id not in decorators:
        return False
    names = set()
    for n in cls.body:
        if isinstance(n, ast.AnnAssign):
            if not (
                isinstance(n.target, ast.Name)
                and isinstance(n.annotation, ast.Name)
                and n.annotation.id in ("int", "float", "bool", "str", "list", "tuple")
                and not n.value
                and n.target.id not in names
            ):
                return False
            names.add(n.target.id)
        elif (
            isinstance(n, ast.FunctionDef) and not n.decorator_list and not n.name.startswith("__")
        ):
            continue
        else:
            return False
    return 0 < len(names) <= 8


def model(source):
    table, hidden, _ = functions(source)
    body = ast.parse(source).body
    types = {}
    occupied = set()
    defined = set()
    decorators = set()
    for stmt in body:
        if isinstance(stmt, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            name = stmt.name
            require(name not in occupied)
            occupied.add(name)
            defined.add(name)
            if isinstance(stmt, ast.ClassDef) and (
                plain_class(stmt) or simple_record(stmt, decorators)
            ):
                types[name] = stmt
        elif isinstance(stmt, (ast.ImportFrom, ast.Import)):
            if isinstance(stmt, ast.ImportFrom) and stmt.module == "dataclasses" and not stmt.level:
                decorators.update(a.asname or a.name for a in stmt.names if a.name == "dataclass")
            aliases = {a.asname or a.name.split(".")[0] for a in stmt.names}
            require(not aliases & defined)
            occupied.update(aliases)
        else:
            written = {
                n.id
                for n in ast.walk(stmt)
                if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del))
            }
            require(not written & (defined | decorators))
            occupied.update(written)
    return {k: v for k, v in table.items() if eligible(v)}, types, hidden


def binding(fn, args, kwargs):
    """Bind exact positional/keyword arguments. Never evaluate a default expression."""
    a = fn.args
    require(not (a.kwarg or a.vararg or a.kwonlyargs))
    names = [p.arg for p in a.posonlyargs + a.args]
    require(len(args) <= len(names))
    require(set(kwargs) <= set(names[max(len(args), len(a.posonlyargs)) :]))
    bound = list(args)
    for i, name in enumerate(names[len(args) :], len(args)):
        if name in kwargs:
            bound.append(kwargs[name])
        else:
            offset = i - len(names) + len(a.defaults)
            require(offset >= 0)
            v = literal(a.defaults[offset])
            require(type(v) in SCALARS)
            bound.append(v)
    return bound


class Probe(Trace):
    def __init__(self, defs, imports, added):
        self.defs, self.types, hidden = defs
        super().__init__(hidden=hidden, steps=1200)
        self.imports = imports
        self.added = added
        self.anchor = None
        self.calls = []
        self.objects = 0

    def tick(self, n):
        super().tick(n)
        if self.depth and n.lineno in self.added:
            self.anchor = n.lineno

    def assign(self, target, value):
        if isinstance(target, ast.Attribute):
            obj = self.value(target.value)
            require(type(obj) is Instance and not target.attr.startswith("__"))
            require(len(obj.fields) < 32 and f"{obj.owner}.{target.attr}" not in self.defs)
            obj.fields[target.attr] = value if type(value) is Instance else bounded(value)
        elif isinstance(target, ast.Name) and type(value) is Instance:
            self.values[target.id] = value
        else:
            super().assign(target, value)

    def block(self, stmts):
        for stmt in stmts:
            if isinstance(stmt, ast.AugAssign) and isinstance(stmt.target, ast.Attribute):
                require(isinstance(stmt.target.value, ast.Name))
                self.tick(stmt)
                old = self.value(stmt.target)
                require(type(old) in SCALARS)
                self.assign(stmt.target, binary(type(stmt.op), old, self.value(stmt.value)))
            else:
                super().block([stmt])

    def invoke(self, key, args, kwargs):
        require(key in self.defs)
        fn = self.defs[key]
        require(
            not any(
                isinstance(n, (ast.Lambda, ast.ClassDef, ast.AsyncFunctionDef))
                or isinstance(n, ast.FunctionDef)
                and n is not fn
                for n in ast.walk(fn)
            )
        )
        self.calls.append(key)
        if fn.lineno in self.added:
            self.anchor = fn.lineno
        return self.recurse(fn, binding(fn, args, kwargs))

    def value(self, n):
        if isinstance(n, ast.Attribute):
            self.tick(n)
            obj = self.value(n.value)
            require(type(obj) is Instance and n.attr in obj.fields)
            return obj.fields[n.attr]
        if isinstance(n, ast.Compare) and self.objects:
            # Dataclass equality would require modeling generated methods.
            require(not any(t.decorator_list for t in self.types.values()))
        if not isinstance(n, ast.Call):
            return super().value(n)
        f = n.func
        key = None
        receiver = None
        if isinstance(f, ast.Name):
            require(f.id not in self.values)
            key = f.id if self.depth else self.imports.get(f.id)
            if key not in self.defs and key not in self.types:
                require(f.id in CALLS or f.id == "isinstance")
                require(f.id not in self.imports)
                # The interpreter must not manufacture string representations of objects.
                require(f.id != "str" or not self.objects)
                return super().value(n)
        elif isinstance(f, ast.Attribute):
            if (
                not self.depth
                and isinstance(f.value, ast.Name)
                and self.imports.get(f.value.id) == "@module"
                and f.value.id not in self.values
            ):
                key = f.attr
            else:
                # Looking up an owner must never run a call twice.
                require(isinstance(f.value, (ast.Name, ast.Attribute, ast.Call)))
                receiver = self.value(f.value)
                if type(receiver) is not Instance:
                    require(isinstance(f.value, ast.Name))
                    return super().value(n)
                require(f.attr not in receiver.fields)
                key = receiver.owner + "." + f.attr
        else:
            raise Unknown()
        self.tick(n)
        require(
            all(k.arg for k in n.keywords) and not any(isinstance(a, ast.Starred) for a in n.args)
        )
        args = [self.value(a) for a in n.args]
        kw = {k.arg: self.value(k.value) for k in n.keywords}
        require(len(kw) == len(n.keywords))
        if key in self.types:
            require(self.objects < 12)
            self.objects += 1
            obj = Instance(key)
            if self.types[key].decorator_list:
                fields = [s.target.id for s in self.types[key].body if isinstance(s, ast.AnnAssign)]
                require(len(args) + len(kw) == len(fields) and set(kw) == set(fields[len(args) :]))
                obj.fields.update(zip(fields, args))
                obj.fields.update(kw)
            elif any(getattr(n, "name", None) == "__init__" for n in self.types[key].body):
                require(self.invoke(key + ".__init__", [obj, *args], kw) is None)
            else:
                require(not args and not kw)
            return obj
        if receiver is not None:
            args.insert(0, receiver)
        return self.invoke(key, args, kw)


def literal_rows(fn, params):
    """Only plain pytest cases with positionally matched literal rows."""
    names = [a.arg for a in fn.args.args]
    if not fn.decorator_list:
        if eligible(fn) and names == params:
            yield {}
        return
    if (
        len(fn.decorator_list) != 1
        or fn.args.vararg
        or fn.args.kwarg
        or fn.args.kwonlyargs
        or fn.args.defaults
    ):
        return
    dec = fn.decorator_list[0]
    if (
        not isinstance(dec, ast.Call)
        or dec.keywords
        or len(dec.args) != 2
        or ast.unparse(dec.func) != "pytest.mark.parametrize"
    ):
        return
    columns, rows = dec.args
    if not (
        isinstance(columns, ast.Constant)
        and isinstance(columns.value, str)
        and isinstance(rows, (ast.List, ast.Tuple))
    ):
        return
    keys = [k.strip() for k in columns.value.split(",")]
    if names != params + keys:
        return
    for row in rows.elts[:16]:
        if len(keys) == 1:
            args = [row]
        elif isinstance(row, (ast.Tuple, ast.List)) and len(row.elts) == len(keys):
            args = row.elts
        else:
            continue
        try:
            yield {key: literal(value) for key, value in zip(keys, args)}
        except Unknown:
            continue


def test_cases(path, source):
    """Use only full, direct imports. No fixture or plugin emulation."""
    module = path.removeprefix("src/")[:-3].replace("/", ".").removesuffix(".__init__")
    tree = ast.parse(source)
    imports = {}
    hidden = set()
    tests = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and not node.level and node.module == module:
            for a in node.names:
                require(a.name != "*")
                imports[a.asname or a.name] = a.name
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name == module and (a.asname or "." not in module):
                    imports[a.asname or a.name] = "@module"
        elif isinstance(node, ast.FunctionDef):
            tests.append((node, []))
        elif isinstance(node, ast.ClassDef) and not node.decorator_list and not node.keywords:
            if any(
                getattr(t, "name", "") in ("setUp", "setUpClass", "setup_method", "__init__")
                for t in node.body
            ):
                continue
            if node.bases and not all(
                ast.unparse(b) in ("TestCase", "unittest.TestCase") for b in node.bases
            ):
                continue
            tests.extend((n, ["self"]) for n in node.body if isinstance(n, ast.FunctionDef))
        else:
            hidden.update(
                n.id
                for n in ast.walk(node)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
            )
    if not imports or set(imports) & hidden:
        return
    for fn, params in tests:
        if not fn.name.startswith("test") or fn.args.posonlyargs or fn.end_lineno - fn.lineno > 150:
            continue
        if not any(isinstance(n, ast.Name) and n.id in imports for n in ast.walk(fn)):
            continue
        for row in literal_rows(fn, params):
            yield fn, imports, row


def check_statement(probe, s):
    """A supported assertion must be reached in the same order in both revisions."""
    if isinstance(s, ast.Assert):
        return bool(probe.value(s.test))
    if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call):
        call = s.value
        if (
            isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name)
            and call.func.value.id == "self"
            and call.func.attr == "assertEqual"
        ):
            require(len(call.args) == 2 and not call.keywords)
            a, b = (probe.value(x) for x in call.args)
            require(type(a) is not Instance and type(b) is not Instance)
            return a == b
    require(isinstance(s, (ast.Assign, ast.AnnAssign, ast.Expr)))
    probe.block([s])
    return None


def replay(fn, imports, old, new, added, coverage, row):
    prior = Probe(old, imports, {})
    head = Probe(new, imports, added)
    for probe in (prior, head):
        probe.values = {k: v.copy() if type(v) is list else v for k, v in row.items()}
    for stmt in fn.body:
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            continue
        try:
            passing = check_statement(prior, stmt)
        except (IndexError, ZeroDivisionError, UnboundLocalError):
            return
        if passing is False:
            return
        try:
            result = check_statement(head, stmt)
        except (IndexError, ZeroDivisionError, UnboundLocalError) as exc:
            if head.anchor and passing is not False:
                return head, stmt.lineno, type(exc).__name__
            return
        if passing is True and head.calls:
            coverage["assertions"] = coverage.get("assertions", 0) + 1
            for name, yes in [
                ("objects", head.objects > 0),
                ("cross_function", len(set(head.calls)) > 1),
            ]:
                if yes:
                    coverage[name] = coverage.get(name, 0) + 1
            if result is False:
                if head.anchor:
                    return head, stmt.lineno, "a failing assertion"
                return


def is_test(path):
    name = PurePosixPath(path).name
    return name.endswith("_test.py") or name.startswith("test_") and name.endswith(".py")


def regression_findings(state, coverage=None):
    if coverage is None:
        coverage = {}
    files = state.get("file_contents", {})
    tests = [(p, s) for p, s in files.items() if is_test(p) and s and len(s) <= 180000][:6]
    attempts = 0
    skip = (
        Unknown,
        Break,
        Continue,
        Cycle,
        Returned,
        ValueError,
        TypeError,
        ArithmeticError,
        SyntaxError,
        RecursionError,
        IndexError,
    )
    for chunk in state.get("diff_chunks", [])[:24]:
        path = chunk["file_path"]
        source = files.get(path)
        if not source or is_test(path) or not path.endswith(".py") or len(source) >= 250000:
            continue
        added = {
            change["new_line_number"]: change["diff_position"]
            for h in chunk["hunks"]
            for change in h["lines"]
            if change["line_type"] == "add"
        }
        if not added:
            continue
        try:
            previous = before(chunk, source.splitlines())
            if not previous:
                continue
            old, new = model(previous), model(source)
            for line, reason in broken_call(old, new, added):
                yield finding(
                    path, source, added, line, "Changed signature breaks a local call", reason
                )
        except skip:
            continue
        for test, body in tests:
            try:
                for fn, imports, row in test_cases(path, body):
                    if attempts >= 120:
                        return
                    attempts += 1
                    try:
                        failure = replay(fn, imports, old, new, added, coverage, row)
                    except skip:
                        continue
                    if failure:
                        head, line, what = failure
                        chain = " → ".join(dict.fromkeys(head.calls))[:160]
                        yield finding(
                            path,
                            source,
                            added,
                            head.anchor,
                            "Existing assertion path regressed",
                            f"Replaying {test}:{line} ({fn.name}) passes on the parent "
                            f"and reaches {what} here. Check {chain}.",
                        )
                        break
            except skip:
                continue


def finding(path, source, added, line, title, body):
    return dict(
        file=path,
        line=line,
        position=added[line],
        source_line=source.splitlines()[line - 1].strip(),
        reviewer="regression",
        confidence=0.93,
        severity="medium",
        category="bug",
        title=title,
        body=body,
        evidence=body,
    )


def accepts(fn, call, implicit):
    params = fn.args
    if (
        params.kwarg
        or params.vararg
        or any(isinstance(a, ast.Starred) for a in call.args)
        or any(k.arg is None for k in call.keywords)
    ):
        return None
    positional = params.posonlyargs + params.args
    count = len(call.args) + implicit
    keywords = {k.arg for k in call.keywords}
    allowed = positional[max(count, len(params.posonlyargs)) :] + params.kwonlyargs
    required = positional[count : len(positional) - len(params.defaults)]
    required += [a for a, d in zip(params.kwonlyargs, params.kw_defaults) if d is None]
    return (
        count <= len(positional)
        and keywords <= {p.arg for p in allowed}
        and {p.arg for p in required} <= keywords
    )


def broken_call(old, new, added):
    """A stable direct caller now fails to bind to a changed function or method."""
    prior, old_types, _ = old
    current, types, _ = new
    for owner, caller in current.items():
        if owner not in prior or ast.dump(caller) != ast.dump(prior[owner]):
            continue
        scope = owner.partition(".")[0] if "." in owner else ""
        if scope and (scope not in old_types or scope not in types):
            continue
        # Do not infer bindings across callbacks, local aliases or exception handlers.
        nodes = list(ast.walk(caller))
        if any(
            isinstance(
                n, (ast.Try, ast.Lambda, ast.comprehension, ast.ImportFrom, ast.Import, ast.With)
            )
            or isinstance(n, ast.FunctionDef)
            and n is not caller
            for n in nodes
        ):
            continue
        locals_ = {a.arg for a in caller.args.args + caller.args.posonlyargs}
        written = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        for call in nodes:
            if not isinstance(call, ast.Call):
                continue
            obj = call.func
            if isinstance(obj, ast.Name) and obj.id not in locals_ | written:
                target = obj.id
                bound = 0
                if target in old_types and target in types:
                    target += ".__init__"
                    bound = 1
            elif (
                scope
                and isinstance(obj, ast.Attribute)
                and isinstance(obj.value, ast.Name)
                and obj.value.id == "self"
                and "self" not in written
                and caller.args.args
                and caller.args.args[0].arg == "self"
            ):
                target = scope + "." + obj.attr
                bound = 1
            else:
                continue
            if target not in prior or target not in current:
                continue
            fn = current[target]
            if fn.lineno not in added:
                continue
            if accepts(prior[target], call, bound) is True and accepts(fn, call, bound) is False:
                yield (
                    fn.lineno,
                    f"The unchanged call in {owner} at line {call.lineno} matched the "
                    f"parent signature. Its arguments no longer bind to {target}. "
                    "Update this caller or preserve the original signature.",
                )


def fetch_tests(state):
    """Read at most two unchanged tests already cited by the immutable head index."""
    from src.github_client.client import GitHubReviewClient, github_token

    sources = dict(state.get("file_contents", {}))
    revision = state.get("pr_metadata", {}).get("head_sha")
    if not revision or not state.get("repo"):
        return sources
    targets = []
    for chunk in state.get("diff_chunks", []):
        path = chunk["file_path"]
        if not path.endswith(".py") or is_test(path):
            continue
        for hit in state.get("contexts", {}).get(path, []):
            candidate = hit.get("path", "")
            if (
                candidate not in sources
                and candidate not in targets
                and is_test(candidate)
                and re.fullmatch(r"[\w/]+\.py", candidate)
            ):
                targets.append(candidate)
    if targets:
        try:
            with GitHubReviewClient(
                token=None if state.get("public") else github_token()
            ) as client:
                for path in targets[:2]:
                    body = client.get_file_content(state["repo"], path, ref=revision)
                    if body and len(body) <= 180000:
                        sources[path] = body
        except Exception:
            # An unavailable optional citation is not a regression.
            pass
    return sources


def review_regressions(state):
    from src.review.specialists import _append_checks

    if state.get("errors"):
        return {}
    sources = fetch_tests(state)
    return {
        "findings": _append_checks(
            state.get("findings", []), regression_findings({**state, "file_contents": sources})
        )
    }
