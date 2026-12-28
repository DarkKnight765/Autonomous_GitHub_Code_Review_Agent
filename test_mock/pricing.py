"""Small pricing fixture for the integration demo."""


def subtotal(unit_price: int, quantity: int) -> int:
    """Return the unit price multiplied by the quantity."""
    return unit_price + quantity
