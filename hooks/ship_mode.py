#!/usr/bin/env python3
"""SessionStart hook for the bossa plugin: tell the architect that ship or hands-on mode is on.

With BOSSA_SHIP=merge or merge-all in the environment, injects the opt-in as additionalContext
into the architect's main session only; workers and subagents get nothing. Unset, empty or "ask"
injects nothing. Unreadable input fails closed: nothing is injected.
BOSSA_ARCHITECT=hands-on is announced the same way; unset, empty or "delegate" injects nothing.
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
MERGE_ALL_VALUE = "merge-all"
HOOK_EVENT = "SessionStart"

MERGE_CONTEXT = (
    "BOSSA_SHIP=merge is set: the user has opted in to shipping without being asked. "
    "Rule 11's exception applies to every ticket in this session."
)
MERGE_ALL_CONTEXT = (
    "BOSSA_SHIP=merge-all is set: the user has opted in to shipping without being asked, "
    "also for tickets that change existing tests, and to the ticket check standing in where "
    "pull requests run no checks. Rule 11's exception applies to every ticket in this session."
)
INVALID_CONTEXT = (
    "BOSSA_SHIP is set to a value bossa does not know. Valid values are ask, merge and "
    "merge-all. Treat it as ask and tell the user once."
)
ARCHITECT_VARIABLE = "BOSSA_ARCHITECT"
DELEGATE_VALUE = "delegate"
HANDS_ON_VALUE = "hands-on"
HANDS_ON_CONTEXT = (
    "BOSSA_ARCHITECT=hands-on is set: the user has opted in to the architect doing git, "
    "checks and small edits itself. The Hands-on mode section applies in this session."
)
INVALID_ARCHITECT_CONTEXT = (
    "BOSSA_ARCHITECT is set to a value bossa does not know. Valid values are delegate and "
    "hands-on. Treat it as delegate and tell the user once."
)
# variable -> (value that means off, context per value that means on, context when unknown)
MODES = (
    (
        SHIP_VARIABLE, ASK_VALUE,
        {MERGE_VALUE: MERGE_CONTEXT, MERGE_ALL_VALUE: MERGE_ALL_CONTEXT}, INVALID_CONTEXT,
    ),
    (
        ARCHITECT_VARIABLE, DELEGATE_VALUE,
        {HANDS_ON_VALUE: HANDS_ON_CONTEXT}, INVALID_ARCHITECT_CONTEXT,
    ),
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
    contexts = []
    for variable, off_value, on_contexts, invalid_context in MODES:
        mode = env.get(variable, "").strip().lower()
        if mode not in ("", off_value):
            contexts.append(on_contexts.get(mode, invalid_context))
    if not contexts:
        return None
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": HOOK_EVENT,
                "additionalContext": "\n".join(contexts),
            }
        }
    )


def _selftest_cases() -> List[tuple]:
    start = '{"hook_event_name": "SessionStart", "source": "startup", "agent_type": %s}'
    architect = start % '"architect"'
    scoped = start % '"bossa:architect"'
    merge = {SHIP_VARIABLE: MERGE_VALUE}
    hands_on = {ARCHITECT_VARIABLE: HANDS_ON_VALUE}
    both = {**merge, **hands_on}
    merge_all = {SHIP_VARIABLE: MERGE_ALL_VALUE}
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
        ("hands-on, bare architect", architect, hands_on, HANDS_ON_CONTEXT),
        ("hands-on, scoped architect", scoped, hands_on, HANDS_ON_CONTEXT),
        (
            "hands-on, padded and upper-cased",
            scoped,
            {ARCHITECT_VARIABLE: " Hands-On "},
            HANDS_ON_CONTEXT,
        ),
        ("architect empty", scoped, {ARCHITECT_VARIABLE: ""}, None),
        ("architect delegate", scoped, {ARCHITECT_VARIABLE: "delegate"}, None),
        (
            "architect unknown value",
            scoped,
            {ARCHITECT_VARIABLE: secret},
            INVALID_ARCHITECT_CONTEXT,
        ),
        ("both modes on", scoped, both, MERGE_CONTEXT + "\n" + HANDS_ON_CONTEXT),
        ("ship ask, hands-on", scoped, {SHIP_VARIABLE: ASK_VALUE, **hands_on}, HANDS_ON_CONTEXT),
        (
            "merge, architect delegate",
            scoped,
            {SHIP_VARIABLE: MERGE_VALUE, ARCHITECT_VARIABLE: DELEGATE_VALUE},
            MERGE_CONTEXT,
        ),
        (
            "both unknown",
            scoped,
            {SHIP_VARIABLE: secret, ARCHITECT_VARIABLE: secret},
            INVALID_CONTEXT + "\n" + INVALID_ARCHITECT_CONTEXT,
        ),
        ("hands-on, worker", start % '"bossa:implementer"', hands_on, None),
        (
            "hands-on, subagent id set",
            '{"agent_type": "bossa:architect", "agent_id": "a1b2"}',
            both,
            None,
        ),
        ("hands-on, bad JSON", "not json", hands_on, None),
        ("merge-all, bare architect", architect, merge_all, MERGE_ALL_CONTEXT),
        ("merge-all, scoped architect", scoped, merge_all, MERGE_ALL_CONTEXT),
        (
            "merge-all, padded and upper-cased",
            scoped,
            {SHIP_VARIABLE: " Merge-All "},
            MERGE_ALL_CONTEXT,
        ),
        ("merge-all near miss", scoped, {SHIP_VARIABLE: "merge_all"}, INVALID_CONTEXT),
        ("merge-all prefix", scoped, {SHIP_VARIABLE: "merge-al"}, INVALID_CONTEXT),
        ("merge-all, worker", start % '"bossa:implementer"', merge_all, None),
        (
            "merge-all, subagent id set",
            '{"agent_type": "bossa:architect", "agent_id": "a1b2"}',
            merge_all,
            None,
        ),
        (
            "merge-all and hands-on",
            scoped,
            {**merge_all, **hands_on},
            MERGE_ALL_CONTEXT + "\n" + HANDS_ON_CONTEXT,
        ),
        (
            "merge-all, architect delegate",
            scoped,
            {**merge_all, ARCHITECT_VARIABLE: DELEGATE_VALUE},
            MERGE_ALL_CONTEXT,
        ),
        (
            "merge-all, architect unknown value",
            scoped,
            {**merge_all, ARCHITECT_VARIABLE: secret},
            MERGE_ALL_CONTEXT + "\n" + INVALID_ARCHITECT_CONTEXT,
        ),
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
