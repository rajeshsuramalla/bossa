#!/usr/bin/env python3
"""SessionStart hook for the bossa plugin: tell the architect that ship mode is on.

With BOSSA_SHIP=merge in the environment, injects the opt-in as additionalContext into the
architect's main session only; workers and subagents get nothing. Unset, empty or "ask"
injects nothing. Unreadable input fails closed: nothing is injected.
"""
import json
import os
import sys
from typing import List, Optional

EXIT_OK = 0
EXIT_SELFTEST_FAILED = 1

PLUGIN = "bossa"
ARCHITECT = ("architect", PLUGIN + ":architect")
SHIP_VARIABLE = "BOSSA_SHIP"
ASK_VALUE = "ask"
MERGE_VALUE = "merge"
HOOK_EVENT = "SessionStart"

MERGE_CONTEXT = (
    "BOSSA_SHIP=merge is set: the user has opted in to shipping without being asked. "
    "Rule 11's exception applies to every ticket in this session."
)
INVALID_CONTEXT = (
    "BOSSA_SHIP is set to a value bossa does not know. Valid values are ask and merge. "
    "Treat it as ask and tell the user once."
)


def is_architect_session(payload: dict) -> bool:
    """True for the architect's main session: named architect and not a spawned subagent."""
    agent_type = payload.get("agent_type")
    if not isinstance(agent_type, str) or agent_type.strip() not in ARCHITECT:
        return False
    return not payload.get("agent_id")


def evaluate(raw: str, environ: Optional[dict] = None) -> Optional[str]:
    """Return the JSON to print for one SessionStart payload, or None to inject nothing."""
    env = os.environ if environ is None else environ
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(payload, dict) or not is_architect_session(payload):
        return None
    mode = env.get(SHIP_VARIABLE, "").strip().lower()
    if mode in ("", ASK_VALUE):
        return None
    context = MERGE_CONTEXT if mode == MERGE_VALUE else INVALID_CONTEXT
    return json.dumps(
        {"hookSpecificOutput": {"hookEventName": HOOK_EVENT, "additionalContext": context}}
    )


def _selftest_cases() -> List[tuple]:
    start = '{"hook_event_name": "SessionStart", "source": "startup", "agent_type": %s}'
    architect = start % '"architect"'
    scoped = start % '"bossa:architect"'
    merge = {SHIP_VARIABLE: MERGE_VALUE}
    secret = "rm-rf-secret"
    return [
        ("merge, bare architect", architect, merge, MERGE_CONTEXT),
        ("merge, scoped architect", scoped, merge, MERGE_CONTEXT),
        ("merge, padded and upper-cased", scoped, {SHIP_VARIABLE: " MERGE "}, MERGE_CONTEXT),
        ("unset", scoped, {}, None),
        ("empty", scoped, {SHIP_VARIABLE: ""}, None),
        ("ask", scoped, {SHIP_VARIABLE: ASK_VALUE}, None),
        ("unknown value", scoped, {SHIP_VARIABLE: secret}, INVALID_CONTEXT),
        ("worker", start % '"bossa:implementer"', merge, None),
        ("missing agent_type", '{"hook_event_name": "SessionStart"}', merge, None),
        ("non-string agent_type", start % "7", merge, None),
        (
            "subagent id set",
            '{"agent_type": "bossa:architect", "agent_id": "a1b2"}',
            merge,
            None,
        ),
        ("bad JSON", "not json", merge, None),
        ("JSON list", "[1, 2]", merge, None),
    ]


def selftest() -> int:
    """Run the built-in cases and report how many pass."""
    cases = _selftest_cases()
    failures = []
    for name, raw, environ, want in cases:
        out = evaluate(raw, environ)
        got = None
        if out is not None:
            ctx = json.loads(out)["hookSpecificOutput"]
            if ctx["hookEventName"] == HOOK_EVENT:
                got = ctx["additionalContext"]
            if "secret" in out:
                got = "raw value leaked: " + out
        if got != want:
            failures.append("FAIL %s: want %r, got %r" % (name, want, got))
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return EXIT_SELFTEST_FAILED
    print("bossa ship_mode selftest: %d cases passed" % len(cases))
    return EXIT_OK


def main(argv: List[str]) -> int:
    """Read one SessionStart event from stdin and print the injection, if any."""
    if "--selftest" in argv[1:]:
        return selftest()
    out = evaluate(sys.stdin.buffer.read().decode("utf-8", "replace"))
    if out is not None:
        print(out)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main(sys.argv))
