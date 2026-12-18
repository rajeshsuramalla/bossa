"""Receipt totals."""
from billing import add_tax


def receipt_total(items_cents, rate_percent):
    """Return the amount due for the items: their sum plus tax, in whole cents."""
    return add_tax(sum(items_cents), rate_percent)
