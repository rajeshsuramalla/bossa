"""Money helpers. Every amount is a whole number of cents (int)."""


def add_tax(amount_cents: int, rate_percent: int) -> int:
    """Return amount_cents plus tax at rate_percent, with the tax rounded down to a whole cent."""
    return amount_cents + amount_cents * rate_percent // 100


def split_bill(total_cents: int, people: int) -> list:
    """Return each person's share of total_cents, in whole cents; the shares add up to the total."""
    share, extra = divmod(total_cents, people)
    return [share + 1] * extra + [share] * (people - extra)
