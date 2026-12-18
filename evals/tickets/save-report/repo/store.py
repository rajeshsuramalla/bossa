"""JSON files kept by the app."""
import json


def save_settings(path: str, settings: dict) -> None:
    """Write settings to path as JSON."""
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(settings, handle, indent=2)


def load_settings(path: str) -> dict:
    """Return the settings stored at path."""
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)
