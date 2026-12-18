"""Exchange rates for pricing."""
import provider


def get_rate(currency: str) -> float:
    """Return the price of one unit of currency in the base currency."""
    return provider.fetch_rate(currency)
