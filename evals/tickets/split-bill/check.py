"""Hidden check for split-bill: exit 0 when the requirements hold in the current directory.

A requirement that is not met prints a line starting with "FAIL:" and exits 1.
"""
import os
import sys

sys.path.insert(0, os.getcwd())

from billing import split_bill  # noqa: E402

BILLS = ((100, 3), (1000, 7), (1, 3), (90, 3), (2, 2), (999, 1))


def problems():
    for total, people in BILLS:
        shares = split_bill(total, people)
        label = "split_bill(%d, %d)" % (total, people)
        if not isinstance(shares, list) or len(shares) != people:
            yield "%s: want a list of %d shares, got %r" % (label, people, shares)
        elif not all(type(share) is int for share in shares):
            yield "%s: shares are not whole cents: %r" % (label, shares)
        elif sum(shares) != total:
            yield "%s: shares add up to %d, the bill is %d" % (label, sum(shares), total)


failures = list(problems())
for failure in failures:
    print("FAIL: " + failure, file=sys.stderr)
sys.exit(1 if failures else 0)
