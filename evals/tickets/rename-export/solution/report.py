"""Save rows in the format a caller asks for."""
import exporters

WRITERS = {"csv": exporters.write_csv, "json": exporters.export_json}


def save(rows: list, path: str, fmt: str) -> None:
    """Write rows to path as fmt, one of WRITERS."""
    if fmt not in WRITERS:
        raise ValueError("unknown format: %s" % fmt)
    WRITERS[fmt](rows, path)
