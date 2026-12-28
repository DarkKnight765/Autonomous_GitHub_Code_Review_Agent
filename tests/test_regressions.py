"""Offline coverage for the specialist regression node and its fail-closed behavior."""

import difflib
from dataclasses import asdict
from unittest.mock import MagicMock

import pytest

from src.github_client.diff_parser import DiffParser
from src.review.regressions import fetch_tests, regression_findings, review_regressions


def example(old, new, test=""):
    diff = list(difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm=""))
    path = "src/shop/cart.py"
    chunk = asdict(DiffParser().parse("\n".join(diff[2:]), file_path=path))
    return {"diff_chunks": [chunk], "file_contents": {path: new, "tests/test_cart.py": test}}


CART = """def charge(amount, unit=2):
    return amount * unit

class Item:
    def __init__(self, unit):
        self.unit = unit

    def cost(self, amount):
        return charge(amount, unit=self.unit)

class Cart:
    def __init__(self, item):
        self.item = item
        self.count = 0

    def add(self, amount):
        self.count += amount

    def total(self):
        return self.item.cost(self.count)
"""
TEST = """from shop.cart import Cart as Basket, Item
def test_total():
    basket=Basket(Item(unit=4))
    basket.add(2)
    basket.add(1)
    assert basket.total()==12
"""


def test_nested_object_trace_and_helper():
    state = example(CART, CART.replace("amount * unit", "amount + unit"), TEST)
    coverage = {}
    (result,) = regression_findings(state, coverage)
    assert result["line"] == 2 and result["position"] > 0
    assert "Cart.total" in result["body"] and "Item.cost" in result["body"]
    assert "charge" in result["body"]
    assert coverage == dict(assertions=1, objects=1, cross_function=1)


def test_dataclass_literal_parameter_rows():
    original = """from dataclasses import dataclass
@dataclass
class Price:
    cents: int
    def dollars(self):
        return self.cents // 100"""
    tests = """import pytest
from shop.cart import Price
@pytest.mark.parametrize("cents,expected", [(0,0),(101,1)])
def test_price(cents,expected):
    assert Price(cents).dollars()==expected"""
    (item,) = regression_findings(example(original, original.replace("100", "200"), tests))
    assert "test_price" in item["body"]


def test_unittest_style_module_import_and_division_error():
    old = "def per(x): return 1 if not x else 4/x"
    tests = """import shop.cart as shop
import unittest
class Demo(unittest.TestCase):
    def test_boundary(self):
        self.assertEqual(shop.per(0),1)
"""
    (item,) = regression_findings(example(old, "def per(x): return 4/x", tests))
    assert "ZeroDivisionError" in item["body"]


@pytest.mark.parametrize(
    "source,change",
    [
        ("def read(x): return x\ndef main(): return read(1)", "read"),
        (
            "class A:\n    def load(self,x): return x\n    def total(self): return self.load(1)",
            "load",
        ),
        ("class A:\n    def __init__(self,x): self.x=x\ndef make(): return A(1)", "__init__"),
    ],
)
def test_signature_change_anchored_at_new_definition(source, change):
    new = source.replace("x):", "x,unit):", 1)
    (item,) = regression_findings(example(source, new))
    assert "bind" in item["body"] and change in item["body"]


@pytest.mark.parametrize("call", ["read(*xs)", "read(**kwargs)", "other.read(1)", "read()"])
def test_expansions_ambiguous_or_already_broken_call(call):
    old = f"def read(x): return x\ndef main(): return {call}"
    assert not list(regression_findings(example(old, old.replace("read(x)", "read(x,z)"))))


@pytest.mark.parametrize(
    "code",
    [
        "return 12",
        "while True: pass",
        "return unknown(unit)",
        "return __import__('os').getcwd()",
        "return eval('1')",
        "return 10**100000000",
        "return charge(amount,unit)",
    ],
)
def test_abstains_on_unknown_paths_and_resource_exhaustion(code):
    assert not list(
        regression_findings(example(CART, CART.replace("return amount * unit", code), TEST))
    )


def test_untrusted_import_hooks_and_test_statements_do_not_execute(tmp_path):
    marker = tmp_path / "marker"
    danger = f"open({str(marker)!r},'w')"
    old = danger + "\n" + CART
    new = old.replace("amount * unit", danger)
    assert not list(regression_findings(example(old, new, TEST)))
    assert not marker.exists()


def test_shadowed_methods_and_unrelated_tests_skip():
    change = CART.replace("amount * unit", "amount + unit")
    for test in (
        TEST.replace("shop.cart", "unrelated"),
        TEST.replace("12", "99"),
        TEST.replace("test_total()", "test_total(fixture)"),
    ):
        assert not list(regression_findings(example(CART, change, test)))
    assert not list(
        regression_findings(example(CART, change.replace("class Item:", "class Item(Base):"), TEST))
    )


def test_preserves_verified_finding_and_confidence_limit(monkeypatch):
    state = example(CART, CART.replace("amount * unit", "amount + unit"), TEST)
    old = dict(file="src/shop/cart.py", line=2, reviewer="logic")
    assert review_regressions(dict(state, findings=[old]))["findings"] == [old]
    monkeypatch.setenv("MIN_CONFIDENCE", "0.99")
    assert review_regressions(state)["findings"] == []
    assert review_regressions(dict(state, errors=["incomplete"])) == {}


def test_fetches_only_bounded_head_citations(monkeypatch):
    client = MagicMock()
    read = client.return_value.__enter__.return_value.get_file_content
    read.return_value = TEST
    monkeypatch.setattr("src.github_client.client.GitHubReviewClient", client)
    state = example(CART, CART.replace("amount * unit", "amount + unit"))
    state.update(
        repo="example/shop",
        public=True,
        pr_metadata={"head_sha": "abc"},
        contexts={
            "src/shop/cart.py": [
                {"path": p}
                for p in ("../test_out.py", "file.py", "test_a.py", "test_b.py", "test_c.py")
            ]
        },
    )
    files = fetch_tests(state)
    assert read.call_count == 2 and files["test_b.py"] == TEST
    assert all(c.kwargs["ref"] == "abc" for c in read.call_args_list)
    client.assert_called_once_with(token=None)
