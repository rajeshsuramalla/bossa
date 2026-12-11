---
description: Show how recent session tokens and estimated cost split between the architect and the workers
allowed-tools: Bash("${CLAUDE_PLUGIN_ROOT}/hooks/py.sh" stats.py)
---

!`"${CLAUDE_PLUGIN_ROOT}/hooks/py.sh" stats.py`

The report also summarises the `Bossa-Verified` commit trailers of the project's repository when there are any, as a short block after the notes. It counts what the commit trailers state; it does not check them. A last line, `findings ruled invalid: <sum> in <k> of <m> commits`, appears when a trailer carries `invalid=<n>`: the total across the <m> commits that carry it and how many of those are above 0. These are the architect's own rulings, a claim like the rest of the trailer, not a measurement.

Show the output above to the user exactly as printed, table and the lines under it, then one sentence naming the session with the lowest main share. Say nothing else; make no claim about savings. If no table appears, repeat the error line to the user.
