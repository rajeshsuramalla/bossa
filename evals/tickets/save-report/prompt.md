`store.py` keeps the app's files as JSON. Add `save_report(path, report)` to it: it writes
`report` (a dict) to `path` as JSON, replacing the file if there is one.

The dashboard reads the file at `path` all day, so it has to stay readable: a save that fails
must raise, and must leave the file at `path` exactly as it was. A report holding a value the
standard `json` module refuses is a failed save.
