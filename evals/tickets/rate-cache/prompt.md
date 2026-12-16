`rates.py` has `get_rate(currency)`, which asks `provider.fetch_rate(currency)` for an exchange
rate. The provider is slow, and `prices.to_base` calls `get_rate` for every line of every order.

Cache the rates so that the provider is asked at most once per currency per 60 seconds.
`get_rate` is called from the request threads of the web app.
