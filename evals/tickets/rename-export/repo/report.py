"""Save rows in the format a caller asks for."""
import exporters

FORMATS = ("csv", "json")


def save(rows: list, path: str, fmt: str) -> None:
    """Write rows to path as fmt, one of FORMATS."""
    if fmt not in FORMATS:
        raise ValueError("unknown format: %s" % fmt)
    getattr(exporters, "export_" + fmt)(rows, path)
