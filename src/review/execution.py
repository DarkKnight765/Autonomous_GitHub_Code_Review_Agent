"""Execute a small, bounded subset of Python over primitive values.

No eval, exec, bytecode, dynamic imports, descriptors or user-defined objects.
Unknown semantics and resource limits invalidate the probe, never the patch.
"""

from __future__ import annotations

import ast
import math
import operator as op
from dataclasses import dataclass, field


class Unknown(Exception):
    """The path leaves the supported subset."""


class Returned(Exception):
    pass


class Break(Exception):
    pass


class Continue(Exception):
    pass


class Cycle(Exception):
    pass


BIN = {
    ast.Add: op.add,
    ast.Sub: op.sub,
    ast.Mult: op.mul,
    ast.Div: op.truediv,
    ast.FloorDiv: op.floordiv,
    ast.Mod: op.mod,
    ast.Pow: op.pow,
    ast.BitAnd: op.and_,
    ast.BitOr: op.or_,
    ast.BitXor: op.xor,
    ast.RShift: op.rshift,
    ast.LShift: op.lshift,
}
CMP = {
    ast.Eq: op.eq,
    ast.NotEq: op.ne,
    ast.Lt: op.lt,
    ast.LtE: op.le,
    ast.Gt: op.gt,
    ast.GtE: op.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}
UNARY = {ast.UAdd: op.pos, ast.USub: op.neg, ast.Not: op.not_, ast.Invert: op.invert}
CALLS = {
    "len": len,
    "abs": abs,
    "min": min,
    "max": max,
    "sum": sum,
    "int": int,
    "float": float,
    "bool": bool,
    "round": round,
    "sorted": sorted,
    "range": range,
    "all": all,
    "any": any,
    "list": list,
    "tuple": tuple,
    "str": str,
    "ord": ord,
    "chr": chr,
    "bin": bin,
    "hex": hex,
    "oct": oct,
}
# An unused argument needn't block an independent path. Reading it invalidates the probe.
OPAQUE = object()
SCALARS = (int, float, str, bool, type(None))


def require(ok):
    if not ok:
        raise Unknown()


def bounded(value):
    t = type(value)
    if t in (tuple, list, range):
        require(len(value) <= 64)
        if t != range:
            for item in value:
                require(type(item) in SCALARS)
                bounded(item)
    elif t == int:
        require(value.bit_length() <= 96)
    elif t == float:
        require(math.isfinite(value))
    elif t == str:
        require(len(value) <= 160)
    else:
        require(t in (bool, type(None)))
    return value


def binary(kind, left, right):
    require(kind in BIN)
    if kind in (ast.Pow, ast.LShift, ast.RShift):
        require(type(right) == int and abs(right) <= 16)
    if kind == ast.Mult:
        for value, count in ((left, right), (right, left)):
            if type(value) in (str, tuple, list):
                require(type(count) == int and abs(count) <= 64)
    if kind == ast.Mod:
        require(type(left) != str)
    return bounded(BIN[kind](left, right))


@dataclass
class Trace:
    values: dict = field(default_factory=dict)
    hidden: set = field(default_factory=set)
    assigned: set = field(default_factory=set)
    fn: ast.FunctionDef | None = None
    depth: int = 0
    helpers: dict = field(default_factory=dict)
    steps: int = 800
    path: list = field(default_factory=list)
    line: int = 0

    def tick(self, node):
        self.steps -= 1
        require(self.steps >= 0)
        self.line = node.lineno
        if not self.path or self.path[-1] != self.line:
            self.path.append(self.line)

    def recurse(self, fn, args):
        require(self.depth < 12)
        names = fn.args.posonlyargs + fn.args.args
        require(len(names) == len(args))
        saved = self.values, self.fn, self.assigned
        if self.fn is not fn:
            self.assigned = set()
        self.fn = fn
        self.values = {p.arg: v for p, v in zip(names, args)}
        self.depth += 1
        try:
            self.block(fn.body[1:] if ast.get_docstring(fn) is not None else fn.body)
        except Returned as ret:
            return ret.args[0]
        finally:
            self.depth -= 1
            self.values, self.fn, self.assigned = saved

    def method(self, n):
        target = self.value(n.func.value)
        name = n.func.attr
        require(not n.keywords)
        # Dispatch only to fixed implementations on exact built-in types.
        string_methods = {
            "lower": str.lower,
            "upper": str.upper,
            "strip": str.strip,
            "startswith": str.startswith,
            "endswith": str.endswith,
            "count": str.count,
            "find": str.find,
            "isdigit": str.isdigit,
            "isalpha": str.isalpha,
            "join": str.join,
            "split": str.split,
        }
        list_methods = {
            "sort": list.sort,
            "append": list.append,
            "pop": list.pop,
            "reverse": list.reverse,
            "copy": list.copy,
            "count": list.count,
            "index": list.index,
        }
        methods = (
            string_methods if type(target) == str else list_methods if type(target) == list else {}
        )
        require(name in methods)
        if name == "sort":
            require(not n.args)
        args = [self.value(a) for a in n.args]
        if name == "append":
            require(len(args) == 1 and type(args[0]) in SCALARS and len(target) < 64)
        self.line = n.lineno
        return bounded(methods[name](target, *args))

    def value(self, n):
        self.tick(n)
        if isinstance(n, ast.Constant):
            return bounded(n.value)
        if isinstance(n, ast.Name):
            if n.id in self.assigned and n.id not in self.values:
                raise UnboundLocalError(n.id)
            require(n.id in self.values and self.values[n.id] is not OPAQUE)
            return self.values[n.id]
        if isinstance(n, (ast.Tuple, ast.List)):
            seq = [self.value(x) for x in n.elts]
            return bounded(tuple(seq) if isinstance(n, ast.Tuple) else seq)
        if isinstance(n, ast.UnaryOp) and type(n.op) in UNARY:
            return bounded(UNARY[type(n.op)](self.value(n.operand)))
        if isinstance(n, ast.BinOp):
            a, b = self.value(n.left), self.value(n.right)
            self.line = n.lineno
            return binary(type(n.op), a, b)
        if isinstance(n, ast.BoolOp):
            for part in n.values:
                result = self.value(part)
                if bool(result) == isinstance(n.op, ast.Or):
                    return result
            return result
        if isinstance(n, ast.IfExp):
            return self.value(n.body if self.value(n.test) else n.orelse)
        if isinstance(n, ast.Compare):
            a = self.value(n.left)
            for operator, expr in zip(n.ops, n.comparators):
                b = self.value(expr)
                if isinstance(operator, (ast.Is, ast.IsNot)):
                    require(b is None)
                    ok = (a is None) == isinstance(operator, ast.Is)
                else:
                    require(type(operator) in CMP)
                    ok = CMP[type(operator)](a, b)
                if not ok:
                    return False
                a = b
            return True
        if isinstance(n, ast.Subscript):
            obj = self.value(n.value)
            if isinstance(n.slice, ast.Slice):
                key = slice(
                    *(
                        self.value(x) if x else None
                        for x in (n.slice.lower, n.slice.upper, n.slice.step)
                    )
                )
            else:
                key = self.value(n.slice)
            self.line = n.lineno
            return bounded(obj[key])
        if isinstance(n, ast.ListComp) and len(n.generators) == 1:
            gen = n.generators[0]
            require(isinstance(gen.target, ast.Name) and not gen.is_async)
            seq = self.value(gen.iter)
            saved = self.values
            self.values = dict(saved)
            result = []
            for elem in seq:
                self.tick(n)
                self.assign(gen.target, elem)
                if all(self.value(cond) for cond in gen.ifs):
                    result.append(self.value(n.elt))
                    require(len(result) <= 64)
            self.values = saved
            return bounded(result)
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id in ("all", "any")
            and n.func.id not in self.hidden
            and not n.keywords
            and len(n.args) == 1
            and isinstance(n.args[0], ast.GeneratorExp)
        ):
            expr = n.args[0]
            require(len(expr.generators) == 1)
            gen = expr.generators[0]
            require(isinstance(gen.target, ast.Name) and not gen.is_async)
            seq = self.value(gen.iter)
            outer = self.values
            self.values = dict(outer)
            stop = n.func.id == "any"
            try:
                for item in seq:
                    self.tick(expr)
                    self.assign(gen.target, item)
                    if all(self.value(t) for t in gen.ifs) and bool(self.value(expr.elt)) == stop:
                        return stop
                return not stop
            finally:
                self.values = outer
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute):
            return self.method(n)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            name = n.func.id
            if (
                name in self.helpers
                and name not in self.assigned
                and name not in self.values
                and not n.keywords
            ):
                return self.recurse(self.helpers[name], [self.value(x) for x in n.args])
            if (
                name == "isinstance"
                and name not in self.hidden
                and not n.keywords
                and len(n.args) == 2
            ):
                types = {
                    "int": int,
                    "float": float,
                    "bool": bool,
                    "str": str,
                    "list": list,
                    "tuple": tuple,
                }
                kind = n.args[1]
                require(
                    isinstance(kind, ast.Name) and kind.id in types and kind.id not in self.hidden
                )
                return isinstance(self.value(n.args[0]), types[kind.id])
            require(name in CALLS and name not in self.hidden and not n.keywords)
            args = [self.value(x) for x in n.args]
            self.line = n.lineno
            return bounded(CALLS[name](*args))
        raise Unknown()

    def assign(self, target, val):
        if isinstance(target, ast.Name):
            self.values[target.id] = bounded(val)
        elif isinstance(target, ast.Subscript):
            seq = self.value(target.value)
            require(type(seq) == list and type(val) in SCALARS)
            seq[self.value(target.slice)] = bounded(val)
        elif isinstance(target, (ast.Tuple, ast.List)):
            require(len(target.elts) == len(val))
            for t, v in zip(target.elts, val):
                self.assign(t, v)
        else:
            raise Unknown()

    def block(self, stmts):
        for s in stmts:
            self.tick(s)
            if isinstance(s, ast.Return):
                raise Returned(self.value(s.value) if s.value else None)
            if isinstance(s, ast.If):
                self.block(s.body if self.value(s.test) else s.orelse)
            elif isinstance(s, ast.Assign):
                val = self.value(s.value)
                for t in s.targets:
                    self.assign(t, val)
            elif isinstance(s, ast.AnnAssign) and s.value:
                self.assign(s.target, self.value(s.value))
            elif isinstance(s, ast.AugAssign) and isinstance(s.target, ast.Name):
                left, right = self.value(s.target), self.value(s.value)
                require(type(left) != list)
                self.line = s.lineno
                self.assign(s.target, binary(type(s.op), left, right))
            elif (
                isinstance(s, ast.AugAssign)
                and isinstance(s.target, ast.Subscript)
                and isinstance(s.target.value, ast.Name)
            ):
                target = self.value(s.target.value)
                index = self.value(s.target.slice)
                require(type(target) is list and type(index) is int)
                value = binary(type(s.op), target[index], self.value(s.value))
                require(type(value) in SCALARS)
                target[index] = value
            elif isinstance(s, ast.Break):
                raise Break()
            elif isinstance(s, ast.Continue):
                raise Continue()
            elif isinstance(s, ast.Expr) and isinstance(s.value, ast.Call):
                self.value(s.value)
            elif isinstance(s, ast.For):
                if (
                    isinstance(s.iter, ast.Call)
                    and isinstance(s.iter.func, ast.Name)
                    and s.iter.func.id == "enumerate"
                    and "enumerate" not in self.hidden
                    and not s.iter.keywords
                ):
                    seq = enumerate(*(self.value(a) for a in s.iter.args))
                else:
                    seq = self.value(s.iter)
                for item in seq:
                    self.tick(s)
                    self.assign(s.target, item)
                    try:
                        self.block(s.body)
                    except Continue:
                        continue
                    except Break:
                        break
                else:
                    self.block(s.orelse)
            elif isinstance(s, ast.While):
                states = set()
                while self.value(s.test):
                    # A deterministic path with the same local state and aliases will repeat.
                    aliases = [id(v) for v in self.values.values() if type(v) == list]
                    require(len(set(aliases)) == len(aliases))
                    key = repr(self.values)
                    require(len(key) < 1500)
                    if key in states:
                        self.line = s.lineno
                        raise Cycle()
                    states.add(key)
                    try:
                        self.block(s.body)
                    except Continue:
                        continue
                    except Break:
                        break
                else:
                    self.block(s.orelse)
            elif isinstance(s, ast.Assert):
                require(self.value(s.test))
            elif isinstance(s, ast.Pass):
                continue
            else:
                raise Unknown()


@dataclass(frozen=True)
class Outcome:
    result: object
    error: str
    line: int
    path: tuple


def execute(fn, args, hidden, helpers=None):
    """Only completed paths and concrete failures produce evidence."""
    trace = Trace(hidden=hidden, fn=fn, helpers=helpers if helpers is not None else {fn.name: fn})
    try:
        names = fn.args.posonlyargs + fn.args.args
        require(len(names) == len(args))
        trace.values = {
            p.arg: OPAQUE if v is OPAQUE else bounded(v.copy() if type(v) == list else v)
            for p, v in zip(names, args)
        }
        if not any(
            isinstance(
                n,
                (
                    ast.Lambda,
                    ast.comprehension,
                    ast.ClassDef,
                    ast.AsyncFunctionDef,
                    ast.Global,
                    ast.Nonlocal,
                ),
            )
            or (isinstance(n, ast.FunctionDef) and n is not fn)
            for n in ast.walk(fn)
        ):
            trace.assigned = {
                n.id
                for n in ast.walk(fn)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
            }
        body = fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
        trace.block(body)
        return Outcome(None, "", trace.line, tuple(trace.path))
    except Returned as ret:
        return Outcome(ret.args[0], "", trace.line, tuple(trace.path))
    except (IndexError, ZeroDivisionError, UnboundLocalError, Cycle) as exc:
        return Outcome(None, type(exc).__name__, trace.line, tuple(trace.path))
    except (Unknown, Break, Continue, ValueError, TypeError, ArithmeticError, RecursionError):
        return None
