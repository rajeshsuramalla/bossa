"""Nightly job: write the day's rows next to the other nightly files."""
import os

from exporters import export_csv

NIGHTLY_FILE = "nightly.csv"


def run(rows: list, directory: str) -> str:
    """Write rows into directory and return the path of the file."""
    path = os.path.join(directory, NIGHTLY_FILE)
    export_csv(rows, path)
    return path
