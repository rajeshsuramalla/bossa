"""File writers. Each takes rows (a list of dicts with the same keys) and the path to write."""
import csv
import json


def export_csv(rows: list, path: str) -> None:
    """Write rows to path as CSV, with a header line."""
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]) if rows else [])
        writer.writeheader()
        writer.writerows(rows)


def export_json(rows: list, path: str) -> None:
    """Write rows to path as JSON."""
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(rows, handle, indent=2)
