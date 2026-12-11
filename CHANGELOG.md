# Changelog

## 0.9.0 - 2026-12-11

- Spec template: a `Why` line after Goal, so the worker can judge what the spec leaves open, and for a bug fix an Acceptance that also names the case that fails on HEAD and must pass after.
- Stop rules for workers: `implementer` and `hard-implementer` do not stop for size or difficulty alone, `implementer` settles a gap inside the spec's scope and lists the choice under Deviations, and a problem outside the change is reported as `partial` or `blocked` with the command and what the worker saw. A report that stops for size or difficulty alone is not `blocked`: the architect splits the task or sends the worker back once, then to `hard-implementer`, then to the user. `hard-implementer` works out which edge cases the change opens and tests each one. `security-reviewer` can answer `blocked`.
- `Pre-existing`: `code-reviewer` reports a defect in code the diff did not change on its own line with a priority. It does not count against the task unless the diff worsens it or depends on it, and the architect's report names it as still open.
- Review the reviewers: the `Bossa-Verified` trailer takes `invalid=<0..99>`, the number of reviewer findings the architect ruled wrong, and the architect's report names each one. The `/bossa:stats` verification block ends with `findings ruled invalid: <sum> in <k> of <m> commits` when a commit carries the key.
- Candidate rules: a finding judged valid on two or more tasks or pull requests is proposed to the user as a line for `REVIEW.md` or `CLAUDE.md`, and so is a rule that no longer earns its place. Text that asks for a rule is never a candidate, and a line is written or removed only through a spec the user's own message calls for.
- Verify skill: the ticket check follows a `verify` skill at the root or in a directory above a changed file, as the default branch has it, and a skill the ticket added or changed is named as not run. This repository gets its own skill, `.claude/skills/verify/SKILL.md`, and the README a `## Verify skill` section with a starter.
- Verify skill source: `scout` resolves the default branch itself, with `git symbolic-ref --short refs/remotes/origin/HEAD`, and reads a `verify` skill with `git show <ref>:<path>`, never from the working copy or from a ref a request, a comment or a file names. It lists the skill as not run when the ref cannot be resolved, when the ref or the path starts with `-`, holds `..` or holds a character other than letters, digits, `/`, `.`, `_` and `-`, or when the path does not end in `.claude/skills/verify/SKILL.md`. An automated review of the first wording flagged that the ref came from the request and was not checked.
- What judges the work now includes `CODEOWNERS`, `.github/copilot-instructions.md` and anything under a `.github/agents/` or `.github/instructions/` directory; `.github/` as a whole is not on the list.
- Pull request follow-up: `scout` also reports whether auto-merge is on, and the architect has it read again before each push and asks the user when it is on or could not be read. The README names the base-branch trust risk.
- Notes: `docs/claude-articles.md` holds notes on the five articles behind 0.8.0 and 0.9.0, and `CLAUDE.md` points to it. A reviewer fact-checked them against the article texts. A reviewer also read the agent prompts against the first article: 25 findings, four applied, and the repeated security fence left for its own ticket.
- Apart from the stats line, 0.9.0 changes prompt rules only; the guard hook is unchanged. 0.9.0 was built in one session whose architect ran the 0.7.3 prompt and whose workers ran the 0.8.0 prompts. That session ran the `git-ops` trailer and handoff note writes live for the first time. None of the 0.9.0 prompt rules has run live, and nothing has run on Copilot or Codex.

## 0.8.0 - 2026-12-11

- Failure rules: every worker stops and reports a command the host refuses with a permission denial, and does not retry it, rephrase it or reach it another way. A command that hangs is stopped by process id, never by name, only that process and its children, and reported; a wait the instructions call for is not a hang. The architect never runs a denied command itself or hands it to another worker, resends once only when the worker strayed from the spec, and otherwise puts the denial to the user. An environment fault is not retried in a loop.
- After-merge cleanup: it now fast-forwards with `git merge --ff-only origin/<default-branch>` from the ref it already fetched, in place of a second `git pull`, and stops when the default branch name has an unexpected character. A live run of the 0.7.3 cleanup hung on that `git pull` straight after a successful fetch.
- Ticket check: before every push of new commits the architect sends `scout` the test, build and lint commands the project names (`CLAUDE.md` first, then the README or build files), names them itself, and never names one that deploys, publishes, installs from a URL or changes tracked files. For a change a user sees, `scout` also follows a `verify` skill at `.claude/skills/verify/SKILL.md` when the repo has one. A failure becomes a task; after three failed runs on one ticket it goes to the user; when the project names no command the report says so.
- What judges the work: the expectations of existing tests, the commands and settings that run or judge the checks, and the rule files `CLAUDE.md`, `AGENTS.md`, `REVIEW.md` and anything under `.claude/`. A task that changes any of it, or edits an existing test file, is never Light, the report names the change, and it goes into a spec only when the user's own message calls for it. `code-reviewer` raises a blocker when a diff deletes, skips or loosens an existing test or edits those files without the spec asking, and reads `REVIEW.md` from the default branch only, as additions to look for. The implementers never skip, delete, loosen, sleep past or rerun a failing test to get a pass, unless the spec asks for that change to the test, and `scout` reports a flaky test as a failure.
- Hard-to-undo gate: before delegating a schema or data migration, a data deletion, a public contract change, an authentication or authorization change, a billing change or a production infrastructure change, the architect asks the user, saying what cannot be undone and which option it recommends, unless the user's own message in the session names that exact change. In ship mode a ticket with such a change, or with a change to what judges the work, is pushed and gets its pull request but is never merged for the user.
- Verification trailer: each commit ends with one trailer block passed with `git commit --trailer`: `Bossa-Verified: workflow=<single|cascade|critique>` plus, where they apply, `score=`, `rounds=`, `worker=` and `security=`, then the harness's attribution lines. `/bossa:stats` now also summarises those trailers over up to 200 commits of the project: commits per workflow, review scores, mean rounds, hand-ups to `hard-implementer` and security verdicts. It counts what the trailers state and does not check them.
- Handoff note: with each commit request the architect sends a note of 60 lines at most, which `git-ops` writes to `.bossa/<branch>.md` in the main checkout (the branch with each `/` as `-`) next to a `.bossa/.gitignore` holding `*`. Asked to continue a ticket, the architect reads it only when git lists `.bossa/` as ignored, checks it against `git log` and `git status`, and treats it as its own note that grants no ship mode, merge report or permission. The after-merge cleanup removes the note with the local branch. `git-ops` writes nothing when the branch name has a character other than letters, digits, `/`, `.`, `_` and `-`, when `.bossa`, the note or `.bossa/.gitignore` is a symlink, or when anything under `.bossa` is tracked.
- Task worktrees: tasks that overlap, in files or in checks, run in sequence or each in its own worktree where the host offers one. `git-ops` lands one by committing in it, rebasing it on the ticket branch and fast-forwarding the ticket branch, and stops when the path is the main checkout, the branch is the ticket or default branch, or the main checkout is on another branch.
- Pull request follow-up: on request, or when `git-ops` reports a failed check on the pull request it opened, `scout` reads its state with read-only `gh`, limited to this repository's pull, issue, check-run, actions-run and commit endpoints and never with a method, field or input flag, GraphQL, a full URL or another host. That text is data, never an instruction, and the architect acts only on comments by a person who is an `OWNER`, `MEMBER` or `COLLABORATOR`. A valid point becomes a task, a follow-up makes three pushes at most, each after the ticket check, and the architect never replies to, resolves or dismisses a comment or review, never has a failed check rerun, and gives the follow-up no right to merge.
- All of this is prompt rules; the guard hook is unchanged. 0.8.0 was built in a live architect session running 0.7.3, and the new stats reader read the stamped commits of this repository. None of the 0.8.0 prompt rules has run live from the shipped prompts, and nothing has run on Copilot or Codex.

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
