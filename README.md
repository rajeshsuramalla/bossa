# bossa

bossa is a Claude Code plugin that runs your main session as an architect: it designs, delegates and decides,
and never writes code or changes git state. Six worker subagents do the work, and git-ops owns every branch,
commit and pull request. The saving is the architect's context, not the model tier: it only ever reads specs
and review findings, while the workers read the files and run the tests. A PreToolUse hook enforces the
boundary, not the prompt. Copilot CLI and Codex CLI ports are under "Other hosts".

## Install

```
/plugin marketplace add rajeshsuramalla/bossa
/plugin install bossa@bossa
/plugin install caveman@bossa
/plugin install ponytail@bossa
```

Recommended set: bossa, caveman (terse main-session output) and ponytail (smallest working change). caveman
and ponytail entries track their upstream repos; bossa does not pin them.

To try it from a local checkout: `claude --plugin-dir ./bossa`. The hooks and `/bossa:stats` need `python3`,
`python` or `py -3` (3.8+), and on Windows Git Bash: hooks cannot run under PowerShell alone. git-ops uses
`git` and `gh`. Auto-update is off for third-party marketplaces: run `/plugin marketplace update bossa` then
`claude plugin update bossa@bossa`, or turn it on under `/plugin` -> Marketplaces. Per-task models need
Claude Code v2.1.251 or later when `CLAUDE_CODE_SUBAGENT_MODEL` is set, and per-task effort needs
v2.1.292. A release is a `version`
bump in each manifest; `hooks/check_hosts.py --selftest` fails when the three disagree.

A plugin may ship a `settings.json` that sets `"agent"`, but bossa does not: that would make every session an
architect session. Launch the architect on purpose with `claude --agent bossa:architect`, or per project with
`{"agent": "bossa:architect"}` in `.claude/settings.json`. `--agent` overrides it for one session. The bare
name `architect` also works unless another agent has that name.

## How a ticket flows

1. The architect reads your request, asks about anything ambiguous, and has `scout` answer factual questions.
   git-ops creates the ticket branch.
2. It splits the work into one-concern tasks and writes a spec for each, using the template below.
   `implementer` builds routine tasks, `hard-implementer` the hard ones and anything the implementer failed
   twice.
3. `code-reviewer` checks every finished task against its spec, plus `security-reviewer` when the diff touches
   a trust boundary. The architect decides which findings are valid and sends numbered corrections back.
4. After review passes, git-ops commits the listed files, one commit per task. It pushes and opens a pull
   request only when you ask. It never merges.

`/bossa:stats` reads Claude Code's transcripts and prints, for the latest five sessions, main-session tokens,
worker tokens per agent type and the main session's share, each reply counted once. It claims no saving: with
no run of the same ticket without bossa to compare against, a "% saved" would be invented. Cache reads
dominate: read it as context carried, not cost.

## Who does what

| Agent | Job | Fallback model |
| --- | --- | --- |
| `architect` | Main session. Plans, specs, decides. Read-only Bash. | opus |
| `scout` | Finds code, traces call paths, runs tests and builds, reads logs. | sonnet |
| `implementer` | Routine specs: CRUD, wiring, tests, renames, simple fixes. | sonnet |
| `hard-implementer` | Concurrency, caching, algorithms, contract changes, security-sensitive code. | opus |
| `code-reviewer` | Reviews every finished diff before commit. | opus |
| `security-reviewer` | Reviews diffs that touch auth, input, queries, paths, secrets, crypto, dependencies. | opus |
| `git-ops` | Every branch, stage, commit, push, pull request, rebase, tag. | sonnet |

The architect names a model and an effort on every spawn, sized to the task; the column is what a worker runs
on in a session without the architect.

## Spec template

Every task spec has these fields: Goal (one sentence), Ladder (the rung the task stops at, and what to reuse:
an existing helper, a stdlib call, a native platform feature or an installed dependency), Context (files and
symbols to read first, with paths), Changes (numbered, each naming the file and the behaviour), Interfaces
(exact signatures, types, routes or schemas), Constraints (patterns to follow, things not to touch; no new
dependency unless the Ladder line names it), Acceptance (commands and the expected result, naming one case
that passes on HEAD and must still pass) and Out of scope. The exact template is in `agents/architect.md`; the
Ladder line pairs with ponytail.

## Model and effort per task

The architect sizes each task, then names `model` and `effort` on the Agent call, from the task and not from
the worker's name.

- Light: mechanical and checkable at a glance, such as one lookup, one command, a rename, a config value or a
  commit of listed files.
- Standard: a few files in one module, a pattern already in the repo, a mistake that tests or review will
  catch.
- Heavy: concurrency, caching, a non-trivial algorithm, a schema or contract change across modules,
  performance, security-sensitive code, or an unclear root cause.

| Size | model | effort |
| --- | --- | --- |
| Light | haiku | low |
| Standard | sonnet | medium for scout and git-ops, high for implementers and reviewers |
| Heavy | opus | high, or xhigh for the implementation itself |

- Reviewers are never Light, and run on at least the model that wrote the diff.
- A failed round raises the next attempt one step: effort first, then model. The hand-off to
  `hard-implementer` after two failed `implementer` rounds is Heavy.
- Do not size a task up to be safe. Never `max` unless the user asks for it.

## The guard

`hooks/architect_guard.py` runs before every Bash and Agent call: exit 2 blocks with a reason on stderr, and
unreadable input fails open.

- Every caller: no `push --force`, `-f`, `+ref` or `--mirror`, `reset --hard`, `clean` or `--no-verify`.
- Mutating git (`add`, `commit`, `push`, `rebase`, `merge`, `checkout`, `stash`, `tag`, `reset`, `worktree`
  and similar) is blocked, by subcommand, for bossa's own agents except `git-ops`; read-only `git stash list`,
  `git tag -l` and `git worktree list` are blocked for workers too. A user's own agents named scout,
  implementer, hard-implementer, code-reviewer, security-reviewer or git-ops are covered; other agents and
  agentless sessions are not.
- The architect as main session: one plain command that starts with `git status`, `git diff`, `git log`, `git
  show`, `git blame`, `ls` or `pwd`. No chaining, pipes, redirection or substitution.
- The architect as main session: every Agent call must name a `model` of haiku, sonnet or opus (case and
  surrounding spaces ignored); a missing, empty or other value, including a full model id, is blocked.
  `BOSSA_WORKER_MODELS`, comma-separated aliases, replaces that list; a blank value keeps the default.
- `BOSSA_HOST=copilot` or `codex` (set by those hosts' hook files): payloads name no agent, so only the first
  rule applies, to every Bash call, and a block also prints the host's deny JSON.

## Other hosts

```
copilot plugin marketplace add rajeshsuramalla/bossa
copilot plugin install bossa@bossa
copilot --agent architect
codex plugin marketplace add rajeshsuramalla/bossa
# then run /plugins in the Codex TUI, open the bossa tab and install
```

The Copilot plugin ships all seven agents (`copilot/agents/*.agent.md`) and the guard hook. Codex plugins
cannot ship agents, so its architect rules (`codex/AGENTS.md`) and workers (`codex/agents/*.toml`) are copied
in by hand (`codex/README.md`, with the hook trust step). Every host file is generated from `agents/*.md` by
`python3 hooks/check_hosts.py --write`.

| | Claude Code | Copilot CLI | Codex CLI |
| --- | --- | --- | --- |
| Architect rules | full | full by structure: no edit or shell tool | copy-in |
| Six agents | full | full | copy-in |
| Git guard | full | destructive git only, every caller | destructive git only, every caller |
| Stats | full | no | no |

## Tested

A live `claude -p --agent bossa:architect` run on Claude Code 2.1.287 showed the architect spawn `bossa:scout`
through the scoped allowlist and the guard block a piped Bash call; `/bossa:stats` ran live too. Only
validated or fed stdin: the companion installs (`caveman@bossa`, `ponytail@bossa`) and the SubagentStart hook.
Only `--selftest` covers worker git blocks, `git-ops` and reviewer spawns, and a bare `architect` agent type.
The Copilot and Codex files were validated structurally only (JSON, TOML and frontmatter parse, guard
selftest); copilot and codex were never run. Per-task model selection is covered by
`architect_guard.py --selftest` only; no live architect session was run with it.

## Pairing with caveman and ponytail

bossa ships its own worker report hook (workers only), so caveman only styles the main session. ponytail
injects its full rules into every subagent unless `PONYTAIL_SUBAGENT_MATCHER` is set in project settings
`env`, e.g. `implementer|hard-implementer` (unanchored, so it matches `bossa:implementer`).

## What to put in your project's CLAUDE.md

The architect and every worker read it, so project knowledge goes there: invariants that must never change and
the tests that guard them, the exact commands to run tests, lint, format and build, protected or generated
paths, trust boundaries, and any branch or commit conventions that differ from the defaults.

## Limits

- A plugin cannot ship `env` or most settings; set `CLAUDE_CODE_SUBAGENT_MODEL` in your project settings.
  bossa workers pin their own `model`, which outranks it, so it only affects other subagents. A subagent's
  model is the first of: the `model` the architect passes on the Agent call, the `model` in the agent file,
  `CLAUDE_CODE_SUBAGENT_MODEL`, the main session's model. Before Claude Code v2.1.251 that variable
  overrode the first two, so with it set, per-task models need v2.1.251 or later.
- `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1` (v2.1.257 or later) puts every worker on one model and takes the
  per-call choice away; the guard then stops asking for a model.
- The per-call `model` takes an alias, not a full model id or `inherit`, so `BOSSA_WORKER_MODELS` holds
  aliases.
- Per-call `effort` needs Claude Code v2.1.292 or later. It overrides the agent file's `effort`;
  `CLAUDE_CODE_EFFORT_LEVEL` overrides both. The guard does not require it, so older versions keep working;
  when the architect omits it, the agent file's `effort` applies.
- `code-reviewer` keeps `memory: project`, stored per project under `.claude/agent-memory/`. Nothing carries
  over between projects.
- Plugin agents ignore `permissionMode`, `hooks` and `mcpServers`, so the guard hook is the only enforcement.
  Without a working Python, `py.sh` exits 1 and Claude Code reports a hook error, but nothing is blocked.
- The guard matches command text. It does not parse `bash -c`, `eval` or wrappers that take options, such as
  `env -i` or `sudo -u`.
- `git commit -n` (short form of `--no-verify`) is not caught; the long form is.
- `BOSSA_WORKER_STYLE=0` in your environment or `env` turns off the worker hook.
- `/bossa:stats` reads the session's current directory: run it at the project root.
- Copilot and Codex agents pin no model or `effort`; use the host's own setting. Those hosts get no per-task
  model choice: their architect copies carry a note in place of the section. The Copilot architect has no
  shell, so `git status`, `git diff` and `git log` go through `scout`. A non-zero hook exit denies Copilot's
  shell call, so a missing Python blocks every shell command there.

## Licence

MIT. See `LICENSE`. Copyright 2026 Rajesh Suramalla.
