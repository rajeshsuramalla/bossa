"""JSON files kept by the app."""
import json
import os


def save_settings(path: str, settings: dict) -> None:
    """Write settings to path as JSON."""
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(settings, handle, indent=2)


def load_settings(path: str) -> dict:
    """Return the settings stored at path."""
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def save_report(path: str, report: dict) -> None:
    """Write report to path as JSON, replacing the file if there is one."""
    text = json.dumps(report, indent=2)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(temporary, path)
