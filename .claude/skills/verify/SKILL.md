---
name: verify
description: Run bossa's own checks on a change to this repository. Use before committing or pushing.
---

bossa has no test suite and no build. Each hook checks itself, and the host
copies of the agents are checked against their sources.

1. Run the nine selftests from the repository root. Each must exit 0 and print
   its pass line:
   - `sh hooks/py.sh check_hosts.py --selftest`
   - `sh hooks/py.sh architect_guard.py --selftest`
   - `sh hooks/py.sh statusline.py --selftest`
   - `sh hooks/py.sh ship_mode.py --selftest`
   - `sh hooks/py.sh worker_style.py --selftest`
   - `sh hooks/py.sh stats.py --selftest`
   - `sh hooks/py.sh compare.py --selftest`
   - `sh hooks/py.sh codex_review.py --selftest`
   - `sh hooks/py.sh evalset.py --selftest`
2. When a file under `agents/` changed: the `check_hosts.py` selftest is the
   check that `copilot/agents/`, `codex/agents/` and `codex/AGENTS.md` still
   match their sources. A failure there means the copies were not
   regenerated. Report it; do not regenerate them as part of verifying. If
   the output says `skipping TOML checks`, the Python in use is older than
   3.11 and `codex/agents/` was not checked: report that too.
3. Report each command with its exit status and its pass line. Report no
   success for a command you did not run.

Never run `check_hosts.py --write` or `statusline.py --install` while
verifying: the first rewrites tracked files and the second changes the
user's settings.
