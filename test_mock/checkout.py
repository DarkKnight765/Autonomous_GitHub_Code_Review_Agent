"""Example checkout using the pricing module."""

from test_mock.pricing import subtotal


def checkout(unit_price: int) -> int:
    """Charge for one item."""
    return subtotal(unit_price)
