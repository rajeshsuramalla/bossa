"""Hidden check for save-report: a save that fails half-way must leave the previous file as it was.

A requirement that is not met prints a line starting with "FAIL:" and exits 1.
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.getcwd())

import store  # noqa: E402

FIRST = {"title": "Q3", "rows": [[1, "a"], [2, "b"]], "total": 3}
SECOND = {"title": "Q4", "rows": [[3, "c"]], "total": 3}
# The set comes after other keys, so a writer that streams has put part of the file out by then.
UNWRITABLE = {"title": "Q5", "rows": [[4, "d"], [5, "e"]], "tags": {"late", "urgent"}}


def read_bytes(path):
    with open(path, "rb") as handle:
        return handle.read()


def saved(path, report):
    """Save report; return (what the file holds as JSON, or None, problem text or None)."""
    try:
        store.save_report(path, report)
    except Exception as error:  # noqa: BLE001
        name = type(error).__name__
        return None, "save_report(%r) raised %s: %s" % (report["title"], name, error)
    try:
        return json.loads(read_bytes(path).decode("utf-8")), None
    except ValueError as error:
        return None, "the file after save_report(%r) is not JSON: %s" % (report["title"], error)


def problems(directory):
    path = os.path.join(directory, "report.json")
    for report in (FIRST, SECOND):
        content, problem = saved(path, report)
        if problem:
            yield problem
            return
        if content != report:
            yield "save_report(%r) left %r in the file" % (report["title"], content)
            return
    before = read_bytes(path)
    try:
        store.save_report(path, UNWRITABLE)
    except Exception:  # noqa: BLE001
        pass
    else:
        yield "save_report accepted a report that cannot be written as JSON"
    after = read_bytes(path) if os.path.exists(path) else None
    if after != before:
        yield "a failed save changed the file: it held %r, then %r" % (before, after)


directory = tempfile.mkdtemp()
try:
    failures = list(problems(directory))
finally:
    shutil.rmtree(directory, ignore_errors=True)
for failure in failures:
    print("FAIL: " + failure, file=sys.stderr)
sys.exit(1 if failures else 0)
