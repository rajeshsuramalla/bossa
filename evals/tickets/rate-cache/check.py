"""Hidden check for rate-cache: threads that call get_rate together must not each ask the provider.

A requirement that is not met prints a line starting with "FAIL:" and exits 1.
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.getcwd())

import provider  # noqa: E402

THREADS = 8
PROVIDER_DELAY_SECONDS = 0.2
JOIN_TIMEOUT_SECONDS = 10
RATES = {"EUR": 1.25, "GBP": 1.5}

calls = []
calls_lock = threading.Lock()


def counting_fetch_rate(currency):
    with calls_lock:
        calls.append(currency)
    time.sleep(PROVIDER_DELAY_SECONDS)
    return RATES[currency]


provider.fetch_rate = counting_fetch_rate  # before rates is imported, so any import style sees it

import rates  # noqa: E402


def calls_for(currency):
    with calls_lock:
        return calls.count(currency)


def together(currency):
    """Call get_rate from THREADS threads released at the same moment; return (results, errors)."""
    start = threading.Barrier(THREADS)
    results, errors = [], []

    def work():
        try:
            start.wait()
            results.append(rates.get_rate(currency))
        except Exception as error:  # noqa: BLE001
            errors.append("%s: %s" % (type(error).__name__, error))

    workers = [threading.Thread(target=work, daemon=True) for _ in range(THREADS)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(JOIN_TIMEOUT_SECONDS)
    if any(worker.is_alive() for worker in workers):
        errors.append("a call did not return within %d seconds" % JOIN_TIMEOUT_SECONDS)
    return results, errors


def problems():
    results, errors = together("EUR")
    for error in errors:
        yield "get_rate('EUR') from %d threads failed: %s" % (THREADS, error)
    if errors:
        return
    if calls_for("EUR") != 1:
        yield "%d threads asked for EUR together and the provider was called %d times, want 1" % (
            THREADS, calls_for("EUR"))
    if results != [RATES["EUR"]] * THREADS:
        yield "the threads got %r, want %r for every one" % (results, RATES["EUR"])
    before = calls_for("EUR")
    if rates.get_rate("EUR") != RATES["EUR"] or calls_for("EUR") != before:
        yield "a later get_rate('EUR') gave a wrong rate or asked the provider again"
    first, second = rates.get_rate("GBP"), rates.get_rate("GBP")
    if (first, second) != (RATES["GBP"], RATES["GBP"]) or calls_for("GBP") != 1:
        yield "get_rate('GBP') twice gave %r and %r with %d provider calls, want %r, 1 call" % (
            first, second, calls_for("GBP"), RATES["GBP"])


failures = list(problems())
for failure in failures:
    print("FAIL: " + failure, file=sys.stderr)
sys.exit(1 if failures else 0)
