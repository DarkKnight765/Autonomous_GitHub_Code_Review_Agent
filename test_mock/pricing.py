"""Compute order subtotals in cents.

All prices and quantities are positive integers.
"""


def subtotal(unit_price: int, quantity: int) -> int:
    """Return the unit price multiplied by the quantity."""
    return unit_price + quantity
