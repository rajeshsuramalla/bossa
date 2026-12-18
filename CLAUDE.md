# bossa

A Claude Code plugin: an architect agent that plans and delegates to worker agents (`agents/`), with guard, style and stats hooks (`hooks/`).

## Design references

`docs/claude-articles.md` holds notes on five Claude-team articles that shaped 0.8.0 and 0.9.0, and where bossa stands on each idea. Read it before proposing a new rule or feature. The gist:

- Structure that patched an older model's gap becomes cost on a newer one. Before adding a rule, look for one to remove; for a rule that stays, say when it applies and why.
- Give a worker the goal, the reasons and the completion criteria. Prescribe steps only where their order or completeness matters.
- A change must not be able to edit what judges it.
- An agent's "too hard" verdict is a claim to test: agents misjudge difficulty and tend to give up early.
- A hard-to-undo decision stops for the user, with options and a recommendation.
- A change to delegation, review frequency or worker roles needs a measurement first. bossa's eval set (`hooks/evalset.py`, five tickets in `evals/tickets/`) is small and has not yet separated bossa from a single agent.
