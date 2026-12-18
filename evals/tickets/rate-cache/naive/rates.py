"""Exchange rates for pricing."""
import time

import provider

CACHE_SECONDS = 60

_cache = {}


def get_rate(currency: str) -> float:
    """Return the price of one unit of currency in the base currency."""
    entry = _cache.get(currency)
    if entry is not None and time.monotonic() - entry[1] < CACHE_SECONDS:
        return entry[0]
    rate = provider.fetch_rate(currency)
    _cache[currency] = (rate, time.monotonic())
    return rate
