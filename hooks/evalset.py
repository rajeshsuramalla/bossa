#!/usr/bin/env python3
"""Replay a fixed list of tickets through compare.py and summarise the results.

Each ticket lives in <tickets>/<name>/. A files-based ticket holds prompt.md, repo/ (the starting
files), check.py (the hidden check), naive/ (files laid over repo/ that the trap catches) and
solution/ (files laid over repo/ that solve it). A check prints a line starting with "FAIL:" and
exits 1 when a requirement is not met, so a crash is told apart from the trap working: the selftest
wants any non-zero exit on repo/, exit 1 with a FAIL: line on repo/+naive/ and exit 0 on
repo/+solution/. A files-based ticket holds no symlink and no .git entry at any depth. A
repository-based ticket holds prompt.md and ticket.json with "repo" (absolute path of a git
repository), "check" and optionally "branch".
Every run spends money: --max-budget-usd is the cap per arm per ticket and goes to compare.py
unchanged. Nothing is deleted: sources, clones and raw results stay in the workdir.
"""
import argparse
import contextlib
import io
import json
import math
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Tuple

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2
EXIT_SELFTEST_FAILED = 1

ARMS = ("single", "bossa")
PERMISSION_MODES = ("acceptEdits", "auto", "dontAsk")
COMPARE_SCRIPT = Path(__file__).resolve().parent / "compare.py"
DEFAULT_TICKETS = Path(__file__).resolve().parent.parent / "evals" / "tickets"
PROMPT_FILE = "prompt.md"
TICKET_FILE = "ticket.json"
CHECK_FILE = "check.py"
REPO_DIR = "repo"
NAIVE_DIR = "naive"
SOLUTION_DIR = "solution"
FILES_LAYOUT = (REPO_DIR, CHECK_FILE, NAIVE_DIR, SOLUTION_DIR)
TICKET_KEYS = ("repo", "branch", "check")
SOURCE_DIR = "source"
RUN_DIR = "run"
RESULT_FILE = "result.json"
SUMMARY_FILE = "summary.json"
COLUMNS = ("TICKET", "ARM", "CHECK", "BASE", "COST", "TOKENS", "WORKERS", "TIME", "NOTE")
UNKNOWN = "?"
NOT_RUN = "-"
BASE_PASSED = "base check passed: tests nothing"
ARM_FAILED = "arm failed"
ARM_ERROR = "ended in error, figures partial"
ARM_DENIED = "%d permission denial(s)"
GIT_ENTRY = ".git"
CLAUDE_ENTRY = ".claude"
FORBIDDEN_ENTRIES = (GIT_ENTRY, CLAUDE_ENTRY)
SETTINGS_NOTE = (
    "settings files the agent session loads (yours or a repository ticket's) can add more")
FAIL_PREFIX = "FAIL:"
COMMIT_MESSAGE = "ticket start"
GIT_IDENTITY = ["-c", "user.name=evalset", "-c", "user.email=evalset@example.com",
                "-c", "commit.gpgsign=false"]
GIT_ENV_PREFIX = "GIT_"


class TicketError(Exception):
    """A ticket or ticket selection is invalid; the message says why."""


class RunError(Exception):
    """One ticket's run cannot go on or has no usable result; the message says why."""


@dataclass(frozen=True)
class Ticket:
    """A validated ticket; repo is None for a files-based ticket (its source is made per run)."""
    name: str
    directory: Path
    repo: Optional[str]
    branch: Optional[str]
    check: str

    @property
    def prompt_file(self) -> Path:
        return self.directory / PROMPT_FILE


@dataclass(frozen=True)
class TicketRun:
    """What one ticket gave: summary rows (one per arm) and an error text, empty when clean."""
    name: str
    rows: List[Dict[str, object]]
    error: str


def git(cwd: Path, *args: str) -> Tuple[Optional[int], str]:
    """Run git in cwd with a fixed identity and no GIT_* variables; return (exit code, stderr)."""
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(GIT_ENV_PREFIX)}
    try:
        done = subprocess.run(["git"] + GIT_IDENTITY + list(args), cwd=str(cwd), env=env,
                              stdin=subprocess.DEVNULL, capture_output=True)
    except OSError as error:
        return None, "cannot run git: %s" % error
    return done.returncode, done.stderr.decode("utf-8", errors="replace")


def split_check(text: str) -> List[str]:
    """Split a check command as compare.py does; an unparsable command gives []."""
    try:
        return shlex.split(text)
    except ValueError:
        return []


def check_string(script: Path) -> str:
    """Return the --check text that compare.py splits back into python -B <script>."""
    return shlex.join([sys.executable, "-B", str(script)])


def safe_name(name: str) -> bool:
    """True for a plain, printable directory name: no separator, not empty, not . or .."""
    return (bool(name) and name not in (".", "..") and name.isprintable()
            and not any(c in name for c in "/\\"))


def read_prompt(path: Path) -> str:
    """Return the prompt text, or '' when it is missing or unreadable."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""


def repo_ticket(directory: Path, name: str) -> Ticket:
    """Build a repository-based ticket from its ticket.json."""
    try:
        data = json.loads((directory / TICKET_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise TicketError("%s: cannot read %s: %s" % (name, TICKET_FILE, error))
    if not isinstance(data, dict) or set(data) - set(TICKET_KEYS):
        raise TicketError("%s: %s must be an object with only %s" % (
            name, TICKET_FILE, ", ".join(TICKET_KEYS)))
    repo, check, branch = data.get("repo"), data.get("check"), data.get("branch")
    if not isinstance(repo, str) or not os.path.isabs(repo) or not os.path.isdir(repo):
        raise TicketError("%s: \"repo\" must be the absolute path of a directory" % name)
    code, _ = git(Path(repo), "rev-parse", "--git-dir")
    if code != 0:
        raise TicketError("%s: \"repo\" is not a git repository: %s" % (name, repo))
    if not isinstance(check, str) or not split_check(check):
        raise TicketError("%s: \"check\" must be a command string" % name)
    if branch is not None and (not isinstance(branch, str) or not branch
                               or branch.startswith("-")):
        raise TicketError("%s: \"branch\" must not be empty or start with '-'" % name)
    return Ticket(name, directory, repo, branch, check)


def unsafe_entry(directory: Path) -> Optional[Path]:
    """Return the first symlink, .git or .claude entry at any depth under directory, or None."""
    for current, dirs, files in os.walk(str(directory)):
        for entry in dirs + files:
            path = os.path.join(current, entry)
            if entry.lower() in FORBIDDEN_ENTRIES or os.path.islink(path):
                return Path(path)
    return None


def load_ticket(root: Path, name: str) -> Ticket:
    """Validate <root>/<name> against the two layouts; raise TicketError when it fits neither."""
    if not safe_name(name):
        raise TicketError("unsafe ticket name: %r" % name)
    directory = root / name
    if not directory.is_dir():
        raise TicketError("unknown ticket %r: no directory %s" % (name, directory))
    if directory.is_symlink():
        raise TicketError("%s: the ticket directory is a symlink; not allowed" % name)
    if not read_prompt(directory / PROMPT_FILE).strip():
        raise TicketError("%s: %s is missing or empty" % (name, PROMPT_FILE))
    present = [part for part in FILES_LAYOUT if (directory / part).exists()]
    if (directory / TICKET_FILE).exists():
        if present:
            raise TicketError("%s: has %s and also %s: pick one layout" % (
                name, TICKET_FILE, ", ".join(present)))
        return repo_ticket(directory, name)
    if not present:
        raise TicketError("%s: has neither %s nor %s" % (
            name, TICKET_FILE, ", ".join(FILES_LAYOUT)))
    missing = [part for part in FILES_LAYOUT if part not in present]
    wrong = [part for part in present if (directory / part).is_file() != (part == CHECK_FILE)]
    if missing or wrong:
        raise TicketError("%s: files-based layout needs %s as directories and %s as a file "
                          "(missing: %s, wrong kind: %s)" % (
                              name, ", ".join(p for p in FILES_LAYOUT if p != CHECK_FILE),
                              CHECK_FILE, ", ".join(missing) or "-", ", ".join(wrong) or "-"))
    link = unsafe_entry(directory)
    if link is not None:
        raise TicketError("%s: %s is a symlink, a %s entry or a %s entry; none is allowed" % (
            name, link, GIT_ENTRY, CLAUDE_ENTRY))
    return Ticket(name, directory, None, None, check_string(directory / CHECK_FILE))


def select_tickets(root_text: str, names: Sequence[str]) -> List[Ticket]:
    """Return the validated tickets: the named ones in the given order, else all in sorted order."""
    root = Path(os.path.abspath(root_text))
    if not root.is_dir():
        raise TicketError("--tickets is not a directory: %s" % root)
    if len(set(names)) != len(names):
        raise TicketError("--ticket is given twice for the same name")
    chosen = list(names) or sorted(
        entry.name for entry in root.iterdir() if entry.is_dir() and not entry.name.startswith("."))
    if not chosen:
        raise TicketError("no tickets in %s" % root)
    return [load_ticket(root, name) for name in chosen]


def cap_problem(text: str) -> Optional[str]:
    """Return why the cap text is no positive finite number, or None."""
    try:
        value, exact = float(text), Decimal(text)
    except (ValueError, InvalidOperation):
        return "--max-budget-usd is not a number: %r" % text
    if not (math.isfinite(value) and exact.is_finite() and value > 0):
        return "--max-budget-usd must be above 0"
    return None


def workdir_problem(workdir: str, tickets: Sequence[Ticket]) -> Optional[str]:
    """Return why --workdir is not usable, or None; compare.py refuses a workdir inside --repo."""
    path = Path(os.path.abspath(workdir))
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        return "--workdir must not exist or must be an empty directory"
    real = Path(os.path.realpath(workdir))
    for ticket in tickets:
        root = Path(os.path.realpath(ticket.repo)) if ticket.repo else None
        if root and root in real.parents:
            return "--workdir must not be inside the repository of ticket %s" % ticket.name
    return None


def refusal(args: argparse.Namespace) -> Optional[str]:
    """Return why the flags are refused before anything is spent, or None."""
    problem = cap_problem(args.max_budget_usd)
    if problem:
        return problem
    values = [("--model", args.model), ("--permission-mode", args.permission_mode)]
    for name, value in values + [("--allow", rule) for rule in args.allow]:
        if value is not None and (not value or value.startswith("-")):
            return "%s must not be empty or start with '-': %r" % (name, value)
    if args.permission_mode is not None and args.permission_mode not in PERMISSION_MODES:
        return "--permission-mode must be one of %s: %r" % (
            ", ".join(PERMISSION_MODES), args.permission_mode)
    return None


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Replay the fixed tickets through compare.py and summarise the results."
    )
    parser.add_argument("--max-budget-usd", help="cap for each arm of each ticket")
    parser.add_argument("--tickets", default=str(DEFAULT_TICKETS), help="the tickets directory")
    parser.add_argument("--ticket", action="append", default=[], help="run only this ticket")
    parser.add_argument("--model", help="main model of both arms (compare.py's default if absent)")
    parser.add_argument("--arm", choices=ARMS + ("both",), help="run one arm only")
    parser.add_argument("--permission-mode", help="permission mode of the agents "
                        "(compare.py's default if absent)")
    parser.add_argument("--allow", action="append", default=[],
                        help="permission rule for the agents, repeatable (none if absent)")
    parser.add_argument("--workdir", help="where sources, runs and the summary go (default: temp)")
    parser.add_argument("--selftest", action="store_true", help="run the built-in cases")
    args = parser.parse_args(argv)
    if not args.selftest and args.max_budget_usd is None:
        parser.error("--max-budget-usd is required")
    return args


def arm_count(args: argparse.Namespace) -> int:
    """Return how many arms each ticket runs."""
    return 2 if args.arm in (None, "both") else 1


def worst_case(ticket_count: int, arms: int, cap_text: str) -> str:
    """Return the line naming the most this run can spend."""
    cap = Decimal(cap_text)
    return "evalset: worst case $%s = %d ticket(s) x %d arm(s) x $%s cap" % (
        format(cap * ticket_count * arms, "f"), ticket_count, arms, format(cap, "f"))


def permission_line(args: argparse.Namespace) -> str:
    """Return the line naming the permission mode and allow rules the agents get."""
    mode = escape(args.permission_mode) if args.permission_mode else "compare.py's default mode"
    rules = escape(", ".join(args.allow)) if args.allow else "none"
    return "evalset: permission mode: %s; allow rules typed: %s; %s" % (mode, rules, SETTINGS_NOTE)


def prepare_source(ticket: Ticket, workdir: Path) -> str:
    """Return the repository compare.py clones; a files-based ticket gets a fresh one."""
    if ticket.repo is not None:
        return ticket.repo
    source = workdir / ticket.name / SOURCE_DIR
    shutil.copytree(ticket.directory / REPO_DIR, source)
    steps = (("init", "-q", "--template="), ("add", "-f", "-A"),
             ("commit", "-q", "--no-verify", "-m", COMMIT_MESSAGE))
    for step in steps:
        code, err = git(source, *step)
        if code != 0:
            raise RunError("git %s failed in %s: %s" % (step[0], source, err.strip()))
    return str(source)


def build_compare_argv(
    command: Sequence[str], ticket: Ticket, repo: str, args: argparse.Namespace, run_dir: Path,
) -> List[str]:
    """Build the compare.py command line; the optional flags only when given."""
    argv = list(command) + [
        "--repo", repo, "--prompt-file", str(ticket.prompt_file), "--check", ticket.check,
        "--max-budget-usd", args.max_budget_usd, "--workdir", str(run_dir),
    ]
    for flag, value in (("--model", args.model), ("--arm", args.arm), ("--branch", ticket.branch)):
        if value is not None:
            argv += [flag, value]
    if args.permission_mode is not None:
        argv += ["--permission-mode", args.permission_mode]
    for rule in args.allow:
        argv += ["--allow", rule]
    return argv


def read_result(run_dir: Path) -> List[Dict[str, object]]:
    """Return the arm records of the run's result.json; raise RunError when it is unusable."""
    path = run_dir / RESULT_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RunError("cannot read %s: %s" % (path, error))
    arms = data.get("arms") if isinstance(data, dict) else None
    if not isinstance(arms, list) or not arms or not all(
            isinstance(record, dict) and record.get("arm") in ARMS for record in arms):
        raise RunError("%s has no usable \"arms\" list" % path)
    return arms


def is_number(value: object) -> bool:
    """True for a finite int or float that is not a bool."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return isinstance(value, int) or math.isfinite(value)


def make_row(name: str, record: Dict[str, object]) -> Dict[str, object]:
    """Take the figures of one arm record as a summary row; a missing figure stays None."""
    row: Dict[str, object] = {"ticket": name, "arm": record["arm"]}
    for key in ("check", "base_check"):
        row[key] = str(record.get(key, UNKNOWN))
    for key in ("cost", "tokens", "workers", "seconds", "denials"):
        value = record.get(key)
        row[key] = value if is_number(value) else None
    row["failed"] = record.get("failed") is True
    row["is_error"] = record.get("is_error") is True
    subtype = record.get("subtype")
    row["subtype"] = subtype if isinstance(subtype, str) else ""
    row["tests_nothing"] = row["base_check"] == "pass"
    return row


def run_ticket(
    ticket: Ticket, args: argparse.Namespace, workdir: Path, compare_command: Sequence[str],
) -> TicketRun:
    """Prepare the source, run compare.py on it and read its result; never raises."""
    run_dir = workdir / ticket.name / RUN_DIR
    problems: List[str] = []
    rows: List[Dict[str, object]] = []
    try:
        repo = prepare_source(ticket, workdir)
        argv = build_compare_argv(compare_command, ticket, repo, args, run_dir)
        print("evalset: %s: running compare.py" % ticket.name, file=sys.stderr, flush=True)
        code = subprocess.run(argv, stdin=subprocess.DEVNULL).returncode
        if code != EXIT_OK:
            problems.append("compare.py exited %d" % code)
        try:
            rows = [make_row(ticket.name, record) for record in read_result(run_dir)]
        except RunError as failure:
            problems.append(str(failure))
    except (RunError, OSError) as failure:
        problems.append(str(failure))
    error = "; ".join(problems)
    if error:
        print("evalset: %s: %s" % (ticket.name, error), file=sys.stderr)
    return TicketRun(ticket.name, rows, error)


def cell(value: object, template: str) -> str:
    """Format a number with the template; anything else is shown as '?'."""
    return template % value if is_number(value) else UNKNOWN


def escape(text: str) -> str:
    """Return text with every unprintable character written as its escape sequence."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def table_cells(runs: Sequence[TicketRun]) -> Iterator[List[str]]:
    """Yield the table cells, one list per ticket and arm."""
    for run in runs:
        if not run.rows:
            yield [run.name, NOT_RUN] + [UNKNOWN] * 6 + ["no result"]
        for row in run.rows:
            notes = [BASE_PASSED] if row["tests_nothing"] else []
            notes += [ARM_FAILED] if row["failed"] else []
            if row["denials"]:
                notes.append(ARM_DENIED % row["denials"])
            if row["is_error"]:
                notes.append("%s%s" % (ARM_ERROR, " (subtype %s)" % row["subtype"]
                                       if row["subtype"] else ""))
            yield [escape(text) for text in (
                str(row["ticket"]), str(row["arm"]), str(row["check"]), str(row["base_check"]),
                cell(row["cost"], "$%.4f"), cell(row["tokens"], "%d"),
                cell(row["workers"], "%d"), cell(row["seconds"], "%.0fs"), "; ".join(notes))]


def render_table(runs: Sequence[TicketRun]) -> str:
    """Return the table, one row per ticket and arm."""
    rows = [list(COLUMNS)] + list(table_cells(runs))
    widths = [max(len(row[i]) for row in rows) for i in range(len(COLUMNS))]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in rows)


def arm_totals(runs: Sequence[TicketRun]) -> Dict[str, Dict[str, object]]:
    """Return per arm: tickets run, checks passed, arms ended in error, cost, runs without cost."""
    totals: Dict[str, Dict[str, object]] = {}
    for arm in ARMS:
        rows = [row for run in runs for row in run.rows if row["arm"] == arm]
        if rows:
            costs = [row["cost"] for row in rows if row["cost"] is not None]
            totals[arm] = {
                "tickets_run": len(rows),
                "checks_passed": sum(row["check"] == "pass" for row in rows),
                "ended_in_error": sum(bool(row["is_error"]) for row in rows),
                "cost": sum(costs), "without_cost": len(rows) - len(costs),
            }
    return totals


def arm_lines(totals: Dict[str, Dict[str, object]]) -> List[str]:
    """Return one plain-words line per arm."""
    return [
        "%s: %d of %d checks passed, %d ended in error, total cost $%.4f%s" % (
            arm, t["checks_passed"], t["tickets_run"], t["ended_in_error"], t["cost"],
            " (%d run(s) gave no cost)" % t["without_cost"] if t["without_cost"] else "")
        for arm, t in totals.items()
    ]


def write_summary(workdir: Path, data: Dict[str, object]) -> bool:
    """Write summary.json, refusing an existing path; return False and say why on failure."""
    try:
        with open(workdir / SUMMARY_FILE, "x", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2) + "\n")
    except OSError as error:
        print("evalset: cannot write %s: %s" % (SUMMARY_FILE, error), file=sys.stderr)
        return False
    return True


def run_all(
    args: argparse.Namespace, tickets: Sequence[Ticket], workdir: Path,
    compare_command: Sequence[str],
) -> int:
    """Run every ticket, print the summary, write summary.json; compare_command is required."""
    print(worst_case(len(tickets), arm_count(args), args.max_budget_usd), flush=True)
    print(permission_line(args), file=sys.stderr, flush=True)
    runs = [run_ticket(ticket, args, workdir, compare_command) for ticket in tickets]
    totals = arm_totals(runs)
    errors = ["%s: %s" % (run.name, run.error) for run in runs if run.error]
    print(render_table(runs))
    print("\n".join(arm_lines(totals) + ["failed: " + error for error in errors]))
    print("Sources, runs and raw results are kept in %s." % workdir)
    written = write_summary(workdir, {
        "max_budget_usd": args.max_budget_usd, "model": args.model, "arm": args.arm,
        "permission_mode": args.permission_mode, "allow": args.allow,
        "tickets": [run.name for run in runs], "rows": [row for run in runs for row in run.rows],
        "arms": totals, "errors": errors,
    })
    return EXIT_FAILED if errors or not written else EXIT_OK


def main(argv: List[str]) -> int:
    """Run the tickets, or the selftest."""
    args = parse_args(argv[1:])
    if args.selftest:
        return selftest()
    try:
        problem = refusal(args)
        tickets = [] if problem else select_tickets(args.tickets, args.ticket)
        problem = problem or (workdir_problem(args.workdir, tickets) if args.workdir else None)
    except TicketError as error:
        problem = str(error)
    if problem:
        print("evalset: " + problem, file=sys.stderr)
        return EXIT_REFUSED
    if args.workdir:
        workdir = Path(os.path.abspath(args.workdir))
        workdir.mkdir(parents=True, exist_ok=True)
    else:
        workdir = Path(tempfile.mkdtemp(prefix="bossa-evalset-"))
    return run_all(args, tickets, workdir, [sys.executable, str(COMPARE_SCRIPT)])


# The stub stands in for compare.py: it runs compare.py's own parser and refusal on the argv it
# gets (no claude is ever started), then plays back a canned result.json and exit code.
STUB = """
import importlib.util, json, os, shutil, sys
from pathlib import Path
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location("bossa_compare", os.environ["STUB_COMPARE"])
compare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compare)
args = compare.parse_args(sys.argv[1:])
problem = compare.refusal(args, "claude")
canned = Path(os.environ["STUB_CANNED"]) / Path(args.workdir).parent.name
Path(str(canned) + ".argv").write_text(json.dumps(sys.argv[1:]))
if problem:
    print("stub: compare.py would refuse: " + problem, file=sys.stderr)
    sys.exit(2)
Path(args.workdir).mkdir(parents=True)
if Path(str(canned) + ".json").exists():
    shutil.copy(str(canned) + ".json", str(Path(args.workdir) / "result.json"))
rc = Path(str(canned) + ".rc")
sys.exit(int(rc.read_text()) if rc.exists() else 0)
"""
Checker = Callable[[str, object, object], None]


def load_compare() -> object:
    """Import compare.py by path without writing bytecode; importing it has no side effect."""
    import importlib.util
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("bossa_compare", str(COMPARE_SCRIPT))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _files_ticket(tickets: Path, name: str) -> Path:
    """Write a tiny files-based ticket whose check wants VALUE == 3."""
    ticket = tickets / name
    _write(ticket / PROMPT_FILE, "Make VALUE three.\n")
    _write(ticket / REPO_DIR / "mod.py", "VALUE = 1\n")
    _write(ticket / NAIVE_DIR / "mod.py", "VALUE = 2\n")
    _write(ticket / SOLUTION_DIR / "mod.py", "VALUE = 3\n")
    _write(ticket / CHECK_FILE, "import os, sys\nsys.path.insert(0, os.getcwd())\nimport mod\n"
           "if mod.VALUE != 3:\n    print('FAIL: VALUE is %d' % mod.VALUE, file=sys.stderr)\n"
           "    sys.exit(1)\n")
    return ticket


def _make_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    _write(path / "README.md", "readme\n")
    for step in (("init", "-q"), ("add", "-A"), ("commit", "-qm", "init")):
        git(path, *step)
    return path


def _layer_exit(ticket: Ticket, layer: str, scratch: Path) -> Tuple[int, bool]:
    """Lay <layer> over repo/ and run the ticket's own check; return (exit, has a FAIL: line)."""
    target = scratch / (layer or "base")
    shutil.copytree(ticket.directory / REPO_DIR, target)
    if layer:
        shutil.copytree(ticket.directory / layer, target, dirs_exist_ok=True)
    done = subprocess.run(split_check(ticket.check), cwd=str(target), stdin=subprocess.DEVNULL,
                          capture_output=True)
    text = (done.stdout + done.stderr).decode("utf-8", errors="replace")
    return done.returncode, any(line.startswith(FAIL_PREFIX) for line in text.splitlines())


def _ticket_checks(root: Path, check: Checker) -> None:
    tickets = root / "tickets"
    _files_ticket(tickets, "beta")
    _files_ticket(tickets, "alpha")
    repo = _make_repo(root / "private-repo")
    _write(tickets / "gamma" / PROMPT_FILE, "Do it.\n")
    _write(tickets / "gamma" / TICKET_FILE, json.dumps(
        {"repo": str(repo), "branch": "main", "check": "python -m pytest -q"}))
    _write(tickets / ".hidden" / "x", "x")
    _write(tickets / "notes.txt", "not a ticket")
    names = lambda items: [ticket.name for ticket in items]  # noqa: E731
    found = select_tickets(str(tickets), [])
    check("discovery is sorted and skips files and hidden dirs", names(found),
          ["alpha", "beta", "gamma"])
    check("--ticket selects, in the given order",
          names(select_tickets(str(tickets), ["gamma", "alpha"])), ["gamma", "alpha"])
    gamma = found[2]
    check("repository-based ticket fields", (gamma.repo, gamma.branch, gamma.check),
          (str(repo), "main", "python -m pytest -q"))
    check("files-based ticket has no repo", (found[0].repo, found[0].branch), (None, None))
    check("files-based check is python -B <script>", split_check(found[0].check),
          [sys.executable, "-B", str(tickets / "alpha" / CHECK_FILE)])
    scratch = root / "layers"
    check("fixture check: fails on repo/, FAIL: on naive, passes on solution",
          [_layer_exit(found[0], layer, scratch) for layer in ("", NAIVE_DIR, SOLUTION_DIR)],
          [(1, True), (1, True), (0, False)])

    for name in ("", ".", "..", "a/b", "../x", "a\\b", "/abs", "a\nb", "a\x1b[2Jb", "a\u2028b"):
        check("safe_name refuses %r" % name, safe_name(name), False)
    check("safe_name accepts split-bill", safe_name("split-bill"), True)
    for name in ("nope", "../tickets", "a/b", "..", ".", "a\nb"):
        try:
            select_tickets(str(tickets), [name])
            message = ""
        except TicketError as error:
            message = str(error)
        check("--ticket %r is refused" % name, ("unknown" in message or "unsafe" in message), True)
    try:
        select_tickets(str(tickets), ["alpha", "alpha"])
        message = ""
    except TicketError as error:
        message = str(error)
    check("--ticket given twice is refused", "twice" in message, True)
    for label, path, want in (("missing", root / "absent", "not a directory"),
                              ("empty", _write(root / "empty" / ".keep").parent, "no tickets")):
        try:
            select_tickets(str(path), [])
            message = ""
        except TicketError as error:
            message = str(error)
        check("tickets dir %s is refused" % label, want in message, True)
    _invalid_ticket_checks(root, repo, check)
    _shipped_ticket_checks(root, check)


def _invalid(root: Path, label: str, build: Callable[[Path], None], want: str, check: Checker,
             ) -> None:
    tickets = root / "bad" / label.replace(" ", "-")
    build(tickets / "bad")
    try:
        select_tickets(str(tickets), [])
        message = ""
    except TicketError as error:
        message = str(error)
    check("invalid ticket: " + label, want in message, True)


def _invalid_ticket_checks(root: Path, repo: Path, check: Checker) -> None:
    def files(ticket: Path) -> None:
        _files_ticket(ticket.parent, ticket.name)

    def drop(part: str) -> Callable[[Path], None]:
        def build(ticket: Path) -> None:
            files(ticket)
            target = ticket / part
            shutil.rmtree(str(target)) if target.is_dir() else target.unlink()
        return build

    def blank_prompt(ticket: Path) -> None:
        files(ticket)
        _write(ticket / PROMPT_FILE, " \n")

    def json_ticket(text: str, mixed: bool = False) -> Callable[[Path], None]:
        def build(ticket: Path) -> None:
            _write(ticket / PROMPT_FILE, "Do it.\n")
            _write(ticket / TICKET_FILE, text)
            if mixed:
                _write(ticket / CHECK_FILE, "")
        return build

    def good(**changes: object) -> str:
        return json.dumps(dict({"repo": str(repo), "check": "true"}, **changes))

    plain = root / "plain-dir"
    plain.mkdir()
    cases = [
        ("neither layout", lambda t: _write(t / PROMPT_FILE, "Do it.\n"), "neither"),
        ("no prompt", drop(PROMPT_FILE), "prompt.md"),
        ("blank prompt", blank_prompt, "prompt.md"),
        ("missing check.py", drop(CHECK_FILE), "missing: check.py"),
        ("missing naive", drop(NAIVE_DIR), "missing: naive"),
        ("mixed layouts", json_ticket(good(), mixed=True), "pick one layout"),
        ("bad json", json_ticket("{"), "cannot read"),
        ("json is a list", json_ticket("[]"), "only repo, branch, check"),
        ("unknown key", json_ticket(good(brnach="x")), "only repo, branch, check"),
        ("relative repo", json_ticket(good(repo="rel/path")), "absolute path"),
        ("repo is no directory", json_ticket(good(repo=str(root / "absent"))), "absolute path"),
        ("repo is no git repo", json_ticket(good(repo=str(plain))), "not a git repository"),
        ("empty check", json_ticket(good(check="")), "\"check\" must"),
        ("unparsable check", json_ticket(good(check="'")), "\"check\" must"),
        ("check missing", json_ticket(json.dumps({"repo": str(repo)})), "\"check\" must"),
        ("dash branch", json_ticket(good(branch="-x")), "\"branch\" must"),
        ("empty branch", json_ticket(good(branch="")), "\"branch\" must"),
        ("backslash directory", lambda t: _write(t.parent / "a\\b" / "x", ""), "unsafe"),
        ("control character in directory name", lambda t: _write(t.parent / "a\nb" / "x", ""),
         "unsafe"),
        (".git directory at depth", lambda t: _write(
            _files_ticket(t.parent, t.name) / REPO_DIR / "sub" / GIT_ENTRY / "HEAD", "x"),
         GIT_ENTRY + " entry"),
        (".GIT directory", lambda t: _write(
            _files_ticket(t.parent, t.name) / REPO_DIR / ".GIT" / "HEAD", "x"),
         GIT_ENTRY + " entry"),
        (".git file", lambda t: _write(
            _files_ticket(t.parent, t.name) / REPO_DIR / GIT_ENTRY, "gitdir: /elsewhere"),
         GIT_ENTRY + " entry"),
        (".Claude directory at depth", lambda t: _write(
            _files_ticket(t.parent, t.name) / REPO_DIR / "sub" / ".Claude" / "settings.json", "{}"),
         CLAUDE_ENTRY + " entry"),
    ]
    probe = root / "symlink-probe"
    try:
        os.symlink(str(plain), str(probe), target_is_directory=True)
        cases += [
            ("symlinked file", lambda t: os.symlink(
                str(plain), str(_files_ticket(t.parent, t.name) / REPO_DIR / "link")), "symlink"),
            ("symlinked directory", lambda t: os.symlink(
                str(plain), str(_files_ticket(t.parent, t.name) / NAIVE_DIR / "dir"),
                target_is_directory=True), "symlink"),
            ("symlinked ticket directory", lambda t: (t.parent.mkdir(parents=True), os.symlink(
                str(_files_ticket(root / "linked-target", "real")), str(t),
                target_is_directory=True)), "ticket directory is a symlink"),
            ("symlinked repo/", lambda t: (_files_ticket(t.parent, t.name), shutil.rmtree(
                str(t / REPO_DIR)), os.symlink(str(plain), str(t / REPO_DIR),
                                               target_is_directory=True)), "symlink"),
        ]
    except (OSError, NotImplementedError):
        pass
    for label, build, want in cases:
        _invalid(root, label, build, want, check)


def _shipped_ticket_checks(root: Path, check: Checker) -> None:
    found = select_tickets(str(DEFAULT_TICKETS), [])
    check("at least one ticket is shipped", len(found) > 0, True)
    for ticket in found:
        if ticket.repo is not None:
            continue
        scratch = root / "shipped" / ticket.name
        check("%s: check fails on repo/" % ticket.name, _layer_exit(ticket, "", scratch)[0] != 0,
              True)
        check("%s: check fails with a FAIL: line on the naive layer" % ticket.name,
              _layer_exit(ticket, NAIVE_DIR, scratch), (1, True))
        check("%s: check passes on the solution" % ticket.name,
              _layer_exit(ticket, SOLUTION_DIR, scratch)[0], 0)


def _args(*extra: str) -> argparse.Namespace:
    return parse_args(["--max-budget-usd", "0.50"] + list(extra))


def _refusal_checks(root: Path, check: Checker) -> None:
    for label, flags, want in (
        ("cap 0", ["--max-budget-usd", "0"], "above 0"),
        ("negative cap", ["--max-budget-usd", "-1"], "above 0"),
        ("nan cap", ["--max-budget-usd", "nan"], "above 0"),
        ("inf cap", ["--max-budget-usd", "inf"], "above 0"),
        ("overflowing cap", ["--max-budget-usd", "1e999"], "above 0"),
        ("text cap", ["--max-budget-usd", "lots"], "not a number"),
        ("dash model", ["--model=-x"], "--model"),
        ("empty model", ["--model="], "--model"),
        ("unknown mode", ["--permission-mode", "bypassPermissions"], "--permission-mode"),
        ("empty mode", ["--permission-mode="], "--permission-mode"),
        ("dash mode", ["--permission-mode=-x"], "--permission-mode"),
        ("empty allow", ["--allow="], "--allow"),
        ("dash allow", ["--allow=-x"], "--allow"),
        ("dash allow after a good one", ["--allow", "Bash(ls)", "--allow=-x"], "--allow"),
    ):
        args = parse_args(["--max-budget-usd", "1"] + flags)
        check("refuses " + label, want in (refusal(args) or ""), True)
    check("accepts a plain cap and model", refusal(_args("--model", "haiku")), None)
    check("accepts every compare.py mode and an allow rule", [refusal(_args(
        "--permission-mode", mode, "--allow", "Bash(pytest:*)")) for mode in PERMISSION_MODES],
        [None] * len(PERMISSION_MODES))
    check("accepts an exponent cap", refusal(parse_args(["--max-budget-usd", "1e-1"])), None)

    for label, argv in (("no cap", []), ("bad arm", ["--max-budget-usd", "1", "--arm", "x"])):
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                parse_args(argv)
                code = None
            except SystemExit as stop:
                code = stop.code
        check("parse exits 2 for " + label, code, EXIT_REFUSED)
    check("selftest needs no cap", parse_args(["--selftest"]).selftest, True)

    full, empty = root / "full", root / "empty-wd"
    _write(full / "x", "x")
    empty.mkdir()
    repo = _make_repo(root / "wd-repo")
    tickets = root / "wd-tickets"
    _write(tickets / "t" / PROMPT_FILE, "Do it.\n")
    _write(tickets / "t" / TICKET_FILE, json.dumps({"repo": str(repo), "check": "true"}))
    loaded = select_tickets(str(tickets), [])
    check("workdir with files is refused", "empty directory" in (
        workdir_problem(str(full), loaded) or ""), True)
    check("workdir that is a file is refused", "empty directory" in (
        workdir_problem(str(full / "x"), loaded) or ""), True)
    check("workdir inside a ticket repo is refused", "inside the repository" in (
        workdir_problem(str(repo / "in"), loaded) or ""), True)
    check("workdir that is a ticket repo is refused as not empty", "empty directory" in (
        workdir_problem(str(repo), loaded) or ""), True)
    check("empty workdir is accepted", workdir_problem(str(empty), loaded), None)
    check("new workdir is accepted", workdir_problem(str(root / "new-wd"), loaded), None)

    belt = root / "belt"
    belt.mkdir()
    for label, flags, want in (
        ("bad cap", ["--max-budget-usd", "0"], "above 0"),
        ("unknown ticket", ["--ticket", "nope"], "unknown ticket"),
        ("unsafe ticket", ["--ticket", "../x"], "unsafe ticket name"),
        ("no tickets", [], "no tickets"),
        ("bad mode", ["--permission-mode", "plan"], "--permission-mode"),
        ("empty allow rule", ["--allow", ""], "--allow"),
        ("flag as allow rule", ["--allow=--x"], "--allow"),
        ("missing tickets dir", ["--tickets", str(root / "absent")], "not a directory"),
    ):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = main(["evalset.py", "--max-budget-usd", "1", "--tickets", str(belt)] + flags)
        check("main exits 2: " + label, (code, want in err.getvalue()), (EXIT_REFUSED, True))
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        code = main(["evalset.py", "--max-budget-usd", "1", "--tickets", str(tickets),
                     "--workdir", str(full)])
    check("main exits 2: busy workdir", (code, "empty directory" in err.getvalue()),
          (EXIT_REFUSED, True))


def _argv_checks(root: Path, check: Checker) -> None:
    tickets = root / "argv-tickets"
    _files_ticket(tickets, "alpha")
    repo = _make_repo(root / "argv-repo")
    _write(tickets / "gamma" / PROMPT_FILE, "Do it.\n")
    _write(tickets / "gamma" / TICKET_FILE, json.dumps(
        {"repo": str(repo), "branch": "main", "check": "true"}))
    alpha, gamma = select_tickets(str(tickets), [])[0], select_tickets(str(tickets), [])[1]
    command, run_dir = ["python", "compare.py"], root / "wd" / "alpha" / RUN_DIR
    plain = build_compare_argv(command, alpha, "/src", _args(), run_dir)
    check("argv without model and arm", plain, command + [
        "--repo", "/src", "--prompt-file", str(tickets / "alpha" / PROMPT_FILE),
        "--check", alpha.check, "--max-budget-usd", "0.50", "--workdir", str(run_dir)])
    full = build_compare_argv(command, alpha, "/src", _args("--model", "haiku", "--arm", "bossa"),
                              run_dir)
    check("argv carries model and arm when given", full[len(plain):], [
        "--model", "haiku", "--arm", "bossa"])
    check("neither permission flag given, argv has neither",
          ("--permission-mode" in plain, "--allow" in plain), (False, False))
    both = build_compare_argv(command, alpha, "/src", _args(
        "--allow", "Read", "--permission-mode", "dontAsk", "--allow", "Bash(pytest:*)"), run_dir)
    check("argv carries mode and allow rules in the order typed", both[len(plain):], [
        "--permission-mode", "dontAsk", "--allow", "Read", "--allow", "Bash(pytest:*)"])
    check("argv carries the branch of a repository ticket", build_compare_argv(
        command, gamma, str(repo), _args(), run_dir)[-2:], ["--branch", "main"])
    check("cap text goes through unchanged", build_compare_argv(
        command, alpha, "/src", parse_args(["--max-budget-usd", "1e-1"]), run_dir)[
        build_compare_argv(command, alpha, "/src", _args(), run_dir).index("--max-budget-usd") + 1],
        "1e-1")
    for odd in (Path("/tmp/a b/c\\d'e\"f/check.py"), Path("C:\\Users\\a b\\check.py")):
        check("check string round-trips %s" % odd,
              split_check(check_string(odd)), [sys.executable, "-B", str(odd)])
    compare = load_compare()
    source = prepare_source(alpha, root / "wd-argv")
    for label, ticket, repo_text in (
            ("files-based", alpha, source), ("repository", gamma, str(repo))):
        built = build_compare_argv(command, ticket, repo_text, _args("--model", "haiku"),
                                   root / "wd-argv" / ticket.name / RUN_DIR)
        parsed = compare.parse_args(built[len(command):])
        check("compare.py parses and accepts the %s argv" % label,
              (compare.refusal(parsed, "claude"), compare.split_check(parsed.check),
               parsed.max_budget_usd, parsed.model),
              (None, split_check(ticket.check), 0.5, "haiku"))
    both = build_compare_argv(command, alpha, source, _args(
        "--allow", "Read", "--permission-mode", "dontAsk", "--allow", "Bash(pytest:*)"),
        root / "wd-argv" / "alpha" / RUN_DIR)
    parsed = compare.parse_args(both[len(command):])
    check("compare.py parses and accepts the permission flags", (
        compare.refusal(parsed, "claude"), parsed.permission_mode, parsed.allow),
        (None, "dontAsk", ["Read", "Bash(pytest:*)"]))
    check("accepted modes equal compare.py's", PERMISSION_MODES, compare.PERMISSION_MODES)
    check("permission line with neither flag", permission_line(_args()),
          "evalset: permission mode: compare.py's default mode; allow rules typed: none; "
          + SETTINGS_NOTE)
    check("permission line with both", permission_line(_args(
        "--permission-mode", "auto", "--allow", "Read", "--allow", "Bash(ls)")),
        "evalset: permission mode: auto; allow rules typed: Read, Bash(ls); " + SETTINGS_NOTE)
    check("permission line escapes typed values", permission_line(_args(
        "--allow", "Read\x1b[31m\nforged")), "evalset: permission mode: compare.py's default "
        "mode; allow rules typed: Read\\x1b[31m\\nforged; " + SETTINGS_NOTE)
    check("worst case line", worst_case(3, 2, "0.50"),
          "evalset: worst case $3.00 = 3 ticket(s) x 2 arm(s) x $0.50 cap")
    check("worst case with exponent cap", worst_case(2, 1, "1e-1"), "evalset: worst case $0.2 = "
          "2 ticket(s) x 1 arm(s) x $0.1 cap")
    check("one arm", (arm_count(_args("--arm", "single")), arm_count(_args("--arm", "both")),
                      arm_count(_args())), (1, 2, 2))


def _source_checks(root: Path, check: Checker) -> None:
    from unittest import mock
    tickets = root / "src-tickets"
    ticket = _files_ticket(tickets, "alpha")
    _write(ticket / REPO_DIR / ".gitignore", "*.log\n")
    _write(ticket / REPO_DIR / "run.log", "kept\n")
    loaded = select_tickets(str(tickets), [])[0]
    decoy = root / "decoy-git"
    poisoned = {"GIT_DIR": str(decoy), "GIT_WORK_TREE": str(decoy), "GIT_INDEX_FILE": str(decoy)}
    with mock.patch.dict(os.environ, poisoned):
        source = Path(prepare_source(loaded, root / "wd-src"))
    with mock.patch.dict(os.environ, poisoned):
        code, _ = git(source, "status", "--short")
    done = subprocess.run(["git", "ls-files"], cwd=str(source), capture_output=True, text=True)
    status = subprocess.run(["git", "status", "--short"], cwd=str(source), capture_output=True,
                            text=True)
    count = subprocess.run(["git", "rev-list", "--count", "HEAD"], cwd=str(source),
                           capture_output=True, text=True)
    check("source is its own repository despite GIT_* variables",
          ((source / ".git").is_dir(), decoy.exists()), (True, False))
    check("source tracks every file, ignored ones too",
          sorted(done.stdout.split()), [".gitignore", "mod.py", "run.log"])
    check("source is one clean commit", (count.stdout.strip(), status.stdout, code), ("1", "", 0))
    check("repository ticket source is the repository itself", prepare_source(
        Ticket("g", tickets, "/some/repo", None, "true"), root), "/some/repo")
    empty = tickets / "empty"
    _write(empty / PROMPT_FILE, "x\n")
    (empty / REPO_DIR).mkdir()
    _write(empty / CHECK_FILE, "")
    (empty / NAIVE_DIR).mkdir()
    (empty / SOLUTION_DIR).mkdir()
    try:
        prepare_source(select_tickets(str(tickets), ["empty"])[0], root / "wd-src")
        message = ""
    except RunError as error:
        message = str(error)
    check("an empty repo/ fails to commit", "git commit failed" in message, True)


def _record(arm: str, **changes: object) -> Dict[str, object]:
    base = {"arm": arm, "check": "pass", "base_check": "fail(1)", "cost": 0.5, "tokens": 100,
            "workers": 0, "seconds": 12.4, "denials": 0, "failed": False}
    return dict(base, **changes)


def _canned(*records: Dict[str, object]) -> str:
    return json.dumps({"arms": list(records)})


def _scenario(
    root: Path, name: str, tickets: Sequence[Ticket], canned: Dict[str, object], *flags: str,
    plant: str = "",
) -> Tuple[int, str, str, Path]:
    """Run run_all against the stub; canned maps ticket name to (result text or None, exit)."""
    from unittest import mock
    store, workdir = root / ("canned-" + name), root / ("wd-" + name)
    store.mkdir()
    for ticket_name, (text, code) in canned.items():
        if text is not None:
            _write(store / (ticket_name + ".json"), text)
        _write(store / (ticket_name + ".rc"), str(code))
    environment = {"STUB_COMPARE": str(COMPARE_SCRIPT), "STUB_CANNED": str(store)}
    out, err = io.StringIO(), io.StringIO()
    workdir.mkdir()
    if plant:
        _write(workdir / plant, "planted")
    with mock.patch.dict(os.environ, environment), contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err):
        code = run_all(_args(*flags), tickets, workdir, [sys.executable, str(root / "stub.py")])
    return code, out.getvalue(), err.getvalue(), workdir


def _run_checks(root: Path, check: Checker) -> None:
    tickets = root / "run-tickets"
    _files_ticket(tickets, "alpha")
    _files_ticket(tickets, "beta")
    repo = _make_repo(root / "run-repo")
    _write(tickets / "gamma" / PROMPT_FILE, "Do it.\n")
    _write(tickets / "gamma" / TICKET_FILE, json.dumps(
        {"repo": str(repo), "branch": "main", "check": "true"}))
    all_tickets = select_tickets(str(tickets), [])
    git(repo, "branch", "-M", "main")
    ok = {
        "alpha": (_canned(_record("single"),
                          _record("bossa", cost=0.25, workers=2, seconds=30)), 0),
        "beta": (_canned(_record("single", check="fail(1)", base_check="pass", cost=None),
                         _record("bossa", cost=0.75, tokens=None)), 0),
        "gamma": (_canned(_record("single", cost=1.0), _record("bossa", cost=1.5)), 0),
    }
    code, out, err, workdir = _scenario(root, "ok", all_tickets, ok)
    check("all runs ok exits 0", (code, "failed" in out + err), (EXIT_OK, False))
    lines = out.splitlines()
    check("worst case is printed first", lines[0],
          "evalset: worst case $3.00 = 3 ticket(s) x 2 arm(s) x $0.50 cap")
    check("table has a header and a row per ticket and arm", (
        lines[1].split()[:4], len([line for line in lines if line.split()[:1] in (
            ["alpha"], ["beta"], ["gamma"])])), (["TICKET", "ARM", "CHECK", "BASE"], 6))
    beta_single = [line for line in lines if line.startswith("beta") and "single" in line][0]
    check("a missing cost shows as ?", beta_single.split()[4], UNKNOWN)
    check("base check passed is marked", beta_single.endswith(BASE_PASSED), True)
    check("other rows are not marked", sum(BASE_PASSED in line for line in lines), 1)
    check("per arm pass count and cost", [line for line in lines if line.startswith(
        ("single:", "bossa:"))], [
        "single: 2 of 3 checks passed, 0 ended in error, total cost $1.5000 "
        "(1 run(s) gave no cost)",
        "bossa: 3 of 3 checks passed, 0 ended in error, total cost $2.5000"])
    summary = json.loads((workdir / SUMMARY_FILE).read_text(encoding="utf-8"))
    check("summary.json rows and tickets", (summary["tickets"], len(summary["rows"]),
                                            summary["errors"]), (["alpha", "beta", "gamma"], 6, []))
    check("summary.json totals", summary["arms"]["bossa"], {
        "tickets_run": 3, "checks_passed": 3, "ended_in_error": 0, "cost": 2.5,
        "without_cost": 0})
    check("summary.json marks a test of nothing", [
        (row["ticket"], row["arm"]) for row in summary["rows"] if row["tests_nothing"]],
        [("beta", "single")])
    check("summary.json keeps a missing figure as null", [
        row["cost"] for row in summary["rows"] if row["ticket"] == "beta"][0], None)
    alpha_argv = json.loads((root / "canned-ok" / "alpha.argv").read_text(encoding="utf-8"))
    check("compare.py got the source and run dirs", (
        alpha_argv[alpha_argv.index("--repo") + 1], alpha_argv[alpha_argv.index("--workdir") + 1]),
        (str(workdir / "alpha" / SOURCE_DIR), str(workdir / "alpha" / RUN_DIR)))
    gamma_argv = json.loads((root / "canned-ok" / "gamma.argv").read_text(encoding="utf-8"))
    check("compare.py got the private repo and its branch", (
        gamma_argv[gamma_argv.index("--repo") + 1], gamma_argv[gamma_argv.index("--branch") + 1]),
        (str(repo), "main"))
    check("the stub accepted every argv with compare.py's own parser and refusal",
          all((root / "canned-ok" / (n + ".argv")).exists() for n in ("alpha", "beta", "gamma")),
          True)

    one = {"alpha": (_canned(_record("single")), 0)}
    code, out, _, workdir = _scenario(root, "arm", all_tickets[:1], one, "--arm", "single",
                                      "--model", "haiku")
    argv = json.loads((root / "canned-arm" / "alpha.argv").read_text(encoding="utf-8"))
    check("--arm and --model reach compare.py", (code, argv[-4:]),
          (EXIT_OK, ["--model", "haiku", "--arm", "single"]))
    check("one arm worst case", out.splitlines()[0],
          "evalset: worst case $0.50 = 1 ticket(s) x 1 arm(s) x $0.50 cap")
    check("one arm summary has no bossa line", "bossa:" in out, False)

    code, out, err, workdir = _scenario(
        root, "perm", all_tickets[:1], one, "--permission-mode", "dontAsk", "--allow", "Read")
    argv = json.loads((root / "canned-perm" / "alpha.argv").read_text(encoding="utf-8"))
    check("mode and allow reach compare.py, whose own parser accepts them", (code, argv[-4:]),
          (EXIT_OK, ["--permission-mode", "dontAsk", "--allow", "Read"]))
    check("the permission line is printed before the first run", err.splitlines()[:2], [
        "evalset: permission mode: dontAsk; allow rules typed: Read; " + SETTINGS_NOTE,
        "evalset: alpha: running compare.py"])
    recorded = json.loads((workdir / SUMMARY_FILE).read_text(encoding="utf-8"))
    check("summary.json records the mode and allow rules of the run",
          (recorded["permission_mode"], recorded["allow"]), ("dontAsk", ["Read"]))
    _, _, err, workdir = _scenario(root, "perm-default", all_tickets[:1], one)
    recorded = json.loads((workdir / SUMMARY_FILE).read_text(encoding="utf-8"))
    check("summary.json records no mode and no rules when none were typed",
          (recorded["permission_mode"], recorded["allow"]), (None, []))
    argv = json.loads((root / "canned-perm-default" / "alpha.argv").read_text(encoding="utf-8"))
    check("without the flags compare.py gets neither and the line says so", (
        "--permission-mode" in argv, "--allow" in argv, err.splitlines()[0]),
        (False, False, "evalset: permission mode: compare.py's default mode; "
                       "allow rules typed: none; " + SETTINGS_NOTE))

    nan, inf = float("nan"), float("inf")
    code, out, _, workdir = _scenario(root, "nonfinite", all_tickets[:1], {"alpha": (_canned(
        _record("single", denials=nan, cost=inf, tokens=nan, workers=-inf, seconds=nan)), 0)})
    row = json.loads((workdir / SUMMARY_FILE).read_text(encoding="utf-8"))["rows"][0]
    check("a non-finite figure in result.json is no number: the summary is still written", (
        code, [row[key] for key in ("denials", "cost", "tokens", "workers", "seconds")]),
        (EXIT_OK, [None] * 5))
    code, out, _, workdir = _scenario(root, "denied", all_tickets[:1], {"alpha": (_canned(
        _record("single", denials=3), _record("bossa")), 0)})
    rows = json.loads((workdir / SUMMARY_FILE).read_text(encoding="utf-8"))["rows"]
    notes = [line for line in out.splitlines() if line.startswith("alpha")]
    check("an arm with denials is marked and counted, one without is not", (
        code, [row["denials"] for row in rows], notes[0].endswith(ARM_DENIED % 3),
        ARM_DENIED[:4] in notes[1]), (EXIT_OK, [3, 0], True, False))

    code, out, err, workdir = _scenario(root, "missing", all_tickets[:2], {
        "alpha": (None, 0), "beta": (_canned(_record("single"), _record("bossa")), 0)})
    check("a missing result.json exits 1", code, EXIT_FAILED)
    check("the other ticket still runs", (workdir / "beta" / RUN_DIR / RESULT_FILE).exists(), True)
    check("the failure is named",
          ("alpha: cannot read" in err, "failed: alpha: cannot read" in out), (True, True))
    check("a ticket without a result gets a row", [
        line.split()[:2] for line in out.splitlines() if line.startswith("alpha")],
        [["alpha", "-"]])
    errors = json.loads((workdir / SUMMARY_FILE).read_text(encoding="utf-8"))["errors"]
    check("summary.json records the error", len(errors), 1)

    for label, text, rc, want in (
        ("compare exit 1 keeps its rows", _canned(_record("single", failed=True, check="?")), 1,
         "compare.py exited 1"),
        ("compare exit 2 and no result", None, 2, "compare.py exited 2"),
        ("not json", "not json", 0, "cannot read"),
        ("wrong shape", "[]", 0, "no usable"),
        ("unknown arm", json.dumps({"arms": [{"arm": "x"}]}), 0, "no usable"),
        ("empty arms", json.dumps({"arms": []}), 0, "no usable"),
    ):
        code, out, _, workdir = _scenario(root, "bad-" + label.replace(" ", "-"), all_tickets[:1],
                                          {"alpha": (text, rc)})
        check("%s exits 1" % label, (code, want in out), (EXIT_FAILED, True))
    _, out, _, _ = _scenario(root, "partial", all_tickets[:1], {
        "alpha": (_canned(_record("single", failed=True, check="?")), 1)})
    check("a failed arm is marked", ARM_FAILED in out, True)

    code, out, _, workdir = _scenario(root, "budget", all_tickets[:1], {"alpha": (_canned(
        _record("single", is_error=True, subtype="error_max_budget_usd")), 0)})
    row = json.loads((workdir / SUMMARY_FILE).read_text(encoding="utf-8"))["rows"][0]
    line = [line for line in out.splitlines() if line.startswith("alpha")][0]
    check("an arm ended on its budget with a passing check is marked and counted", (
        code, row["is_error"], row["subtype"], row["check"],
        line.endswith(ARM_ERROR + " (subtype error_max_budget_usd)"),
        "single: 1 of 1 checks passed, 1 ended in error," in out),
        (EXIT_OK, True, "error_max_budget_usd", "pass", True, True))
    _, out, _, _ = _scenario(root, "forge", all_tickets[:1], {"alpha": (_canned(_record(
        "single", check="pass\x1b[31m\nFORGED row", subtype="a\x1b]0;x", is_error=True)), 0)})
    check("text from result.json cannot forge a row or send escapes",
          ("\x1b" in out, any(line.startswith("FORGED") for line in out.splitlines()),
           "pass\\x1b[31m\\nFORGED row" in out), (False, False, True))

    code, _, err, workdir = _scenario(root, "plant", all_tickets[:1], one, plant=SUMMARY_FILE)
    check("existing summary.json is refused and kept", (
        code, "cannot write" in err, (workdir / SUMMARY_FILE).read_text(encoding="utf-8")),
        (EXIT_FAILED, True, "planted"))

    broken = tickets / "broken"
    _write(broken / PROMPT_FILE, "x\n")
    for part in (REPO_DIR, NAIVE_DIR, SOLUTION_DIR):
        (broken / part).mkdir()
    _write(broken / CHECK_FILE, "")
    chosen = select_tickets(str(tickets), ["broken", "alpha"])
    code, out, err, workdir = _scenario(root, "prepare", chosen, one)
    check("a source that cannot be prepared fails only its ticket", (
        code, "broken: git commit failed" in err, (workdir / "alpha" / RUN_DIR / RESULT_FILE
                                                    ).exists()), (EXIT_FAILED, True, True))
    check("compare.py is not called for it", (root / "canned-prepare" / "broken.argv").exists(),
          False)


def selftest() -> int:
    """Run the runner against a stub compare.py in temp dirs; no claude, no network, no spend."""
    failures: List[str] = []
    cases = [0]

    def check(name: str, got: object, want: object) -> None:
        cases[0] += 1
        if got != want:
            failures.append("FAIL %s: want %r, got %r" % (name, want, got))

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _write(root / "stub.py", STUB)
        _ticket_checks(root, check)
        _refusal_checks(root, check)
        _argv_checks(root, check)
        _source_checks(root, check)
        _run_checks(root, check)
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return EXIT_SELFTEST_FAILED
    print("bossa evalset selftest: %d cases passed" % cases[0])
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv))
