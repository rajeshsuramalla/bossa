#!/usr/bin/env python3
"""Report how a project's recent Claude Code sessions split tokens between main and workers.

Reads the transcripts Claude Code keeps under its projects directory: one JSONL file per session
plus one per subagent in <session>/subagents/, whose agent-<id>.meta.json names the agent type.
Tokens are input + cache read + cache creation + output, taken from message.usage on assistant
records. It measures where tokens went; it makes no claim about what a different setup would use.
Cost is an estimate from a list-price table dated PRICES_AS_OF; update the table when list prices
change.
"""
import argparse
import contextlib
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

EXIT_OK = 0
EXIT_NO_SESSIONS = 1
EXIT_SELFTEST_FAILED = 1

DEFAULT_SESSIONS = 5
CONFIG_DIR_VARIABLE = "CLAUDE_CONFIG_DIR"
DEFAULT_CONFIG_DIR = ".claude"
ARCHITECT_SETTINGS = ("architect", "bossa:architect")
UNKNOWN_AGENT_TYPE = "unknown"
SHORT_ID_LENGTH = 8
STARTED_LENGTH = len("YYYY-MM-DDTHH:MM")
INPUT_KEY = "input_tokens"
CACHE_READ_KEY = "cache_read_input_tokens"
CREATION_KEY = "cache_creation_input_tokens"
INPUT_KEYS = (INPUT_KEY, CACHE_READ_KEY, CREATION_KEY)
OUTPUT_KEY = "output_tokens"
PRICES_AS_OF = "2026-12-09"
NOTE = (
    "tokens = input + cache read + cache write + output per reply; cache reads dominate and "
    "bill at a lower rate"
)
COST_NOTE = (
    "$ = estimate at Anthropic API list prices of %s, fast mode doubled; US-only routing, "
    "web search fees and discounts not counted; $? = model not in the price table; "
    "a subscription plan is not billed per token" % PRICES_AS_OF
)
UNKNOWN_MODEL = "unknown"
MILLION = 1_000_000
FAST_MULTIPLIER = 2
LONG_PROMPT_TOKENS = 100_000
MAX_COUNT = 10**15
COST_DECIMALS = 4
TEXT_COLUMNS = 3
HEADER = (
    "SESSION",
    "STARTED (UTC)",
    "MAIN AS",
    "MAIN",
    "MAIN OUT",
    "MAIN $",
    "WORKERS",
    "WORKERS OUT",
    "WORKERS $",
    "MAIN SHARE",
)

# USD per million tokens: input, 5-minute cache write, 1-hour cache write, cache read, output.
Price = Tuple[float, float, float, float, float]
_PRICE_ROWS: Tuple[Tuple[Tuple[str, ...], Tuple[str, ...], Price], ...] = (
    (("fable", "mythos"), ("5.2",), (8, 10, 16, 0.20, 40)),
    (("fable", "mythos"), ("5.1",), (10, 12.50, 20, 0.25, 50)),
    (("fable", "mythos"), ("5",), (10, 12.50, 20, 1, 50)),
    (("opus",), ("5.5",), (4, 5, 8, 0.20, 20)),
    (("opus",), ("5", "4.8", "4.7", "4.6", "4.5"), (5, 6.25, 10, 0.50, 25)),
    (("opus",), ("4.1", "4"), (15, 18.75, 30, 1.50, 75)),
    (("sonnet",), ("5.5",), (2, 2.50, 4, 0.10, 10)),
    (("sonnet",), ("5",), (2, 2.50, 4, 0.20, 10)),
    (("sonnet",), ("4.6", "4.5", "4"), (3, 3.75, 6, 0.30, 15)),
    (("haiku",), ("5.5",), (0.10, 0.125, 0.20, 0.01, 0.50)),
    (("haiku",), ("4.5",), (1, 1.25, 2, 0.10, 5)),
)
PRICES: Dict[Tuple[str, str], Price] = {
    (family, version): price
    for families, versions, price in _PRICE_ROWS
    for family in families
    for version in versions
}
# ponytail: fixed 200-commit window and 5 second limit, no flag to widen either
TRAILER_COMMITS = 200
GIT_TIMEOUT_SECONDS = 5
TRAILER_KEY = "Bossa-Verified"
# The leading NUL starts one record per commit, so a commit is never split or merged.
TRAILER_FORMAT = "%%x00%%(trailers:key=%s,valueonly)" % TRAILER_KEY
MAX_INTEGER_DIGITS = 2
MAX_VALUE_LENGTH = 20
WORKFLOWS = ("single", "cascade", "critique", "none")
WORKERS = ("implementer", "hard-implementer", "scout", "git-ops")
SECURITY_VALUES = ("pass", "notes", "fail")
HARD_WORKER = "hard-implementer"
ENUM_KEYS = {"workflow": WORKFLOWS, "worker": WORKERS, "security": SECURITY_VALUES}
RANGE_KEYS = {"score": (1, 5), "rounds": (1, 99), "invalid": (0, 99)}
# Only ASCII letters, digits and '-' can match, so control and escape characters never pass.
TRAILER_TOKEN = re.compile(r"([a-z]+)=([A-Za-z0-9-]{1,%d})" % MAX_VALUE_LENGTH)
LONG_PROMPT_KEY = ("haiku", "5.5")
LONG_PROMPT_PRICE: Price = (0.50, 0.625, 1, 0.05, 2.50)
# Family and version, then only a name end, space, -YYYYMMDD, -v<digit>, @, [ or : may follow.
MODEL_PATTERN = re.compile(
    r"claude-(fable|mythos|opus|sonnet|haiku)-(\d+)(?:[-.](\d{1,2}))?"
    r"(?=$|\s|-\d{8}(?!\d)|-v\d|[@\[:])"
)


@dataclass
class Tally:
    """Token counts, estimated cost, per-model (tokens, cost or None), and merged transcripts."""

    total: int = 0
    output: int = 0
    agents: int = 0
    cost: float = 0.0
    models: Dict[str, Tuple[int, Optional[float]]] = field(default_factory=dict)

    def add(self, other: "Tally") -> None:
        self.total += other.total
        self.output += other.output
        self.agents += other.agents
        self.cost += other.cost
        for name, (tokens, cost) in other.models.items():
            held_tokens, held_cost = self.models.get(name, (0, None if cost is None else 0.0))
            self.models[name] = (held_tokens + tokens, None if cost is None else held_cost + cost)


def encode_project(path: str) -> str:
    """Return Claude Code's directory name for a project: non-alphanumerics become '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def locate_projects_dir(project: Path, config_dir: Path) -> Optional[Path]:
    """Return the transcript directory for a project, or None when it does not exist."""
    for candidate in (os.path.abspath(project), os.path.realpath(project)):
        found = config_dir / "projects" / encode_project(candidate)
        if found.is_dir():
            return found
    return None


def _count(value: object) -> int:
    """Return a token count, or 0 for anything that is not a sane non-negative integer."""
    return value if type(value) is int and 0 <= value <= MAX_COUNT else 0


def _price(model: object, prompt_tokens: int) -> Optional[Price]:
    """Return the price row for a model name, or None when the table does not list it."""
    found = MODEL_PATTERN.search(model.lower()) if isinstance(model, str) else None
    if not found:
        return None
    family, major, minor = found.groups()
    key = (family, "%s.%s" % (major, minor) if minor else major)
    if key == LONG_PROMPT_KEY and prompt_tokens > LONG_PROMPT_TOKENS:
        return LONG_PROMPT_PRICE
    return PRICES.get(key)


def message_cost(model: object, usage: dict) -> Optional[float]:
    """Return the estimated dollars for one message, or None when the model is unpriced."""
    # ponytail: not counted: US-only routing (1.1x), web search fees, batch or negotiated discounts
    prompt = sum(_count(usage.get(key)) for key in INPUT_KEYS)
    price = _price(model, prompt)
    if price is None:
        return None
    rate_input, rate_5m, rate_1h, rate_read, rate_output = price
    created = _count(usage.get(CREATION_KEY))
    breakdown = usage.get("cache_creation")
    if isinstance(breakdown, dict):
        hour = _count(breakdown.get("ephemeral_1h_input_tokens"))
        five = _count(breakdown.get("ephemeral_5m_input_tokens"))
        five += max(0, created - five - hour)
    else:
        five, hour = created, 0
    cost = (
        _count(usage.get(INPUT_KEY)) * rate_input
        + five * rate_5m
        + hour * rate_1h
        + _count(usage.get(CACHE_READ_KEY)) * rate_read
        + _count(usage.get(OUTPUT_KEY)) * rate_output
    ) / MILLION
    return cost * FAST_MULTIPLIER if usage.get("speed") == "fast" else cost


def _usage(record: dict) -> Optional[Tuple[object, Tally]]:
    """Return (message key, tokens) for an assistant record that carries usage, else None."""
    message = record.get("message")
    if record.get("type") != "assistant" or not isinstance(message, dict):
        return None
    usage = message.get("usage")
    if not isinstance(usage, dict):
        return None
    output = _count(usage.get(OUTPUT_KEY))
    total = output + sum(_count(usage.get(key)) for key in INPUT_KEYS)
    model = message.get("model")
    cost = message_cost(model, usage)
    name = model if isinstance(model, str) and model else UNKNOWN_MODEL
    models = {name: (total, cost)} if total else {}
    return message.get("id"), Tally(total=total, output=output, cost=cost or 0.0, models=models)


def _scan(lines: Iterable[str]) -> Tuple[Tally, str, bool]:
    """Sum transcript lines: tokens, first timestamp, and whether it ran as the architect."""
    by_message: Dict[object, Tally] = {}
    started = ""
    architect = False
    for number, line in enumerate(lines):
        try:
            record = json.loads(line)
        except ValueError:
            continue  # a live session can be mid-write, so a torn line is expected
        if not isinstance(record, dict):
            continue
        started = started or str(record.get("timestamp") or "")
        if record.get("type") == "agent-setting":
            architect = architect or record.get("agentSetting") in ARCHITECT_SETTINGS
        found = _usage(record)
        if found:
            # A reply split over several records repeats the same usage under one message id.
            key = found[0] if isinstance(found[0], str) and found[0] else ("line", number)
            by_message[key] = found[1]
    tally = Tally(agents=1)
    for part in by_message.values():
        tally.add(part)
    return tally, started, architect


def read_transcript(path: Path) -> Tuple[Tally, str, bool]:
    """Stream one transcript line by line and sum it."""
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            return _scan(handle)
    except OSError as error:
        print("stats: cannot read %s: %s" % (path, error), file=sys.stderr)
        return Tally(), "", False


def agent_type(transcript: Path) -> str:
    """Read the agent type from the transcript's sibling meta file."""
    meta = transcript.with_suffix(".meta.json")
    try:
        value = json.loads(meta.read_text(encoding="utf-8")).get("agentType")
    except (OSError, ValueError, AttributeError):
        return UNKNOWN_AGENT_TYPE
    return value if isinstance(value, str) and value else UNKNOWN_AGENT_TYPE


def _share(main: int, workers: int) -> Optional[float]:
    return round(100.0 * main / (main + workers), 1) if main + workers else None


def _dollars(cost: float) -> float:
    return round(cost, COST_DECIMALS)


def _row(session: str, started: str, role: str, main: Tally, workers: Dict[str, Tally]) -> dict:
    worker_total = Tally()
    for tally in workers.values():
        worker_total.add(tally)
    return {
        "session": session,
        "started": started,
        "main_as": role,
        "main": {"total": main.total, "output": main.output, "cost_usd": _dollars(main.cost)},
        "workers_total": {
            "total": worker_total.total,
            "output": worker_total.output,
            "cost_usd": _dollars(worker_total.cost),
        },
        "workers": {
            kind: {
                "total": t.total,
                "output": t.output,
                "cost_usd": _dollars(t.cost),
                "agents": t.agents,
            }
            for kind, t in sorted(workers.items())
        },
        "main_share_pct": _share(main.total, worker_total.total),
    }


def read_session(main_path: Path) -> Tuple[dict, Tally, Dict[str, Tally]]:
    """Sum a session's main and subagent transcripts: its row, main tally, workers by type."""
    main, started, architect = read_transcript(main_path)
    workers: Dict[str, Tally] = {}
    for transcript in sorted((main_path.with_suffix("") / "subagents").glob("agent-*.jsonl")):
        workers.setdefault(agent_type(transcript), Tally()).add(read_transcript(transcript)[0])
    role = "architect" if architect else "main"
    return _row(main_path.stem, started, role, main, workers), main, workers


def collect(projects_dir: Path, sessions: int) -> dict:
    """Report the latest sessions, newest first, and their totals."""
    dated = []
    for path in projects_dir.glob("*.jsonl"):
        try:
            dated.append((path.stat().st_mtime, path))
        except FileNotFoundError:
            continue  # the session file was removed after the directory was listed
    newest = [path for _, path in sorted(dated, key=lambda item: item[0], reverse=True)]
    read = [read_session(path) for path in newest[:sessions]]
    main = Tally()
    workers: Dict[str, Tally] = {}
    for _, session_main, session_workers in read:
        main.add(session_main)
        for kind, tally in session_workers.items():
            workers.setdefault(kind, Tally()).add(tally)
    totals = _row("total", "", "", main, workers)
    totals["sessions"] = len(read)
    everything = Tally()
    everything.add(main)
    for tally in workers.values():
        everything.add(tally)
    totals["models"] = {
        name: {"total": tokens, "cost_usd": None if cost is None else _dollars(cost)}
        for name, (tokens, cost) in everything.models.items()
    }
    return {
        "note": NOTE,
        "cost_note": COST_NOTE,
        "prices_as_of": PRICES_AS_OF,
        "sessions": [row for row, _, _ in read],
        "totals": totals,
    }


def _number(value: int) -> str:
    return "{:,}".format(value)


def _money(amount: float) -> str:
    text = "$%.2f" % amount
    return "<$0.01" if amount > 0 and text == "$0.00" else text


def _line(label: str, started: str, role: str, row: dict) -> Tuple[str, ...]:
    share = row["main_share_pct"]
    return (
        label, started, role,
        _number(row["main"]["total"]), _number(row["main"]["output"]),
        _money(row["main"]["cost_usd"]),
        _number(row["workers_total"]["total"]), _number(row["workers_total"]["output"]),
        _money(row["workers_total"]["cost_usd"]),
        "n/a" if share is None else "%.1f%%" % share,
    )


def _models_line(models: Dict[str, dict]) -> str:
    """List models, highest cost first, unpriced ones last."""
    def order(item: Tuple[str, dict]) -> Tuple[bool, float, str]:
        cost = item[1]["cost_usd"]
        return cost is None, -(cost or 0.0), item[0]

    parts = [
        "%s %s tok %s"
        % (name, _number(m["total"]), "$?" if m["cost_usd"] is None else _money(m["cost_usd"]))
        for name, m in sorted(models.items(), key=order)
    ]
    return "models: " + "; ".join(parts)


def _table_rows(report: dict) -> List[Tuple[str, ...]]:
    """Return the header, one row per session, its worker sub-rows, and the TOTAL row."""
    rows: List[Tuple[str, ...]] = [HEADER]
    for row in report["sessions"]:
        started = row["started"][:STARTED_LENGTH].replace("T", " ")
        rows.append(_line(row["session"][:SHORT_ID_LENGTH], started, row["main_as"], row))
        for kind, w in row["workers"].items():
            label = "  %s x%d" % (kind, w["agents"])
            rows.append((
                label, "", "", "", "", "",
                _number(w["total"]), _number(w["output"]), _money(w["cost_usd"]), "",
            ))
    totals = report["totals"]
    count = totals["sessions"]
    label = "TOTAL (%d session%s)" % (count, "" if count == 1 else "s")
    rows.append(_line(label, "", "", totals))
    return rows


def render_table(report: dict) -> str:
    """Format the report as a plain table, then the models line and the two note lines."""
    rows = _table_rows(report)
    widths = [max(len(r[i]) for r in rows) for i in range(len(HEADER))]

    def format_row(row: Tuple[str, ...]) -> str:
        cells = [
            c.ljust(w) if i < TEXT_COLUMNS else c.rjust(w)
            for i, (c, w) in enumerate(zip(row, widths))
        ]
        return "  ".join(cells).rstrip()

    footer = [_models_line(report["totals"]["models"]), report["note"], report["cost_note"]]
    return "\n".join([format_row(r) for r in rows] + footer)


def _trailer_fields(line: str) -> Dict[str, object]:
    """Return the valid known key=value tokens of one trailer line, the first of each key."""
    fields: Dict[str, object] = {}
    for token in line.split(" "):
        found = TRAILER_TOKEN.fullmatch(token)
        # The first valid token for a key wins, so a malformed earlier one does not shadow it.
        if not found or found.group(1) in fields:
            continue
        key, value = found.groups()
        if key in ENUM_KEYS and value in ENUM_KEYS[key]:
            fields[key] = value
        elif key in RANGE_KEYS and value.isdigit() and len(value) <= MAX_INTEGER_DIGITS:
            low, high = RANGE_KEYS[key]
            if low <= int(value) <= high:
                fields[key] = int(value)
    return fields


def _stamp(record: str) -> Optional[Dict[str, object]]:
    """Return the fields of a commit's first trailer line with a valid workflow, else None."""
    for line in record.split("\n"):
        fields = _trailer_fields(line.rstrip("\r"))
        if "workflow" in fields:
            return fields
    return None


def summarize_trailers(records: Iterable[str]) -> dict:
    """Count the commits whose record holds a Bossa-Verified line with a valid workflow."""
    workflows: Counter = Counter()
    scores: Counter = Counter()
    security: Counter = Counter()
    rounds: List[int] = []
    invalid: List[int] = []
    stamped = hard = 0
    for record in records:
        fields = _stamp(record)
        if fields is None:
            continue
        stamped += 1
        workflows[fields["workflow"]] += 1
        if "score" in fields:
            scores[fields["score"]] += 1
        if "rounds" in fields:
            rounds.append(fields["rounds"])
        if "invalid" in fields:
            invalid.append(fields["invalid"])
        if fields.get("worker") == HARD_WORKER:
            hard += 1
        if "security" in fields:
            security[fields["security"]] += 1
    return {
        "stamped": stamped,
        "workflows": dict(workflows),
        "scores": dict(scores),
        "rounds_mean": sum(rounds) / len(rounds) if rounds else None,
        "hard_implementer": hard,
        "security": dict(security),
        "invalid": invalid,
    }


def read_trailer_records(project: str) -> Optional[List[str]]:
    """Return one Bossa-Verified record per recent commit of the repository, or None on failure."""
    command = [
        "git", "-c", "log.showSignature=false", "log", "-n", str(TRAILER_COMMITS),
        "--format=" + TRAILER_FORMAT,
    ]
    try:
        done = subprocess.run(
            command, capture_output=True, timeout=GIT_TIMEOUT_SECONDS, stdin=subprocess.DEVNULL,
            cwd=project,
        )
        if done.returncode != 0:
            return None
        return done.stdout.decode("utf-8", errors="replace").split("\x00")
    except (OSError, subprocess.SubprocessError):
        # An absent repository or git is normal for this optional block, so it stays silent.
        return None


def render_verification(summary: dict) -> str:
    """Format the summary as up to five lines of numbers and fixed words, or '' when empty."""
    if not summary["stamped"]:
        return ""

    def counts(table: dict, order: Iterable[object], joiner: str) -> str:
        return ", ".join(joiner % (key, table[key]) for key in order if table.get(key))

    lines = ["%s trailers (up to %d commits): %d; %s" % (
        TRAILER_KEY, TRAILER_COMMITS, summary["stamped"],
        counts(summary["workflows"], WORKFLOWS, "%s %d"),
    )]
    if summary["scores"]:
        lines.append("review score: " + counts(summary["scores"], range(1, 6), "%d x%d"))
    extras = []
    if summary["rounds_mean"] is not None:
        extras.append("rounds mean %.1f" % summary["rounds_mean"])
    if summary["hard_implementer"]:
        extras.append("%s %d" % (HARD_WORKER, summary["hard_implementer"]))
    if extras:
        lines.append("; ".join(extras))
    if summary["security"]:
        lines.append("security: " + counts(summary["security"], SECURITY_VALUES, "%s %d"))
    if summary["invalid"]:
        lines.append("findings ruled invalid: %d in %d of %d commits" % (
            sum(summary["invalid"]), sum(1 for n in summary["invalid"] if n),
            len(summary["invalid"]),
        ))
    return "\n".join(lines)


def verification_block(project: str) -> str:
    """Return the verification block for the project's repository, or '' on any problem."""
    try:
        if not os.path.isdir(project):
            return ""
        return render_verification(summarize_trailers(read_trailer_records(project) or []))
    except Exception:  # noqa: BLE001 - an optional block must never break the report
        return ""


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Token split between main session and workers.")
    parser.add_argument("--project", default=os.getcwd(), help="project directory (default: cwd)")
    parser.add_argument(
        "--sessions", type=int, default=DEFAULT_SESSIONS, help="latest sessions to read"
    )
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    parser.add_argument("--selftest", action="store_true", help="run the built-in cases")
    args = parser.parse_args(argv)
    if args.sessions < 1:
        parser.error("--sessions must be at least 1")
    return args


def main(argv: List[str]) -> int:
    """Print the token split for a project's latest sessions."""
    args = parse_args(argv[1:])
    if args.selftest:
        return selftest()
    config_dir = Path(os.environ.get(CONFIG_DIR_VARIABLE) or Path.home() / DEFAULT_CONFIG_DIR)
    projects_dir = locate_projects_dir(Path(args.project), config_dir)
    report = collect(projects_dir, args.sessions) if projects_dir else None
    if not report or not report["sessions"]:
        expected = config_dir / "projects" / encode_project(os.path.abspath(args.project))
        print(
            "stats: no Claude Code sessions found for %s (looked in %s)"
            % (args.project, projects_dir or expected),
            file=sys.stderr,
        )
        return EXIT_NO_SESSIONS
    if args.json:
        print(json.dumps(report, indent=2))
        return EXIT_OK
    block = verification_block(args.project)
    print(render_table(report) + ("\n" + block if block else ""))
    return EXIT_OK


def _write(path: Path, records: List[object], torn: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records) + torn, encoding="utf-8")


def _reply(message_id: str, inp: int, read: int, created: int, out: int) -> dict:
    usage = {
        "input_tokens": inp,
        "cache_read_input_tokens": read,
        "cache_creation_input_tokens": created,
        "output_tokens": out,
    }
    return {"type": "assistant", "message": {"id": message_id, "usage": usage}}


def _fake_projects(root: Path) -> None:
    """Two sessions: A (architect, two subagents, a duplicated reply) newer than B (torn line)."""
    name = encode_project(os.path.abspath(root / "proj"))
    projects = root / DEFAULT_CONFIG_DIR / "projects" / name
    first = {"type": "user", "timestamp": "2026-09-30T10:00:00.000Z", "message": {"role": "user"}}
    older = {**first, "timestamp": "2026-09-29T08:30:00.000Z"}
    architect = {"type": "agent-setting", "agentSetting": "architect"}
    replies = [_reply("m1", 10, 100, 1000, 50), _reply("m1", 10, 100, 1000, 50)]
    records = [architect, first] + replies + [_reply("m2", 1, 2, 3, 4)]
    _write(projects / "aaaaaaaa-1111.jsonl", records)
    workers = (("a1", "scout", (5, 0, 0, 5)), ("a2", "bossa:implementer", (100, 0, 0, 20)))
    for agent, kind, tokens in workers:
        sub = projects / "aaaaaaaa-1111" / "subagents"
        _write(sub / ("agent-%s.jsonl" % agent), [_reply("s-" + agent, *tokens)])
        (sub / ("agent-%s.meta.json" % agent)).write_text(json.dumps({"agentType": kind}))
    torn = '{"type": "assistant", "message": {"id": "b2", "usage": {"input_tok'
    _write(projects / "bbbbbbbb-2222.jsonl", [older, _reply("b1", 7, 0, 0, 3)], torn=torn)
    os.utime(projects / "aaaaaaaa-1111.jsonl", (2000, 2000))
    os.utime(projects / "bbbbbbbb-2222.jsonl", (1000, 1000))


def _run(argv: List[str], reader: Optional[dict] = None) -> Tuple[int, str, str]:
    """Run main with the git reader replaced by mock settings, by default no commits."""
    from unittest import mock

    out, err = io.StringIO(), io.StringIO()
    # The git call is not part of the selftest, so no table run depends on this repository.
    settings = {"return_value": []} if reader is None else reader
    patched = mock.patch.object(sys.modules[__name__], "read_trailer_records", **settings)
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), patched:
        code = main(["stats.py"] + argv)
    return code, out.getvalue(), err.getvalue()


def _selftest_checks(root: Path, check: Callable[[str, object, object], None]) -> None:
    project = str(root / "proj")
    code, out, _ = _run(["--project", project, "--json"])
    report = json.loads(out)
    a, b = report["sessions"]
    totals = report["totals"]
    check("exit code", code, EXIT_OK)
    check("newest first", (a["session"], b["session"]), ("aaaaaaaa-1111", "bbbbbbbb-2222"))
    check(
        "duplicate and no-usage records skipped",
        a["main"],
        {"total": 1170, "output": 54, "cost_usd": 0.0},
    )
    check("architect marker", (a["main_as"], b["main_as"]), ("architect", "main"))
    check(
        "workers grouped by type",
        a["workers"],
        {
            "bossa:implementer": {"total": 120, "output": 20, "cost_usd": 0.0, "agents": 1},
            "scout": {"total": 10, "output": 5, "cost_usd": 0.0, "agents": 1},
        },
    )
    check("main share", a["main_share_pct"], 90.0)
    check(
        "torn line skipped, no workers",
        (b["main"], b["workers"], b["main_share_pct"]),
        ({"total": 10, "output": 3, "cost_usd": 0.0}, {}, 100.0),
    )
    check(
        "started",
        (a["started"], b["started"]),
        ("2026-09-30T10:00:00.000Z", "2026-09-29T08:30:00.000Z"),
    )
    check(
        "totals",
        (totals["main"], totals["workers_total"], totals["main_share_pct"], totals["sessions"]),
        (
            {"total": 1180, "output": 57, "cost_usd": 0.0},
            {"total": 130, "output": 25, "cost_usd": 0.0},
            90.1,
            2,
        ),
    )
    newest = json.loads(_run(["--project", project, "--sessions", "1", "--json"])[1])
    kept = [s["session"] for s in newest["sessions"]]
    check("--sessions 1 keeps the newest", kept, ["aaaaaaaa-1111"])
    table = _run(["--project", project])[1].splitlines()
    check("table totals row", table[-4].split()[:3], ["TOTAL", "(2", "sessions)"])
    check("table footer and json note", (table[-2:], report["note"]), ([NOTE, COST_NOTE], NOTE))
    cost_keys = [report["cost_note"], report["prices_as_of"]]
    check("json cost keys", cost_keys, [COST_NOTE, PRICES_AS_OF])
    unpriced = {"unknown": {"total": 1310, "cost_usd": None}}
    check("unpriced fixture models", report["totals"]["models"], unpriced)
    check("unpriced models line", table[-3], "models: unknown 1,310 tok $?")
    kinds = [line.split()[0] for line in table[2:4]]
    check("table lists worker types", kinds, ["bossa:implementer", "scout"])
    code, _, err = _run(["--project", str(root / "elsewhere")])
    missing = (code, "no Claude Code sessions" in err)
    check("missing projects dir", missing, (EXIT_NO_SESSIONS, True))
    dangling = root / DEFAULT_CONFIG_DIR / "projects" / encode_project(os.path.abspath(project))
    try:
        (dangling / "cccccccc-3333.jsonl").symlink_to(root / "gone.jsonl")
    except (OSError, NotImplementedError):
        return  # no symlink support here, so the vanished-file case cannot be built
    count = len(json.loads(_run(["--project", project, "--json"])[1])["sessions"])
    check("vanished session file skipped", count, 2)


def _near(got: Optional[float], want: float) -> bool:
    return got is not None and math.isclose(got, want, rel_tol=1e-9, abs_tol=1e-12)


def _cost_cases() -> List[Tuple[str, str, dict, float]]:
    sonnet, haiku, fable = "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2"
    base = {"input_tokens": 1000, CACHE_READ_KEY: 10000, "output_tokens": 500}
    hour = {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 2000}
    split = {"ephemeral_5m_input_tokens": 1000, "ephemeral_1h_input_tokens": 1000}
    million = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
    low = {"input_tokens": 1000, CACHE_READ_KEY: 50000, "output_tokens": 100}
    long = {"input_tokens": 1, CACHE_READ_KEY: 150000, "output_tokens": 100}
    edge = {"input_tokens": 50000, CACHE_READ_KEY: 50000}
    return [
        ("1-hour cache write", sonnet, {**base, CREATION_KEY: 2000, "cache_creation": hour}, 0.016),
        ("no breakdown bills 5-minute", sonnet, {**base, CREATION_KEY: 2000}, 0.013),
        ("leftover write bills 5m", sonnet, {CREATION_KEY: 3000, "cache_creation": split}, 0.009),
        ("haiku 5.5 low row", haiku, low, 0.00065),
        ("haiku 5.5 long prompt", haiku, long, 0.0077505),
        ("haiku 5.5 at the threshold", haiku, edge, 0.0055),
        ("fable", fable, million, 48),
        ("fast mode doubles", fable, {**million, "speed": "fast"}, 96),
        ("standard speed", fable, {**million, "speed": "standard"}, 48),
    ]


def _cost_checks(check: Callable[[str, object, object], None]) -> None:
    """Price one message at a time, by usage shape and by model name."""
    for name, model, usage, want in _cost_cases():
        check(name, _near(message_cost(model, usage), want), True)
    forms = {
        "us.anthropic.claude-sonnet-5-5": 2,
        "claude-haiku-4-5-20251001": 1,
        "claude-opus-4-5@20251101": 5,
        "claude-opus-5-5[1m]": 4,
        "CLAUDE-OPUS-5-5": 4,
        "claude-opus-4-20250514": 15,
        "claude-mythos-5-2": 8,
    }
    for model, rate in forms.items():
        cost = message_cost(model, {"input_tokens": 1_000_000})
        check("name form " + model, _near(cost, rate), True)
    forms = {
        "claude-opus-4-5-20251101": 5,
        "anthropic.claude-fable-5-2-v1:0": 8,
    }
    for model, rate in forms.items():
        cost = message_cost(model, {"input_tokens": 1_000_000})
        check("name form " + model, _near(cost, rate), True)
    lookalikes = (
        "claude-sonnet-5-5-5", "claude-opus-5-5-5", "claude-haiku-5-5x", "claude-opus-5-5.1",
        "claude-opus-5-50", "claude-opus-45",
    )
    for model in lookalikes:
        check("lookalike unpriced " + model, message_cost(model, {"input_tokens": 100}), None)
    sonnet = "claude-sonnet-5-5"
    for bad in (-5000, True, 2.5, 10**400):
        usage = {"input_tokens": bad, "output_tokens": bad}
        check("bad count %r is zero" % (bad,), message_cost(sonnet, usage), 0.0)
        record = {"type": "assistant", "message": {"model": sonnet, "usage": usage}}
        check("bad count tokens %r" % (bad,), _usage(record)[1].total, 0)
    for model in ("claude-opus-5-7", "claude-sonnet-3-7-20250219", "<synthetic>", "", None, 5):
        check("unpriced %r" % (model,), message_cost(model, {"input_tokens": 100}), None)
    odd = {"type": "assistant", "message": {"model": 5, "usage": {"input_tokens": 100}}}
    kept = _usage(odd)[1]
    want = (100, 0.0, {UNKNOWN_MODEL: (100, None)})
    check("unpriced tokens kept", (kept.total, kept.cost, kept.models), want)
    listed = {"type": "assistant", "message": {"id": ["x"], "usage": {"input_tokens": 7}}}
    lines = [json.dumps(listed), json.dumps(listed)]
    check("unhashable message id counts per line", _scan(lines)[0].total, 14)
    zero = {"type": "assistant", "message": {"model": "<synthetic>", "usage": {}}}
    check("zero tokens never unpriced", _usage(zero)[1].models, {})


def _priced_reply(message_id: str, model: str, **usage: object) -> dict:
    return {"type": "assistant", "message": {"id": message_id, "model": model, "usage": usage}}


def _priced_fixture(root: Path) -> None:
    """One session: a main transcript, and two worker transcripts on different models."""
    name = encode_project(os.path.abspath(root / "priced"))
    projects = root / DEFAULT_CONFIG_DIR / "projects" / name
    hour = {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 2000}
    sonnet = _priced_reply(
        "m1", "claude-sonnet-5-5", input_tokens=1000, cache_read_input_tokens=10000,
        cache_creation_input_tokens=2000, output_tokens=500, cache_creation=hour,
    )
    _write(projects / "dddddddd-4444.jsonl", [sonnet, sonnet, sonnet])
    haiku = _priced_reply(
        "s1", "claude-haiku-5-5", input_tokens=2000, cache_read_input_tokens=50000,
        output_tokens=200,
    )
    fable = _priced_reply(
        "s2", "claude-fable-5-2", input_tokens=1_000_000, output_tokens=1_000_000
    )
    opus = _priced_reply("s3", "claude-opus-5-7", input_tokens=100)
    sub = projects / "dddddddd-4444" / "subagents"
    agents = (("a1", "scout", [haiku]), ("a2", "bossa:implementer", [fable, opus]))
    for agent, kind, records in agents:
        _write(sub / ("agent-%s.jsonl" % agent), records)
        (sub / ("agent-%s.meta.json" % agent)).write_text(json.dumps({"agentType": kind}))


def _priced_checks(root: Path, check: Callable[[str, object, object], None]) -> None:
    """Check the priced session's costs, models and table against hand-computed sums."""
    _priced_fixture(root)
    project = str(root / "priced")
    report = json.loads(_run(["--project", project, "--json"])[1])
    row, totals = report["sessions"][0], report["totals"]
    check("session main cost", _near(row["main"]["cost_usd"], 0.016), True)
    check("session workers cost", _near(row["workers_total"]["cost_usd"], 48.0008), True)
    workers = row["workers"]
    check("implementer cost", _near(workers["bossa:implementer"]["cost_usd"], 48.0), True)
    check("scout cost", _near(workers["scout"]["cost_usd"], 0.0008), True)
    both = (totals["main"], totals["workers_total"])
    check("total costs", both, (row["main"], row["workers_total"]))
    models = totals["models"]
    tokens = {name: m["total"] for name, m in models.items()}
    want = {"claude-sonnet-5-5": 13500, "claude-haiku-5-5": 52200, "claude-fable-5-2": 2_000_000}
    check("models tokens", tokens, {**want, "claude-opus-5-7": 100})
    check("models unpriced is null", models["claude-opus-5-7"]["cost_usd"], None)
    priced = (("claude-sonnet-5-5", 0.016), ("claude-haiku-5-5", 0.0008))
    priced += (("claude-fable-5-2", 48.0),)
    for model, cost in priced:
        check("models cost " + model, _near(models[model]["cost_usd"], cost), True)
    rows = _table_rows(report)
    check("ten columns in every row", {len(r) for r in rows}, {len(HEADER)})
    money = (rows[1][5], rows[1][8], rows[-1][5], rows[-1][8])
    check("main and total money", money, ("$0.02", "$48.00", "$0.02", "$48.00"))
    check("sub-row money", [r[8] for r in rows[2:4]], ["$48.00", "<$0.01"])
    line = _run(["--project", project])[1].splitlines()[-3]
    check("models line order", line, (
        "models: claude-fable-5-2 2,000,000 tok $48.00; claude-sonnet-5-5 13,500 tok $0.02; "
        "claude-haiku-5-5 52,200 tok <$0.01; claude-opus-5-7 100 tok $?"
    ))


def _invalid_checks(check: Callable[[str, object, object], None]) -> None:
    """Check the invalid=<n> token: range, hostile values, the output line and its counts."""
    base = "workflow=single"
    plain = summarize_trailers([base])
    for value in ("0", "3", "99"):
        got = summarize_trailers([base + " invalid=" + value])
        check("invalid=%s accepted" % value, got["invalid"], [int(value)])
    for bad in ("100", "-1", "abc", "1.5", "9" * 5000):
        check("invalid=%s dropped" % bad[:8], summarize_trailers([base + " invalid=" + bad]), plain)
    check("bad invalid leaves the rest counted",
          summarize_trailers([base + " score=4 invalid=100"])["scores"], {4: 1})
    first = summarize_trailers([base + " invalid=abc invalid=2 invalid=5"])
    check("first valid invalid wins", first["invalid"], [2])
    check("no key, no line", "findings" in render_verification(plain), False)
    check("zero-only line", render_verification(summarize_trailers([base + " invalid=0"]))
          .splitlines()[-1], "findings ruled invalid: 0 in 0 of 1 commits")
    mix = summarize_trailers([
        base + " invalid=0", base + " invalid=3 security=pass", base + " invalid=4", base,
        "invalid=7",
    ])
    check("line is last, sums k of m", render_verification(mix).splitlines()[-1],
          "findings ruled invalid: 7 in 2 of 3 commits")

def _trailer_checks(check: Callable[[str, object, object], None]) -> None:
    """Parse trailer lines by shape: valid, invalid, hostile and mixed."""
    full = summarize_trailers([
        "workflow=cascade score=4 rounds=3 worker=hard-implementer security=notes"
    ])
    want = {
        "stamped": 1, "workflows": {"cascade": 1}, "scores": {4: 1}, "rounds_mean": 3.0,
        "hard_implementer": 1, "security": {"notes": 1}, "invalid": [],
    }
    check("full trailer", full, want)
    for name in WORKFLOWS:
        check("workflow " + name, summarize_trailers(["workflow=" + name])["workflows"], {name: 1})
    bare = summarize_trailers(["workflow=none"])
    check("workflow none is counted", (bare["stamped"], bare["rounds_mean"], bare["scores"]),
          (1, None, {}))
    check("missing workflow", summarize_trailers(["score=5 rounds=2"])["stamped"], 0)
    check("bad workflow", summarize_trailers(["workflow=maybe"])["stamped"], 0)
    for bad in ("0", "6", "-1", "x", "", "2.5", "\u0661"):
        check("score %r ignored" % bad, summarize_trailers(["workflow=single score=" + bad]), {
            **summarize_trailers(["workflow=single"]),
        })
    for value, mean in (("100", None), ("1.5", None), ("99", 99.0)):
        got = summarize_trailers(["workflow=single rounds=" + value])["rounds_mean"]
        check("rounds %s" % value, got, mean)
    unknown = summarize_trailers(["workflow=single color=red extra worker=nobody security=ok"])
    check("unknown key and values ignored", unknown, summarize_trailers(["workflow=single"]))
    twice = "workflow=single workflow=cascade score=2 score=5 rounds=4 rounds=8"
    dupes = summarize_trailers([twice])
    check("first duplicate wins", (dupes["workflows"], dupes["scores"], dupes["rounds_mean"]),
          ({"single": 1}, {2: 1}, 4.0))
    hostile = summarize_trailers(["\x1b]0;evil\x07 workflow=cascade score=5\x1b[2J rounds=2\x00"])
    check("control characters drop their token", hostile["workflows"], {"cascade": 1})
    check("control characters never reach a value", (hostile["scores"], hostile["rounds_mean"]),
          ({}, None))
    check("escape inside workflow", summarize_trailers(["workflow=single\x1b[31m"])["stamped"], 0)
    check("empty input", summarize_trailers([]), summarize_trailers(["", "  ", "garbage"]))
    check("empty summary renders nothing", render_verification(summarize_trailers([])), "")
    mixed = summarize_trailers([
        "workflow=single rounds=1 score=5", "", "workflow=cascade rounds=2 worker=hard-implementer",
        "workflow=critique score=5 security=pass", "workflow=none rounds=4", "rounds=9",
    ])
    check("mean over lines that carry rounds", mixed["rounds_mean"], 7 / 3)
    check("stamped excludes lines without workflow", mixed["stamped"], 4)
    check("score histogram", mixed["scores"], {5: 2})
    check("hard implementer count", mixed["hard_implementer"], 1)
    check("verification block", render_verification(mixed), "\n".join([
        "Bossa-Verified trailers (up to %d commits): 4; single 1, cascade 1, critique 1, none 1"
        % TRAILER_COMMITS,
        "review score: 5 x2",
        "rounds mean 2.3; hard-implementer 1",
        "security: pass 1",
    ]))
    only = render_verification(summarize_trailers(["workflow=single"]))
    check("block with workflow only is one line", len(only.splitlines()), 1)
    single = summarize_trailers(["workflow=single"])
    for key in ("score", "rounds"):
        huge = summarize_trailers(["workflow=single %s=%s" % (key, "9" * 5000)])
        check("5000-digit %s ignored" % key, huge, single)
    check("maybe then single", summarize_trailers(["workflow=maybe workflow=single"]), single)
    two = summarize_trailers(["workflow=single score=2\nworkflow=cascade score=5"])
    check("two lines in a record count once", (two["workflows"], two["scores"]),
          ({"single": 1}, {2: 1}))
    later = summarize_trailers(["score=5\nworkflow=single"])
    check("a later line can carry the stamp", later["workflows"], {"single": 1})
    for separator in ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"):
        pair = summarize_trailers(["x" + separator + "workflow=single"])
        check("separator %r is not a line end" % separator, pair["stamped"], 0)
        both = summarize_trailers(["workflow=single" + separator + "workflow=cascade"])
        check("separator %r never adds a commit" % separator, both["stamped"] <= 1, True)
    crlf = summarize_trailers(["security=pass\r\nworkflow=single score=4\r\n"])
    check("CRLF line ends parse", (crlf["workflows"], crlf["scores"]), ({"single": 1}, {4: 1}))
    _invalid_checks(check)
    check("two commits count twice", summarize_trailers(["workflow=none", "workflow=none"])
          ["stamped"], 2)


def _wiring_checks(root: Path, check: Callable[[str, object, object], None]) -> None:
    """Check how main prints, hides or survives the verification block."""
    project = root / "proj"
    project.mkdir()
    argv = ["--project", str(project)]
    stamped = {"return_value": ["workflow=single score=5"]}
    base = _run(argv)
    check("no records, table alone", base[0], EXIT_OK)
    block = "Bossa-Verified trailers (up to %d commits): 1; single 1\nreview score: 5 x1"
    want = base[1] + block % TRAILER_COMMITS + "\n"
    check("stamped record appends the block", _run(argv, stamped)[1], want)
    check("reader failure returns None", _run(argv, {"return_value": None})[1], base[1])
    broken = _run(argv, {"side_effect": RuntimeError("boom")})
    check("reader exception leaves the table", (broken[0], broken[1]), (EXIT_OK, base[1]))
    plain = _run(argv + ["--json"])[1]
    check("json carries no verification", _run(argv + ["--json"], stamped)[1], plain)
    absent = _run(["--project", str(root / "priced")], stamped)[1]
    tagged = {"return_value": ["workflow=single score=5 invalid=2"]}
    check("json ignores invalid", _run(argv + ["--json"], tagged)[1], plain)
    check("no block for a project not on disk", "Bossa-Verified" in absent, False)


def selftest() -> int:
    """Build fake transcripts in a temp dir and check the computed numbers."""
    failures: List[str] = []
    cases = [0]

    def check(name: str, got: object, want: object) -> None:
        cases[0] += 1
        if got != want:
            failures.append("FAIL %s: want %r, got %r" % (name, want, got))

    saved = os.environ.get(CONFIG_DIR_VARIABLE)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _fake_projects(root)
        os.environ[CONFIG_DIR_VARIABLE] = str(root / DEFAULT_CONFIG_DIR)
        try:
            _selftest_checks(root, check)
            _priced_checks(root, check)
            _wiring_checks(root, check)
        finally:
            if saved is None:
                os.environ.pop(CONFIG_DIR_VARIABLE, None)
            else:
                os.environ[CONFIG_DIR_VARIABLE] = saved
        _cost_checks(check)
        _trailer_checks(check)
        check("directory encoding", encode_project("/home/a.b/c_d-e"), "-home-a-b-c-d-e")
        check("locate misses cleanly", locate_projects_dir(root / "nope", root), None)
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return EXIT_SELFTEST_FAILED
    print("bossa stats selftest: %d cases passed" % cases[0])
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv))
