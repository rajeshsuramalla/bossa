#!/usr/bin/env python3
"""PreToolUse guard for the bossa plugin.

1. Destructive git is blocked for every caller.
2. Mutating git is blocked for bossa's own agents except git-ops.
3. The architect, as the main session, gets read-only Bash and must name an allowed
   worker model (BOSSA_WORKER_MODELS, default haiku, sonnet, opus) on every Agent call,
   unless CLAUDE_CODE_SUBAGENT_MODEL_FORCE is on: Claude Code then takes the choice away.

Exit 0 allows, exit 2 blocks with the reason on stderr. Unreadable input fails open.

BOSSA_HOST=copilot or codex: those PreToolUse payloads carry no agent identity, so only
rule 1 applies, to every Bash call, and a block also prints the host's deny JSON on stdout.
"""
import json
import os
import re
import sys
from typing import Dict, List, Optional, Tuple

EXIT_ALLOW = 0
EXIT_BLOCK = 2
EXIT_SELFTEST_FAILED = 1

PLUGIN = "bossa"
HOST_ENV = "BOSSA_HOST"
HOST_CLAUDE = "claude"
HOST_COPILOT = "copilot"
HOST_CODEX = "codex"
HOSTS = (HOST_CLAUDE, HOST_COPILOT, HOST_CODEX)
GIT_OPS = ("git-ops", PLUGIN + ":git-ops")
ARCHITECT = ("architect", PLUGIN + ":architect")
BARE_AGENTS = (
    "architect",
    "scout",
    "implementer",
    "hard-implementer",
    "code-reviewer",
    "security-reviewer",
    "git-ops",
)
WORKER_MODELS_ENV = "BOSSA_WORKER_MODELS"
DEFAULT_WORKER_MODELS = ("haiku", "sonnet", "opus")
FORCE_MODEL_ENV = "CLAUDE_CODE_SUBAGENT_MODEL_FORCE"
FORCE_OFF_VALUES = ("", "0", "false", "no", "off")

# Known ceiling: wrappers with options (env -i, sudo -u), bash -c and eval are not unwrapped.
LINE_CONTINUATION = re.compile(r"\\\r?\n")
BLANKS = re.compile(r"[ \t]+")
QUOTED_OR_WORD = r"""(?:"[^"]*"|'[^']*'|\S+)"""
ASSIGNMENT = r"""[A-Za-z_]\w*=(?:"[^"]*"|'[^']*'|\S*)"""
WRAPPERS = re.compile(
    r"(^|[;&|(`]) *(?:(?:" + ASSIGNMENT + r"|env|command|sudo) +)+", re.MULTILINE
)

# Git global options that may sit between `git` and the subcommand.
GIT_OPTION = (
    r"(?:-[Cc] +" + QUOTED_OR_WORD
    + r"|--(?:git-dir|work-tree|namespace) +" + QUOTED_OR_WORD
    + r"|--[a-z][a-z-]*(?:=(?:\"[^\"]*\"|'[^']*'|\S*))?)"
)
GIT = r"git(?: +" + GIT_OPTION + r")* +"
COMMAND_START = r"(?:^|[;&|(`] *)"
SUBCOMMAND_END = r"(?=[\s;&|)`]|$)"
DESTRUCTIVE = re.compile(
    COMMAND_START
    + GIT
    + r"(?:push(?: .*)? (?:--force[a-z-]*(?:=\S*)?|--mirror|-[a-z]*f[a-z]*|\+\S+)"
    + r"|reset(?: .*)? --hard"
    + r"|clean"
    + r"|(?:commit|push)(?: .*)? --no-verify)"
    + SUBCOMMAND_END,
    re.MULTILINE,
)
GIT_WRITE = re.compile(
    COMMAND_START
    + GIT
    + r"(?:add|commit|push|pull|fetch|merge|rebase|cherry-pick|revert|reset|checkout"
    + r"|switch|restore|stash|tag|rm|mv|apply|am|worktree"
    + r"|branch +(?:-[dDmM]|--delete|--move))"
    + SUBCOMMAND_END,
    re.MULTILINE,
)
CHAINING = re.compile(r"[;&|`<>\r\n]|\$\(|--output")
ARCHITECT_BASH = re.compile(r"(?:git (?:status|diff|log|show|blame)|ls|pwd)(?: |$)")

BLOCK_DESTRUCTIVE = "force push, reset --hard, clean and --no-verify are never allowed."
BLOCK_GIT_WRITE = "only git-ops may change git state. Report back so the architect can delegate it."
BLOCK_MODEL = "name the worker's model on every Agent call, sized to the task: one of %s."
BLOCK_CHAINING = "one read-only command, no chaining or redirection."
BLOCK_ARCHITECT_BASH = (
    "architect Bash is limited to git status, diff, log, show, blame, ls, pwd. "
    "Use scout, a reviewer or git-ops."
)


def _text(source: Dict, key: str) -> str:
    """Return source[key] as a string, or an empty string when absent."""
    value = source.get(key)
    return "" if value is None else str(value)


def _is_bossa_agent(agent_type: str) -> bool:
    """Tell this plugin's agents from other plugins' and the user's own."""
    return agent_type.startswith(PLUGIN + ":") or agent_type in BARE_AGENTS


def _collapse(command: str) -> str:
    """Join continued lines and squeeze runs of blanks so patterns see one spacing."""
    return BLANKS.sub(" ", LINE_CONTINUATION.sub("", command)).strip()


def _unwrap(command: str) -> str:
    """Drop VAR=val, env, command and sudo prefixes that hide a git command."""
    return WRAPPERS.sub(r"\1", command)


def _host() -> str:
    """Return the host named by BOSSA_HOST; an unset or unknown value means Claude Code."""
    host = os.environ.get(HOST_ENV, HOST_CLAUDE)
    return host if host in HOSTS else HOST_CLAUDE


def _worker_models() -> Tuple[str, ...]:
    """Return the allowed worker models: BOSSA_WORKER_MODELS when it names any, else the default."""
    names = (name.strip().lower() for name in os.environ.get(WORKER_MODELS_ENV, "").split(","))
    return tuple(name for name in names if name) or DEFAULT_WORKER_MODELS


def _model_forced() -> bool:
    """Tell whether Claude Code forces one model on every subagent, so the call cannot name one."""
    return os.environ.get(FORCE_MODEL_ENV, "").strip().lower() not in FORCE_OFF_VALUES


def _deny_json(host: str, reason: str) -> str:
    """Return the stdout JSON that makes the host deny the tool call, or "" for Claude Code."""
    if host == HOST_COPILOT:
        return json.dumps({"permissionDecision": "deny", "permissionDecisionReason": reason})
    if host == HOST_CODEX:
        return json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        )
    return ""


def check(event: Dict, host: str = HOST_CLAUDE) -> Optional[str]:
    """Return the reason to block this tool call, or None to allow it."""
    tool = _text(event, "tool_name")
    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        raise ValueError("tool_input is not an object")
    agent_id = _text(event, "agent_id")
    agent_type = _text(event, "agent_type")
    command = _collapse(_text(tool_input, "command"))

    if tool == "Bash":
        git_view = _unwrap(command)
        if DESTRUCTIVE.search(git_view):
            return BLOCK_DESTRUCTIVE
        if host != HOST_CLAUDE:
            return None
        if _is_bossa_agent(agent_type) and agent_type not in GIT_OPS:
            if GIT_WRITE.search(git_view):
                return BLOCK_GIT_WRITE

    if host != HOST_CLAUDE or agent_id or agent_type not in ARCHITECT:
        return None

    if tool == "Agent":
        allowed = _worker_models()
        if not _model_forced() and _text(tool_input, "model").strip().lower() not in allowed:
            return BLOCK_MODEL % ", ".join(allowed)
    elif tool == "Bash":
        if CHAINING.search(command):
            return BLOCK_CHAINING
        if not ARCHITECT_BASH.match(command):
            return BLOCK_ARCHITECT_BASH
    return None


def evaluate(raw: str, host: str = HOST_CLAUDE) -> Tuple[int, str, str]:
    """Turn raw hook input into an exit code, a stderr message and a stdout deny payload."""
    try:
        event = json.loads(raw)
        if not isinstance(event, dict):
            raise ValueError("hook input is not a JSON object")
        reason = check(event, host)
    except ValueError as error:
        return EXIT_ALLOW, "bossa guard: unreadable hook input (%s); allowing" % error, ""
    if reason:
        message = "Blocked: " + reason
        return EXIT_BLOCK, message, _deny_json(host, message)
    return EXIT_ALLOW, "", ""


def _call(tool: str, agent_type: str = "", agent_id: str = "", **tool_input: str) -> str:
    return json.dumps(
        {
            "tool_name": tool,
            "agent_type": agent_type,
            "agent_id": agent_id,
            "tool_input": tool_input,
        }
    )


def _selftest_cases() -> List[Tuple[str, str, int]]:
    def bash(command: str, agent_type: str = "", agent_id: str = "") -> str:
        return _call("Bash", agent_type, agent_id, command=command)

    def spawn(agent_type: str, **tool_input: str) -> str:
        return _call("Agent", agent_type, **tool_input)

    def agent_call(model: object) -> str:
        agent_type = PLUGIN + ":architect"
        return json.dumps(
            {"tool_name": "Agent", "agent_type": agent_type, "tool_input": {"model": model}}
        )

    architect = PLUGIN + ":architect"
    scout = "scout"
    ops = "git-ops"
    other = "other-plugin:worker"
    return [
        ("force push, any caller", bash("git push origin x -f", "implementer"), EXIT_BLOCK),
        ("reset --hard, plain session", bash("git reset --hard HEAD~1"), EXIT_BLOCK),
        ("--no-verify, even for git-ops", bash("git commit --no-verify", ops), EXIT_BLOCK),
        ("git clean, namespaced git-ops", bash("git clean -fd", PLUGIN + ":git-ops"), EXIT_BLOCK),
        ("force push behind -C", bash("git -C . push --force", ops), EXIT_BLOCK),
        ("push +ref", bash("git push origin +main", ops), EXIT_BLOCK),
        ("push bundled -uf", bash("git push -uf origin x", ops), EXIT_BLOCK),
        ("push --force-with-lease=", bash("git push --force-with-lease=main:abc", ops), EXIT_BLOCK),
        ("push --mirror", bash("git push --mirror", ops), EXIT_BLOCK),
        ("reset flags before --hard", bash("git reset HEAD~1 --hard", ops), EXIT_BLOCK),
        ("commit message mentions -n", bash('git commit -m "fix -n flag"', ops), EXIT_ALLOW),
        ("clean behind VAR=val", bash("FOO=1 git clean -fd", ops), EXIT_BLOCK),
        ("clean named in a message", bash("git commit -m 'git clean up docs'", ops), EXIT_ALLOW),
        ("grep for git clean", bash('grep -rn "git clean"', scout), EXIT_ALLOW),
        ("commit by namespaced worker", bash("git commit", PLUGIN + ":implementer"), EXIT_BLOCK),
        ("commit by bare worker", bash("git commit -m x", "implementer"), EXIT_BLOCK),
        ("commit chained after cd", bash("cd x && git commit -m y", scout), EXIT_BLOCK),
        ("commit by namespaced scout", bash("git commit", PLUGIN + ":scout"), EXIT_BLOCK),
        ("commit by bare scout", bash("git commit", scout), EXIT_BLOCK),
        ("commit after line continuation", bash("git \\\ncommit", scout), EXIT_BLOCK),
        ("commit with a tab", bash("git\tcommit", scout), EXIT_BLOCK),
        ("commit behind VAR=val", bash("GIT_EDITOR=true git commit", scout), EXIT_BLOCK),
        ("commit behind env", bash("env git commit", scout), EXIT_BLOCK),
        ("commit behind sudo", bash("sudo git commit", scout), EXIT_BLOCK),
        ("commit behind command", bash("command git commit", scout), EXIT_BLOCK),
        ("commit behind VAR=val after &&", bash("cd x && FOO=1 git commit", scout), EXIT_BLOCK),
        ("commit after --opt=val", bash("git --git-dir=.git commit", scout), EXIT_BLOCK),
        ("commit after --opt flag", bash("git --no-pager commit", scout), EXIT_BLOCK),
        ("commit after --opt value", bash("git --git-dir .git commit", scout), EXIT_BLOCK),
        ("commit after quoted -C", bash('git -C "my repo" commit', scout), EXIT_BLOCK),
        ("commit after quoted -c", bash("git -c 'a.b=c d' commit", scout), EXIT_BLOCK),
        ("commit ended by semicolon", bash("git commit;ls", scout), EXIT_BLOCK),
        ("commit in a subshell", bash("(git commit)", scout), EXIT_BLOCK),
        ("stash list is still stash", bash("git stash list", scout), EXIT_BLOCK),
        ("worker reads git log", bash("git log --oneline", scout), EXIT_ALLOW),
        ("worker reads status behind -C", bash("git -C x status", scout), EXIT_ALLOW),
        ("worker lists branches", bash("git branch", scout), EXIT_ALLOW),
        ("commit by other plugin agent", bash("git commit", other), EXIT_ALLOW),
        ("force push, other plugin agent", bash("git push -f", other), EXIT_BLOCK),
        ("commit by bare git-ops", bash("git commit -m x", ops), EXIT_ALLOW),
        ("commit by namespaced git-ops", bash("git commit -m x", PLUGIN + ":git-ops"), EXIT_ALLOW),
        ("commit by plain session", bash("git commit -m x"), EXIT_ALLOW),
        ("worker runs tests", bash("npm test", PLUGIN + ":implementer"), EXIT_ALLOW),
        ("architect git status", bash("git status --short", architect), EXIT_ALLOW),
        ("bare architect ls", bash("ls -la", "architect"), EXIT_ALLOW),
        ("architect pipe", bash("git diff | head", architect), EXIT_BLOCK),
        ("architect newline chain", bash("git status\nrm -rf x", architect), EXIT_BLOCK),
        ("architect continued pipe", bash("git status \\\n| head", architect), EXIT_BLOCK),
        ("architect redirect", bash("git log > out.txt", architect), EXIT_BLOCK),
        ("architect substitution", bash("ls $(pwd)", architect), EXIT_BLOCK),
        ("architect env prefix", bash("env git status", architect), EXIT_BLOCK),
        ("architect off-list command", bash("npm test", architect), EXIT_BLOCK),
        ("architect as subagent", bash("npm test", architect, agent_id="a1"), EXIT_ALLOW),
        ("architect omits model", spawn(architect), EXIT_BLOCK),
        ("bare architect omits model", spawn("architect"), EXIT_BLOCK),
        ("architect passes sonnet", spawn(architect, model="sonnet"), EXIT_ALLOW),
        ("architect passes opus", spawn(architect, model="opus"), EXIT_ALLOW),
        ("architect passes haiku", spawn(architect, model="haiku"), EXIT_ALLOW),
        ("architect passes Sonnet padded", spawn(architect, model=" Sonnet "), EXIT_ALLOW),
        ("architect passes fable", spawn(architect, model="fable"), EXIT_BLOCK),
        ("architect passes full opus id", spawn(architect, model="claude-opus-5-5"), EXIT_BLOCK),
        ("architect passes inherit", spawn(architect, model="inherit"), EXIT_BLOCK),
        ("architect passes null model", agent_call(None), EXIT_BLOCK),
        ("architect passes list model", agent_call(["sonnet"]), EXIT_BLOCK),
        ("architect passes number model", agent_call(5), EXIT_BLOCK),
        ("architect subagent omits model", _call("Agent", architect, "a1"), EXIT_ALLOW),
        ("worker omits model", spawn(PLUGIN + ":implementer"), EXIT_ALLOW),
        ("plain session omits model", spawn(""), EXIT_ALLOW),
        ("worker passes opus", spawn(PLUGIN + ":implementer", model="opus"), EXIT_ALLOW),
        ("input is not JSON", "not json", EXIT_ALLOW),
        ("input is a JSON list", "[1, 2]", EXIT_ALLOW),
    ]


def _host_cases() -> List[Tuple[str, str, str, int, str]]:
    """Return (name, host, input, exit code, stdout) cases for the Copilot and Codex modes."""
    deny = "Blocked: " + BLOCK_DESTRUCTIVE
    copilot_json = _deny_json(HOST_COPILOT, deny)
    codex_json = _deny_json(HOST_CODEX, deny)
    force_push = _call("Bash", command="git push --force origin main")
    worker_commit = _call("Bash", "implementer", command="git commit -m x")
    architect_pipe = _call("Bash", "architect", command="git diff | head")
    architect_no_model = _call("Agent", "architect")
    return [
        ("claude block prints no stdout", HOST_CLAUDE, force_push, EXIT_BLOCK, ""),
        ("copilot destructive deny json", HOST_COPILOT, force_push, EXIT_BLOCK, copilot_json),
        ("copilot worker commit allowed", HOST_COPILOT, worker_commit, EXIT_ALLOW, ""),
        ("copilot architect pipe allowed", HOST_COPILOT, architect_pipe, EXIT_ALLOW, ""),
        ("codex destructive deny json", HOST_CODEX, force_push, EXIT_BLOCK, codex_json),
        ("codex worker commit allowed", HOST_CODEX, worker_commit, EXIT_ALLOW, ""),
        ("codex architect pipe allowed", HOST_CODEX, architect_pipe, EXIT_ALLOW, ""),
        ("copilot architect omits model", HOST_COPILOT, architect_no_model, EXIT_ALLOW, ""),
        ("codex architect omits model", HOST_CODEX, architect_no_model, EXIT_ALLOW, ""),
    ]


def _host_env_cases() -> List[Tuple[str, Optional[str], str]]:
    """Return (name, BOSSA_HOST value or None for unset, expected host) cases."""
    return [
        ("host unset is claude", None, HOST_CLAUDE),
        ("host copilot is read", HOST_COPILOT, HOST_COPILOT),
        ("unknown host is claude", "bogus", HOST_CLAUDE),
    ]


def _worker_model_cases() -> List[Tuple[str, Optional[str], str, int]]:
    """Return (name, BOSSA_WORKER_MODELS value or None for unset, model, exit code) cases."""
    return [
        ("env list allows fable", "sonnet, Fable", "fable", EXIT_ALLOW),
        ("env list blocks opus", "sonnet, Fable", "opus", EXIT_BLOCK),
        ("blank env keeps default, opus", " , ", "opus", EXIT_ALLOW),
        ("blank env keeps default, fable", " , ", "fable", EXIT_BLOCK),
    ]


def _forced_model_cases() -> List[Tuple[str, Optional[str], int]]:
    """Return (name, CLAUDE_CODE_SUBAGENT_MODEL_FORCE value or None, exit code) for no model."""
    return [
        ("force on skips model rule", "1", EXIT_ALLOW),
        ("force TRUE skips model rule", " TRUE ", EXIT_ALLOW),
        ("force 0 keeps model rule", "0", EXIT_BLOCK),
        ("force off keeps model rule", "Off", EXIT_BLOCK),
        ("force blank keeps model rule", " ", EXIT_BLOCK),
        ("force unset keeps model rule", None, EXIT_BLOCK),
    ]


def selftest() -> int:
    """Run the built-in cases and report how many pass."""
    failures = []
    saved_models = os.environ.pop(WORKER_MODELS_ENV, None)
    saved_force = os.environ.pop(FORCE_MODEL_ENV, None)
    cases = _selftest_cases()
    for name, raw, expected in cases:
        code, _, _ = evaluate(raw)
        if code != expected:
            failures.append("FAIL %s: want exit %d, got %d" % (name, expected, code))
    host_cases = _host_cases()
    for name, host, raw, expected, expected_stdout in host_cases:
        code, _, stdout = evaluate(raw, host)
        if code != expected or stdout != expected_stdout:
            failures.append(
                "FAIL %s: want exit %d and %r, got %d and %r"
                % (name, expected, expected_stdout, code, stdout)
            )
    env_cases = _host_env_cases()
    saved = os.environ.pop(HOST_ENV, None)
    for name, value, expected_host in env_cases:
        os.environ.pop(HOST_ENV, None)
        if value is not None:
            os.environ[HOST_ENV] = value
        if _host() != expected_host:
            failures.append("FAIL %s: want %s, got %s" % (name, expected_host, _host()))
    os.environ.pop(HOST_ENV, None)
    if saved is not None:
        os.environ[HOST_ENV] = saved
    model_cases = _worker_model_cases()
    for name, value, model, expected in model_cases:
        os.environ.pop(WORKER_MODELS_ENV, None)
        if value is not None:
            os.environ[WORKER_MODELS_ENV] = value
        code, _, _ = evaluate(_call("Agent", PLUGIN + ":architect", model=model))
        if code != expected:
            failures.append("FAIL %s: want exit %d, got %d" % (name, expected, code))
    os.environ.pop(WORKER_MODELS_ENV, None)
    if saved_models is not None:
        os.environ[WORKER_MODELS_ENV] = saved_models
    force_cases = _forced_model_cases()
    for name, value, expected in force_cases:
        os.environ.pop(FORCE_MODEL_ENV, None)
        if value is not None:
            os.environ[FORCE_MODEL_ENV] = value
        code, _, _ = evaluate(_call("Agent", PLUGIN + ":architect"))
        if code != expected:
            failures.append("FAIL %s: want exit %d, got %d" % (name, expected, code))
    os.environ.pop(FORCE_MODEL_ENV, None)
    if saved_force is not None:
        os.environ[FORCE_MODEL_ENV] = saved_force
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return EXIT_SELFTEST_FAILED
    total = len(cases) + len(host_cases) + len(env_cases) + len(model_cases) + len(force_cases)
    print("bossa guard selftest: %d cases passed" % total)
    return EXIT_ALLOW


def main(argv: List[str]) -> int:
    """Read one PreToolUse event from stdin; print the verdict and exit with its code."""
    if "--selftest" in argv[1:]:
        return selftest()
    code, message, stdout = evaluate(sys.stdin.buffer.read().decode("utf-8", "replace"), _host())
    if stdout:
        print(stdout)
    if message:
        print(message, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
