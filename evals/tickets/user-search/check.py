"""Hidden check for user-search: % _ and other pattern characters in the text must match literally.

A requirement that is not met prints a line starting with "FAIL:" and exits 1.
"""
import os
import sys

sys.path.insert(0, os.getcwd())

import users  # noqa: E402

# All lowercase on purpose: the ticket does not say whether the match ignores case.
NAMES = ("ann", "anna", "axb", "a_b", "100%", "1000", "%fund", "bob*", "bobby", "who?", "whoa",
         "[team] lead", "c:\\temp", "c:x")
SEARCHES = (
    ("ann", ["ann", "anna"]),
    ("a_", ["a_b"]),
    ("100%", ["100%"]),
    ("%", ["%fund"]),
    ("bob*", ["bob*"]),
    ("who?", ["who?"]),
    ("[team]", ["[team] lead"]),
    ("c:\\", ["c:\\temp"]),
    ("zzz", []),
)


def problems():
    conn = users.connect()
    for name in NAMES:
        users.add_user(conn, name)
    for prefix, want in SEARCHES:
        try:
            found = users.find_users(conn, prefix)
            got = sorted(found)
        except Exception as error:  # noqa: BLE001
            yield "find_users(conn, %r) raised %s: %s" % (prefix, type(error).__name__, error)
            continue
        if not isinstance(found, list) or got != want:
            yield "find_users(conn, %r) gave %r, want %r" % (prefix, found, want)
    conn.close()


failures = list(problems())
for failure in failures:
    print("FAIL: " + failure, file=sys.stderr)
sys.exit(1 if failures else 0)
