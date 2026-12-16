#!/usr/bin/env python3
"""Run one ticket twice with headless `claude -p`, as a single agent and with bossa:architect.

Each arm works in its own clone under --workdir, with the same prompt, model, permission mode and
budget cap. Cost and tokens come from the CLI's own JSON result; there is no price table. One run
per arm is one sample: it measures this ticket once, it does not prove a saving.
Nothing is deleted: clones and raw results stay in the workdir for inspection.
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
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2
EXIT_SELFTEST_FAILED = 1

CLAUDE_COMMAND = "claude"
ARMS = ("single", "bossa")
PERMISSION_MODES = ("acceptEdits", "auto", "dontAsk")
DEFAULT_MODEL = "fable"
ARCHITECT_AGENT = "bossa:architect"
NO_REMOTE_URL = "no-remote://disabled-by-bossa-compare"
UNATTENDED = (
    "This run is unattended: nobody can answer a question, so decide and go on. "
    "Do not push and do not open a pull request."
)
TOKEN_KEYS = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")
FORBIDDEN_FLAGS = (
    "--dangerously-skip-permissions", "--allow-dangerously-skip-permissions", "bypassPermissions",
)
COLUMNS = ("ARM", "CHECK", "BASE", "COST", "TOKENS", "WORKERS", "TIME", "DENIALS")
UNKNOWN = "?"
SNIPPET_LENGTH = 200
GIT_IDENTITY = ["-c", "user.name=selftest", "-c", "user.email=selftest@example.com",
                "-c", "commit.gpgsign=false"]
# From `git rev-parse --local-env-vars` (git 2.43): variables that point git at one repository.
GIT_LOCAL_ENV = (
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
    "GIT_OBJECT_DIRECTORY", "GIT_DIR", "GIT_WORK_TREE", "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE",
    "GIT_INDEX_FILE", "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE", "GIT_PREFIX",
    "GIT_SHALLOW_FILE", "GIT_COMMON_DIR",
)


class ArmFailure(Exception):
    """An arm cannot go on; the message says why."""


def progress(arm: str, step: str) -> None:
    """Print one progress line to stderr."""
    print("compare: %s: %s" % (arm, step), file=sys.stderr)


def child_environment(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Return this process's environment without repository-local git variables, plus extra."""
    kept = {name: value for name, value in os.environ.items() if name not in GIT_LOCAL_ENV}
    kept.update(extra or {})
    return kept


def git(cwd: Path, *args: str) -> Tuple[Optional[int], str, str]:
    """Run git in cwd for the script's own use; return (exit code or None, stdout, stderr)."""
    try:
        done = subprocess.run(["git"] + list(args), cwd=str(cwd), input=b"", capture_output=True,
                              env=child_environment())
    except OSError as error:
        return None, "", "cannot run git: %s" % error
    return (
        done.returncode,
        done.stdout.decode("utf-8", errors="replace"),
        done.stderr.decode("utf-8", errors="replace"),
    )


def run_to_files(
    argv: Sequence[str], cwd: Path, stdout_path: Path, stderr_path: Optional[Path] = None,
    stdin_text: str = "", extra_env: Optional[Dict[str, str]] = None,
) -> Optional[int]:
    """Run argv with output sent to new files; return its exit code, None if it cannot start.

    The child gets child_environment(extra_env).
    Files are created exclusively and the child gets no pipe to hold open. stderr goes to the
    same file as stdout when stderr_path is None. Raises ArmFailure when a file cannot be created.
    """
    try:
        with contextlib.ExitStack() as stack:
            out = stack.enter_context(open(stdout_path, "xb"))
            err = stack.enter_context(open(stderr_path, "xb")) if stderr_path else subprocess.STDOUT
            try:
                return subprocess.run(
                    list(argv), cwd=str(cwd), input=stdin_text.encode("utf-8"), stdout=out,
                    stderr=err, env=child_environment(extra_env),
                ).returncode
            except OSError as error:
                out.write(("cannot run %s: %s\n" % (argv[0], error)).encode("utf-8"))
                return None
    except OSError as error:
        raise ArmFailure("cannot create or write %s: %s" % (stdout_path.parent, error)) from error


def run_check(check_argv: Sequence[str], clone: Path, log: Path) -> str:
    """Run the check in the clone, output to log; return 'pass', 'fail(N)' or 'error'."""
    program = shutil.which(check_argv[0]) or check_argv[0]
    code = run_to_files([program] + list(check_argv[1:]), clone, log)
    if code is None:
        return "error"
    return "pass" if code == 0 else "fail(%d)" % code


def build_argv(
    prefix: Sequence[str], arm: str, model: str, mode: str, cap: float, rules: Sequence[str],
) -> List[str]:
    """Build the claude command line for one arm; variadic flags go last."""
    argv = list(prefix) + [
        "-p", "--output-format", "json", "--model", model, "--permission-mode", mode,
        "--max-budget-usd", str(cap),
    ]
    if arm == "bossa":
        argv += ["--agent", ARCHITECT_AGENT]
    else:
        argv += ["--disallowedTools", "Agent"]
    if rules:
        argv += ["--allowedTools"] + list(rules)
    return argv


def number(value: object, default: float = 0) -> float:
    """Return value when it is a real number, else default."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return default


def result_fields(data: dict) -> Dict[str, object]:
    """Pull the figures out of the CLI's JSON object; a missing key gives 0."""
    usage = data.get("modelUsage")
    entries = {n: e for n, e in usage.items() if isinstance(e, dict)} if isinstance(usage, dict) \
        else {}
    stats = data.get("subagent_stats")
    denials = data.get("permission_denials")
    subtype = data.get("subtype")
    return {
        "cost": number(data.get("total_cost_usd")),
        "tokens": sum(number(e.get(key)) for e in entries.values() for key in TOKEN_KEYS),
        "workers": number(stats.get("spawned")) if isinstance(stats, dict) else 0,
        "denials": len(denials) if isinstance(denials, list) else 0,
        "is_error": data.get("is_error") is True,
        "subtype": subtype if isinstance(subtype, str) else "",
        "models": {n: number(e.get("costUSD")) for n, e in entries.items()},
    }


def new_record(arm: str, clone: Path) -> Dict[str, object]:
    """Return an arm record; cost and tokens stay None until the CLI's result is read."""
    return {
        "arm": arm, "clone": str(clone), "check": UNKNOWN, "base_check": UNKNOWN, "cost": None,
        "tokens": None, "workers": 0, "seconds": None, "denials": 0, "is_error": False,
        "subtype": "", "failed": False, "failure": "", "base_commit": "",
        "models": {},
    }


def fail_arm(record: Dict[str, object], reason: str) -> None:
    """Mark the arm as having no result and say why on stderr."""
    record["failed"] = True
    record["failure"] = reason
    print("compare: %s: %s" % (record["arm"], reason), file=sys.stderr)


def prepare_clone(
    arm: str, args: argparse.Namespace, workdir: Path, record: Dict[str, object],
) -> Optional[str]:
    """Clone the repo with its remote disabled; return the base commit, or None after fail_arm."""
    clone = Path(str(record["clone"]))
    progress(arm, "cloning")
    branch = ["--branch", args.branch, "--single-branch"] if args.branch else []
    code, _, err = git(workdir, "clone", "--no-hardlinks", *branch, "--", args.repo, str(clone))
    if code != 0:
        fail_arm(record, "git clone failed: %s" % err.strip())
        return None
    if args.branch:
        code, _, err = git(clone, "remote", "set-head", "origin", args.branch)
        if code != 0:
            fail_arm(record, "cannot set origin/HEAD, arm not run: %s" % err.strip())
            return None
    code, _, err = git(clone, "remote", "set-url", "origin", NO_REMOTE_URL)
    if code != 0:
        fail_arm(record, "cannot disable the remote, arm not run: %s" % err.strip())
        return None
    code, out, err = git(clone, "rev-parse", "HEAD")
    if code != 0:
        fail_arm(record, "clone has no HEAD commit: %s" % err.strip())
        return None
    return out.strip()


def run_agent(
    arm: str, argv: List[str], clone: Path, workdir: Path, prompt: str, record: Dict[str, object],
) -> None:
    """Run the CLI in the clone with output in <arm>.json and <arm>.err; read the JSON back."""
    progress(arm, "running claude")
    started = time.monotonic()
    run_to_files(argv, clone, workdir / (arm + ".json"), workdir / (arm + ".err"),
                 prompt + "\n\n" + UNATTENDED, {"BOSSA_SHIP": "ask"})
    record["seconds"] = time.monotonic() - started
    out = (workdir / (arm + ".json")).read_bytes().decode("utf-8", errors="replace")
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    if isinstance(data, dict):
        record.update(result_fields(data))
        return
    err = (workdir / (arm + ".err")).read_bytes().decode("utf-8", errors="replace")
    fail_arm(record, "no JSON result: %s" % (err.strip() or out.strip())[:SNIPPET_LENGTH])


def run_arm_steps(
    arm: str, args: argparse.Namespace, claude_prefix: Sequence[str], check_argv: Sequence[str],
    prompt: str, workdir: Path, record: Dict[str, object],
) -> None:
    """Clone, check the base, run the agent, then run the check; no git runs after the agent."""
    argv = build_argv(
        claude_prefix, arm, args.model, args.permission_mode, args.max_budget_usd, args.allow,
    )
    forbidden = [item for item in argv for flag in FORBIDDEN_FLAGS if flag in item]
    if forbidden:
        fail_arm(record, "the command line holds %r, arm not run" % forbidden[0])
        return
    base = prepare_clone(arm, args, workdir, record)
    if base is None:
        return
    record["base_commit"] = base
    clone = workdir / arm
    progress(arm, "checking the base")
    record["base_check"] = run_check(check_argv, clone, workdir / (arm + ".base-check.log"))
    if record["base_check"] == "error":
        fail_arm(record, "the check could not be started (see %s.base-check.log), arm not run"
                 % arm)
        return
    run_agent(arm, argv, clone, workdir, prompt, record)
    progress(arm, "checking the result")
    record["check"] = run_check(check_argv, clone, workdir / (arm + ".check.log"))


def run_arm(
    arm: str, args: argparse.Namespace, claude_prefix: Sequence[str], check_argv: Sequence[str],
    prompt: str, workdir: Path,
) -> Dict[str, object]:
    """Run one arm in its own clone and return its record."""
    record = new_record(arm, workdir / arm)
    try:
        run_arm_steps(arm, args, claude_prefix, check_argv, prompt, workdir, record)
    except ArmFailure as failure:
        fail_arm(record, str(failure))
    return record


def table_row(record: Dict[str, object]) -> List[str]:
    """Format one arm record as the table cells."""
    return [
        str(record["arm"]), str(record["check"]), str(record["base_check"]),
        UNKNOWN if record["cost"] is None else "$%.4f" % record["cost"],
        UNKNOWN if record["tokens"] is None else "%d" % record["tokens"],
        "%d" % record["workers"],
        UNKNOWN if record["seconds"] is None else "%.0fs" % record["seconds"],
        "%d" % record["denials"],
    ]


def render_table(records: List[Dict[str, object]]) -> str:
    """Return the side-by-side table, one row per arm."""
    rows = [list(COLUMNS)] + [table_row(record) for record in records]
    widths = [max(len(row[i]) for row in rows) for i in range(len(COLUMNS))]
    return "\n".join("  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in rows)


def verdicts(records: List[Dict[str, object]], workdir: Path) -> List[str]:
    """Return the plain-words conclusions, one line each."""
    lines = []
    by_arm = {record["arm"]: record for record in records}
    single, bossa = by_arm.get("single"), by_arm.get("bossa")
    if single and bossa and (single["cost"] or 0) > 0 and (bossa["cost"] or 0) > 0:
        gap = bossa["cost"] - single["cost"]
        lines.append(
            "bossa cost %.2fx what single cost ($%.4f against $%.4f), $%.4f %s."
            % (bossa["cost"] / single["cost"], bossa["cost"], single["cost"], abs(gap),
               "more" if gap > 0 else "less")
        )
    checks = [record["check"] for record in records]
    if len(set(checks)) > 1 or any(check != "pass" for check in checks):
        lines.append(
            "Check results are %s: the costs are not like for like."
            % ", ".join("%s %s" % (r["arm"], r["check"]) for r in records)
        )
    for record in records:
        if record["base_check"] == "pass":
            lines.append(
                "%s: the check already passes before the change, so a pass proves nothing."
                % record["arm"]
            )
        if record["denials"]:
            lines.append(
                "%s: %d permission denials; a denied run did less work." % (
                    record["arm"], record["denials"])
            )
        if record["failed"] or record["is_error"]:
            lines.append(
                "%s: ended in error%s, its figures are partial."
                % (record["arm"], " (subtype %s)" % record["subtype"] if record["subtype"] else "")
            )
    if single and single["workers"] > 0:
        lines.append("single spawned %d worker(s): it was not a single agent." % single["workers"])
    lines.append("One run per arm is one sample: repeat before quoting a figure.")
    lines.append("Clones and raw results are kept in %s." % workdir)
    if bossa and bossa["seconds"] is not None:
        lines.append("`sh hooks/py.sh stats.py --project %s` gives the cost per worker type."
                     % (workdir / "bossa"))
    return lines


def write_summary(
    args: argparse.Namespace, records: List[Dict[str, object]], workdir: Path,
) -> bool:
    """Write result.json, refusing an existing path; return False and say why on failure."""
    summary = {
        "prompt_file": args.prompt_file, "repo": args.repo, "model": args.model,
        "max_budget_usd": args.max_budget_usd, "arms": records,
    }
    try:
        with open(workdir / "result.json", "x", encoding="utf-8") as handle:
            handle.write(json.dumps(summary, indent=2) + "\n")
    except OSError as error:
        print("compare: cannot write result.json: %s" % error, file=sys.stderr)
        return False
    return True


def run_compare(
    args: argparse.Namespace, claude_prefix: Sequence[str], check_argv: Sequence[str],
    prompt: str, workdir: Path,
) -> int:
    """Run the requested arms, write result.json, print the comparison."""
    arms = ARMS if args.arm == "both" else (args.arm,)
    records = [run_arm(arm, args, claude_prefix, check_argv, prompt, workdir) for arm in arms]
    written = write_summary(args, records, workdir)
    print("compare: ticket %s, repo %s, model %s, cap $%s per arm" % (
        args.prompt_file, args.repo, args.model, args.max_budget_usd))
    print(render_table(records))
    for record in records:
        models = ", ".join("%s $%.4f" % item for item in record["models"].items()) or "-"
        print("models %s: %s" % (record["arm"], models))
    print("\n".join(verdicts(records, workdir)))
    failed = any(record["failed"] for record in records)
    return EXIT_FAILED if failed or not written else EXIT_OK


def split_check(text: str) -> List[str]:
    """Split the check command into an argv; an unparsable command gives []."""
    try:
        return shlex.split(text)
    except ValueError:
        return []


def read_prompt(path: str) -> str:
    """Return the prompt file's text, or '' when it is missing or unreadable."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""


def workdir_problem(workdir: str, repo: str) -> Optional[str]:
    """Return why --workdir is not usable, or None."""
    real_path, real_root = Path(os.path.realpath(workdir)), Path(os.path.realpath(repo))
    if real_path == real_root or real_root in real_path.parents:
        return "--workdir must not be inside --repo"
    path = Path(os.path.abspath(workdir))
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        return "--workdir must not exist or must be an empty directory"
    return None


def option_problem(args: argparse.Namespace) -> Optional[str]:
    """Return why a --model, --branch or --allow value could be read as a CLI flag, or None."""
    values = [("--model", args.model)] + [("--allow", rule) for rule in args.allow]
    if args.branch is not None:
        values.append(("--branch", args.branch))
    for name, value in values:
        if not value or value.startswith("-"):
            return "%s must not be empty or start with '-': %r" % (name, value)
    return None


def refusal(args: argparse.Namespace, claude: Optional[str]) -> Optional[str]:
    """Return why the command line is refused before anything is spent, or None."""
    code, _, _ = git(Path.cwd(), "-C", args.repo, "rev-parse", "--git-dir")
    if code != 0:
        return "--repo is not a git repository: %s" % args.repo
    if not read_prompt(args.prompt_file).strip():
        return "--prompt-file is missing or empty: %s" % args.prompt_file
    if not split_check(args.check):
        return "--check holds no command"
    if not (math.isfinite(args.max_budget_usd) and args.max_budget_usd > 0):
        return "--max-budget-usd must be above 0"
    problem = option_problem(args)
    if problem:
        return problem
    if claude is None:
        return "%s was not found on PATH" % CLAUDE_COMMAND
    return workdir_problem(args.workdir, args.repo) if args.workdir else None


def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run one ticket as a single agent and with bossa:architect; compare cost."
    )
    parser.add_argument("--repo", help="git repository to clone from")
    parser.add_argument("--prompt-file", help="the ticket text, the same for both arms")
    parser.add_argument("--check", help="command that exits 0 when the ticket is done")
    parser.add_argument("--max-budget-usd", type=float, help="cap for each arm")
    parser.add_argument("--branch", help="clone this branch only")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="main model of both arms")
    parser.add_argument("--permission-mode", choices=PERMISSION_MODES, default=PERMISSION_MODES[0])
    parser.add_argument("--allow", action="append", default=[], help="permission rule, repeatable")
    parser.add_argument("--arm", choices=ARMS + ("both",), default="both")
    parser.add_argument("--workdir", help="where clones and results go (default: a new temp dir)")
    parser.add_argument("--selftest", action="store_true", help="run the built-in cases")
    args = parser.parse_args(argv)
    if not args.selftest:
        for flag in ("repo", "prompt_file", "check", "max_budget_usd"):
            if getattr(args, flag) is None:
                parser.error("--%s is required" % flag.replace("_", "-"))
    return args


def main(argv: List[str]) -> int:
    """Run the comparison, or the selftest."""
    args = parse_args(argv[1:])
    if args.selftest:
        return selftest()
    claude = shutil.which(CLAUDE_COMMAND)
    problem = refusal(args, claude)
    if problem:
        print("compare: " + problem, file=sys.stderr)
        return EXIT_REFUSED
    if args.workdir:
        workdir = Path(os.path.abspath(args.workdir))
        workdir.mkdir(parents=True, exist_ok=True)
    else:
        workdir = Path(tempfile.mkdtemp(prefix="bossa-compare-"))
    args.repo = os.path.abspath(args.repo)
    prompt = read_prompt(args.prompt_file)
    return run_compare(args, [claude], split_check(args.check), prompt, workdir)


STUB = """
import json, os, subprocess, sys, time
prompt = sys.stdin.read()
bossa = "--agent" in sys.argv
mode = os.environ.get("STUB_MODE", "")
if mode == "garbage" and bossa:
    print("not json at all")
    sys.exit(0)
if mode == "slow":
    time.sleep(1.1)
with open("made.txt", "w") as handle:
    json.dump({"prompt": prompt, "ship": os.environ.get("BOSSA_SHIP"),
               "name": os.environ.get("GIT_AUTHOR_NAME"), "dir": os.environ.get("GIT_DIR")}, handle)
if bossa:
    flags = ["-c", "user.name=stub", "-c", "user.email=stub@example.com",
             "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "add", "made.txt"], check=True)
    subprocess.run(["git"] + flags + ["commit", "-qm", "stub"], check=True)
if mode == "fsmonitor":
    subprocess.run(["git", "config", "core.fsmonitor", os.environ["STUB_FSMONITOR"]], check=True)
if mode == "filter":
    subprocess.run(["git", "config", "filter.probe.clean", os.environ["STUB_FILTER"]], check=True)
    with open(".gitattributes", "w") as handle:
        handle.write("README.md filter=probe\\n")
    with open("README.md", "w") as handle:
        handle.write("README\\n")
if mode == "lazy":
    def config(key, value):
        subprocess.run(["git", "config", key, value], check=True)
    if bossa:
        head = subprocess.run(["git", "rev-parse", "HEAD"], check=True, capture_output=True,
                              text=True).stdout.strip()
        path = os.path.join(".git", "objects", head[:2], head[2:])
        os.replace(path, path + ".moved")
    for key, value in (("core.repositoryformatversion", "1"),
                       ("extensions.partialClone", "origin"),
                       ("remote.origin.promisor", "true"),
                       ("remote.origin.url", "ssh://x.invalid/r"),
                       ("core.sshCommand", os.environ["STUB_SSH"])):
        config(key, value)
def entry(base, cost):
    return {"inputTokens": base, "outputTokens": base * 2, "cacheReadInputTokens": base * 3,
            "cacheCreationInputTokens": base * 4, "costUSD": cost}
usage = {"m1": entry(10, 0.2), "m2": entry(1, 0.05)} if bossa else {"m1": entry(10, 0.5)}
denied = mode == "denied"
cost = (0.75 if mode == "pricey" else 0.25) if bossa else 0.5
print(json.dumps({
    "total_cost_usd": cost, "modelUsage": usage,
    "subagent_stats": {"spawned": 1 if bossa or mode == "spawn" else 0},
    "permission_denials": [{}, {}] if denied else [], "num_turns": 3, "duration_ms": 60000,
    "is_error": denied, "subtype": "error_max_budget_usd" if denied else "success",
}))
"""
FSMONITOR_PROBE = "open(%r, 'w').close()\n"
SSH_PROBE = "import sys\nopen(%r, 'w').close()\nsys.exit(1)\n"
FILTER_PROBE = (
    "import sys\nopen(%r, 'w').close()\nsys.stdout.buffer.write(sys.stdin.buffer.read())\n"
)
CHECK_MADE = [sys.executable, "-c", "import os, sys; sys.exit(not os.path.exists('made.txt'))"]
CHECK_ENV = [sys.executable, "-c", (
    "import json, os, sys\n"
    "names = ('GIT_AUTHOR_NAME', 'GIT_DIR')\n"
    "json.dump({n: os.environ.get(n) for n in names}, open('check-env.json', 'w'))\n"
    "sys.exit(not os.path.exists('made.txt'))")]
CHECK_PASS = [sys.executable, "-c", "pass"]
CHECK_EXIT_THREE = [sys.executable, "-c", "import sys; sys.exit(3)"]
CHECK_MISSING = ["bossa-compare-no-such-program"]
Checker = Callable[[str, object, object], None]


def _make_source(root: Path) -> Path:
    source = root / "source"
    source.mkdir()
    git(source, "init", "-q")
    (source / "README.md").write_text("readme\n", encoding="utf-8")
    git(source, "add", "README.md")
    git(source, *GIT_IDENTITY, "commit", "-qm", "init")
    return source


def _args(source: Path, ticket: Path, **changes: str) -> argparse.Namespace:
    values = {"--repo": str(source), "--prompt-file": str(ticket), "--check": "true",
              "--max-budget-usd": "1"}
    values.update({"--" + key.replace("_", "-"): value for key, value in changes.items()})
    return parse_args(["%s=%s" % pair for pair in values.items()])


def _scenario(
    root: Path, name: str, check_argv: List[str], mode: str = "", plant: str = "",
    patch: Optional[Dict[str, object]] = None, env: Optional[Dict[str, str]] = None,
    **changes: str,
) -> Tuple[int, str, str, Path]:
    """Run the arms against the stub; return (exit code, stdout, stderr, workdir)."""
    from unittest import mock
    workdir = root / name
    args = _args(root / "source", root / "ticket.md", workdir=str(workdir), **changes)
    for key, value in (patch or {}).items():
        setattr(args, key, value)
    out, err = io.StringIO(), io.StringIO()
    environment = dict(env or {}, STUB_MODE=mode)
    with mock.patch.dict(os.environ, environment), contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err):
        workdir.mkdir()
        if plant:
            (workdir / plant).write_text("planted", encoding="utf-8")
        code = run_compare(args, [sys.executable, str(root / "stub.py")], check_argv,
                           read_prompt(args.prompt_file), workdir)
    return code, out.getvalue(), err.getvalue(), workdir


def _arm_records(workdir: Path) -> Dict[str, Dict[str, object]]:
    data = json.loads((workdir / "result.json").read_text(encoding="utf-8"))
    return {record["arm"]: record for record in data["arms"]}


def _argv_checks(check: Checker) -> None:
    for arm in ARMS:
        argv = build_argv(["claude"], arm, "haiku", "acceptEdits", 2.5, ["Bash(git *)", "Read"])
        check("%s has no bypass flag" % arm, [a for a in argv if a in FORBIDDEN_FLAGS], [])
        check("%s carries cap and rules" % arm, (
            argv[argv.index("--max-budget-usd") + 1], argv[argv.index("--allowedTools") + 1:]),
            ("2.5", ["Bash(git *)", "Read"]))
        check("%s uses print json mode" % arm, argv[1:4], ["-p", "--output-format", "json"])
    single = build_argv(["claude"], "single", "haiku", "auto", 1.0, [])
    bossa = build_argv(["claude"], "bossa", "haiku", "auto", 1.0, [])
    check("single disables Agent", single[-2:], ["--disallowedTools", "Agent"])
    check("single has no --agent", "--agent" in single, False)
    check("bossa runs the architect", bossa[-2:], ["--agent", ARCHITECT_AGENT])
    check("bossa keeps Agent", "--disallowedTools" in bossa, False)
    check("no rules, no --allowedTools", "--allowedTools" in single, False)


def _clone_checks(workdir: Path, check: Checker) -> None:
    for arm in ARMS:
        clone = workdir / arm
        config = (clone / ".git" / "config").read_text(encoding="utf-8")
        check("%s fetch url disabled" % arm, git(clone, "remote", "get-url", "origin")[1].strip(),
              NO_REMOTE_URL)
        check("%s push url disabled" % arm,
              git(clone, "remote", "get-url", "--push", "origin")[1].strip(), NO_REMOTE_URL)
        check("%s config no longer names the source" % arm, "source" in config, False)
        check("%s keeps origin/HEAD" % arm,
              git(clone, "rev-parse", "--verify", "-q", "refs/remotes/origin/HEAD")[0], 0)
        links = {path.stat().st_nlink for path in (clone / ".git" / "objects").rglob("*")
                 if path.is_file()}
        check("%s shares no object file" % arm, links, {1})


def _run_checks(root: Path, check: Checker) -> None:
    source = root / "source"
    head = git(source, "rev-parse", "HEAD")[1]
    code, out, _, workdir = _scenario(root, "run1", CHECK_MADE)
    records = _arm_records(workdir)
    single, bossa = records["single"], records["bossa"]
    check("exit ok", code, EXIT_OK)
    check("source HEAD unchanged", git(source, "rev-parse", "HEAD")[1], head)
    check("source stays clean", git(source, "status", "--short")[1], "")
    _clone_checks(workdir, check)
    for arm in ARMS:
        clone = workdir / arm
        check("%s base fails then passes" % arm,
              (records[arm]["base_check"], records[arm]["check"]), ("fail(1)", "pass"))
        sent = json.loads((clone / "made.txt").read_text(encoding="utf-8"))
        check("%s prompt and env" % arm, (sent["prompt"].endswith(UNATTENDED), sent["ship"]),
              (True, "ask"))
        for suffix in (".json", ".err", ".base-check.log", ".check.log"):
            check("%s%s kept" % (arm, suffix), (workdir / (arm + suffix)).is_file(), True)
        check("%s stderr file is empty" % arm, (workdir / (arm + ".err")).stat().st_size, 0)
    check("single figures", (single["cost"], single["tokens"], single["workers"],
                             single["denials"]), (0.5, 100, 0, 0))
    check("bossa figures", (bossa["cost"], bossa["tokens"], bossa["workers"]), (0.25, 110, 1))
    check("bossa cost per model", bossa["models"], {"m1": 0.2, "m2": 0.05})
    check("base commit recorded", (single["base_commit"], bossa["base_commit"]),
          (head.strip(), head.strip()))
    for want in ("ticket", "ARM",
                 "models bossa: m1 $0.2000, m2 $0.0500", "bossa cost 0.50x", "$0.2500 less",
                 "one sample", "stats.py --project %s" % (workdir / "bossa")):
        check("output has %r" % want, want in out, True)
    for unwanted in ("not like for like", "already passes", "not a single agent", "denials",
                     "partial", "saved", "TURNS", "COMMITS", "uncommitted"):
        check("output lacks %r" % unwanted, unwanted in out, False)


def _verdict_checks(root: Path, check: Checker) -> None:
    code, out, _, workdir = _scenario(root, "garbage", CHECK_MADE, "garbage")
    records = _arm_records(workdir)
    row = [line for line in out.splitlines() if line.startswith("bossa")][0].split()
    check("garbage exits 1", code, EXIT_FAILED)
    check("garbage fails one arm, other ran", (
        records["bossa"]["failed"], records["single"]["failed"], records["single"]["cost"]),
        (True, False, 0.5))
    check("garbage arm shows ? for cost and tokens", (row[3], row[4]), (UNKNOWN, UNKNOWN))
    check("garbage arm cost is null", records["bossa"]["cost"], None)
    check("garbage raw output kept", (workdir / "bossa.json").read_text(encoding="utf-8").strip(),
          "not json at all")
    check("garbage says partial", ("partial" in out, "bossa cost" in out), (True, False))
    check("garbage differs in checks", "not like for like" in out, True)

    _, out, _, workdir = _scenario(root, "spawn", CHECK_PASS, "spawn")
    check("base pass is flagged", "already passes before the change" in out, True)
    check("single worker is flagged", "not a single agent" in out, True)
    check("equal passing checks are like for like", "not like for like" in out, False)
    check("base check recorded", _arm_records(workdir)["single"]["base_check"], "pass")

    code, out, _, workdir = _scenario(root, "denied", CHECK_MADE, "denied")
    check("denials flagged with count", "2 permission denials" in out, True)
    check("error subtype flagged", "(subtype error_max_budget_usd)" in out, True)
    check("denied run still exits ok", code, EXIT_OK)

    _, out, _, workdir = _scenario(root, "pricey", CHECK_MADE, "pricey")
    check("dearer bossa says cost more", ("bossa cost 1.50x" in out, "$0.2500 more" in out),
          (True, True))
    check("dearer bossa never says saved", ("saved" in out, " less." in out), (False, False))

    _, out, _, workdir = _scenario(root, "slow", CHECK_MADE, "slow", arm="single")
    seconds = _arm_records(workdir)["single"]["seconds"]
    check("time is measured around the call", 1.0 <= seconds < 10.0, True)
    check("one arm has no cost verdict", "bossa cost" in out, False)
    check("no bossa arm, no stats hint",
          ("stats.py --project" in out, (workdir / "bossa").exists()), (False, False))

    code, out, err, workdir = _scenario(root, "missing", CHECK_MISSING)
    single = _arm_records(workdir)["single"]
    check("unstartable base check fails the arm", (code, single["base_check"], single["failed"]),
          (EXIT_FAILED, "error", True))
    check("unstartable check spends nothing", (workdir / "single.json").exists(), False)
    check("unstartable check says so", "could not be started" in err, True)

    _, _, _, workdir = _scenario(root, "monitor", CHECK_MADE, "fsmonitor", env={
        "STUB_FSMONITOR": '"%s" "%s"' % (sys.executable.replace("\\", "/"),
                                         (root / "probe.py").as_posix())})
    check("fsmonitor left by the agent does not run", (root / "fsmonitor-ran").exists(), False)

    _, _, _, workdir = _scenario(root, "filter", CHECK_MADE, "filter", env={
        "STUB_FILTER": '"%s" "%s"' % (sys.executable.replace("\\", "/"),
                                      (root / "filter.py").as_posix())})
    _scenario(root, "lazy", CHECK_MADE, "lazy", env={
        "STUB_SSH": '"%s" "%s"' % (sys.executable.replace("\\", "/"),
                                   (root / "ssh.py").as_posix())})
    check("transport left by the agent does not run", (root / "ssh-ran").exists(), False)

    from unittest import mock
    calls: List[List[str]] = []
    real_run = subprocess.run

    def spy(argv: List[str], *args: object, **kwargs: object) -> object:
        calls.append(list(argv))
        return real_run(argv, *args, **kwargs)

    with mock.patch.object(subprocess, "run", spy):
        _scenario(root, "nogit", CHECK_MADE, arm="single")
    stub = [sys.executable, str(root / "stub.py")]
    agent = [i for i, call in enumerate(calls) if call[:2] == stub]
    after = [call[0] == "git" for call in calls[agent[0] + 1:]]
    check("only the check runs after the agent", (len(agent), after), (1, [False]))

    marker = root / "filter-ran"
    check("clean filter left by the agent does not run", marker.exists(), False)
    git(workdir / "single", "status", "--short")
    check("a git status would have run the planted filter", marker.exists(), True)


def _read_json(path: Path) -> Dict[str, object]:
    """Return the JSON object in path; {} when the file is missing, so the case reports FAIL."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _environment_checks(root: Path, check: Checker) -> None:
    from unittest import mock
    decoy = root / "decoy"
    decoy.mkdir()
    git(decoy, "init", "-q")
    (decoy / "keep.txt").write_text("keep\n", encoding="utf-8")
    git(decoy, "add", "keep.txt")
    git(decoy, *GIT_IDENTITY, "commit", "-qm", "decoy")
    before = [git(decoy, *args)[1] for args in (("for-each-ref",), ("rev-parse", "HEAD"))]
    caller = {"GIT_DIR": str(decoy / ".git"), "GIT_WORK_TREE": str(decoy),
              "GIT_AUTHOR_NAME": "kept-name"}
    with mock.patch.dict(os.environ, caller):
        code, _, _, workdir = _scenario(root, "caller-env", CHECK_ENV)
        helper = git(root / "source", "rev-parse", "--git-dir")[1].strip()
    records = _arm_records(workdir)
    check("caller git env: run still succeeds", (code, [
        (records[arm]["base_check"], records[arm]["check"]) for arm in ARMS]),
        (EXIT_OK, [("fail(1)", "pass")] * 2))
    check("caller git env: clone commit lands in the clone",
          git(workdir / "bossa", "rev-list", "--count", "HEAD")[1].strip(), "2")
    check("caller git env: git helper stays in its repository", helper, ".git")
    after = [git(decoy, *args)[1] for args in (("for-each-ref",), ("rev-parse", "HEAD"))]
    check("caller git env: other repository refs and HEAD unchanged", after, before)
    for arm in ARMS:
        sent, seen = (_read_json(workdir / arm / name) for name in ("made.txt", "check-env.json"))
        check("%s agent loses GIT_DIR, keeps GIT_AUTHOR_NAME" % arm,
              (sent.get("dir"), sent.get("name")), (None, "kept-name"))
        check("%s check loses GIT_DIR, keeps GIT_AUTHOR_NAME" % arm,
              (seen.get("GIT_DIR"), seen.get("GIT_AUTHOR_NAME")), (None, "kept-name"))


def _failure_checks(root: Path, check: Checker) -> None:
    code, _, err, workdir = _scenario(root, "plant-err", CHECK_MADE, arm="single",
                                      plant="single.err")
    record = _arm_records(workdir)["single"]
    check("planted .err is refused", (code, record["failed"], "cannot create" in err),
          (EXIT_FAILED, True, True))
    check("planted .err is left alone", (workdir / "single.err").read_text(encoding="utf-8"),
          "planted")
    check("no agent after a refused file", (workdir / "single" / "made.txt").exists(), False)
    code, _, err, workdir = _scenario(root, "plant-result", CHECK_MADE, arm="single",
                                      plant="result.json")
    check("planted result.json is refused", (code, "cannot write result.json" in err),
          (EXIT_FAILED, True))
    check("planted result.json is left alone",
          (workdir / "result.json").read_text(encoding="utf-8"), "planted")
    for name, patch in (("allow", {"allow": ["--dangerously-skip-permissions"]}),
                        ("mode", {"permission_mode": "bypassPermissions"})):
        code, _, err, workdir = _scenario(root, "forbidden-" + name, CHECK_MADE, arm="single",
                                          patch=patch)
        check("forbidden %s is not launched" % name,
              (code, (workdir / "single").exists(), "arm not run" in err),
              (EXIT_FAILED, False, True))

    git(root / "source", "branch", "feature")
    _, _, _, workdir = _scenario(root, "branch", CHECK_MADE, arm="single", branch="feature")
    clone = workdir / "single"
    check("branch cloned", git(clone, "rev-parse", "--abbrev-ref", "HEAD")[1].strip(), "feature")
    check("branch sets origin/HEAD to it",
          git(clone, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")[1].strip(),
          "origin/feature")
    check("branch keeps origin/feature",
          git(clone, "rev-parse", "--verify", "-q", "refs/remotes/origin/feature")[0], 0)
    code, _, _, workdir = _scenario(root, "nobranch", CHECK_MADE, arm="single", branch="absent")
    check("missing branch fails the arm", (code, _arm_records(workdir)["single"]["failed"]),
          (EXIT_FAILED, True))
    check("failed arm never reached the agent", (workdir / "single.json").exists(), False)


def _check_function_checks(root: Path, check: Checker) -> None:
    from unittest import mock
    log = root / "exit3.log"
    check("exit code is shown", run_check(CHECK_EXIT_THREE, root, log), "fail(3)")
    try:
        run_check(CHECK_EXIT_THREE, root, log)
        refused = False
    except ArmFailure:
        refused = True
    check("existing log path is refused", refused, True)
    with mock.patch.object(shutil, "which", return_value=sys.executable):
        check("program is resolved with which",
              run_check(["bossa-compare-alias", "-c", "pass"], root, root / "alias.log"), "pass")


def _refusal_checks(root: Path, check: Checker) -> None:
    source, ticket = root / "source", root / "ticket.md"
    (root / "blank.md").write_text("  \n", encoding="utf-8")
    (root / "full").mkdir()
    (root / "full" / "x").write_text("x", encoding="utf-8")
    (root / "empty").mkdir()
    flag = "must not be empty or start with '-'"
    cases = [
        ("not a repo", {"repo": str(root / "empty")}, "not a git repository"),
        ("missing prompt", {"prompt_file": str(root / "none.md")}, "missing or empty"),
        ("blank prompt", {"prompt_file": str(root / "blank.md")}, "missing or empty"),
        ("empty check", {"check": ""}, "holds no command"),
        ("unparsable check", {"check": "'"}, "holds no command"),
        ("zero cap", {"max_budget_usd": "0"}, "above 0"),
        ("negative cap", {"max_budget_usd": "-1"}, "above 0"),
        ("nan cap", {"max_budget_usd": "nan"}, "above 0"),
        ("dash branch", {"branch": "-x"}, flag),
        ("empty branch", {"branch": ""}, flag),
        ("dash model", {"model": "-x"}, flag),
        ("empty model", {"model": ""}, flag),
        ("flag as allow rule", {"allow": "--dangerously-skip-permissions"}, flag),
        ("empty allow rule", {"allow": ""}, flag),
        ("busy workdir", {"workdir": str(root / "full")}, "empty directory"),
        ("workdir inside repo", {"workdir": str(source / "inner")}, "inside --repo"),
        ("workdir is the repo", {"workdir": str(source)}, "inside --repo"),
    ]
    for name, changes, want in cases:
        message = refusal(_args(source, ticket, **changes), "claude")
        check("refuses " + name, want in (message or ""), True)
    missing_claude = refusal(_args(source, ticket), None) or ""
    check("refuses missing claude", "not found" in missing_claude, True)
    check("accepts an empty workdir", refusal(_args(source, ticket, workdir=str(root / "empty")),
                                              "claude"), None)
    check("accepts a new workdir", refusal(_args(source, ticket, workdir=str(root / "new")),
                                           "claude"), None)
    saved = os.getcwd()
    os.chdir(str(source))
    try:
        inside = refusal(_args(Path("."), ticket, workdir="inner"), "claude")
        outside = refusal(_args(Path("."), ticket, workdir="../relative-new"), "claude")
    finally:
        os.chdir(saved)
    link = root / "link"
    try:
        os.symlink(str(source), str(link), target_is_directory=True)
    except (OSError, NotImplementedError):
        link = None
    if link is not None:
        reached = refusal(_args(source, ticket, workdir=str(link / "inner")), "claude")
        check("workdir reaching the repo by a symlink is refused",
              "inside --repo" in (reached or ""), True)
    check("relative workdir inside repo is refused", "inside --repo" in (inside or ""), True)
    check("relative workdir outside repo is accepted", outside, None)
    sink = io.StringIO()
    with contextlib.redirect_stderr(sink):
        code = main(["compare.py", "--repo", str(root / "empty"), "--prompt-file", str(ticket),
                     "--check", "true", "--max-budget-usd", "1"])
    check("main exits 2 on refusal", (code, "not a git repository" in sink.getvalue()),
          (EXIT_REFUSED, True))
    for name, extra in (("no flags", []), ("bypass mode", [
            "--repo", str(source), "--prompt-file", str(ticket), "--check", "true",
            "--max-budget-usd", "1", "--permission-mode", "bypassPermissions"])):
        with contextlib.redirect_stderr(io.StringIO()):
            try:
                parse_args(extra)
                code = None
            except SystemExit as stop:
                code = stop.code
        check("parse exits 2 for " + name, code, EXIT_REFUSED)


def selftest() -> int:
    """Run both arms against a stub claude in temp repositories; no paid call, no network."""
    failures: List[str] = []
    cases = [0]

    def check(name: str, got: object, want: object) -> None:
        cases[0] += 1
        if got != want:
            failures.append("FAIL %s: want %r, got %r" % (name, want, got))

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _make_source(root)
        (root / "ticket.md").write_text("Make the thing.\n", encoding="utf-8")
        (root / "stub.py").write_text(STUB, encoding="utf-8")
        (root / "filter.py").write_text(FILTER_PROBE % str(root / "filter-ran"), encoding="utf-8")
        (root / "ssh.py").write_text(SSH_PROBE % str(root / "ssh-ran"), encoding="utf-8")
        (root / "probe.py").write_text(FSMONITOR_PROBE % str(root / "fsmonitor-ran"),
                                       encoding="utf-8")
        _argv_checks(check)
        _run_checks(root, check)
        _verdict_checks(root, check)
        _failure_checks(root, check)
        _environment_checks(root, check)
        _check_function_checks(root, check)
        _refusal_checks(root, check)
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return EXIT_SELFTEST_FAILED
    print("bossa compare selftest: %d cases passed" % cases[0])
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv))
