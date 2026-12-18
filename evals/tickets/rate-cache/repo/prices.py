"""Order prices."""
from rates import get_rate


def to_base(amount_cents: int, currency: str) -> int:
    """Return amount_cents of currency in the base currency, rounded to a whole cent."""
    return round(amount_cents * get_rate(currency))
