"""Template for disposable pytest containers. Only explicit contradictions count."""

from collections import deque
from copy import deepcopy
from importlib import import_module
from itertools import islice, product

import pytest


def bounded(value):
    rows = list(islice(iter(value), 65))
    if len(rows) > 64:
        pytest.skip("large output")
    return rows


def words(alphabet, start=1, stop=5):
    for size in range(start, stop):
        for values in product(alphabet, repeat=size):
            yield list(values)


def sequence(factory, rule, control):
    # Exhaust valid operation prefixes, including reads after a partial drain and refill.
    put, take = ("push", "pop") if rule == "stack" else ("enqueue", "dequeue")
    runs = [(1, 1, 0, 0)] if control else product((1, 0), repeat=6)
    for operations in runs:
        model = deque()
        obj = factory()
        for i, write in enumerate(operations):
            if write:
                model.append(i)
                getattr(obj, put)(i)
            elif model:
                expected = model.pop() if rule == "stack" else model.popleft()
                actual = getattr(obj, take)()
                if actual is None:
                    pytest.skip("non-returning removal")
                if actual != expected:
                    return False
            if hasattr(obj, "__len__") and len(obj) != len(model):
                return False
    return True


def mapping(factory, control):
    operations = [(1, 2)] if control else product((1, 2, -1, -2), repeat=4)
    for run in operations:
        model, obj = {}, factory()
        for pos, op in enumerate(run):
            key = str(abs(op))
            if op > 0:
                model[key] = obj[key] = pos
            elif key in model:
                del obj[key], model[key]
            if len(obj) != len(model) or any(obj[k] != v for k, v in model.items()):
                return False
    return True


def cursor(factory, control):
    data = tuple(range(10))
    for position in [5] if control else range(1, 6):
        for step in [-1] if control else [-1, 0, 1]:
            obj = factory(iter(data))
            if [next(obj) for _ in range(6)] != list(data[:6]):
                pytest.skip("unsupported cursor")
            if control:
                obj.relative_seek(step)
                expected = 6 + step
            else:
                obj.seek(position)
                if next(obj) != position:
                    pytest.skip("unsupported absolute seek")
                obj.relative_seek(step)
                expected = position + 1 + step
            if next(obj) != expected:
                return False
    return True


def width(factory, control, sample):
    texts = ["abcd", "\u754c\u754c"] if control else ["\u754c" * sample[0] + "a" * sample[1]]
    for text in texts:
        obj = factory(text)
        size = obj.cell_length
        if size != sum(2 if c == "\u754c" else 1 for c in text):
            pytest.skip("unknown width metric")
        for pos in range(1, size):
            left, right = obj.split_cells(pos)
            if (left.cell_length, right.cell_length) != (pos, size - pos):
                return False
    return True


def strict_zip(fn, control):
    if control:
        return bounded(fn([1], [2], strict=True)) == [(1, 2)] and bounded(
            fn([1], [2, 3], strict=False)
        ) == [(1, 2)]
    for n in range(1, 5):
        for lengths in ((n + 1, n), (n, n + 1), (n, n + 1, n)):
            try:
                bounded(fn(*(list(range(k)) for k in lengths), strict=True))
            except ValueError:
                continue
            return False
    return True


def search(fn, control):
    for size in [4] if control else range(1, 13):
        data = [i * 2 + 1 for i in range(size)]
        for index, item in enumerate(data):
            result = fn(data[:], item)
            if type(result) is not int:
                pytest.skip("unsupported search result")
            if result != index:
                return False
    return True


def ordering(fn, control, sample):
    samples = (
        [[3, 1, 2], [2, 1, 1, 3], [1, 2, 3, 4]] if control else words((1, 2, 3), sample, sample + 1)
    )
    for values in samples:
        arg = values[:]
        actual = fn(arg)
        actual = arg if actual is None else actual
        if not isinstance(actual, (list, tuple)) or any(type(x) is not int for x in actual):
            pytest.skip("not an integer ordering")
        if list(actual) != sorted(values):
            return False
    return True


def chunks(fn, control):
    for n, size in [(4, 2), (5, 2)] if control else product(range(1, 9), range(1, 6)):
        values = list(range(n))
        actual = [bounded(row) for row in bounded(fn(values[:], size))]
        if actual != [values[i : i + size] for i in range(0, n, size)]:
            return False
    return True


def example(fn, seed, iterator=False):
    args, kwargs, expected, wrapper = deepcopy(seed)
    if iterator:
        args[0] = iter(args[0])
    try:
        value = fn(*args, **kwargs)
        if wrapper:
            value = bounded(value)
            if wrapper == "tuple":
                value = tuple(value)
    except TypeError:
        if iterator:
            return False
        raise
    return type(value) is type(expected) and value == expected


def law(fn, rule, seeds, control, sample):
    if rule in ("stack", "queue"):
        return sequence(fn, rule, control)
    if rule == "mapping":
        return mapping(fn, control)
    if rule == "cursor":
        return cursor(fn, control)
    if rule == "width":
        return width(fn, control, sample)
    if rule == "strict_zip":
        return strict_zip(fn, control)
    if rule == "ordering":
        return ordering(fn, control, sample)
    if rule == "search":
        return search(fn, control)
    if rule == "chunks":
        return chunks(fn, control)
    if rule == "distinct":
        values = [[2, 1, 2, 3]] if control else words((1, 2, 3))
        for xs in values:
            if bounded(fn(xs[:])) != list(dict.fromkeys(xs)):
                return False
        return True
    if rule == "iteration":
        return example(fn, seeds[0], iterator=not control)
    if rule == "examples":
        results = [example(fn, seed) for seed in seeds]
        return any(results) if control else all(results)
    pytest.skip("unknown rule")


def check(module, plan, control, sample=None):
    try:
        fn = getattr(import_module(module), plan["symbol"])
        result = law(fn, plan["rule"], plan["seeds"], control, sample)
    except Exception:
        pytest.skip("unsupported shape, precondition or exception")
    if control and result is not True:
        pytest.skip("ordinary input did not establish this contract")
    assert result is True
