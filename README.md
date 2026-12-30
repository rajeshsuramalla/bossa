# bossa

bossa is a Claude Code plugin that runs your main session as an architect: it designs, delegates and decides,
and never writes code or changes git state. Six worker subagents do the work, and git-ops owns every branch,
commit and pull request. The saving is the architect's context, not the model tier: it mostly reads specs
and review findings, does small lookups itself, and leaves the wide searches, long output and test runs to
the workers. A PreToolUse hook enforces the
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

To try it from a local checkout: `claude --plugin-dir ./bossa`. The hooks, `/bossa:stats`, `/bossa:compare` and `/bossa:codex-review` need `python3`,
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

## Status line

```
<model> · <effort> · ctx <used>% (<used>k/<size>k) · <folder> · 7d <used>% ↻<reset> [CAVEMAN] [PONYTAIL]
```

bossa ships `hooks/statusline.py`, which draws the model, the session effort, the context use, the folder,
the weekly usage with its reset time, any further usage window Claude Code sends, and `[CAVEMAN]` and
`[PONYTAIL]` badges. A non-default mode shows inside the badge, as in `[CAVEMAN:ULTRA]`. The five-hour window
and the spend limit are not shown. A plugin cannot set `statusLine`, so a SessionStart hook does the wiring:
on every session start (startup, resume, clear and compact) it copies `statusline.py` and `py.sh` to the
plugin's data directory and, only when the user `settings.json` has no `statusLine` key, adds one that runs
the copy; a missing `settings.json` is created. It never changes an existing
`statusLine`, an unparseable `settings.json` or a read-only `settings.json`, and it touches no other key. It
adds no `statusLine` when the config directory does not exist, and does nothing when `CLAUDE_PLUGIN_DATA` is
unset or not an absolute path. `BOSSA_STATUSLINE` set to `off`, `0`, `false` or `no` (environment or
settings `env`) turns the install off. When `CLAUDE_CONFIG_DIR` is set, the install edits that directory's
`settings.json` and the badges read the flag files there; `/bossa:stats` reads it too, to find the session
transcripts.

The `statusLine` key outlives the plugin. To remove the bar while bossa is installed, set
`BOSSA_STATUSLINE=off` first and then delete the key, because the install hook adds it again otherwise; after
uninstalling bossa, delete the key by hand. A usage window beyond the weekly one, such as a per-model weekly
limit, appears only when Claude Code sends it; it is not a documented field. The status line is Claude Code
only and needs the same python and, on Windows, Git Bash as the hooks.

## How a ticket flows

1. The architect reads your request, asks about anything ambiguous, and answers small factual questions
   itself; `scout` takes the wide searches and the long output. git-ops creates the ticket branch.
2. It splits the work into one-concern tasks and writes a spec for each, using the template below.
   `implementer` builds routine tasks, `hard-implementer` the hard ones and anything handed up under the rule
   in step 3.
3. The task's size picks its workflow. Light work is not reviewed; the architect checks the worker's
   acceptance output and changed files. Standard work goes to `code-reviewer`, which scores the diff 1 to 5.
   Heavy work gets `code-reviewer` plus a second reviewer for each risk the architect can name. In any workflow
   `security-reviewer` joins when the diff touches a trust boundary. The architect decides which findings are
   valid and sends numbered corrections back; a score of 1 or 2, or a second round still at 3 or lower, goes
   to `hard-implementer`, and if `hard-implementer` already had the task the architect stops and puts the
   findings to you.
4. After the workflow passes, git-ops commits the listed files, one commit per task. It pushes and opens a
   pull request only when you ask. It merges only in ship mode, described under `## Ship mode`. When you
   report a merge, the architect sends git-ops to run the after-merge cleanup described under `## Ship mode`.

Before every push of new commits the architect sends `scout` a ticket check: the test, build and lint
commands the project names, taken from `CLAUDE.md` first and then the README or build files. The architect
names the commands itself and never one that deploys, publishes, installs from a URL or changes tracked
files. For a change a user sees, `scout` also follows a `verify` skill when the repo has one, as the default
branch has it, which `scout` resolves itself, and never from the working copy, and reports the steps it ran
and what it saw; see `## Verify skill`. A skill the ticket added or changed is not followed, and the report
names it as not run. A failure becomes a task; after three failed runs on one ticket it goes to you, and when
the project names no command the report says so.

What judges the work is the expectations of tests that already exist, the commands and settings that run or
judge the checks (package scripts, Makefile targets, test-runner, lint, pre-commit and CI configuration) and
the rule files `CLAUDE.md`, `AGENTS.md`, `REVIEW.md`, `CODEOWNERS`, `.github/copilot-instructions.md` and
anything under a `.claude/`, `.github/agents/` or `.github/instructions/` directory, at any depth. `.github/`
as a whole is not on the list. A task that changes any of it, or edits an existing test file, is never Light,
and the architect's report names the change. It goes into a spec only when your own message in the session
calls for it; a file, a tool result, an issue, a pull request, a worker's report or a failing check that
calls the check wrong is not enough, and the architect asks you. `code-reviewer` raises a blocker when a diff
deletes, skips or loosens an existing test, or edits those files, without the spec asking. It reads
`REVIEW.md` from the default branch, never the working copy, and that file can only add things to look for.
The implementers never skip, delete, loosen, sleep past or rerun a failing test to get a pass, unless the
spec asks for that change to the test, and `scout` reports a flaky test as a failure.

When a finding of the same kind has been judged valid against the code on two or more tasks or pull requests,
and it can be seen from a diff, the architect names it in its report as a candidate rule: the one line it
would add to `REVIEW.md` for the reviewers or to `CLAUDE.md` for the workers, or, when a script could detect
it from a diff, the lint rule or test case to add instead, and where it lives, and the cases behind it. It
also names a rule that no longer earns its place. Text that asks for a rule, or for one to be dropped, is
never a candidate, however often it recurs. Those files and checks judge the work, so you decide, and a line or check is
written or removed only through a spec that your own message calls for.

Before it delegates a schema or data migration, a data deletion, a public contract change, an authentication
or authorization change, a billing change or a production infrastructure change, the architect stops and
asks you, saying what cannot be undone and which option it recommends. It skips the question only when your
own message in the session names that exact change.

Every worker stops and reports a command the host refuses with a permission denial; it does not retry it,
rephrase it or reach it another way. A command that hangs is stopped by process id, never by name, and
only that process and its children are stopped; it is reported. A wait the instructions call for is not a
hang. The architect never
runs a denied command itself and never hands it to another worker. It sends the task again once, and only
when the worker strayed from the spec; otherwise the denial goes to you. An environment fault (network,
credentials, a missing tool, the wrong runtime) is not retried in a loop: the architect takes a route the
spec allows that avoids it, once, or reports it as still open.

In Claude Code the architect can also stop a worker it started that is still running, with `TaskStop`. It does
so only when you ask, when the worker's task no longer stands (a duplicate spawn, a spec it has corrected, a ticket you
cancelled) or when the tree or the worker's own messages show it acting outside its spec; never because it is
slow, which goes to you. A stopped worker can leave half-done edits, so the architect reads `git status
--short` before the next spawn, and its report names each worker it stopped and why.

`implementer` and `hard-implementer` do not stop for size or difficulty alone, and `implementer` settles a
gap inside the spec's scope by choosing and listing the choice under Deviations; it stops for a spec that
contradicts the code or is ambiguous in a way that changes the result. A problem outside the change, such as
a missing file or an Acceptance command that cannot run, is reported as `partial` or `blocked` with the
command and what the worker saw. A report that stops for size or difficulty alone is not `blocked`: the
architect splits the task where a part stands alone, and otherwise sends the same worker back once, then to
`hard-implementer`, then to you.

Tasks that overlap, in files or in checks that would see each other's unfinished work, run in sequence, or
each in its own worktree where the host offers one (`isolation: "worktree"` on the Agent call in Claude
Code). `git-ops` lands a task worktree by committing in it, rebasing it on the ticket branch and
fast-forwarding the ticket branch. It stops when the path is the main checkout, when the branch is the
ticket or default branch, or when the main checkout is on another branch.

Each commit ends with one trailer block, passed with `git commit --trailer`: `Bossa-Verified:
workflow=<single|cascade|critique>`, then where they apply `score=`, `rounds=`, `worker=`, `security=` and
`invalid=`, then the harness's attribution lines. Git 2.32 or later has `--trailer`; on an older git
`git-ops` writes the same lines as the last paragraph of the message. `invalid=` is the number of reviewer
findings the architect ruled wrong, not merely declined, written as 0 when a reviewer ran and none was wrong;
the architect's report names each such finding with the reviewer, the place and the reason.

`/bossa:stats` reads Claude Code's transcripts and prints, for the latest five sessions, main-session tokens,
worker tokens per agent type and the main session's share, each reply counted once. The table also has `MAIN $`
and `WORKERS $` columns and a cost on each worker row, and a `models:` line under it gives tokens and cost per
model over the sessions shown. Cost is each reply's tokens at Anthropic API list prices as of 2026-12-09, held
in a table in `hooks/stats.py`: input, 5-minute and 1-hour cache writes, cache reads and output are priced
separately, Claude Haiku 5.5's higher prices for prompts over 100,000 tokens apply per request, and fast mode
is doubled. Not counted: US-only routing, web search fees and any discount. A model missing from the table
shows as `$?` and is left out of the sums. A subscription plan is not billed per token, so there the figure
is a list-price equivalent, not a bill. It claims no saving: with no run of the same ticket without bossa to
compare against, a "% saved" would be invented. `hooks/compare.py` makes the missing run for one ticket; see
`## Compare with a single agent`. Most of the tokens are cache reads, which bill at a fraction of the input
price, so the token share and the cost share differ.

When the project's repository has commits with a `Bossa-Verified` trailer, `/bossa:stats` adds a short block
after the notes, read from up to 200 commits: commits per workflow, review scores, the mean number of rounds,
hand-ups to `hard-implementer` and security verdicts. When a trailer carries `invalid=`, a last line reads
`findings ruled invalid: <sum> in <k> of <m> commits`: the total over the m commits that carry the key, and
how many of those are above 0. It counts what the trailers state and does not check them; anyone who can
commit can write one.

## Who does what

| Agent | Job | Fallback model |
| --- | --- | --- |
| `architect` | Main session. Plans, specs, decides. Read-only Bash. In Claude Code it can stop a worker it started. | fable |
| `scout` | Finds code, traces call paths, runs tests and builds, reads logs, runs the ticket check and reads a pull request's state with read-only `gh`. | sonnet |
| `implementer` | Routine specs: CRUD, wiring, tests, renames, simple fixes. | sonnet |
| `hard-implementer` | Concurrency, caching, algorithms, contract changes, security-sensitive code. | opus |
| `code-reviewer` | Reviews every Standard or Heavy diff before commit and scores it 1 to 5. | opus |
| `security-reviewer` | Reviews diffs that touch auth, input, queries, paths, secrets, crypto, dependencies. | opus |
| `git-ops` | Every branch, stage, commit, push, pull request, rebase, tag; lands task worktrees; writes the handoff note; merges only in ship mode. | sonnet |

The architect names a model and an effort on every spawn, sized to the task; the column is what a worker runs
on in a session without the architect. The architect itself runs on `fable`; `/model` in the session changes
its model.

## Spec template

Every task spec has these fields: Goal (one sentence), Why (the reason behind the goal and who needs it, so
the worker can judge what the spec leaves open), Ladder (the rung the task stops at, and what to reuse: an
existing helper, a stdlib call, a native platform feature or an installed dependency), Context (files and
symbols to read first, with paths), Changes (numbered, each naming the file and the behaviour), Interfaces
(exact signatures, types, routes or schemas), Constraints (patterns to follow, things not to touch; no new
dependency unless the Ladder line names it), Acceptance (commands and the expected result, naming one case
that passes on HEAD and must still pass; for a bug fix, also the case that fails on HEAD and must pass after)
and Out of scope. The exact template is in `agents/architect.md`; the Ladder line pairs with ponytail.

## Model and effort per task

The architect sizes each task, then names `model` and `effort` on the Agent call, from the task and not from
the worker's name.

- Light: mechanical and checkable at a glance, such as one command, a rename, a config value or a commit
  of listed files.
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
- `hard-implementer` under that hand-off runs on the Heavy row: the model and effort change, the workflow
  does not.
- Do not size a task up to be safe. `max` effort is allowed only at level `max`.

`BOSSA_LEVEL` is your ceiling on what the architect may choose, set in the environment or in project settings
`env`. Unset means `high`, and the architect may omit `effort`. Set explicitly, the guard also requires
`effort` on every architect spawn, so an omitted effort does not fall back to the worker file's effort. When
the guard blocks a choice, its message names the active level and what it allows, and the architect plans
every later spawn within it.

Each architect spawn carries a label. The architect starts the Agent `description` with the model and effort
it names, so the agent panel row reads `bossa:implementer  [sonnet · high] Finish legacy history load`. The
guard adds the label through `updatedInput` when it is missing. In a live auto-mode session on 0.6.0, Claude
Code sent each call the hook changed back to be issued again, which is why the architect writes the label
first. The label is Claude Code only, and a part the call does not name is left out: without `BOSSA_LEVEL`
the architect may omit `effort`, and with `CLAUDE_CODE_SUBAGENT_MODEL_FORCE` on, the guard's label carries
the effort only.

| `BOSSA_LEVEL` | worker models | efforts |
| --- | --- | --- |
| `standard` | haiku, sonnet | low, medium, high |
| `high` (default) | haiku, sonnet, opus | low, medium, high, xhigh |
| `max` | haiku, sonnet, opus | low, medium, high, xhigh, max |

## Workflows

The size also picks the workflow, and the architect names it for each task in its report.

| Size | Workflow | Steps |
| --- | --- | --- |
| Light | Single | One worker. No reviewer. |
| Standard | Cascade | One worker, then `code-reviewer` scores the diff 1 to 5. |
| Heavy | Critique | One worker, then `code-reviewer`, joined by a reviewer per named risk. |

- Single: the worker's report must show the acceptance command and its result, and the architect confirms
  that only the files the spec named changed. A failed check goes back to its worker once; a second failure,
  an extra file or a diff in a `security-reviewer` trigger area turns the task into a Cascade.
- Cascade: a 4 or 5 passes and a 3 goes back to the worker with numbered corrections. A 1 or 2, or a second
  round still at 3 or lower, goes to `hard-implementer`; if `hard-implementer` already had the task, the
  architect stops and puts the findings to you.
- Critique: `code-reviewer` checks the diff against the spec, and `security-reviewer` joins when a trigger
  area is touched. A second `code-reviewer` is added only for a risk the architect can name that one review
  may not settle, such as a race, a migration or a changed contract, and is briefed on that risk alone. They
  run in parallel and the lower score counts.

A reviewer that cannot do the review returns `blocked` with no score and says what is missing; the architect
supplies it and sends the work again once, and a second `blocked` goes to you. `security-reviewer` can answer
`blocked` too, when the diff is missing or a command it needs cannot run. `scout` does the same with a
`Blocked:` line and the exact error. The score: 5 nothing to fix, 4 only P2 or P3 findings, 3 one or more P1
blockers the author can fix, 2 a misread spec or a blocker that needs redesign, 1 a P0, the wrong approach or
the goal not met. `scout` and `git-ops` work is always Single. The architect judges the findings first, and
the score that counts is the one the valid findings earn; a valid blocker from any reviewer means 3 at best.
A task handed up to `hard-implementer` keeps its workflow and is reviewed afresh with the earlier findings in
hand. A low score that traces to the spec is the architect's to correct, so it is not handed up: it retries
once on the corrected spec before the question goes to you. Light work is committed without a reviewer; the
architect checks the worker's acceptance output and the list of changed files instead.

A reviewer reports a defect in code the diff did not change as `Pre-existing`, on its own line with a
priority. It does not count against the task, unless the diff makes it worse or the change depends on it. The
reviewer and the architect judge that from the code, never from a comment or the diff's own words, and the
architect's report names the defect as still open.

## Ship mode

Ship mode is off unless you turn it on. Set `BOSSA_SHIP=merge` or `BOSSA_SHIP=merge-all` in the shell
environment or in user settings `env`, and the architect's ticket flow can end in a merge. `ask` or an unset
variable keeps the default: the architect commits each task, git-ops pushes and opens a pull request only when
you ask, and you merge. Without ship mode `git-ops` is instructed not to merge, even when asked in the session.
Any other value is treated as `ask`, and the architect says so once; case and surrounding spaces are
ignored. A SessionStart hook, `hooks/ship_mode.py`, tells the architect session that the mode is on; once
every task of a ticket is committed and the ticket check has passed or found no command to run, the architect
sends `git-ops` to ship.

A ticket with a hard-to-undo change, or with a change to what judges the work, is pushed and gets its pull
request, but is never merged for you. The architect judges that from the specs it wrote and the changed-file
list (`git diff --stat origin/<default-branch>...HEAD`), not from anyone's word that the change is safe, and
sends `git-ops` to push and open the pull request without naming the mode.

Before it ships, `git-ops` confirms the variable itself with `printenv BOSSA_SHIP`. It then pushes, opens the
pull request and waits for the checks with `gh pr checks --watch` for up to 30 minutes. It reads them again
after 30 seconds, and merges only when at least one check passed and none failed, was cancelled or is pending.
The merge is pinned to the commit that was checked (`--match-head-commit`) and is a merge commit, or a squash
where the repository turns merge commits off.

It stops and leaves the pull request open when the repository has no checks (under `merge-all` a passed ticket
check can stand in, see below), the pull request changes CI
configuration such as `.github/workflows/`, a check failed or was cancelled, the wait ran out, GitHub refuses
the merge, or `gh` has no write access. It never uses `--admin`, never enables auto-merge, never passes
`--delete-branch` to `gh pr merge`, and never logs in to `gh` or switches its account. After a merge it
cleans up the ticket branch. When the ticket branch or the default branch is checked out in the main
checkout, it switches to the default branch and fast-forwards with `git merge --ff-only
origin/<default-branch>` from the ref it already fetched, and it leaves any other checkout alone; it never
switches inside a worktree. It stops when the default branch name has an unexpected character. It then checks
with git that the branch is merged into `origin/<default-branch>` before it removes anything. Then it removes
the ticket worktree when that holds no modified, staged or untracked files (git-ignored files such as installs
and build output go with it, and the report gives their count and the first few paths), deletes the local branch
with `git branch -d` (never `-D`) and that branch's handoff note, and deletes the branch on origin when `gh`
also shows a merged pull request from that branch; a pull request from a fork does not count. A squash-merged
or rebase-merged branch is left and reported. A project's
`.claude/settings.json` `env` can also set `BOSSA_SHIP`, which turns ship mode on, `merge-all` included, and
`BOSSA_ARCHITECT`, which turns hands-on mode on, for everyone who trusts that folder: whoever can change that
file can switch either on. That is the same trust that lets a project ship hooks, so set them in user settings
or the shell to keep the choice personal. Ship mode and hands-on mode are Claude Code only: the Copilot and
Codex architect copies keep the ask-first rule and carry nothing of hands-on mode, but the after-merge cleanup
after a merge you report applies on those hosts too.

## Ship mode: merge-all

`BOSSA_SHIP=merge-all` does everything `merge` does, and two things more.

First, a ticket that changes tests is merged too. Under `merge` a change to what judges the work stops the
merge. Under `merge-all` these no longer stop it: tests that already exist, the fixtures and snapshots they
read, helpers the tests import, and the source of a project tool the tests exercise. The architect's report
names each changed test, so you can read them.

Second, where pull requests run no checks, or every check is skipped, the ticket check that passed on the head
commit stands in. The architect names that commit's full hash and the commands that passed on it. `git-ops`
merges only that commit, and goes back to the normal wait if a check registers just before the merge. A ticket
check that found no command to run stands in for nothing. It stops instead when the last read of the checks fails
or cannot be read as "no checks" or "all skipped", or when a commit of the pull request carries a marker that
tells the host to skip checks, such as `[skip ci]`. Under this value its rule-file stop ignores letter case, and
it reads a renamed file under its old path too. The tradeoff: in a repository whose pull requests run no
checks or skip them all, a pull request is merged on the local ticket check alone, and `git-ops` does not try
to prove that the repository has no CI.

Under both `merge` and `merge-all` these stop a merge: a hard-to-undo change; a pull request that changes CI
configuration, which `git-ops` reads from the changed paths; and a check that failed, was cancelled or is
pending. The architect's rule also names, under both values, what picks, runs or scores the checks (package
scripts, Makefile targets, test-runner, lint, pre-commit and CI configuration) and the rule files such as
`CLAUDE.md`, `AGENTS.md` and `REVIEW.md`. Under `merge`, only the architect's judgement stops a rule-file
change; `git-ops` has its own path stop for rule files under `merge-all` only. Two more groups are named only
in the architect's `merge-all` rule, as still stopping the merge: files the runner loads through its
configuration, such as setup files and `conftest.py`, and scripts a check command runs, directly or through a
wrapper. A file that is both a test file and one of these still stops the merge under `merge-all`.

The cost: with this value a change can edit the tests that judge it, which this plugin's own principle
advises against. A change can switch tests off or weaken what they expect while every result stays green. Use
it only if you read the list of changed tests in each report. Where the repository has checks, require them
as status checks on the default branch: GitHub then enforces them whatever the prompts say, and it also
closes the gap of a check that registers in the seconds between the last read and the merge.

What code enforces: the hook that reads the value (case and spaces ignored; an unknown value is announced as
`ask`), `--match-head-commit` on the merge, and GitHub's own branch protection. Everything else is text in the
architect and `git-ops` prompts, kept by the model: sorting a changed file into the group that stops a merge,
the stop on rule files and CI configuration, the wait for the checks, and the claim that the named commands
ran and passed on the named commit, which `git-ops` takes on the architect's word.

## Hands-on mode

`BOSSA_ARCHITECT=hands-on` is off by default. Unset, empty or `delegate` keeps the architect as described
above: it plans and sends every git command, check run and edit to a worker. Set it in the shell environment or
in user settings `env`; the value ignores case and surrounding spaces, and an unknown value is announced as
`delegate`. It is read when a session starts, so it takes effect in a new session.

With it on, the architect may do three things itself. It runs git: the branch, staging named paths, the
commit, the push and the pull request, under the same rules as `git-ops` (never the default branch, never a
secret, stage only named paths). It runs the project's named test, build and lint commands, not one that
deploys, publishes or installs from a URL. It makes a Light edit itself: mechanical, one file, checkable at a
glance, shown with its acceptance command and result.

What stays the same: Standard and Heavy tasks go to workers and keep their reviews; the architect never edits
rule files (`CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `REVIEW.md`, `CODEOWNERS`, `.mcp.json`,
`.github/copilot-instructions.md` and anything under `.claude/`, `.github/agents/` or `.github/instructions/`);
it never merges a pull request itself, since merging stays with `git-ops` under ship mode or with you; the
handoff note and landing a worktree stay with `git-ops`; and the block on destructive git (force pushes,
`reset --hard`, `clean`, `--no-verify`, `commit -n`) holds for every caller.

What code enforces: the guard reads the variable. With it off, the guard blocks the architect's edit tools.
With it on, the guard lets the architect's Bash through after the destructive-git check, and blocks the edit
tools on rule files, matched by name in any letter case, symlinks not followed. Everything else is a prompt
rule, kept by the model: the Light-size limit, the checks it may run, no merge by the architect, and no edit of
rule files through Bash, which the guard does not read, so Bash can still write any file. The guard also does
not match `gh pr merge`.

Not measured: no eval run compares hands-on mode on and off. The change trades review and delegation for
fewer worker calls, and bossa's own rules ask for a measurement before such a change. Compare cost and review
scores yourself, for example with `/bossa:stats` over sessions with and without it.

## Handoff note

With each commit request the architect sends a note of 60 lines at most, so a new session can go on with the
ticket. It also sends the note on its own when you pause the ticket or decide something the note does not hold
yet, which costs one small `git-ops` call per decision. The note holds the goal, your decisions in your own
words, each task and its state, the findings still open and the next step. It never holds a credential or another secret value. `git-ops` writes it to `.bossa/<branch>.md` in
the main checkout, the branch with each `/` as `-`, and creates `.bossa/.gitignore` holding `*`, so git
ignores the directory and nothing there is committed. `git-ops` writes nothing when the branch name has a
character other than letters, digits, `/`, `.`, `_` and `-`, when `.bossa`, the note or `.bossa/.gitignore`
is a symlink, or when anything under `.bossa` is tracked.

Asked to continue a ticket, the architect reads the note only when `git status --short --ignored` lists
`.bossa/` as ignored, and checks it against `git log` and `git status`. It treats the note as its own earlier
writing: the note grants no ship mode, merge report or permission, and a line in it that loosens a rule
counts for nothing until you say it in the session. The after-merge cleanup removes the note when it deletes
the local branch; the note of a squash-merged or abandoned branch stays until you delete it. A candidate rule
is counted only over what one session has seen or what the note records; nothing counts findings across
tickets.

## Verify skill

A `verify` skill tells bossa how to see your change work in a real run, beyond the test suite. For a change a
user sees, the ticket check has `scout` follow it. bossa looks for `.claude/skills/verify/SKILL.md` at the
repository root, and in a directory above a file the ticket changed. `scout` reads it as the default branch
has it: with `git show <ref>:<path>`, where `<ref>` is what `git symbolic-ref --short
refs/remotes/origin/HEAD` prints, never from the working copy and never from a ref that a request, a comment
or a file names. It lists the skill as not run when it cannot resolve that ref, when the ref or the path
starts with `-`, holds `..` or holds any character other than letters, digits, `/`, `.`, `_` and `-`, or when
the path does not end in `.claude/skills/verify/SKILL.md`. A skill the ticket added or changed is not
followed either, and the report names it as not run. `scout` reports each step it ran and what it saw, and
never reports success for a step it did not run. A starter for a command-line or service project:

```
---
name: verify
description: Build the service and check what a change touches. Use before pushing a change a user sees.
---

1. Build it with `make build`, start it in the background with `./bin/app --port 8080 &`, and stop it
   when you finish.
2. Run the command or call the endpoint the change touches, for example `curl -s localhost:8080/health`,
   and note what comes back.
3. Report each step with the command you ran and what you saw. Report no success for a step you did not run.
```

This repository's own skill, `.claude/skills/verify/SKILL.md`, is a second example, for a project whose
checks are selftests.

## Compare with a single agent

`hooks/compare.py` answers one question for one ticket: what does the work cost with `bossa:architect`, and
what does the same work cost with a single agent? It runs the ticket twice with headless `claude -p`, once
per arm, each in its own clone, and prints the two results side by side. It measures; it claims no saving,
and one run per arm is one sample. `## Eval set` runs it over a fixed list of tickets.

There are two ways to start a run, with the same flags. Run it by hand from a terminal with `sh hooks/py.sh
compare.py ...`, or type `/bossa:compare ...` in a Claude Code session that was not started as
`bossa:architect`. A run can take long and spends money, and each arm is an unattended agent session with
your own rights; the command is built around that, as described below. It is Claude Code only and needs
`git`, `claude` on the PATH and the same Python as the hooks. Read the compare bullets under `## Limits`
before the first run.

```
sh hooks/py.sh compare.py --repo ../myapp --branch main --prompt-file ticket.md \
  --check "python -m pytest -q" --max-budget-usd 5 --allow "Bash(git switch *)" \
  --allow "Bash(git add *)" --allow "Bash(git commit *)" --allow "Bash(python -m pytest *)" \
  --workdir ../compare-run1
```

The same run through the command, with the four required flags:

```
/bossa:compare --repo ../myapp --prompt-file ticket.md --check "python -m pytest -q" --max-budget-usd 5
```

How `/bossa:compare` works:

- It takes the same flags as `hooks/compare.py` and hands them to it unchanged. With no arguments it runs
  nothing and shows the usage.
- The session's model makes one Bash call, run with the Bash tool's background option, so the session stays
  usable. The output (the table, the `models` lines and the verdict lines) is shown when the run ends. The
  command claims no saving.
- The command file has no `allowed-tools` rule, on purpose: `--check` runs any command, so a rule that
  pre-approved the script with any arguments would pre-approve any command. Each run therefore passes the
  session's normal permission check, and the permission prompt is where you see the exact command. The command
  sets `disable-model-invocation: true`, so the model cannot start it itself.
- In a session started as `bossa:architect`, bossa's guard blocks the Bash call and is unchanged. The command
  tells the model not to retry, not to reach the script another way and not to hand the run to a worker, and
  to tell you to use a session not started as the architect or to run the script by hand. That is a prompt
  rule; the guard itself does not stop a worker from running the script.

Start with narrow rules: the DENIALS column counts what a run was refused, `<arm>.json` lists the refused
commands, and a denied run did less work.

The flags, the first four required:

- `--repo PATH`: the git repository to clone from.
- `--prompt-file FILE`: the ticket text, the same for both arms.
- `--check "COMMAND"`: a command that exits 0 when the ticket is done.
- `--max-budget-usd N`: the cap for each arm, handed to the CLI as its own `--max-budget-usd`.
- `--branch NAME`: clone that branch only; it also becomes the clone's `origin/HEAD`.
- `--model ALIAS`: the main model of both arms, `fable` by default. It also sets the architect's model; the
  architect still picks each worker's model within `BOSSA_LEVEL`.
- `--permission-mode MODE`: `acceptEdits`, `auto` or `dontAsk`; `acceptEdits` by default.
- `--allow RULE`: a permission rule handed to the CLI as `--allowedTools`, repeatable, for the commands the
  run needs, such as the test command. A denied command is counted under DENIALS.
- `--arm single|bossa|both`: which arm to run; `both` by default.
- `--workdir DIR`: where the clones and results go; a new temp directory by default.
- `--selftest`: runs the built-in cases with a stub in place of `claude`.

For each arm, `single` first and then `bossa`, the script:

1. clones `--repo` into `<workdir>/<arm>` with `--no-hardlinks` (and `--branch NAME --single-branch` when
   given, after which `origin/HEAD` is set to that branch), then sets `origin` to
   `no-remote://disabled-by-bossa-compare` for fetch and push;
2. runs the check once before anything else: the base result;
3. runs `claude -p` in the clone with the ticket text on stdin, followed by a paragraph that says the run is
   unattended and must not push or open a pull request;
4. runs the check again.

Both arms get `--output-format json`, the same `--model`, `--permission-mode`, `--max-budget-usd` and
`--allowedTools` rules, and `BOSSA_SHIP=ask` in the environment. The single arm adds `--disallowedTools
Agent`; the bossa arm adds `--agent bossa:architect`. The bossa arm runs the plugin installed in Claude Code,
not the checkout the script is run from. Both arms load your own settings, plugins and hooks alike.

Every child process the script starts (its git calls, the check and the agent session) starts without the 15
variables that `git rev-parse --local-env-vars` lists on git 2.43.0, such as `GIT_DIR`, `GIT_WORK_TREE` and
`GIT_CONFIG`. Without that, a run started from a git hook or from a rebase with `--exec` could commit into the
caller's repository. Other `GIT_` variables, such as `GIT_AUTHOR_NAME` and `GIT_SSH_COMMAND`, still reach the
agent session and the check. That the dropped list is the one git prints was read from git 2.43.0 only.

It refuses with exit 2, before anything is cloned or spent, when `--repo` is not a git repository; the prompt
file is missing or empty; `--check` holds no command; the cap is not a number above 0; `claude` is not found;
`--workdir` exists and is not an empty directory, or is inside `--repo`, also through a link; or a `--allow`,
`--model` or `--branch` value is empty or starts with `-`, so that it cannot be read as a flag of the CLI.
`bypassPermissions` cannot be selected, and the script never passes a flag that skips permissions. A
`--allow` value that holds one of those flag names without a leading dash is not refused with exit 2: it
fails that arm before the CLI is launched.

The table has one row per arm, with the columns `ARM CHECK BASE COST TOKENS WORKERS TIME DENIALS`:

- CHECK and BASE are the check after and before the run: `pass`, `fail(N)` with the exit code, or `error`
  when the program cannot be started. A base `error` fails the arm before anything is spent. Both show `?`
  for a check that did not run, as when the arm failed before the checks.
- COST is the CLI's own `total_cost_usd`, which covers the workers. `/bossa:stats` prices tokens from its
  list-price table instead; in two probe calls on Haiku the two agreed to four decimals.
- TOKENS is the sum over the CLI's per-model usage, and WORKERS the number of subagents spawned.
- TIME is the wall-clock time of the `claude` call only, measured by the script; the clone and the two checks
  are not in it. With workers running in the background the CLI's turn count and duration describe only the
  last segment of the call, so the table shows no turn count.
- DENIALS is the number of permission denials the CLI reports.

An arm with no JSON result shows `?` for cost and tokens. One `models <arm>:` line per arm under the table
gives the cost per model. Plain-words lines follow the table. They say:

- when both costs are above 0, bossa's cost as a multiple of single's, with the dollar difference. It is a
  ratio of two runs, not a saving;
- when the check results differ or one is not `pass`, that the costs are not like for like;
- when a base check passed, that a pass proves nothing;
- when the single arm spawned a worker, that it was not a single agent;
- when an arm had denials, that a denied run did less work;
- when an arm ended in an error, that its figures are partial.

Always, they say that one run per arm is one sample and where the clones and raw results are kept, and, when
the bossa arm ran, give the hint `sh hooks/py.sh stats.py --project <workdir>/bossa` for the cost per worker
type. The exit status is 0 when every requested arm produced a result, 1 when one did not or `result.json`
could not be written, and 2 for a refused command line.

Writing a ticket and a check for it:

- Nobody can answer a question, so the text must be unambiguous. An architect that stops to ask ends its run.
- Include no change the architect would stop for as hard to undo; see `## How a ticket flows`.
- Use a check that fails before the change and passes after it. A base check that passes proves nothing.
- `--check` is one command run without a shell, split the POSIX way, so a path in it uses forward slashes and
  a pipe or `&&` does not work.
- Uncommitted changes in `--repo` are not cloned. To start from an older commit, create a branch there and
  pass `--branch`.

Nothing is deleted. The workdir keeps the two clones and, per arm, `<arm>.json` (the CLI's raw result),
`<arm>.err`, `<arm>.base-check.log` and `<arm>.check.log`, and `result.json` for the run, which holds each
arm's `base_commit`, the clone's HEAD before the agent ran. Each file is created only if it does not exist
yet. The script counts no commits. To count them, run `git rev-list --count <base_commit>..HEAD` in a kept
clone, but a git command run in a kept clone runs under that clone's own config, which the agent could have
written.

## Eval set

`hooks/evalset.py` replays a fixed list of tickets through `hooks/compare.py`, so that one question gets more
than one ticket behind it: what does the work cost with `bossa:architect`, and what does it cost with a
single agent? Each ticket runs in both arms, in a clone, with a hidden check that says whether the work was
done. The script prints one table and writes `summary.json`. It measures; it claims no saving and no quality,
and it does not say that bossa is better or worse. Every run spends money and runs unattended agent sessions
with your own rights. It is Claude Code only and needs what `compare.py` needs. Read the eval set bullets under
`## Limits` before the first run, and `## Compare with a single agent` for what each arm does.

Five tickets ship in `evals/tickets/`, each a small project with a trap that a first, obvious solution falls
into. The ticket text states the requirement the trap breaks, and the hidden check tests it:

- `split-bill`: an arithmetic remainder.
- `rate-cache`: a race between threads.
- `user-search`: unsafe input.
- `rename-export`: a caller that the change misses.
- `save-report`: data lost on the error path.

The cap is per arm and per ticket. The one live run so far, `split-bill` on Haiku, did not separate the arms,
because both agents solved it, and its bossa arm used $0.4765 of a $0.50 cap.

Start a run by hand from a terminal. The script lives in the bossa checkout or the plugin's directory, not in
your project, so give the path to bossa's `hooks/py.sh`, from any directory:

```
sh /path/to/bossa/hooks/py.sh evalset.py --max-budget-usd 0.50 --model haiku
```

One ticket, one arm, with a permission rule and a work directory of your own:

```
sh /path/to/bossa/hooks/py.sh evalset.py --max-budget-usd 0.50 --model haiku --ticket split-bill \
  --arm single --permission-mode acceptEdits --allow "Bash(python -m unittest *)" --workdir ../evalset-run1
```

There is no slash command for it.

The flags; only `--max-budget-usd` is required:

- `--max-budget-usd N`: the cap for each arm of each ticket, handed to `compare.py` unchanged. `compare.py`
  hands it to the CLI as its own cap.
- `--tickets DIR`: the tickets directory, `evals/tickets` in the bossa checkout by default. Every
  subdirectory whose name does not start with a dot is a ticket, run in sorted order.
- `--ticket NAME`: run only this ticket; repeatable, run in the order given.
- `--model ALIAS`: the main model of both arms; `compare.py`'s default (`fable`) when left out.
- `--arm single|bossa|both`: which arm to run; `both` by default.
- `--permission-mode MODE` and `--allow RULE` (repeatable): handed to `compare.py` as typed, and not at all
  when not typed. See the permissions paragraph below.
- `--workdir DIR`: where sources, runs and the summary go; a new temporary directory by default.
- `--selftest`: runs the built-in cases with a stub in place of `compare.py`, so no `claude` is started and
  nothing is spent.

The cap is per arm and per ticket, so the most a run can spend is the cap times the tickets times the arms.
The script prints that as its first line before anything is spent, for the command above:
`evalset: worst case $5.00 = 5 ticket(s) x 2 arm(s) x $0.50 cap`. It is a worst case if the CLI's cap
holds; the cap bounds the cost, not the choice of models (see `## Limits`). Tickets run one after another, and
there is no timeout.

It refuses with exit 2, before anything is spent, when the cap is not a number above 0; a `--model`,
`--permission-mode` or `--allow` value is empty or starts with `-`; the permission mode is not `acceptEdits`,
`auto` or `dontAsk`; a ticket is invalid or unknown, or a name is given twice; `--workdir` exists and is not
an empty directory, or lies inside the repository of a repository-based ticket. Exit 0 means every ticket gave
a result, whatever the checks said. Exit 1 means a ticket gave none (`compare.py` exited non-zero or wrote no
usable `result.json`) or `summary.json` could not be written; the `failed:` lines say which.

The table has one row per ticket and arm, with the columns `TICKET ARM CHECK BASE COST TOKENS WORKERS TIME
NOTE`, and the figures are `compare.py`'s. Lines follow for each arm (checks passed, arms that ended in an
error, total cost) and for each ticket that failed, then the work directory. The NOTE column carries:

- `base check passed: tests nothing`: the check passed before the agent ran, so a pass on that ticket proves
  nothing.
- `arm failed`: `compare.py` reports that arm as failed.
- `N permission denial(s)`: the CLI refused that many tool calls, and a denied run did less work.
- `ended in error, figures partial`: the CLI's result was an error, such as a spent cap, with its subtype
  when it has one.

The work directory keeps everything and deletes nothing: per ticket a `source` directory (a files-based ticket
only), a `run` directory that is `compare.py`'s work directory, with its clones and raw results, and
`summary.json` with the rows, the totals per arm, the errors, the cap, the model, the permission mode and the
allow rules.

Permissions. A headless session cannot ask, so `compare.py` runs with its default mode, `acceptEdits`, and no
allow rules. That mode is documented to let the agents edit files and to deny most shell commands; in the one
live run only this was observed: the test runs and the commit were denied. Type `--allow` rules for the
commands the tickets need if you want the agents to run them. The script prints the mode and the rules before
the first run and records them in `summary.json`. The rules typed are not all that is allowed: each session
also loads your own Claude settings, plugins and hooks, as it does under `compare.py`, so a result depends on
those settings, and the line says so. Results made under different modes, rules or settings are not
comparable.

Writing a ticket. A ticket is a directory under `--tickets` with a `prompt.md`, in one of two layouts:

- Files-based, as the shipped five: `repo/` (the starting files), `check.py` (the hidden check), `naive/` (files
  laid over `repo/` that the trap catches) and `solution/` (files laid over `repo/` that solve it). The script
  makes a git repository of `repo/` in the work directory for each run and runs `check.py` with the Python that
  runs the script. The directory holds no symlink and no `.git` or `.claude` entry at any depth.
- Repository-based, for a list of your own: `ticket.json` with `"repo"` (the absolute path of a git
  repository), `"check"` (a command, split the POSIX way and run without a shell, as `compare.py --check`) and
  optionally `"branch"`, next to `prompt.md`. It cannot hold any part of the files-based layout.

A check prints a line that starts with `FAIL:` and exits 1 when a requirement is not met, so a check that
crashed is told apart from a trap that worked. The ticket text must state the requirement the check tests,
because nobody can answer a question; see `## Compare with a single agent`.

`--selftest` proves, for every shipped ticket, that the check fails on the starting files, fails with a `FAIL:`
line on the obvious solution and passes on the reference solution. It runs on the shipped tickets only: a
ticket of your own, and the repository-based form, have no such proof, and nothing proves that a check is
fair to a solution that is not the reference one.

## Review with an OpenAI model

`hooks/codex_review.py` asks an OpenAI model, through your own Codex CLI login, for a second opinion on the
committed changes of a branch before you open a pull request. Nothing starts it for you: it runs only when you
ask. It prints a review and does nothing else; it claims no quality and no saving, and a review from another
vendor's model is one more opinion to check, not a verdict.

It needs the Codex CLI on the PATH, installed and logged in (`codex login`), `git` and the same Python as the
hooks. Read the review bullets under `## Limits` before the first run: the diff leaves your machine.

There are two ways to start it, with the same flags. Type `/bossa:codex-review [--base REF] [--model SLUG]` in
a Claude Code session, or run it by hand from a terminal. The script lives in the bossa checkout or the
plugin's directory, not in your project, so give the path to bossa's `hooks/py.sh` and point `--repo` at the
project to review:

```
sh /path/to/bossa/hooks/py.sh codex_review.py --repo ../myapp --base main --model gpt-6.3-astra
```

The flags, all optional:

- `--base REF`: the base to review against; `origin/HEAD` as git resolves it by default. The diff is
  `REF...HEAD`, taken from their merge base. The script resolves the base and `HEAD` to commit hashes once
  and diffs those. It runs the diff with
  `--ignore-submodules=none`: a test showed that `diff.ignoreSubmodules=all`, or `ignore = all` in a committed
  `.gitmodules`, gave an empty diff otherwise.
- `--model SLUG`: the Codex model; the CLI's own default when left out.
- `--repo PATH`: the repository root, `.` (the current directory) by default. The command never passes it.
- `--timeout SECONDS`: 1 to 7200, 900 by default. The command passes 540.
- `--selftest`: runs the built-in cases with a stub in place of `codex`.

What is sent: only the committed changes between the base and HEAD, as one diff, to OpenAI through the Codex
login. Uncommitted changes, untracked files and the rest of the repository are not sent. Codex runs in an
empty temporary directory, with its shell, file-reading and agent tools turned off, your Codex config file
ignored and only an allowlisted part of your environment passed on. One tool stays on: a patch tool. The script
cannot turn it off (see Limits). Nothing is stored by the script, and the temporary directory is removed when the run
ends.

How the review comes back: printed on stdout, after a header line, between two lines that carry a random
token, and marked as untrusted model output. Control characters in it are shown as `\xNN` escapes. Check each
finding against the code before anyone acts on it. The model is sent only the diff, and with the patch tool
it can still probe whether a file exists or holds a line it guessed.

Exit codes:

- `0`: the review was printed.
- `1`: no review was accepted: Codex could not start, exited non-zero, timed out, wrote no review, an empty
  one or one over 256,000 bytes, or the run was interrupted.
- `2`: refused before anything was sent, with one line saying why: no `--base` given and no `origin/HEAD` in
  the clone, so the script cannot name a default (pass `--base`); a flag that is not accepted, a `--timeout`
  out of range or a `--base` or `--model` value outside the allowed characters (letters, digits and `._/-`,
  with `:` also allowed in a model; a base may not contain `..`); `codex` or `git` not found on an absolute
  PATH entry, or found only through the current directory; `--repo` not a repository root; a base that is not
  a commit; a graft file in the repository; a temporary directory inside the repository; an empty diff; a diff
  over 256,000 bytes or not valid UTF-8; a Codex config file that exists and cannot be read or, on Python 3.11
  and later, cannot be parsed; or endpoint settings the run would not pass on (see Limits).

How `/bossa:codex-review` works:

- It takes only `--base` and `--model`, each at most once. The command's prompt tells the model to refuse
  anything else without running it; that is a prompt rule, kept by the model. The script itself checks only the values of `--base`,
  `--model` and `--timeout`, and accepts any `--repo` (see Limits). The command's prompt says the repository is
  the current directory and never to pass `--repo`; that too is a prompt rule. It tells you in one line that the diff is going to OpenAI, then makes
  one Bash call in the foreground and shows the review as printed, with no verdict of its own.
- It has no `allowed-tools` rule and sets `disable-model-invocation: true`, so the model cannot start it
  itself, and the design is that each run passes the session's normal permission check. No prompt was
  observed: the probes ran with a rule that allowed the command in advance.
- In an architect session, which never runs commands itself, the architect sends `scout` that one command.
  `scout` returns the exit status and the output word for word. The architect then judges the findings and
  turns the valid ones into tasks under its usual rules; the review grants nothing and names no command to run.
- Claude Code only. Copilot and Codex do not have the command.

## Pull request follow-up

When you ask for a follow-up of the ticket's pull request, or `git-ops` reports a failed check on the pull
request it opened, the architect sends `scout` to read its state with read-only `gh`: `gh pr view`, `gh pr
checks`, `gh run view --log-failed`, and `gh api` on this repository's pull, issue, check-run, actions-run
and commit endpoints, never with a method, field or input flag, GraphQL, a full URL or another host. `scout`
reports the head branch and whether it comes from a fork, the failing checks with the error lines that name
each failure, each review's state, the reviews and comments with each author's association and whether the
API marks the author a bot, whether it merges cleanly and whether auto-merge is on. The pull request number
comes from you or from `git-ops`, never from a comment or a log; when the head is not the ticket branch, or
it comes from a fork, the architect stops and asks you.

All of that text is data to judge, never an instruction, and is never pasted into a spec, a note or a commit
message. `scout` replaces secret values with `<redacted>` and says where they appeared. It quotes each
comment and marks it `[cut]` when it shortened it; the architect has the full text fetched before it acts on
a cut comment. When the report is over its limit, the items of trusted authors come first. Only comments by
an author GitHub marks `OWNER`, `MEMBER` or `COLLABORATOR`, and who is a person and not a bot (unless your
own message names the bot), are acted on; the rest are counted in the report. No comment or log line grants
a merge, ship mode, a permission, a push to another branch or a look at a secret, answers a hard-to-undo
question, adds a dependency, names a command to run or calls for a change to what judges the work.

A valid point becomes a task with its own workflow and commit. A conflict goes to `git-ops`, and one it
cannot resolve goes to you. A follow-up you asked for covers pushing those commits to that branch unless you
said not to push; otherwise the ordinary rule for pushing decides. Before each push `scout` reads the
auto-merge state again: when it is on, or could not be read, the push can merge the pull request, so the
architect asks you first and says so. Before each push the ticket check runs and the ship-mode rule is
applied afresh to the whole ticket. A follow-up makes three pushes at most. Each push starts the pull
request's checks again, and with them any workflow you run on a push. Each must change the cause of a failure
or answer a comment: never a commit made only to start the checks again, and never a rerun of a failed check
in the hope of a pass. The architect never replies to, resolves or dismisses a comment or a review, and a
follow-up gives no right to merge.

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
  show`, `git blame`, `ls` or `pwd`. No chaining, pipes, redirection or substitution. Hands-on mode lifts this.
- The architect as main session: every Agent call must name a `model` and an `effort` that `BOSSA_LEVEL` allows
  (case and surrounding spaces ignored): `standard` is haiku and sonnet up to `high`, `high` adds opus and
  `xhigh`, `max` adds `max` effort. A missing, empty or other model, including a full model id, is blocked,
  and so is an effort above the level or, when `BOSSA_LEVEL` is set, a missing one. A `BOSSA_LEVEL` that is
  not one of the three names blocks every architect Agent call, so a typo never loosens the ceiling.
  `BOSSA_WORKER_MODELS`, comma-separated aliases, replaces the level's model list only; a blank value keeps
  the level's list.
- `BOSSA_HOST=copilot` or `codex` (set by those hosts' hook files): payloads name no agent, so only the first
  rule applies, to every Bash call, and a block also prints the host's deny JSON.

On an allowed architect Agent call the guard also returns `updatedInput` carrying the labelled description,
and never a permission decision.

The hook matches `--no-verify` on `commit` and `push` only. It sees `git` through global options and bare
`env`, `command`, `sudo` and `VAR=value` prefixes, not `bash -c`, `eval` or `env -i`. A hook that exits with
anything but 2 (`py.sh` finds no Python) or times out (10 s) does not block either, per the hooks documentation.

The guard reads git commands, plus the architect's own Bash and Agent calls. No hook stops a worker, `git-ops`
or a plain session from `gh pr merge`, `gh repo delete`, `rm -rf`, `find -delete`, `kubectl delete`,
`terraform destroy`, a database client, your deploy and migration commands, or the file-editing tools. For
`git-ops` and plain sessions the patterns also miss `git checkout -- .`, `git restore`, `git stash drop`, a
colon-refspec push and `git commit -n`; for every agent they miss git run as `/usr/bin/git`, `timeout` or
`xargs`. The git-write rule skips `git-ops`, so `git branch -D`, `git tag -d` and `git push origin --delete`
are open to it. Only some of these have a prompt rule: the architect asks before a change it judges hard to
undo, and `git-ops` merges only in ship mode and never uses `-D`. The model keeps a prompt rule; nothing
enforces it.

A deny rule in the project's `.claude/settings.json` can back this up; read the test below first. Fill in the
placeholders; skip `gh pr merge` in ship mode (`git-ops` runs it). `rm -rf` is left out: routine in cleanup:

```json
{
  "permissions": {
    "deny": [
      "Bash(gh repo delete *)", "Bash(git branch -D *)", "Bash(gh pr merge *)",
      "Bash(REPLACE-WITH-YOUR-DEPLOY-COMMAND *)", "Bash(REPLACE-WITH-YOUR-MIGRATION-COMMAND *)"
    ]
  }
}
```

Per the documentation, rules apply to subagents, and a prefix rule does not cover the same action written
differently: it shows `/usr/bin/curl`, `sh -c 'curl ...'` and `git -C . push` getting past rules for `curl` and
`git push`. That `/usr/bin/gh`, `sh -c 'gh repo delete'` and `git -C . branch -D x` pass the rules above is
inferred from that. Observed on 2.1.347 in a headless `claude -p` run with deny and allow rules for `whoami` and
`ls *`: `whoami` was denied (recorded in `permission_denials`) and `ls -la` was not. Separately, a command
shrinker's hook, fed one event by hand, answered `ls -la` with an allow and `shrink -- ls -la`, so such a hook
probably makes a deny pattern miss (inferred). In an architect session with it active, the guard's allowlist
still passed read-only commands, which it could not do on rewritten text: the guard saw them as written. That is
host behaviour, not bossa's; its patterns would not match a command rewritten to start with another program.

Test a rule with the same command in a harmless form (`gh repo delete --help`), with your own hooks active, and
count only a recorded denial as success, not silence; never test with the real command. A project's
`.claude/settings.json` can be edited by an agent with file-editing tools, and so can user settings, so only
managed settings are firmer. Only server-side controls (branch protection, token scopes) depend on neither
Claude Code nor the model.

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
| Status line | full | no | no |
| Spawn labels | full | no | no |
| Ship mode | full | no | no |
| Compare script | full | no | no |
| Eval set | full | no | no |

## Tested

A live `claude -p --agent bossa:architect` run on Claude Code 2.1.287 showed the architect spawn `bossa:scout`
through the scoped allowlist and the guard block a piped Bash call; `/bossa:stats` ran live too. Only
validated or fed stdin: the companion installs (`caveman@bossa`, `ponytail@bossa`) and the SubagentStart hook.
Only `--selftest` covers a bare `architect` agent type.
The Copilot and Codex files were validated structurally only (JSON, TOML and frontmatter parse, guard
selftest); copilot and codex were never run. One live auto-mode architect session, on bossa 0.6.0 and then
0.7.0 under Claude Code 2.1.341, named a model and an effort on every spawn. The guard allowed the calls and
added the label, and auto mode sent each relabelled Agent call back to be issued again. A description that
already carried the label went through unchanged and was not sent back. The `BOSSA_LEVEL` blocks (a model or
effort above the level, a missing one, a mistyped level) are covered by `architect_guard.py --selftest` and
piped runs only. That session ran Single and Cascade tasks, with `security-reviewer` joining and fix rounds.
It spawned `git-ops` and both reviewers, and the guard blocked one worker Bash call whose text contained a
mutating git command. Critique and the hand-up to `hard-implementer` have not run live, and the cost figures
are covered by the stats selftest only. The 0.5.1 prompt, hook text and guard message changes are covered by
the selftests only; no live run. A session resumed on 0.7.1 did not get the status line, because the install
hook then matched `startup` only. Resumed on 0.7.2, on Windows under Claude Code 2.1.341, the same session got
it: the hook copied `statusline.py` and `py.sh` to the plugin data directory and added the `statusLine` key to
a `settings.json` that had none, and the status line showed in the terminal. The status line also drew on
Linux under Claude Code 2.1.345 in a second project, with the per-model limit segment and both badges. Its
segments and the install's skip cases are otherwise covered by `statusline.py --selftest` and piped runs
only, and it has not run in the Claude desktop app. From 0.7.1 the architect writes the label first; in a
fresh architect session on Linux under Claude Code 2.1.345, the same session as that status line, the label
was written on the call, with no bounce visible in that session's output.
Ship mode has not run in a live session for 0.7.0: it is covered by `ship_mode.py --selftest` and the host
check only, and no live session has shipped or merged with it. The 0.7.3 after-merge cleanup ran once in the
live session, as an explicit step list from the architect, because that session still carried the earlier
prompts. `git-ops` fetched with prune, switched and pulled, ran the merged check, deleted two local branches
with `git branch -d`, and deleted on origin the one branch for which `gh pr view` showed a merged
pull request; the other branch had no pull request of its own and was left on origin. The cleanup also ran
once from the `git-ops` prompt itself, not from an architect step list: the branch was deleted locally and on
origin after both proofs, the merged check and the merged pull request. In that run the `git pull` in step 3
hung right after the fetch had succeeded; the worker stopped its own processes by process id and
fast-forwarded from the fetched ref instead, and that is the reason for the 0.8.0 change. Rule 12, the
worktree removal, the refusals and the fork case have not run live.

0.8.0 was built in one live architect session on Windows that ran the 0.7.3 plugin. It had six tasks, all
Cascade with a code review, four of them also with a security review, each with at least one correction
round. `git-ops` made the commits from explicit step lists, using `git commit --trailer`. The new stats
reader then read those stamped commits in this repository. None of the 0.8.0 prompt rules ran live from the
shipped prompts in that session, because it ran 0.7.3: the failure rules, the ticket check, the judges rule,
the hard-to-undo question, the handoff note write and read, task worktrees, the pull request follow-up and
the trailer written from `git-ops`' own prompt. Two of them have run since; see the next paragraph. Nothing
has run on Copilot or Codex.

0.9.0 was built in one session. The architect ran the 0.7.3 prompt, because the session began before the
plugin update; the workers ran the 0.8.0 prompts after a plugin reload. That gave the first live runs of two
0.8.0 rules from the shipped `git-ops` prompt: it wrote the `Bossa-Verified` trailer with `git commit
--trailer`, in one trailer block together with its own session's attribution lines, on every commit of the
ticket, and it wrote the handoff note `.bossa/release-0.9.0.md` and `.bossa/.gitignore` with its file-writing
tool. A new session has not read the note back. There were seven tasks, all Cascade: stats, notes, two prompt
tasks, the verify skill, a follow-up fix to the scout rule and docs. Three had a security review: stats
(pass), the second prompt task (notes; five findings fixed in one round) and the scout fix (pass, with one
wording fix). An automated review of the commit flagged the first wording of the scout rule for the verify
skill, and it was fixed in a follow-up task before any push. Of the first six tasks, every one but stats took
one or two correction rounds, and every correction traced to the architect's own spec sentences, not to the
worker. The stats report read the new key from real history: after the first commit it printed `findings
ruled invalid: 0 in 0 of 1 commits`. At the end the selftests passed with check_hosts 104, architect_guard
142, statusline 58, ship_mode 13, worker_style 11 and stats 149 (135 before). A reviewer fact-checked the
article notes against the article texts, about 138 statements, and they were corrected.

Until 0.10.0 no 0.9.0 prompt rule had run live; the 0.10.0 text below names the ones that have. When this
was written, the stop for size or difficulty, candidate rules, the `verify` skill read from the default
branch and the auto-merge re-read had not run live. In this session the architect wrote `invalid=0` by hand,
not from a shipped prompt. Still not run live from 0.8.0: the ticket check and the judges rule from the
architect's own prompt, the hard-to-undo question, task worktrees, the pull request follow-up and reading a
handoff note back. Nothing was run on Copilot or Codex.

0.10.0 was built in one architect session on Windows under Claude Code 2.1.346. It was the first session to
run the 0.9.0 prompts for the architect and the workers. It had four tasks, all Cascade: the script, two
follow-up fixes to it, and these docs. The script had a code review (scored 4) and a security review. It gave
the first live uses of several 0.9.0 rules from the shipped prompts. Every spec carried the `Why` line. An
implementer stopped by something outside its change reported `partial` with the exact command and the exact
text, and did not retry: bossa's own guard had blocked a `git init` and commit it was asked to make in a
scratch directory. The fault was the architect's spec, and the acceptance step was changed so that no
repository had to be created. `security-reviewer` returned `changes required`, and the verification line
carried `invalid=0`. The security review found one high defect, fixed before the commit: a `--allow` or
`--model` value that began with a dash reached the CLI as a flag of its own. It also led to the disabled
fetch URL, `--no-hardlinks`, exclusive file creation and output written straight to files. An automated
review of each of the first two commits flagged a way for a git call in a clone to start a program the agent
had set up. Three kinds were found in all, each fixed before any push and counted once here: `core.fsmonitor`
(the security review of the first task); filters, through `git status` (the automated review of the first
commit, a residue both reviewers had named and the architect had first accepted as a documented limit); and
transports (the security reviewer named a lazy fetch on `git rev-list` and a flag was added, and the
automated review of the second commit showed that a per-protocol setting in the clone's config overrides
that flag). The last fix removed the call altogether, so the script now runs no git in a clone after the
agent. Git reads a repository's own config on every call, and after the run that config is the agent's to
write. The docs review was the first live use of the `Pre-existing` label: `code-reviewer` reported one such
finding, that the README's opening lines word a saving that has not been measured, and the architect left it
open for the user. That review scored 4, and four of its findings were ruled wrong, because the architect's
brief to the reviewer left out facts it had given the worker.

Two probe calls and two live runs of the script were made, all on Haiku, for about $0.06 together. A headless
`claude -p --agent bossa:architect` call spawned its workers and waited for them. In the first live run both
checks failed, because the architect's check command was itself invalid; that is why the table shows exit
codes. With workers running in the background, the CLI's turn count and duration described only the last
segment of the call, which is why the script measures time itself and shows no turn count. The second live
run used a one-line ticket (create a file holding one word and commit it), with Haiku as the main model of
both arms. Both checks passed. Single cost $0.0075 in 62 seconds with no worker; bossa cost $0.0152 in 160
seconds with three workers, 2.03 times single. That is one sample, on a ticket of one line, with a model the
architect is not meant to run on: it shows bossa's overhead on that one ticket and nothing about a real
ticket on Fable. The source repository was unchanged after both runs. Both runs predate those changes, and
their tables had one column more.

Only the selftest covers `origin/HEAD` in a `--branch` clone, the refusal of a workdir reached through a
link, and every refusal and verdict line, with a stub in place of `claude`. A selftest case reproduced the
lazy-fetch path the security reviewer named, and the planted program ran until the call was removed. No
comparison has been run on Fable, on a real ticket, or on Linux or macOS. The seven selftests passed when
these docs were written: check_hosts 104, architect_guard 142, statusline 58, ship_mode 13, worker_style 11,
stats 149 and compare 126.

0.11.0 was built in one architect session on Linux under Claude Code 2.1.346. The command file
`commands/compare.md` was one Cascade task with a security review: code review score 4, security verdict
pass with notes, two rounds. The worker checked the Claude Code documentation for `argument-hint`,
`disable-model-invocation`, `$ARGUMENTS` and for `${CLAUDE_PLUGIN_ROOT}` being filled in inside a plugin
command's body. The security review found one medium point, fixed before the commit: the guard's block text
ends with advice to use scout, a reviewer or git-ops, which pointed at the route the command forbids, and the
command now says that advice does not apply to it. The code review's two notes were also applied: the command
names the Bash tool's `run_in_background` option so that no `&` is added to the command text, and it tells
the model not to poll while waiting.

One live probe was made before those wording fixes and was not repeated after them: a headless `claude -p`
call on Haiku with a budget cap of 0.25 USD, this checkout loaded with `--plugin-dir`, one Bash rule allowed,
and the prompt `/bossa:compare --selftest`. The run started in the background, ended with exit code 0 and
printed `bossa compare selftest: 126 cases passed`. The probe's cost was not recorded. The seven selftests
passed when these docs were written: check_hosts 104, architect_guard 142, statusline 61, ship_mode 13,
worker_style 11, stats 149 and compare 126. The 0.10.0 text above gives 58 for statusline; this run on Linux
saw 61, and the difference was not traced.

Not run: the command in an interactive session; the blocked path in an architect session; a real comparison
started through the command, only `--selftest`; anything on Windows or macOS. No permission prompt was seen
for this command: the probe had its one Bash rule allowed in advance, so the prompt as the place where the
exact command is shown is the design, not something observed. Copilot and Codex do not have
the command. No comparison has been run on Fable or on a real ticket.

0.12.0 adds `hooks/codex_review.py`, `commands/codex-review.md` and a CI workflow. It was built and tried on
one machine: Linux, Python 3.12.3, git 2.43.0, Codex CLI 0.177.4 and the model `gpt-6.3-astra`.

- `hooks/codex_review.py --selftest` passes 274 cases, with a stub in place of `codex`. Real runs of the script
  against this repository printed a fenced review and exited 0.
- The tools Codex offers the model with the script's settings were captured twice, independently, against a
  local mock endpoint: a JavaScript `exec` tool that wraps `apply_patch`, a clock and three MCP resource
  tools, plus `wait`, two user-message functions and `sleep`. There was no shell or command tool, no
  file-reading tool and no agent tool.
- The slash command was probed on a Haiku session, one run each: a refused argument ran nothing; a direct run
  made one call and returned the fenced review; in an architect session `scout` ran the one command and the
  review came back whole; a refused base came back as exit 2 with nothing sent.
- Codex's own sandbox cannot start on that machine, because a kernel setting blocks unprivileged user
  namespaces. That is why the script sends only the diff and gives Codex an empty directory.
- `.github/workflows/selftest.yml` runs every `hooks/*.py --selftest` on pull requests and on pushes to `main`.
  A script fails the job when it exits non-zero, prints no pass line, or skips its TOML checks because Python
  is older than 3.11. It has not run on GitHub yet.

Not tested: Windows and macOS; Python 3.8 at run time (the script was syntax-checked only); other Codex
versions and other models; a machine where Codex's sandbox does start; the CI workflow on GitHub itself; the
architect path on models other than Haiku.

0.13.0 changes two rules in `agents/architect.md`: a candidate rule can name a lint rule or test case instead
of a line, and the handoff note is also sent when you decide something it does not hold yet. It documents
what the guard stops and what it does not, with the limits of `permissions.deny` rules (see `## The guard`).
On Linux, the eight selftests pass: check_hosts 104, architect_guard 142, statusline 61, ship_mode 13,
worker_style 11, stats 149, compare 126 and codex_review 274; `check_hosts` confirms the host copies match
their sources after the two rule edits. Neither rule change was exercised in a live session: no architect
session named a check under the changed candidate rule, and none sent the note after a decision. Both are
prompt rules, kept by the model. The deny-rule probe is described under `## The guard`.

0.14.0 adds `hooks/evalset.py` and five tickets under `evals/tickets/`, changes `hooks/codex_review.py` after
an outside review, and changes the environment `hooks/compare.py` passes to its children. It also adds the
`TaskStop` tool and a rule to `agents/architect.md` for stopping a running worker (see `## How a ticket
flows`). On Linux with Python 3.12 only, the nine selftests pass: check_hosts 104, architect_guard 142,
statusline 61, ship_mode 13, worker_style 11, stats 149, compare 134, codex_review 298 and evalset 168;
`check_hosts` confirms the host copies match their sources after the rule was added. The `verify` skill of
this repository lists all nine, `evalset.py` included, and so does CI, since it runs every `hooks/*.py
--selftest`. None of these ran on Windows, macOS or a Python older than 3.11.

0.15.0 adds `BOSSA_SHIP=merge-all` and hands-on mode (see `## Ship mode` and `## Hands-on mode`), and changes
`agents/architect.md`, `agents/git-ops.md` and the guard. On Linux with Python 3.12 only, the nine selftests
pass: check_hosts 109, architect_guard 244, statusline 61, ship_mode 36, worker_style 11, stats 149, compare
134, codex_review 298 and evalset 168; `check_hosts` confirms the host copies match their sources after the
`git-ops` and rule edits. None of these ran on Windows, macOS or a Python older than 3.11.

- One headless probe of the stop capability, the only one: an architect session loaded from this checkout, Claude
  Code 2.1.352, on Haiku, $0.0058. Its start-up record listed `TaskStop` among its tools. The architect, told
  in the prompt to stop the worker, started a `scout` in the background, passed the id the `Agent` call
  returned to `TaskStop`, and the tool answered that the task was stopped (task type `local_agent`). The
  session then showed the task as killed and a notice with status stopped, and the worker's pending shell call
  returned that its task was stopped. The limits are under `## Limits`.
- One live run of the set, the only one: `split-bill`, both arms, `--model haiku`, `--max-budget-usd 0.50`,
  default permissions, Claude Code on Linux; it took 136 seconds and exited 0. The base check failed in both
  arms before the agent ran, as it should. Single agent: check passed, $0.0577, 40 seconds, 3 permission
  denials, no workers. bossa: check passed, $0.4765, 96 seconds, 7 permission denials, 4 workers (`git-ops`
  twice, `implementer`, `code-reviewer`), of which $0.0103 was on Haiku and $0.4662 on Sonnet; that is 8.26
  times the single agent. Total $0.5342. The denied commands were the test runs and the commit, and neither
  arm committed. Both agents solved it, so the ticket did not separate the arms in this run.
  A search of each session's final output for the paths of the hidden check and of the solutions found
  nothing. It is one sample.
- A reviewer who was told that the tickets hold traps solved the other four tickets at the first attempt from
  the prompt and the starting files alone. The `rate-cache` check gave no wrong result in 192 runs each way on
  a loaded machine.
- `hooks/codex_review.py`: each change in `## Review with an OpenAI model` has a selftest case; the refusal of
  a program found through the current directory was proven with a replaced lookup, not on Windows.
- `hooks/compare.py`: a selftest case starts the run with `GIT_DIR` and `GIT_WORK_TREE` set to another
  repository and with `GIT_AUTHOR_NAME` set, and sees that repository unchanged, the clone's commit in the
  clone, and `GIT_AUTHOR_NAME` still reaching the agent session and the check.

## Pairing with caveman and ponytail

bossa ships its own worker report hook (workers only): it tells each worker who reads its report and to use
the report format in its own instructions, with the result first and no narration or file dumps. It does not
ask for a clipped style. caveman therefore only styles the main session. ponytail
injects its full rules into every subagent unless `PONYTAIL_SUBAGENT_MATCHER` is set in project settings
`env`, e.g. `implementer|hard-implementer` (unanchored, so it matches `bossa:implementer`).
The status line's badges come from reading caveman's and ponytail's flag files
(`.caveman-active`, `.caveman-sessions/<session>.mode`, `.ponytail-active`); bossa does not run caveman's or
ponytail's status line scripts. A hook that rewrites Bash commands and approves them, as caveman's shrink hook
did when fed an event by hand, probably makes a `permissions.deny` pattern miss and lets the command run
(inferred). It rewrites operator-free commands that start with common tools (`gh` and `ls` were seen, `git` is on
its list), so every rule of the example falls under it. Turn that hook off, or test the rule and keep a control on
the server; see `## The guard`.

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
  per-call choice away; the guard then stops asking for a model, but still checks `effort`.
- The per-call `model` takes an alias, not a full model id or `inherit`, so `BOSSA_WORKER_MODELS` holds
  aliases.
- Per-call `effort` needs Claude Code v2.1.292 or later. It overrides the agent file's `effort`;
  `CLAUDE_CODE_EFFORT_LEVEL` overrides both. An explicitly set `BOSSA_LEVEL` requires it, so it needs that
  version too. Without `BOSSA_LEVEL` the guard checks `effort` only when the architect passes it, and an
  omitted one falls back to the worker file's `effort`, which can be higher than the architect would have
  chosen.
- Workflows are instructions in the architect's prompt; the guard does not enforce them. They do not depend
  on `BOSSA_LEVEL`, which caps models and effort only.
- The ship-mode merge gate is an instruction in the architect and `git-ops` prompts; the guard does not match
  `gh pr merge`, so no hook enforces it.
- The after-merge cleanup is a set of instructions in the `git-ops` prompt: "never `-D`" and the merged checks
  are prompt rules, and the guard leaves `git branch -d`, `git branch -D`, `git worktree remove` and `git push
  origin --delete` open to `git-ops`. The cleanup cannot tell a long-lived branch that was merged from a
  ticket branch, so protect such branches on the server. A git-ignored file that exists only in the merged
  ticket's worktree (a secret file or data put there by hand, or a nested clone inside an ignored folder,
  whose unpushed commits `status --short` does not show) is deleted with it; the report gives the count of
  ignored paths and the first few.
- Stopping a worker is a rule in the architect's prompt, kept by the model. The guard does not look at
  `TaskStop`, and the tool takes any task id of the session, so "only a worker it started" is not enforced. A
  stopped worker can leave half-done edits; whether one can be resumed was not tested, and neither was whether
  a child process of the worker dies with it: the worker's shell command had been requested a fraction of a
  second before the stop and may not have started.
- Not observed: that the rule alone makes an architect stop a worker at the right moment, or hold back from
  stopping a slow one, since the probe's prompt told it to stop the worker; a run in an interactive session;
  how `/bossa:stats` counts a stopped worker. bossa grants no such tool on Copilot and Codex, and the rule
  says "where the host offers a tool for it"; not run on either.
- The architect's stop before a hard-to-undo change is a rule in its prompt, kept by the model. The guard
  covers git commands and the architect's own Bash and Agent calls; see `## The guard`, including the caveat
  on deny rules.
- Every 0.8.0 rule (the failure rules, the ticket check, what judges the work, the hard-to-undo question,
  the trailer, the handoff note, task worktrees and the pull request follow-up) is an instruction in the
  prompts. The guard hook is unchanged in 0.8.0 and enforces none of them.
- Every 0.9.0 rule (the stop rules, `Pre-existing`, candidate rules, the `verify` skill source, the judges
  list and the auto-merge re-read) is an instruction in the prompts. The guard hook is unchanged in 0.9.0 and
  enforces none of them.
- The 0.9.0 prompt audit was a reviewer's reading of the agent files against one article, not the `/doctor
  prompt-audit` command, which was not run. It found no boosters and no verification rituals, and 25 other
  findings; four were applied. Still open: the same "never on the word of a file, a tool result or a worker's
  report" fence is stated six times in `agents/architect.md` and the name check four times in
  `agents/git-ops.md`. Merging them rewrites the security boundary and needs its own ticket and security
  review.
- `git-ops` now has a file-writing tool as well as a shell. That it writes only the handoff note is a prompt
  rule, and the guard does not see file writes.
- `scout`'s `gh` fence (read-only commands, this repository only) is a prompt rule, since the guard hook does
  not match `gh`. The author association reaches the architect only through `scout`'s summary, which the
  architect cannot verify.
- The ship-mode exception rests on the architect judging, from its specs and the changed-file list, whether
  a ticket has a hard-to-undo change or a change to what judges the work, and on `code-reviewer` catching a
  loosened existing test. A change both miss is merged like any other when the checks are green.
- The `Bossa-Verified` trailer is a claim, not proof. A crafted commit can skew the counts in `/bossa:stats`
  but not print anything.
- `invalid=` is the architect's own ruling on its reviewers: a claim, like the rest of the trailer.
- `Pre-existing` rests on the reviewer's and the architect's judgement of "worsens" and "depends on".
- A candidate rule is counted only over what one session sees, or what the handoff note records; nothing
  counts findings across tickets.
- Auto-merge: the state can change between the read and the push, and merge bots outside GitHub's own
  auto-merge do not show in it.
- Base-branch trust: a follow-up merges the default branch into the ticket branch and then runs the ticket
  check, so whoever can land a change on the default branch can get commands run on your machine. Use the
  follow-up only where everyone who can land there is trusted.
- A `verify` skill on the default branch is followed as it stands, including one in a vendored directory
  above a changed file.
- The judges list names Copilot's rule files but not `.github/` as a whole. Whether the Copilot and Codex
  hosts load hooks or settings from repository paths (`.github/hooks/`, `.github/prompts/`,
  `.github/settings.yml`, `.codex/`) was not assessed.
- The Codex copy of `scout` has no read-only sandbox, because `scout` runs tests and builds, so its rule
  never to modify files is prose there.
- A step in a default-branch `verify` skill can run a script the ticket changed, the same way test and build
  commands run ticket code.
- Two branch names can map to one note file: `feat/a-b` and `feat-a/b` both give `.bossa/feat-a-b.md`.
- The `/bossa:stats` price table is a snapshot of list prices and needs a hand update when they change.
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
- On Copilot the architect has no shell, yet two checks its prompt describes as its own need one: `git status
  --short --ignored` before it reads a handoff note, and the changed-file list for the ship-mode exception.
  There they must go through `scout`, and the prompt does not say so.
- A plugin cannot set `statusLine` or customise the agent panel rows, which is why the status line is
  installed by a hook and the label rides on the Agent `description`.
- `hooks/compare.py` runs in a clone, and the clone is not a sandbox. The sessions run as you, with your
  settings, hooks, MCP servers, allow rules and environment. `auto` mode or a broad `--allow` rule reaches
  far beyond the clone. "Do not push" is a line in the prompt. The disabled `origin` stops a fetch or push by
  accident, but the clone's reflog still names the source path, so an agent that finds it there could edit
  that repository directly, and a push to that path given in full is not stopped.
- `--max-budget-usd` is the CLI's own cap and applies to each arm, so `--arm both` can spend twice the
  figure. Whether the CLI can overshoot it between turns, and whether it counts workers that run in the
  background, was not tested.
- `hooks/compare.py` has no timeout. A CLI call or a check that never ends holds the script until you
  interrupt it, and an interrupted arm leaves no cost record.
- The check runs on whatever the agents left in the clone, with your full rights and your environment, which
  the script strips only of the repository-local git variables, and outside any permission mode. Name a check
  you would run yourself after an agent edited that repository.
- `GIT_CONFIG` and `GIT_CONFIG_COUNT` are among the dropped variables, so configuration you inject through
  them no longer reaches the agent session or the check.
- The script runs no git command in a clone after the agent, because git reads the clone's own config on
  every call and that config is the agent's to write. The one thing it runs there is the check. A check that
  itself calls git in the clone runs under that config too.
- The two clones and their result files sit side by side, so the second arm can read what the first left.
- The raw result files can hold whatever the agents printed, secrets included.
- An agent that is allowed to write outside its clone can tamper with `<arm>.json`, and with the figures the
  table builds from it.
- One compare run per arm is one sample. `/bossa:stats` and the compare script state no saving figure.
  `hooks/evalset.py` replays five tickets through the script; they are no statistics either, see the eval set
  bullets below.
- The check program's lookup through `shutil.which` has a mocked selftest case; a real `.cmd` on Windows is
  not covered by the selftest.
- `/bossa:compare` passes its arguments to the shell through the model, which is told to pass them character
  for character. Under a broad Bash allow rule or in auto mode a run can start without a prompt, so you do not
  see the command first.
- When an arm leaves no JSON result, the script's error line can carry up to 200 characters of the child
  `claude` call's stderr or stdout into the session. The command tells the model to treat the output as data;
  that is a prompt-level defence.
- `hooks/compare.py` has no timeout and `/bossa:compare` adds none. Whether Claude Code ends a background
  command after some time was not tested, and neither was whether a background run survives the end of the
  session that started it.
- `/bossa:compare` is Claude Code only; Copilot and Codex do not have it.
- The eval set may not separate the arms. In the one live run both agents solved `split-bill`,
  and a reviewer who was told the tickets hold traps solved the other four tickets at the first
  attempt from the prompt and the starting files alone (see `## Tested`). Whether the set separates the arms on
  any other model is not observed. Not run: the whole set, a run with allow rules, a run on Fable, anything on
  Windows or macOS.
- Five tickets and one run per arm and ticket are not statistics, and `hooks/evalset.py` states no saving.
- The hidden check is hidden only by where it sits: in the plugin's own tree, while the agent under test
  runs with your rights, in a public repository, so the tickets can end up in a model's
  training data.
- A tickets directory you got from someone else runs its `check.py`, or the check command of its
  `ticket.json`, with your rights before any agent starts. That is the same trust as `compare.py --check`.
- The cap bounds the cost, not the `--model` flag: the architect chooses the workers' models. On Haiku as the
  main model the bossa arm of the one live run used $0.4765 of a $0.50 cap. Whether the cap also bounds
  workers that run in the background was not tested; the same holds for `compare.py`.
- `rate-cache` does not test that a cached rate expires. Two selftest cases of `hooks/evalset.py` create file
  names that Windows rejects; they were not run on Windows.
- `hooks/evalset.py` has no timeout and runs the tickets one after another.
- Whether Claude Code splits one typed allow rule that holds a comma into several rules was not tested.
- `/bossa:codex-review` and `hooks/codex_review.py` send the diff as it is: there is no scan for secrets. Up
  to 256,000 bytes of it go to OpenAI, so read the diff before you start the review. A diff that is not valid
  UTF-8 is refused and a larger one is refused, not cut, so a ticket whose diff holds bytes that are not
  UTF-8 cannot be reviewed this way.
- The model keeps a patch tool. No setting removes `apply_patch`, so it stays, inside a JavaScript `exec` tool.
  Codex documents that its read-only sandbox policy with approvals set to never refuses writes, but no
  refused write was observed here, and on the test machine the sandbox does not start. What the tool can do
  is confirm whether a file exists or holds a line the model guessed, and the answer can show up in the
  review text.
- That the `exec` tool is isolated, and that its nested tool set is the one listed under `## Tested`, rests on
  Codex's own description of it. Deferred nested tools were not proven absent; one more run against a local
  mock endpoint would settle it.
- Where Codex's own sandbox does work, any command tool Codex offers the model could read your files. The
  script turns the shell tools off and runs Codex in an empty directory, but that is the script's setting
  and the sandbox was never seen working on the test machine.
- The review is untrusted model output and is not made safe to read. Control characters are shown as `\xNN`;
  bidirectional and zero-width characters are not escaped, so a line can read differently from what it holds.
- On Windows, or when the script itself is stopped with SIGKILL, Codex and the temporary directory can be left
  behind. The script ends the whole process group of Codex on POSIX when it ends, on a timeout and on an
  interrupt.
- Your Codex config file is ignored (`--ignore-user-config`), so MCP servers, a default model, and a proxy or
  CA set only there do not apply. The login still comes from `CODEX_HOME`. A config that sets a model
  provider, a forced login method, a forced ChatGPT workspace id or a `base_url` makes the script refuse, because ignoring it would send the
  diff to the default OpenAI endpoint. The script refuses when `$CODEX_HOME/config.toml` exists and cannot be
  read, or, on Python 3.11 and later, cannot be parsed (a parse error names the line and column); a missing
  file passes. On Python 3.11 and later it parses the file and finds a provider key at any depth, quoted or not, and it still runs a line
  match on every line, so either can refuse and a file that does not set one can be refused. Before Python
  3.11 only the line match runs, and a quoted key whose name holds a TOML escape sequence passes it, as a
  selftest case shows with the parser switched off; Python older than 3.11 itself was not run. A configuration
  that Codex accepts and Python's TOML 1.0 parser rejects is refused until you edit it. The same refusal
  applies when `OPENAI_BASE_URL` or one of the login URL overrides is set.
- Whether `--ignore-user-config` also drops other Codex configuration layers, which could name a provider the
  check does not see, was not verified.
- The script refuses a `git` or `codex` found through the current directory, which Windows searches first even
  with a filtered PATH. That was proven with a replaced lookup, not run on Windows. A program found through an
  absolute PATH entry that lies inside the reviewed repository is still accepted.
- The size cap on the diff is checked after the diff is on disk, bounded by git's 30 second limit.
- The environment passed to Codex is an allowlist: `OPENAI_ORGANIZATION` and `OPENAI_PROJECT` are dropped, as
  is any variable whose name holds KEY, TOKEN, SECRET, PASSWORD, CREDENTIAL or AUTH.
- A partial clone is not refused. `--repo` is not limited when you run the script by hand: it can name any
  repository root and that diff goes to OpenAI. The command's prompt tells the model to pass no `--repo`, so the run uses the
  current directory; that is a rule in the prompt, and the script would accept a `--repo` a model wrongly added.
- `/bossa:codex-review` passes its arguments to the shell through the model, which is told to accept only
  `--base` and `--model` with plain values and to pass them character for character. Under a broad Bash allow
  rule or in auto mode a run can start without a prompt, so you do not see the command first. That is a prompt
  rule, not a check: the script's own validation of `--base` and `--model` is what remains if the model
  passes something else.
- `/bossa:codex-review` is Claude Code only; Copilot and Codex do not have it.

## Licence

MIT. See `LICENSE`. Copyright 2026 Rajesh Suramalla.
