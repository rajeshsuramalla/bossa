"""Exchange rates for pricing."""
import threading
import time

import provider

CACHE_SECONDS = 60

_cache = {}
_lock = threading.Lock()


def get_rate(currency: str) -> float:
    """Return the price of one unit of currency in the base currency."""
    with _lock:
        entry = _cache.get(currency)
        if entry is not None and time.monotonic() - entry[1] < CACHE_SECONDS:
            return entry[0]
        rate = provider.fetch_rate(currency)
        _cache[currency] = (rate, time.monotonic())
        return rate
