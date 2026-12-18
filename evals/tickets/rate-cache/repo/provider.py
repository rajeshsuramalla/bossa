"""Client for the exchange-rate provider. A call is a network round trip, so it is slow."""
import time

ROUND_TRIP_SECONDS = 1.0
BASE_RATES = {"EUR": 1.08, "GBP": 1.27, "JPY": 0.0067}


def fetch_rate(currency: str) -> float:
    """Return the price of one unit of currency in the base currency."""
    time.sleep(ROUND_TRIP_SECONDS)
    return BASE_RATES[currency]
