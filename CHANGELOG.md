# Changelog

## 0.7.3 - 2026-12-10

- After-merge cleanup: `git-ops` now cleans up the ticket branch after a merge, in this order. It acts only on the ticket branch the request names or the head branch of the pull request it merged, and stops without deleting anything when the name is the default branch or has an unusual character. It runs `git fetch origin --prune` and stops if that fails, then in the main checkout switches to the default branch and pulls with `--ff-only` when the ticket or default branch is checked out there; it never switches inside a worktree.
- Merged check first: each side (local, origin) is decided on its own by `git branch --merged` and `git branch -r --merged` against `origin/<default-branch>`, before anything is removed. A squash- or rebase-merged branch is left and reported with its tip.
- Removal: the ticket worktree is removed (path from `git worktree list --porcelain`, no `--force`) only when it holds no modified, staged, untracked or ignored files; otherwise it and its branch are left. The local branch goes with `git branch -d`, never `-D`. The branch on origin goes only when `gh pr view` also shows a merged pull request from that branch (not one from a fork) and the remote head is still the commit that was checked.
- Architect rule 12 (the report rule is now 13): after a merge the user reports, the architect sends `git-ops` to run the cleanup without asking, naming the ticket branch, and takes the merge and the branch name only from the user or its own ticket. The guard still leaves these commands open to `git-ops`, so the rules are prompt-only.
- The cleanup has not run in a live session; the guard is unchanged and does not enforce it.

## 0.7.2 - 2026-12-10

- Status line install: the SessionStart hook ran on fresh startup only, so a session resumed after an update never got the bar; it now runs on every session start.
- The example status line in the README and the selftest uses a neutral folder name.

## 0.7.1 - 2026-12-10

- Spawn labels: the architect now writes the `[model · effort]` label at the start of each Agent `description` itself, because a live 0.6.0 session in auto mode showed Claude Code sending every Agent call the guard relabelled back to be issued again; the guard still adds a missing label.
- The prompt change has not run in a live session; `check_hosts.py --selftest` covers that the architect text and its host substitution still match.

## 0.7.0 - 2026-12-10

- Ship mode: opt-in with `BOSSA_SHIP=merge` in the environment or settings `env`, and a SessionStart hook, `hooks/ship_mode.py`, tells the architect when it is on; the default still never merges.
- Merge gate: `git-ops` merges only after `gh pr checks --watch` shows at least one passing check and none failed, cancelled or pending, and it stops with the pull request open when the repository has no checks, CI configuration changed, or GitHub refuses the merge.
- Ship mode has not run in a live session; it is covered by `ship_mode.py --selftest` and the host check only.

## 0.6.0 - 2026-12-10

- Status line: bossa ships `hooks/statusline.py`, and a new SessionStart hook installs it as the `statusLine` when `settings.json` has none, unless `BOSSA_STATUSLINE=off` is set.
- Spawn labels: the guard prefixes each allowed architect Agent call's `description` with the model and effort it named, through `updatedInput`, so the agent panel row shows them; block rules and exit codes are unchanged.
- `hooks/check_hosts.py` now expects the `SessionStart` event in `hooks/hooks.json`.
- The status line and spawn labels have not run in a live session; they are covered by `statusline.py --selftest`, `architect_guard.py --selftest` and piped runs only.

## 0.5.1 - 2026-12-09

- These changes follow an audit of bossa against Anthropic's agent-harness guidance, and are prompt, hook text and message edits with no guard logic change.
- Lookups: the architect reads or searches itself when a few calls answer a question, and sends `scout` only for wide searches, traces across many files and long output (tests, builds, logs). A Light task no longer includes "one lookup", and the architect looks for an existing helper itself.
- Critique, changing 0.5.0's: a Heavy task gets `code-reviewer`, plus `security-reviewer` on a trigger area, plus a second `code-reviewer` only for a risk the architect can name, briefed on that risk alone. The fixed second reviewer on sonnet is gone; reviewers run on at least the model that wrote the diff.
- Effort fallbacks now match the architect's table: the architect and `implementer` fall back to `high` (was `xhigh`) and `scout` to `medium` (was `high`). `hard-implementer`, `code-reviewer`, `security-reviewer` and `git-ops` are unchanged.
- Worker report hook: it no longer asks for a terse, article-dropping style that contradicted each worker's report format. It tells the worker who reads the report, to use its own format, to put the result first and to leave out narration and dumps.
- Guard messages say what to do next: a blocked destructive git command asks for the need in the report, an invalid `BOSSA_LEVEL` asks the user to fix it, and a chained Bash call points to `scout`. The architect's prompt also says to plan later spawns within the level a block message names. Exit codes and rules are unchanged.
- Could not do it: `code-reviewer` can return the verdict `blocked` with no score, `scout` starts with `Blocked:` and the exact error, and the architect treats either as missing input, not a score: it supplies it and sends the work again once, and a second `blocked` goes to the user.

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
