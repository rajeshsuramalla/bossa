#!/usr/bin/env python3
"""PreToolUse guard for the bossa plugin.

1. Destructive git is blocked for every caller.
2. Mutating git is blocked for bossa's own agents except git-ops.
3. The architect, as the main session, gets read-only Bash and must name a worker model
   and effort that BOSSA_LEVEL (standard, high, max; default high) allows on every Agent
   call. BOSSA_WORKER_MODELS replaces the level's model list. Effort is optional only
   while BOSSA_LEVEL is unset. CLAUDE_CODE_SUBAGENT_MODEL_FORCE skips the model rule.
4. The architect, as the main session, may not use Edit, Write, MultiEdit or NotebookEdit.

BOSSA_ARCHITECT=hands-on (the user's opt-in; delegate is the default) lifts rule 2 and the
read-only Bash of rule 3 for the architect's main session, and lets it edit any file but a
rule file. Rule 1 and the Agent rules still apply.

An allowed architect Agent call gets its description prefixed with the worker's model and
effort through updatedInput.

Exit 0 allows, exit 2 blocks with the reason on stderr. Unreadable input fails open.

BOSSA_HOST=copilot or codex: those PreToolUse payloads carry no agent identity, so only
rule 1 applies, to every Bash call, and a block also prints the host's deny JSON on stdout.
"""
import json
import os
import posixpath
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
LEVEL_ENV = "BOSSA_LEVEL"
DEFAULT_LEVEL = "high"
# level -> (allowed worker models, allowed efforts)
LEVELS: Dict[str, Tuple[Tuple[str, ...], Tuple[str, ...]]] = {
    "standard": (("haiku", "sonnet"), ("low", "medium", "high")),
    DEFAULT_LEVEL: (("haiku", "sonnet", "opus"), ("low", "medium", "high", "xhigh")),
    "max": (("haiku", "sonnet", "opus"), ("low", "medium", "high", "xhigh", "max")),
}
FORCE_MODEL_ENV = "CLAUDE_CODE_SUBAGENT_MODEL_FORCE"
FORCE_OFF_VALUES = ("", "0", "false", "no", "off")
LABEL_SEPARATOR = " \u00b7 "
LABEL_FORMAT = "[%s]"
ARCHITECT_MODE_ENV = "BOSSA_ARCHITECT"
HANDS_ON = "hands-on"
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
EDIT_PATH_KEYS = ("file_path", "notebook_path")
# Path parts that make a file one of the rules the work is judged by, at any depth.
# Known ceiling: matched by name in any case, symlinks not followed; hands-on Bash can write anyway.
RULE_PATH_PARTS = (
    "CLAUDE.md",
    "CLAUDE.local.md",
    ".mcp.json",
    "AGENTS.md",
    "REVIEW.md",
    "CODEOWNERS",
    ".github/copilot-instructions.md",
    ".claude",
    ".github/agents",
    ".github/instructions",
)

# Known ceiling: wrappers with options (env -i, sudo -u), bash -c and eval are not unwrapped.
# Nor caught: time, exec, nice and xargs prefixes, { git ...; }, then git, -c core.hooksPath=.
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
GIT_OPTIONS = r"(?: +" + GIT_OPTION + r")* +"
GIT = r"git" + GIT_OPTIONS
# Also \git, /usr/bin/git, 'git' and "git": each runs git, and every caller meets this check.
ANY_GIT = r"""(?:\\|[^\s;&|(`'"]*/)?(?:git|'git'|"git")""" + GIT_OPTIONS
# One shell word, quotes kept whole, so a -n inside a quoted commit message is no flag.
SHELL_WORD = r"""(?:[^\s"';&|)`]|"[^"]*"|'[^']*')+"""
COMMAND_START = r"(?:^|[;&|(`] *)"
SUBCOMMAND_END = r"(?=[\s;&|)`]|$)"
DESTRUCTIVE = re.compile(
    COMMAND_START
    + ANY_GIT
    + r"(?:push(?: .*)? (?:--force[a-z-]*(?:=\S*)?|--mirror|-[a-z]*f[a-z]*|\+\S+)"
    + r"|reset(?: .*)? --hard"
    + r"|clean"
    + r"|(?:commit|push)(?: .*)? --no-verify"
    # commit -n is --no-verify; flags before it in a cluster are the ones that take no value.
    + r"|commit(?: +" + SHELL_WORD + r")*? +-[aeiopqsvz]*n\S*)"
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

BLOCK_DESTRUCTIVE = (
    "force push, reset --hard, clean and --no-verify are never allowed. "
    "Say in your report what you needed it for."
)
BLOCK_GIT_WRITE = "only git-ops may change git state. Report back so the architect can delegate it."
BLOCK_LEVEL = (
    "BOSSA_LEVEL is %r; it must be one of %s. "
    "Ask the user to fix or unset it: no worker can start until then."
)
BLOCK_MODEL = "level %s allows models %s and effort %s; name both on the Agent call."
BLOCK_EFFORT = "level %s allows effort %s; name it on the Agent call."
BLOCK_CHAINING = (
    "one read-only command, no chaining or redirection. Send scout for pipes, tests or builds."
)
BLOCK_ARCHITECT_BASH = (
    "architect Bash is limited to git status, diff, log, show, blame, ls, pwd. "
    "Use scout, a reviewer or git-ops."
)
BLOCK_ARCHITECT_EDIT = (
    "the architect delegates edits to a worker. Only the user can turn on hands-on mode, "
    "with BOSSA_ARCHITECT=hands-on in the environment."
)
BLOCK_RULE_FILE = (
    "%s is a rule file: it judges the work, so hands-on mode never edits it. "
    "Delegate it only when the user's own message calls for that change."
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


def _level() -> Tuple[str, bool]:
    """Return BOSSA_LEVEL stripped and lower-cased, and whether it was set explicitly."""
    raw = os.environ.get(LEVEL_ENV, "").strip().lower()
    return raw or DEFAULT_LEVEL, bool(raw)


def _worker_models(level: str) -> Tuple[str, ...]:
    """Return the allowed worker models: BOSSA_WORKER_MODELS when it names any, else the level's."""
    names = (name.strip().lower() for name in os.environ.get(WORKER_MODELS_ENV, "").split(","))
    return tuple(name for name in names if name) or LEVELS[level][0]


def _model_forced() -> bool:
    """Tell whether Claude Code forces one model on every subagent, so the call cannot name one."""
    return os.environ.get(FORCE_MODEL_ENV, "").strip().lower() not in FORCE_OFF_VALUES


def _hands_on() -> bool:
    """Tell whether BOSSA_ARCHITECT, trimmed and in any case, is hands-on; anything else is off."""
    return os.environ.get(ARCHITECT_MODE_ENV, "").strip().lower() == HANDS_ON


def _is_rule_file(path: str) -> bool:
    """Tell whether a path, absolute or relative, names a rule file or a file in a rule folder."""
    # Lower-cased: on macOS and Windows claude.md and .Claude/ are the same files as the rules.
    wrapped = "/%s/" % posixpath.normpath(path.replace("\\", "/")).lower()
    return any("/%s/" % part.lower() in wrapped for part in RULE_PATH_PARTS)


def _check_edit(tool_input: Dict) -> Optional[str]:
    """Return the reason to block an architect edit, or None when hands-on mode allows it."""
    if not _hands_on():
        return BLOCK_ARCHITECT_EDIT
    for key in EDIT_PATH_KEYS:
        path = tool_input.get(key)
        if path is None:
            continue
        # A path that is not a string is unreadable input: evaluate() fails open, as for Bash.
        if not isinstance(path, str):
            raise ValueError("%s is not a string" % key)
        if _is_rule_file(path):
            return BLOCK_RULE_FILE % path
    return None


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


def _check_spawn(tool_input: Dict) -> Optional[str]:
    """Return the reason to block an architect Agent call that breaks the level, or None."""
    level, explicit = _level()
    if level not in LEVELS:
        return BLOCK_LEVEL % (level, ", ".join(LEVELS))
    models = _worker_models(level)
    efforts = LEVELS[level][1]
    if not _model_forced() and _text(tool_input, "model").strip().lower() not in models:
        return BLOCK_MODEL % (level, ", ".join(models), ", ".join(efforts))
    effort = _text(tool_input, "effort").strip().lower()
    if (effort and effort not in efforts) or (not effort and explicit):
        return BLOCK_EFFORT % (level, ", ".join(efforts))
    return None


def _is_architect_session(event: Dict, host: str) -> bool:
    """Tell whether the event comes from the architect running as the main Claude Code session."""
    return (
        host == HOST_CLAUDE
        and not _text(event, "agent_id")
        and _text(event, "agent_type") in ARCHITECT
    )


def _labelled_description(tool_input: Dict) -> Optional[str]:
    """Return the Agent description prefixed with the worker's model and effort, or None."""
    # The force variable is a flag, not a model name, so a forced call names no model.
    model = "" if _model_forced() else _text(tool_input, "model").strip().lower()
    effort = _text(tool_input, "effort").strip().lower()
    parts = [part for part in (model, effort) if part]
    if not parts:
        return None
    label = LABEL_FORMAT % LABEL_SEPARATOR.join(parts)
    description = _text(tool_input, "description")
    if description.startswith(label):
        return None
    return label + " " + description if description.strip() else label


def _relabel(event: Dict, host: str) -> str:
    """Return the stdout JSON that labels an allowed architect Agent call, or "" to leave it."""
    if _text(event, "tool_name") != "Agent" or not _is_architect_session(event, host):
        return ""
    tool_input = event.get("tool_input") or {}
    description = _labelled_description(tool_input)
    if description is None:
        return ""
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "updatedInput": {**tool_input, "description": description},
            }
        }
    )


def check(event: Dict, host: str = HOST_CLAUDE) -> Optional[str]:
    """Return the reason to block this tool call, or None to allow it."""
    tool = _text(event, "tool_name")
    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        raise ValueError("tool_input is not an object")
    agent_type = _text(event, "agent_type")
    command = _collapse(_text(tool_input, "command"))

    if tool == "Bash":
        git_view = _unwrap(command)
        if DESTRUCTIVE.search(git_view):
            return BLOCK_DESTRUCTIVE
        if host != HOST_CLAUDE:
            return None
        if _hands_on() and _is_architect_session(event, host):
            return None
        if _is_bossa_agent(agent_type) and agent_type not in GIT_OPS:
            if GIT_WRITE.search(git_view):
                return BLOCK_GIT_WRITE

    if not _is_architect_session(event, host):
        return None

    if tool == "Agent":
        return _check_spawn(tool_input)
    if tool in EDIT_TOOLS:
        return _check_edit(tool_input)
    if tool == "Bash":
        if CHAINING.search(command):
            return BLOCK_CHAINING
        if not ARCHITECT_BASH.match(command):
            return BLOCK_ARCHITECT_BASH
    return None


def evaluate(raw: str, host: str = HOST_CLAUDE) -> Tuple[int, str, str]:
    """Turn raw hook input into an exit code, a stderr message and a stdout payload."""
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
    return EXIT_ALLOW, "", _relabel(event, host)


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
        ("commit -n", bash("git commit -n -m x", ops), EXIT_BLOCK),
        ("commit -n after the message", bash("git commit -m x -n", ops), EXIT_BLOCK),
        ("commit -nm cluster", bash('git commit -nm "x"', ops), EXIT_BLOCK),
        ("commit -anm cluster", bash("git commit -anm x", ops), EXIT_BLOCK),
        ("commit -mn is a message", bash("git commit -mn", ops), EXIT_ALLOW),
        ("message with -n, single quotes", bash("git commit -m 'skip -n here'", ops), EXIT_ALLOW),
        ("message with -n, glued quote", bash('git commit -m"a -n b"', ops), EXIT_ALLOW),
        ("-n in a piped command", bash("git commit -m x | grep -n y", ops), EXIT_ALLOW),
        ("push -n is a dry run", bash("git push -n origin x", ops), EXIT_ALLOW),
        ("force push via \\git", bash("\\git push -f", ops), EXIT_BLOCK),
        ("force push via /usr/bin/git", bash("/usr/bin/git push --force", ops), EXIT_BLOCK),
        ("reset via ./git", bash("./git reset --hard", ops), EXIT_BLOCK),
        ("clean via 'git'", bash("'git' clean -fd", ops), EXIT_BLOCK),
        ('no-verify via "git"', bash('"git" commit --no-verify', ops), EXIT_BLOCK),
        ("commit -n via /usr/bin/git", bash("/usr/bin/git commit -n", ops), EXIT_BLOCK),
        ("/usr/bin/git behind sudo", bash("sudo /usr/bin/git push -f", ops), EXIT_BLOCK),
        ("path ending in git is a word", bash("ls a/git clean", scout), EXIT_ALLOW),
        ("plain /usr/bin/git commit", bash("/usr/bin/git commit -m x", ops), EXIT_ALLOW),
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


def _level_cases() -> List[Tuple[str, Dict[str, str], str, str, int]]:
    """Return (name, env, host, input, exit code) cases for BOSSA_LEVEL and its neighbours."""
    architect = PLUGIN + ":architect"

    def agent(**tool_input: object) -> str:
        return json.dumps(
            {"tool_name": "Agent", "agent_type": architect, "tool_input": tool_input}
        )

    def case(name: str, env: Dict[str, str], raw: str, expected: int, host: str = HOST_CLAUDE):
        return name, env, host, raw, expected

    unset: Dict[str, str] = {}
    standard = {LEVEL_ENV: "standard"}
    explicit_high = {LEVEL_ENV: "high"}
    ceiling = {LEVEL_ENV: "max"}
    bogus = {LEVEL_ENV: "standrad"}
    listed = {LEVEL_ENV: "standard", WORKER_MODELS_ENV: "sonnet,fable"}
    forced = {LEVEL_ENV: "standard", FORCE_MODEL_ENV: "1"}
    return [
        case("unset: sonnet, no effort", unset, agent(model="sonnet"), EXIT_ALLOW),
        case("unset: opus xhigh", unset, agent(model="opus", effort="xhigh"), EXIT_ALLOW),
        case("unset: sonnet max", unset, agent(model="sonnet", effort="max"), EXIT_BLOCK),
        case("unset: padded HIGH", unset, agent(model="sonnet", effort=" HIGH "), EXIT_ALLOW),
        case("unset: effort turbo", unset, agent(model="sonnet", effort="turbo"), EXIT_BLOCK),
        case("unset: effort null", unset, agent(model="sonnet", effort=None), EXIT_ALLOW),
        case("unset: effort number", unset, agent(model="sonnet", effort=5), EXIT_BLOCK),
        case("unset: effort true", unset, agent(model="sonnet", effort=True), EXIT_BLOCK),
        case("unset: effort list", unset, agent(model="sonnet", effort=["high"]), EXIT_BLOCK),
        case("blank level is unset", {LEVEL_ENV: " "}, agent(model="sonnet"), EXIT_ALLOW),
        case("standard: sonnet high", standard, agent(model="sonnet", effort="high"), EXIT_ALLOW),
        case("standard: haiku low", standard, agent(model="haiku", effort="low"), EXIT_ALLOW),
        case("standard: opus high", standard, agent(model="opus", effort="high"), EXIT_BLOCK),
        case("standard: sonnet xhigh", standard, agent(model="sonnet", effort="xhigh"), EXIT_BLOCK),
        case("standard: no effort", standard, agent(model="sonnet"), EXIT_BLOCK),
        case("high set: opus xhigh", explicit_high, agent(model="opus", effort="xhigh"), EXIT_ALLOW),
        case("high set: opus max", explicit_high, agent(model="opus", effort="max"), EXIT_BLOCK),
        case("high set: no effort", explicit_high, agent(model="opus"), EXIT_BLOCK),
        case("max: opus max", ceiling, agent(model="opus", effort="max"), EXIT_ALLOW),
        case("max: fable max", ceiling, agent(model="fable", effort="max"), EXIT_BLOCK),
        case("max: no effort", ceiling, agent(model="opus"), EXIT_BLOCK),
        case(
            "padded Standard", {LEVEL_ENV: " Standard "},
            agent(model="opus", effort="high"), EXIT_BLOCK,
        ),
        case(
            "padded Standard allows sonnet", {LEVEL_ENV: " Standard "},
            agent(model="sonnet", effort="high"), EXIT_ALLOW,
        ),
        case("invalid level blocks", bogus, agent(model="sonnet", effort="high"), EXIT_BLOCK),
        case("invalid level, worker", bogus, _call("Agent", PLUGIN + ":implementer"), EXIT_ALLOW),
        case("invalid level, plain session", bogus, _call("Agent"), EXIT_ALLOW),
        case("invalid level, subagent", bogus, _call("Agent", architect, "a1"), EXIT_ALLOW),
        case("list: fable high", listed, agent(model="fable", effort="high"), EXIT_ALLOW),
        case("list: haiku low", listed, agent(model="haiku", effort="low"), EXIT_BLOCK),
        case("list: fable xhigh", listed, agent(model="fable", effort="xhigh"), EXIT_BLOCK),
        case("forced: no model, high", forced, agent(effort="high"), EXIT_ALLOW),
        case("forced: no model, no effort", forced, agent(), EXIT_BLOCK),
        case("forced: no model, xhigh", forced, agent(effort="xhigh"), EXIT_BLOCK),
        case("copilot standard omits both", standard, agent(), EXIT_ALLOW, HOST_COPILOT),
        case("codex standard omits both", standard, agent(), EXIT_ALLOW, HOST_CODEX),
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


def _relabel_cases() -> List[Tuple[str, Dict[str, str], str, str, int, Optional[Dict]]]:
    """Return (name, env, host, input, exit code, expected updatedInput or None) cases."""
    architect = PLUGIN + ":architect"
    fields = {
        "subagent_type": PLUGIN + ":implementer",
        "prompt": "p",
        "model": "sonnet",
        "effort": "high",
        "description": "X",
    }

    def agent(agent_type: str = architect, agent_id: str = "", drop: Tuple[str, ...] = (), **more):
        merged = {key: value for key, value in {**fields, **more}.items() if key not in drop}
        return _call("Agent", agent_type, agent_id, **merged)

    def labelled(description: str, drop: Tuple[str, ...] = (), **more) -> Dict:
        merged = {**fields, **more, "description": description}
        return {key: value for key, value in merged.items() if key not in drop}

    def case(name, raw, updated=None, env=None, host=HOST_CLAUDE, code=EXIT_ALLOW):
        return name, env or {}, host, raw, code, updated

    both = "[sonnet \u00b7 high] X"
    forced = {FORCE_MODEL_ENV: "1"}
    return [
        case("label model and effort", agent(), labelled(both)),
        case(
            "label is lower-cased and trimmed", agent(model=" Sonnet ", effort=" HIGH "),
            labelled(both, model=" Sonnet ", effort=" HIGH "),
        ),
        case("label without effort", agent(drop=("effort",)), labelled("[sonnet] X", ("effort",))),
        case("blank description gets the label alone", agent(description=" "),
             labelled("[sonnet \u00b7 high]")),
        case("absent description gets the label alone", agent(drop=("description",)),
             labelled("[sonnet \u00b7 high]")),
        case("labelled description is kept", agent(description=both)),
        case("plain session is left alone", agent("")),
        case("subagent call is left alone", agent(agent_id="a1")),
        case("blocked spawn has no update", agent(model="fable"), code=EXIT_BLOCK),
        case("copilot is left alone", agent(), host=HOST_COPILOT),
        case("codex is left alone", agent(), host=HOST_CODEX),
        case("bash is left alone", _call("Bash", architect, command="ls")),
        case("forced drops the model", agent(), labelled("[high] X"), forced),
        case("forced without effort has no label", agent(drop=("effort",)), env=forced),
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


def _hands_on_cases() -> List[Tuple[str, Optional[str], str, str, int]]:
    """Return (name, BOSSA_ARCHITECT value or None for unset, host, input, exit code) cases."""
    architect = PLUGIN + ":architect"

    def bash(command: str, agent_type: str = architect, agent_id: str = "") -> str:
        return _call("Bash", agent_type, agent_id, command=command)

    def edit(path: str, tool: str = "Edit", agent_type: str = architect, agent_id: str = ""):
        key = "notebook_path" if tool == "NotebookEdit" else "file_path"
        return _call(tool, agent_type, agent_id, **{key: path})

    def case(name, value, raw, expected, host=HOST_CLAUDE):
        return name, value, host, raw, expected

    on = HANDS_ON
    off = None
    blocked_path_cases = [
        ("CLAUDE.md", "CLAUDE.md"),
        ("nested CLAUDE.md", "/repo/pkg/CLAUDE.md"),
        ("AGENTS.md", "/repo/AGENTS.md"),
        ("REVIEW.md", "REVIEW.md"),
        ("CODEOWNERS", "/repo/.github/CODEOWNERS"),
        ("copilot instructions", "/repo/.github/copilot-instructions.md"),
        (".claude settings", "/repo/.claude/settings.json"),
        ("nested .claude skill", "/repo/pkg/.claude/skills/verify/SKILL.md"),
        (".github/agents", "/repo/.github/agents/scout.agent.md"),
        (".github/instructions", ".github/instructions/py.instructions.md"),
        ("windows .claude path", "C:\\repo\\.claude\\settings.json"),
        ("CLAUDE.md behind ..", "/repo/src/../CLAUDE.md"),
        (".github/agents behind ..", "/repo/.github/x/../agents/a.md"),
        ("./ prefix", "./CLAUDE.md"),
        ("lower-case claude.md", "claude.md"),
        ("upper-case CLAUDE.MD", "CLAUDE.MD"),
        (".Claude folder", ".Claude/settings.json"),
        ("upper-case copilot .MD", ".github/copilot-instructions.MD"),
        ("CLAUDE.local.md", "CLAUDE.local.md"),
        (".mcp.json", "/repo/.mcp.json"),
        ("docs/claude.md", "/repo/docs/claude.md"),
    ]
    return [
        case("on: architect npm test", on, bash("npm test"), EXIT_ALLOW),
        case("on: architect commit", on, bash("git commit -m x"), EXIT_ALLOW),
        case("on: architect push", on, bash("git push origin feat/x"), EXIT_ALLOW),
        case("on: architect pipe", on, bash("git diff | head"), EXIT_ALLOW),
        case("on: architect chain", on, bash("npm test && git status"), EXIT_ALLOW),
        case("on: architect force push", on, bash("git push --force origin x"), EXIT_BLOCK),
        case("on: architect reset --hard", on, bash("git reset --hard HEAD~1"), EXIT_BLOCK),
        case("on: architect --no-verify", on, bash("git commit --no-verify -m x"), EXIT_BLOCK),
        case("on: architect commit -n", on, bash("git commit -n -m x"), EXIT_BLOCK),
        case("on: architect commit -nm", on, bash("git commit -nm x"), EXIT_BLOCK),
        case("on: architect \\git force push", on, bash("\\git push -f"), EXIT_BLOCK),
        case("on: architect path git reset", on, bash("/usr/bin/git reset --hard"), EXIT_BLOCK),
        case("on: architect quoted git clean", on, bash("'git' clean -fd"), EXIT_BLOCK),
        case("on: architect push -n", on, bash("git push -n origin x"), EXIT_ALLOW),
        case("on: architect message with -n", on, bash('git commit -m "a -n"'), EXIT_ALLOW),
        case("on: chained force push", on, bash("npm test && git push -f"), EXIT_BLOCK),
        case("on padded upper-case: commit", " Hands-On ", bash("git commit -m x"), EXIT_ALLOW),
        case("delegate: architect commit", "delegate", bash("git commit -m x"), EXIT_BLOCK),
        case("empty: architect commit", "", bash("git commit -m x"), EXIT_BLOCK),
        case("unknown: architect commit", "handson", bash("git commit -m x"), EXIT_BLOCK),
        case("unknown: architect npm test", "yes", bash("npm test"), EXIT_BLOCK),
        case("off: architect git status", off, bash("git status --short"), EXIT_ALLOW),
        case("off: architect npm test", off, bash("npm test"), EXIT_BLOCK),
        case("off: architect commit", off, bash("git commit -m x"), EXIT_BLOCK),
        case("off: architect push", off, bash("git push origin feat/x"), EXIT_BLOCK),
        case("off: architect pipe", off, bash("git diff | head"), EXIT_BLOCK),
        case("off: architect chain", off, bash("npm test && git status"), EXIT_BLOCK),
        case("off: architect force push", off, bash("git push --force origin x"), EXIT_BLOCK),
        case("off: architect reset --hard", off, bash("git reset --hard HEAD~1"), EXIT_BLOCK),
        case("off: architect --no-verify", off, bash("git commit --no-verify -m x"), EXIT_BLOCK),
        case("on: architect subagent commit", on, bash("git commit", agent_id="a1"), EXIT_BLOCK),
        case("on: architect subagent npm test", on, bash("npm test", agent_id="a1"), EXIT_ALLOW),
        case("on: worker commit", on, bash("git commit -m x", "implementer"), EXIT_BLOCK),
        case("on: git-ops commit", on, bash("git commit -m x", "git-ops"), EXIT_ALLOW),
        case("on: architect omits model", on, _call("Agent", architect), EXIT_BLOCK),
        case("off: architect Edit", off, edit("src/app.py"), EXIT_BLOCK),
        case("off: bare architect Write", off, edit("a.py", "Write", "architect"), EXIT_BLOCK),
        case("off: architect MultiEdit", off, edit("src/app.py", "MultiEdit"), EXIT_BLOCK),
        case("delegate: architect NotebookEdit", "delegate", edit("a.ipynb", "NotebookEdit"),
             EXIT_BLOCK),
        case("unknown: architect Edit", "handson", edit("src/app.py"), EXIT_BLOCK),
        case("off: architect Edit with no path", off, _call("Edit", architect), EXIT_BLOCK),
        case("off: architect Edit, list path", off, _call("Edit", architect, file_path=["a"]),
             EXIT_BLOCK),
        case("on: architect Edit", on, edit("src/app.py"), EXIT_ALLOW),
        case("on: architect Write absolute", on, edit("/repo/src/app.py", "Write"), EXIT_ALLOW),
        case("on: architect MultiEdit", on, edit("src/app.py", "MultiEdit"), EXIT_ALLOW),
        case("on: architect NotebookEdit", on, edit("n/a.ipynb", "NotebookEdit"), EXIT_ALLOW),
        case("on: handoff note", on, edit("/repo/.bossa/feat-x.md", "Write"), EXIT_ALLOW),
        case("on: MYCLAUDE.md", on, edit("/repo/MYCLAUDE.md"), EXIT_ALLOW),
        case("on: claude.md.bak", on, edit("/repo/claude.md.bak"), EXIT_ALLOW),
        case("on: .claude-plugin", on, edit("/repo/.claude-plugin/plugin.json"), EXIT_ALLOW),
        case("on: .claudeignore", on, edit("/repo/.claudeignore"), EXIT_ALLOW),
        case("on: .claude-like folder", on, edit("/repo/.claudex/CLAUDE.mdx"), EXIT_ALLOW),
        case("on: .github workflow", on, edit("/repo/.github/workflows/ci.yml"), EXIT_ALLOW),
        case("on: list path fails open", on, _call("Edit", architect, file_path=["CLAUDE.md"]),
             EXIT_ALLOW),
        case("on: NotebookEdit under .claude", on, edit(".claude/n.ipynb", "NotebookEdit"),
             EXIT_BLOCK),
        case("on: Write CLAUDE.md", on, edit("CLAUDE.md", "Write"), EXIT_BLOCK),
        case("on: worker Edit CLAUDE.md", on, edit("CLAUDE.md", agent_type="implementer"),
             EXIT_ALLOW),
        case("off: worker Edit", off, edit("src/app.py", agent_type=PLUGIN + ":implementer"),
             EXIT_ALLOW),
        case("off: plain session Edit", off, edit("src/app.py", agent_type=""), EXIT_ALLOW),
        case("off: architect subagent Edit", off, edit("src/app.py", agent_id="a1"), EXIT_ALLOW),
        case("on: architect subagent Edit CLAUDE.md", on, edit("CLAUDE.md", agent_id="a1"),
             EXIT_ALLOW),
        case("copilot on: architect pipe", on, bash("git diff | head"), EXIT_ALLOW, HOST_COPILOT),
        case("codex on: force push", on, bash("git push -f"), EXIT_BLOCK, HOST_CODEX),
    ] + [
        case("on: rule file, " + name, on, edit(path), EXIT_BLOCK)
        for name, path in blocked_path_cases
    ]


def selftest() -> int:
    """Run the built-in cases and report how many pass."""
    failures = []
    saved_models = os.environ.pop(WORKER_MODELS_ENV, None)
    saved_force = os.environ.pop(FORCE_MODEL_ENV, None)
    saved_level = os.environ.pop(LEVEL_ENV, None)
    saved_mode = os.environ.pop(ARCHITECT_MODE_ENV, None)
    cases = _selftest_cases()
    for name, raw, expected in cases:
        code, _, _ = evaluate(raw)
        if code != expected:
            failures.append("FAIL %s: want exit %d, got %d" % (name, expected, code))
    level_cases = _level_cases()
    for name, env, host, raw, expected in level_cases:
        for variable in (LEVEL_ENV, WORKER_MODELS_ENV, FORCE_MODEL_ENV):
            os.environ.pop(variable, None)
        os.environ.update(env)
        code, _, _ = evaluate(raw, host)
        if code != expected:
            failures.append("FAIL %s: want exit %d, got %d" % (name, expected, code))
    for variable in (LEVEL_ENV, WORKER_MODELS_ENV, FORCE_MODEL_ENV):
        os.environ.pop(variable, None)
    host_cases = _host_cases()
    for name, host, raw, expected, expected_stdout in host_cases:
        code, _, stdout = evaluate(raw, host)
        if code != expected or stdout != expected_stdout:
            failures.append(
                "FAIL %s: want exit %d and %r, got %d and %r"
                % (name, expected, expected_stdout, code, stdout)
            )
    relabel_cases = _relabel_cases()
    for name, env, host, raw, expected, updated in relabel_cases:
        os.environ.pop(FORCE_MODEL_ENV, None)
        os.environ.update(env)
        code, message, stdout = evaluate(raw, host)
        want_stdout = (
            json.dumps(
                {"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": updated}}
            )
            if updated
            else ""
        )
        if code != expected or stdout != want_stdout or bool(message) != (code == EXIT_BLOCK):
            failures.append(
                "FAIL %s: want exit %d and %r, got %d and %r (stderr %r)"
                % (name, expected, want_stdout, code, stdout, message)
            )
    os.environ.pop(FORCE_MODEL_ENV, None)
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
    hands_on_cases = _hands_on_cases()
    for name, value, host, raw, expected in hands_on_cases:
        os.environ.pop(ARCHITECT_MODE_ENV, None)
        if value is not None:
            os.environ[ARCHITECT_MODE_ENV] = value
        code, _, _ = evaluate(raw, host)
        if code != expected:
            failures.append("FAIL %s: want exit %d, got %d" % (name, expected, code))
    os.environ.pop(ARCHITECT_MODE_ENV, None)
    if saved_mode is not None:
        os.environ[ARCHITECT_MODE_ENV] = saved_mode
    if saved_force is not None:
        os.environ[FORCE_MODEL_ENV] = saved_force
    if saved_level is not None:
        os.environ[LEVEL_ENV] = saved_level
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return EXIT_SELFTEST_FAILED
    total = sum(
        map(
            len,
            (
                cases, level_cases, host_cases, relabel_cases, env_cases, model_cases,
                force_cases, hands_on_cases,
            ),
        )
    )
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
