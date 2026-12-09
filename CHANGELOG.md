# Changelog

## 0.5.0 - 2026-12-09

- `BOSSA_LEVEL` ceiling: the guard limits which worker models and efforts the architect may name on an Agent call. `standard` allows haiku and sonnet up to `high` effort, `high` (the default when unset) adds opus and `xhigh`, `max` adds `max` effort. Set explicitly, the level also requires `effort` on every call, which needs Claude Code v2.1.292 or later; unset, effort stays optional as in 0.4.0. A value that is not one of the three names blocks every architect Agent call. `BOSSA_WORKER_MODELS` still replaces the level's model list, and `CLAUDE_CODE_SUBAGENT_MODEL_FORCE` still skips only the model rule.
- Workflows: the architect names a workflow per task from its size. Light work is a Single: one worker, no reviewer, and the architect checks the acceptance output and the changed files. Standard work is a Cascade: `code-reviewer` scores the diff 1 to 5, a 4 or 5 passes, a 3 goes back to the worker, and a 1 or 2 goes to `hard-implementer`. Heavy work is a Critique: two or three reviewers in parallel, the lower score counts. `code-reviewer` now reports `Score: 1-5`, and git-ops commits one commit per task. This replaces 0.4.0's "a failed round raises effort, then model".
- `/bossa:stats` estimates cost: `MAIN $` and `WORKERS $` columns, a cost on each worker row and a `models:` line with tokens and cost per model. Prices are Anthropic API list prices as of 2026-12-09, held in a table in `hooks/stats.py`. Not counted: US-only routing, web search fees and any discount; a model missing from the table shows as `$?`.
- The architect now runs on `fable`; `/model` in the session changes it. The architect's prompt no longer says never to use `max` unless asked: `max` effort is allowed only at level `max`.

## 0.4.0 - 2026-12-09

- Per-task model and effort: the architect sizes each task as light, standard or heavy and names `model` and `effort` on every Agent call from a three-row table, instead of relying on the model fixed in each worker's frontmatter. Reviewers are never light, a failed round raises effort and then model, and `max` is for explicit requests only.
- Guard: an architect Agent call must name a `model` from an allowed list (haiku, sonnet, opus by default, replaced by `BOSSA_WORKER_MODELS`); a missing or other value is blocked. This replaces the rule that forbade `opus`, and the guard skips the check when `CLAUDE_CODE_SUBAGENT_MODEL_FORCE` is on. Effort is asked for by the prompt, not enforced, so older Claude Code versions keep working.
- Worker frontmatter models are now only the fallback for sessions without the architect. The Copilot and Codex architect copies carry a short note instead of the section, since those hosts cannot choose a model per call.

## 0.3.0 - 2026-10-01

- Copilot CLI plugin: `copilot plugin install bossa@bossa` brings the architect and the six workers as `.agent.md` files, generated from the Claude agents so the prompt text has one source, plus the destructive-git guard. The Copilot architect has read and search tools only.
- Codex CLI copy-in: `codex/AGENTS.md` carries the architect rules and `codex/agents/*.toml` the six workers, because Codex plugins cannot ship agents. A Codex plugin manifest ships the guard hook, which you trust once with `/hooks`.
- Guard host mode: `BOSSA_HOST=copilot` or `codex` applies only the destructive-git rule and prints the host's deny JSON, since those hosts name no agent. `hooks/check_hosts.py --selftest` validates every host file and keeps it in step with `agents/*.md`.

## 0.2.0 - 2026-10-01

- Companion plugins: caveman and ponytail are offered from the bossa marketplace, installed with `/plugin install caveman@bossa` and `/plugin install ponytail@bossa`.
- Worker report hook: a SubagentStart hook asks every bossa worker for a terse report that leads with status, files, tests and risks. It skips the architect, and `BOSSA_WORKER_STYLE=0` turns it off.
- `/bossa:stats` reports how the latest sessions' tokens split between the main session and each worker type. It measures where tokens went and claims no saving.

## 0.1.0 - 2026-10-01

- Architect main session and six worker subagents: scout, implementer, hard-implementer, code-reviewer, security-reviewer and git-ops.
- Guard hook that blocks destructive git for everyone, reserves mutating git for git-ops, and keeps the architect to read-only commands.
- Marketplace manifest so the plugin installs with `/plugin install bossa@bossa`.
