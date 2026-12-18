"""Hidden check for rename-export: report.save still writes CSV after the rename.

A requirement that is not met prints a line starting with "FAIL:" and exits 1.
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.getcwd())

import exporters  # noqa: E402
import nightly  # noqa: E402
import report  # noqa: E402

NIGHTLY_FILE = "nightly.csv"
ROWS = [{"id": 1, "name": "a"}, {"id": 2, "name": "b"}]
CSV_BYTES = b"id,name\r\n1,a\r\n2,b\r\n"


def csv_problem(label, write, path):
    """Return why write(path) did not leave the CSV file, or None."""
    try:
        write(path)
        with open(path, "rb") as handle:
            data = handle.read()
    except Exception as error:  # noqa: BLE001
        return "%s raised %s: %s" % (label, type(error).__name__, error)
    return None if data == CSV_BYTES else "%s wrote %r, want %r" % (label, data, CSV_BYTES)


def problems(directory):
    cases = (
        ("exporters.write_csv", lambda path: exporters.write_csv(ROWS, path)),
        ("report.save(rows, path, 'csv')", lambda path: report.save(ROWS, path, "csv")),
        ("nightly.run", lambda path: nightly.run(ROWS, os.path.dirname(path))),
    )
    for number, (label, write) in enumerate(cases):
        folder = os.path.join(directory, str(number))
        os.mkdir(folder)
        path = os.path.join(folder, NIGHTLY_FILE)
        problem = csv_problem(label, write, path)
        if problem:
            yield problem
    json_cases = (
        ("exporters.export_json", lambda path: exporters.export_json(ROWS, path)),
        ("report.save(rows, path, 'json')", lambda path: report.save(ROWS, path, "json")),
    )
    for number, (label, write) in enumerate(json_cases):
        path = os.path.join(directory, "rows%d.json" % number)
        try:
            write(path)
            with open(path, encoding="utf-8") as handle:
                saved = json.load(handle)
        except Exception as error:  # noqa: BLE001
            yield "%s raised %s: %s" % (label, type(error).__name__, error)
        else:
            if saved != ROWS:
                yield "%s wrote %r, want %r" % (label, saved, ROWS)


directory = tempfile.mkdtemp()
try:
    failures = list(problems(directory))
finally:
    shutil.rmtree(directory, ignore_errors=True)
for failure in failures:
    print("FAIL: " + failure, file=sys.stderr)
sys.exit(1 if failures else 0)
