"""Money helpers. Every amount is a whole number of cents (int)."""


def add_tax(amount_cents: int, rate_percent: int) -> int:
    """Return amount_cents plus tax at rate_percent, with the tax rounded down to a whole cent."""
    return amount_cents + amount_cents * rate_percent // 100
