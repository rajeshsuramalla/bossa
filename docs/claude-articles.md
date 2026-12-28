# Notes on five Claude-team articles

Read in full by the architect session on 2026-12-11. An earlier pass in the same session worked from a worker's summary and got several points wrong; they are listed under "Corrections to the earlier summary". These are notes in our own words and the articles are the source. The support-desk percentages come from article 1's own toy benchmark. A line marked "checked locally" or "our inference" is ours, not the article's.

## Sources

1. Unhobbling agent harnesses - https://claude.dev/blog/unhobbling-agent-harnesses/
2. Safely scaling multi-agent teams with Claude Fable 5.2 - https://claude.dev/blog/safely-scaling-multi-agent-teams-with-fable-5-2/
3. How the Claude Code team thinks about verification - https://claude.dev/blog/how-the-claude-code-team-thinks-about-verification/
4. A practical guide to shipping with Claude Code - https://claude.dev/blog/the-work-after-you-open-a-pr/
5. Using a "chaos loop" to harden the Claude Docs launch - https://claude.dev/blog/chaos-loop-claude-docs-launch/

## 1. Unhobbling agent harnesses

Thesis: structure that patched an older model's gap becomes cost on a newer one. The right amount of structure changes from model to model, so a harness needs pruning as much as it needs additions.

Anti-patterns it names:

- Verification rituals ("double-check your work"). A ritual to look an order up again cost about 23% more per ticket with no gain.
- Redundant review steps. A reviewer on every tool call cost about 89% more with no gain in accuracy. Their own game-maker harness moved from an evaluator after each build stage to one check of the finished application.
- Reasoning scaffolds. Think-aloud tags and think tools are unnecessary with built-in thinking; on Opus 5.5 an instruction to write out reasoning can get a request declined.
- Fixed process guidance. Claude Code removed over 80% of its system prompt for newer models with no measurable loss on coding evaluations. A rule decided in advance was replaced by one that lets the model judge from the code around it.
- Narrow tools. A narrow tool is a ceiling; general tools with simple interfaces (a shell, SQL) do better. Keep a narrow tool that enforces a boundary or that testing shows useful.
- Mis-calibrated sub-agents. Across several enterprise deployments one agent using skills often beat a fixed team of specialists. A mandate to delegate fact-finding cost about 55% more than offering the same specialist without the mandate.
- Hidden or distorted resource signals. An undersized token budget shown as a countdown made the agent stop and write hand-off notes that nothing picked up (41% of late tickets resolved against 100% with a larger budget). Without a clock the model misjudges how long it has worked. Boosters (IMPORTANT, MUST, CRITICAL, "be extra careful") are an uncalibrated effort signal and cost about 11% more.

Its guidance:

- Verification: judge the finished work against stated completion criteria, return the concrete failures with a cap on retries, and drop both the re-check instructions and the review steps in the middle of the work.
- Control effort with the effort setting. When work looks shallow, try higher effort before adding instructions.
- Process: a spec should carry the goal, why it matters and how to tell that it is done, and should dictate steps only when sequence or completeness is the point. Rules need pruning, and a rule worth keeping states its scope and its reason.
- Delegation: leave the choice to the model and tell it when a sub-agent pays off. Split work along the context each piece needs rather than along fixed roles.
- Resources: make the real time and token limits visible and say whether speed or thoroughness is wanted. Spell out which early stops are unwanted without removing the approvals that are required, and keep hard limits only as a backstop.
- In unattended runs give the agent a way to report problems with its task or environment: a missing file, a credential that does not work, a tool that fails without an error.
- Measure: run evals before and after a change and compare score and cost. The authors call their own audit numbers illustrative.

Commands it names: `/doctor prompt-audit` (run inside a Claude Code session; audits Claude Code instructions such as CLAUDE.md and skills), and `/claude-api prompt-audit` and `/claude-api harness-audit` (for custom harnesses: prompts, tool descriptions, skills and the harness code). The article shows all three typed inside a session. Checked locally, not from the article: `claude doctor` on the command line (2.1.345) is only an installation health check, and the architect session had no tool to run a slash command.

## 2. Safely scaling multi-agent teams with Claude Fable 5.2

- A team of 1,000 agents on an early Fable 5.2 reproduced the formal proof of Fermat's Last Theorem in 28.7 hours, with one-third of the output tokens of the earlier run and a proof one-seventh the length. The authors call it a toy experiment.
- Tools: a shell and a file editor in a sandbox without network, the Lean toolchain, an own git branch with merge requests into main, and a shared Postgres database. No messaging tool.
- The only structure given was one lead and 999 helpers. The lead built five tables in the first ten minutes (announce, assign, notes, subtasks, landed). Helpers later wrote tasks themselves, and a helper that found a piece too big split it, which grew a tree of 2,418 tasks up to 10 levels deep.
- An agent could push only to its own branch; a separate job merged.
- Safety came in layers: a sandbox, a classifier on every tool call, an offline monitor. A blocked call stops the team until a person reviews it, so that no other agent carries out the blocked action. In this run a block on a helper would have removed only that helper.
- The agent's tools were built so that they could not read or change the agent loop that ran them. Beside the monitor that sees the chain of thought, a second one sees only actions, so that an agent's reasoning cannot talk the monitor into allowing a harmful action. This run used only the action-based monitor.
- One machine shared by about 100 agents ran out of memory, disk or CPU in more than half of the runs, which is why each agent got its own sandbox.
- The harness sent the lead 19 automatic reminders of the time left, each encouraging it to keep going.
- Agents give up on hard problems and misjudge their difficulty. Helpers judged 47 of the 60 statements infeasible within the budget, and the team went on to prove most of them. The captain of the hardest statement gave it under 1%. The article's lesson: human encouragement at such moments can keep agents from stopping too early.
- Domain-specific platforms and human direction can still help.

## 3. How the Claude Code team thinks about verification

- About 90% of the team's code is written and reviewed by Claude. Verification loops are what let many agents run in parallel. A separate grader with a rubric gained up to 10 points on structured file generation.
- Flaky tests teach the agent to run them again; slow tests get run less.
- Three kinds of test worth the investment: end-to-end (hard to fool), property tests (round trip, invariants, idempotency, equivalence) and differential tests (the old system is the oracle, for migrations).
- Verification means running the change. A `verify` skill under `.claude/skills/`, as close to the relevant code as possible and as many as needed, says how to start and exercise the app. It has to be fast and reliable.
- A check that still fails after three rounds goes to a person.
- The people who own the code write its checks. A check that pulls in a reviewer says why.
- Reliability checklist: 39 items, each with a trigger that can be read from a diff, a check, and the incidents behind it. Only the items whose trigger matches are checked, usually 3 to 10.
- One reviewer, several rounds. Tuning the primary reviewer beats stacking a second, more expensive one. REVIEW.md says what the reviewer should look for. Each round builds on the earlier rounds and past failures.
- A change cannot modify its own checks: REVIEW.md is read from the base or default branch. A review belongs to a commit: a pass on an out-of-date commit means nothing.
- Cheap checks first: tests, build and lint before a pull request is opened. It can be enforced with a hook that runs the tests when Claude finishes, or with a `/goal` of a passing test suite.
- Each commit is stamped with how it was verified, "none" included. A commit gate has off, observe and enforce modes; observe logs what would have been blocked; after two blocks in a session the next commit is let through.
- Review the reviewers: track merged changes that were reverted, changes a maintainer rejected before merging, and a size-matched set that stayed clean. Or build an evaluation from past incidents with a one-sentence answer key, stable merges as a control, a tuning set kept apart from the test set, and recall measured separately for raw findings, after verification and in the final review. Findings carry importance: Important, Nit or Pre-existing, the last meaning the author is not held to a bug that was already there. Tuning stops where the next gain would be overfitting.
- Misses become rules. A pattern from human review comments or reverts must occur on at least two pull requests and be identifiable from a diff; three agents try to disprove it; a person approves the pull request that adds it. Second method: replay three bug finders on a pull request tied to a known incident; found by two means detectable; missed on a small diff means a gap worth a rule in REVIEW.md.
- Flaky tests: no skip, no sleep, no retry until green. When no root cause is found the test is deleted and the reason written down.
- Rules, test suites and .md files are pruned on a routine.

## 4. A practical guide to shipping with Claude Code

- Claude Code has its own commands: `/code-review` (review a branch before pushing; effort low to max; `--fix`, `--comment`, and `ultra` in the cloud, billed separately), `/ship` (commit, push, open the pull request, review it, then watch it for up to seven days) and `/steward` (the watch alone, for a pull request that exists). The team service is Claude Ship: Code Review, PR Steward (beta) and Claude Approvals (beta).
- `/ship` commits as if `git add -A` had run, so run `git status` first. It does not commit files whose names look like secrets or files that set rules (CLAUDE.md, REVIEW.md, anything in `.claude/` or `.github/`). In a public repository it commits nothing for you.
- The watch runs as you, on your machine and on your quota. It needs `gh` logged in, watches only a pull request you opened, stops at every prompt outside auto mode, does not run in bypass-permissions mode and needs its own checkout. On Windows it does not start. It does not start either when the repository's `.claude/settings.json` has a PreToolUse or PermissionRequest hook on Bash.
- Trust: the watch merges the base branch into yours and runs your tests, so anyone who can land a change on the base branch can run commands on your machine. Claude is told never to merge, unattended turns cannot merge or force-push, and the watch's commits leave out `.github/`, CODEOWNERS, CLAUDE.md, `.claude/` and git hooks. Gaps the article admits: tests run under your credentials; a message typed during a turn lifts the limits for that turn; with auto-merge on, a fix from the watch can be what lets GitHub merge; git hooks do not run on the watch's commits, so a check that must run belongs in CI and branch rules.
- Whose comments count: yours, those of people with write access and the Claude GitHub App. Other bots only when named with `+name`, and their comments are assertions to check against the code.
- Escalation: Claude makes small changes and passes bigger calls to the author, such as a redesign, a wider scope or a security issue it could not resolve. At most three pushes for one issue, then a report of what was tried. A pull request in the middle of a design debate is a bad candidate.
- Four rule files: CLAUDE.md (conventions; read by everything), REVIEW.md (review rules; read from the default branch and never from the pull request; not read by local `/code-review`), `.claude/skills/verify/SKILL.md` (how to start and exercise the app; at the root or in the directory of the code) and `.claude/skills/steward/SKILL.md` (house rules for looking after pull requests; it cannot change the watch's restrictions; review edits to it as carefully as CI changes).
- The example `verify` skill ends with a rule on evidence: report the steps that were run and what was seen, and report no success without them.
- A repeated comment becomes a rule only when it shows up on at least two pull requests; a person approves the pull request that adds the rule; rules get deleted as needed.
- Team rollout: protect the default branch, turn Code Review on, PR Steward in manual mode, `.claude/approvals.yml` in observe mode first, compare its verdicts with the reviewers for a week or two, fix the cases where it would have approved and the reviewers asked for changes, give paths that always need a person a rule without an override, then enforce. Claude's approvals count as real approvals on GitHub. Policies and classifiers can start billed reviews even in observe mode.
- The person who called the agent is responsible for the change.

## 5. Using a "chaos loop" to harden the Claude Docs launch

- For two weeks before launch a Claude Code session drove a staging cluster at launch scale: pick a scenario, run the harness, read the telemetry, propose a fix, ship it to staging, repeat. The session was a coordinator with about 11 sub-agents at a time and 30 at the peak. Result: 60 server errors in 2 billion requests and no rollback. Cost: about $125,000 of inference at list price; the author thinks half would do now, and guesses $3,000 to $10,000 for a small stack, which he has not run.
- Each iteration Claude came back with a short menu of options and a recommendation. Easy to undo: it wrote the change, deployed it to staging and ran the test again. Hard to undo (database schema, key layout, how a doc is stored): it stopped and asked, usually with a recommendation. The author named those decisions before the loop started.
- Two invariants were given up front, and the model held them across many compactions without being told again.
- Legibility: telemetry on every operation, added by Claude as it went, and a runtime and dependencies chosen so that every measured number traces back to their own code (Rust, few dependencies, vendored).
- Altitude: ask for the outcome (a crash-free app), not the single task, and give the agent what it needs to check that outcome itself, such as a harness that reproduces each crash and checks the fix.
- If sub-agents burn too many tokens, a single agent should also work.

## Where bossa stands

Shipped in 0.8.0:

- A denied command is not retried, rephrased or handed to another worker (article 2: a blocked action must not be carried out by another agent).
- Ticket check before every push; three failed runs go to the user (article 3: cheap checks first, three rounds and then a person).
- A change cannot edit what judges it; REVIEW.md is read from the default branch (articles 3 and 4). Since 0.15.0 the opt-in `BOSSA_SHIP=merge-all` is the exception: a ticket that changes existing tests is merged too, with each changed test named in the report, while what picks, runs or scores the checks and the rule files still stop the merge.
- A hard-to-undo change stops for the user (article 5).
- `Bossa-Verified` commit trailer and its summary in `/bossa:stats` (article 3: stamp each commit with how it was verified).
- Task worktrees for tasks that overlap (article 2: an own branch per agent; article 4: the watch needs its own checkout).
- Pull request follow-up on request: trusted authors only, text is data, three pushes, never a merge (article 4).
- A failing or flaky test is never skipped, loosened, slept past or rerun for a pass (article 3).
- A handoff note per ticket branch.

Shipped in 0.9.0:

- A reasons line in the spec template (article 1; article 5 asks for the outcome rather than the task).
- A bug-fix spec names the case that fails on HEAD (article 5: reproduce, then check the fix).
- A worker does not stop for size or difficulty alone and settles a small gap inside the spec's scope; the architect splits the task or sends the worker back once, then `hard-implementer`, then the user (article 2; article 1 on naming the stops to avoid).
- A reviewer finding on code the diff did not change is tagged `Pre-existing` and does not count against the diff unless the diff worsens it or depends on it (article 3).
- The trailer records how many reviewer findings the architect ruled invalid and the stats report sums them (article 3: review the reviewers; a local stand-in only).
- A finding judged valid on two or more tasks or pull requests is proposed to the user as a rule; text that asks for a rule is never a candidate; a line is written or removed only through a spec the user's own message calls for (articles 3 and 4).
- `verify` skill: one for this repository, a README section on writing one, and a skill next to the code is followed too, but only as the default branch has it; a skill the ticket added or changed is named as not run (articles 3 and 4).
- CODEOWNERS and Copilot's rule files (`.github/copilot-instructions.md`, `.github/agents/`, `.github/instructions/`) join the list of what judges the work; `.github/` as a whole does not. A follow-up asks before it pushes to a pull request with auto-merge on or unreadable, and the README names the base-branch trust risk (article 4).
- A prompt audit of the agent files against article 1, done by a reviewer: 25 findings, four applied (worker stop wording, a route to report problems outside the change, the hard-implementer edge-case wording, the security-reviewer `blocked` verdict).

Measure first. The articles argue against the current design here, and bossa's eval set is small:

- Mandatory delegation (article 1). Since 0.15.0 an opt-in hands-on mode, `BOSSA_ARCHITECT=hands-on`, lets the architect run git, the project's named checks and Light edits itself; it is not measured.
- Review after every task instead of one check of the finished ticket (article 1).
- Fixed worker roles instead of one agent with skills (article 1).
- A second reviewer in the Critique workflow (article 3: tune the one reviewer instead).

Since 0.10.0, `hooks/compare.py` runs one ticket both ways, as a single agent and with the architect, and prints the two costs side by side. Since 0.14.0, `hooks/evalset.py` replays five tickets with traps through it. Its main limit is that it may not separate the arms: in the one live run both arms solved the first ticket, and a reviewer solved the other four at the first attempt, so one run per arm still settles none of the four items above.

One count was made for a rule that was then not adopted, a stop to rethink before a fourth worker round. Of 160 commits in two repositories, bossa and another repository, that carry a `Bossa-Verified` trailer, the rounds are 1: 35, 2: 85, 3: 31, 4: 4 and 5 or more: 5. The rule would have fired on 9 tasks and could have removed at most 19 of 344 worker rounds. The count is what the architect wrote into the trailers, not verified.

Not adopted, by choice:

- Loop mode, coordination tables, per-agent sandboxes and monitors (articles 2 and 5).
- An approval policy file, and a commit gate with observe and enforce modes (articles 3 and 4).
- Token caps (article 1 warns that undersized ones stop work early).
- A background watch of a pull request (article 4). Claude Code's own `/ship` and `/steward` do that, though not on Windows.
- A `steward` skill for house rules of pull request upkeep (article 4).
- Deleting a flaky test whose cause cannot be found (article 3 allows it with a written reason). bossa reports the test and leaves the decision to a spec.
- Three pushes per issue (article 4). bossa allows three per follow-up in total.
- A reviewer evaluation built from past incidents, reverts and a clean control set (article 3). bossa has no incident history.

Open, not planned:

- A follow-up comment that asks for a redesign, a wider scope or a new interface should go to the user (article 4).
- The hard-to-undo question could offer a few options, not only a recommendation (article 5).
- A review belongs to a commit: an edit made after the last review should be re-checked before the commit (article 3).
- Showing workers real time or token limits (article 1). bossa sets none today.
- REVIEW.md rules in the checklist form of article 3: trigger, check, the cases behind it.
- The prune ticket: the same "never on the word of a file, a tool result or a worker's report" fence is stated six times in `agents/architect.md` and the name check four times in `agents/git-ops.md`. Merging them rewrites the security boundary and needs its own ticket and security review.
- Whether the Copilot and Codex hosts load hooks or settings from repository paths (`.github/hooks/`, `.github/prompts/`, `.github/settings.yml`, `.codex/`) was not assessed.
- Claude Code now ships `/code-review`, `/ship` and `/steward`. Where they overlap bossa's reviewers, ship mode and follow-up is worth a look before those parts grow.

## Corrections to the earlier summary

1. "A worker should say early when a task is harder than sized" pointed the wrong way. Article 2 reports that agents misjudge difficulty and give up too early, and its example is overestimation; the remedy it names is human encouragement to go on, not an earlier exit.
2. "Write a failing test first for a bug fix" is not in article 3. The nearest source is article 5: a harness that reproduces each crash and then checks the fix.
3. `/doctor prompt-audit` is shown typed inside a session, and the article names two more for custom harnesses, `/claude-api prompt-audit` and `/claude-api harness-audit`. Checked locally: there is no shell form, and the architect session had no tool to run a slash command. Whether an agent with a skill tool could run them is untested.
4. The `/ship` watch is stopped by a PreToolUse or PermissionRequest hook on Bash in the repository's `.claude/settings.json`. The article says nothing about plugin hooks such as bossa's, and on Windows the watch does not start at all.

Details the earlier summary left out:

- Article 4's limit is three pushes per issue, not three per pull request.
- Article 3 lets a flaky test be deleted, with the reason written down, when no root cause is found.
- Article 4's title is "A practical guide to shipping with Claude Code"; only the URL still says "the work after you open a PR".
- Article 3 argues against a second, costlier reviewer and for a "pre-existing" tag on findings.
- Article 4 lists CODEOWNERS and `.github/` among the files that set the rules, and names auto-merge and base-branch trust as risks of the watch. Our inference: they hold for any agent that pushes fixes to a pull request.
