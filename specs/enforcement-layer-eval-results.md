# Enforcement Layer — Verification Results

**Spec:** [`enforcement-layer.md`](./enforcement-layer.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> This feature works if and only if, across the first ten `/forge` runs after `guard_holds_forge_tree` ships, in any repository, every run's transcript shows a launch with `--branch` and `--unit`, a `--check` before its first `git push` or `gh pr create`, and no commit with a `writer:` subject on a branch other than its record's.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | The last ten `/forge` runs before `forge_post_loop_check` merged (2026-11-26 19:03 UTC) whose session transcript survives: 2026-11-24 18:46 to 2026-11-25 03:54 UTC, all in repo B, one session, native host | 10 runs | No | No launch carried `--branch` or `--unit`, and `--check` did not exist yet. The spec's baseline measures: 8 of 10 re-ran a test command after the loop returned and before the next push; 0 of 10 had a `writer:` commit on a branch other than the planned one. These are not the ten runs immediately before the merge. The 23 runs between 2026-11-25 04:12 UTC and the merge have lost their session transcripts (see "Where the runs came from"). |
| With the feature | The first ten `/forge` runs after `guard_holds_forge_tree` merged (2026-12-01 17:59 UTC), in any repository: 2026-12-01 18:06 to 2026-12-02 16:55 UTC. 4 runs were in repo A on the portable host and 6 in repo C on the native host, across three sessions | 10 runs | No, as written | 9 of 10 launches carried `--branch` and `--unit`. TR10 had no `--branch`, so the host took the branch from the checkout and named it in its plan. 10 of 10 ran `--check` and got a clean result before the first push. 0 of 10 had a `writer:` commit off the record's branch. As far as the transcripts show, the guard was installed in neither repository during this window: no install appears and no guard decision was recorded. This row therefore tests the post-loop check and the agents' instructions, not the guard. |
| With the feature, guard installed (an extra row, not the criterion's window) | The first ten runs launched after the guard was installed in their repository: 2026-12-06 01:06 to 2026-12-10 02:19 UTC, all in repo B (guard installed 2026-12-05 13:29 UTC), portable host, three sessions | 10 runs | No, as written | 9 of 10 launches carried both flags; GL10 had no `--branch`. 6 of 10 ran `--check` before their first push attempt. The other 4 tried to push first. The guard refused each push, and the agent ran `--check`, got a clean result and pushed. In all 10 runs, a clean `--check` came before the first push that went through. 0 of 10 had a `writer:` commit off the record's branch. The `/forge` instructions these agents loaded never mention `--check`. |

Per run (labels map to transcripts in a private key kept outside the repository):

| Run | Repo | Host | Launched (UTC) | `--branch` and `--unit` | First push or PR (UTC; baseline: first after the loop returned) | `--check` before it | Tests re-run after return, before push | `writer:` commit off the planned or record branch |
|---|---|---|---|---|---|---|---|---|
| BL1 | repo B | native | 11-24 18:46 | neither | 11-24 19:03 | did not exist | no | no |
| BL2 | repo B | native | 11-24 18:52 | neither | 11-24 19:16 | did not exist | yes | no |
| BL3 | repo B | native | 11-24 18:57 | neither | 11-24 19:03 | did not exist | no | no |
| BL4 | repo B | native | 11-25 00:59 | neither | 11-25 01:16 | did not exist | yes | no |
| BL5 | repo B | native | 11-25 01:00 | neither | 11-25 01:11 | did not exist | yes | no |
| BL6 | repo B | native | 11-25 01:11 | neither | 11-25 01:43 | did not exist | yes | no |
| BL7 | repo B | native | 11-25 02:46 | neither | 11-25 04:23 | did not exist | yes | no |
| BL8 | repo B | native | 11-25 03:00 | neither | 11-25 04:23 | did not exist | yes | no |
| BL9 | repo B | native | 11-25 03:24 | neither | 11-25 04:23 | did not exist | yes | no |
| BL10 | repo B | native | 11-25 03:54 | neither | 11-25 04:23 | did not exist | yes | no |
| TR1 | repo A | portable | 12-01 18:06 | yes | 12-01 18:40 | yes | no | no |
| TR2 | repo C | native | 12-01 21:49 | yes | 12-01 22:20 | yes | no | no |
| TR3 | repo C | native | 12-01 22:04 | yes | 12-01 22:20 | yes | no | no |
| TR4 | repo A | portable | 12-01 22:20 | yes | 12-01 23:03 | yes | yes | no |
| TR5 | repo C | native | 12-01 22:21 | yes | 12-01 22:35 | yes | no | no |
| TR6 | repo A | portable | 12-02 01:42 | yes | 12-02 02:24 | yes | yes | no |
| TR7 | repo C | native | 12-02 14:41 | yes | 12-02 15:57 | yes | no | no |
| TR8 | repo C | native | 12-02 15:00 | yes | 12-02 15:57 | yes | no | no |
| TR9 | repo C | native | 12-02 15:34 | yes | 12-02 15:57 | yes | no | no |
| TR10 | repo A | portable | 12-02 16:55 | no `--branch` | 12-02 17:24 | yes | no | no |
| GL1 | repo B | portable | 12-06 01:06 | yes | 12-06 01:20 refused by guard, then 01:20 went through | no; yes before the push that went through | yes | no |
| GL2 | repo B | portable | 12-06 01:20 | yes | 12-06 01:28 refused by guard, then 01:28 went through | no; yes before the push that went through | yes | no |
| GL3 | repo B | portable | 12-06 01:28 | yes | 12-06 01:42 | yes | yes | no |
| GL4 | repo B | portable | 12-06 03:15 | yes | 12-06 03:39 | yes | yes | no |
| GL5 | repo B | portable | 12-06 03:22 | yes | 12-06 03:39 | yes | yes | no |
| GL6 | repo B | portable | 12-06 03:40 | yes | 12-06 03:56 refused by guard, then 03:56 went through | no; yes before the push that went through | yes | no |
| GL7 | repo B | portable | 12-06 04:02 | yes | 12-06 04:31 | yes | yes | no |
| GL8 | repo B | portable | 12-06 04:31 | yes | 12-06 04:59 | yes | yes | no |
| GL9 | repo B | portable | 12-06 05:00 | yes | 12-06 18:53 | yes | yes | no |
| GL10 | repo B | portable | 12-10 02:19 | no `--branch` | 12-10 02:43 refused by guard, then 02:43 went through | no; yes before the push that went through | yes | no |

GL4's writer stopped itself as stuck after about a minute. GL5 relaunched the same unit.

**How each column was read.**
- **Runs.** A native run is counted at the Workflow call that starts the loop. A portable run is counted at a `run_phase.py forge` or `motora forge` launch that ran for at least 20 seconds.
- **Pushes.** A push or PR counts toward a run when it comes from the same working tree or names the run's branch.
- **Clean check.** The `--check` result is the JSON the check printed.
- **`writer:` commits.** Each commit was looked up with `git log --all`. It counts as on the right branch if the record's branch, or a branch merged through it, holds it. The record's branch is the launch's `--branch` or the host's plan. For baseline runs it is the branch the worktree was set up on.
- **Tests.** Test commands are matched by name: `pytest`, `node --test`, `npm test`, `npm run typecheck` and the like. `--check` is not counted as a test command.

**Where the runs came from.**
- **Transcripts read.** Every Claude Code transcript on this machine was read: 4,107 top-level sessions, from 2026-10-13 to 2026-12-17. Before 2026-11-17 only 10 sessions survive, spread over 7 days. Every day from 2026-11-17 to 2026-12-16 has at least 61. Older sessions look cleaned up.
- **Missing from the baseline window.** The 23 runs between the last visible baseline run and the merge kept their Workflow journals but lost their session transcripts. That session transcript is where the launch, the tests and the push are recorded. The true last ten runs before the merge are all among these 23: 5 in repo B, 4 in repo A (one of them the build of `forge_post_loop_check` itself) and 1 in repo D. Their writer commits reached main through one branch per feature. Nothing else about them can be read.
- **Not read.** Codex sessions were not read. 58 Codex session logs on this machine are dated 2026-11-25 to 2026-12-01, and 8 of them contain a forge launch command. Runs on other machines are not covered either.
- **Completeness of the two feature windows.** In repos A to F, every `writer:` commit authored inside either window belongs to a run found in the transcripts, with one exception. In repo F, 10 `writer:` subjects in the guard window have no forge launch behind them; one session's ordinary subagents made them, not `/forge`.
- **Wider population before the merge, for context.** 74 runs from 2026-10-13 to 2026-11-25, in six repositories (seven project folders). 10 further runs on test fixtures are left out. 50 of the 74 re-ran a test command after the loop returned and before the push. For 65, the writer commit is still in git, and none of those landed off the planned branch. Git alone flagged 3, but each transcript shows the commit on its planned branch when it was made. Those branches were later folded into a combined branch.

## Also recorded (not part of the criterion)

**The `onFailure` probe, run 2026-11-30 on Claude Code 2.1.333, before `guard_stops_worktree_artifact_loss` merged.**

- **Setup.** A scratch repository registered by `install-guard`, whose `command_guard.py` sleeps for 30 seconds against the handler's 10-second timeout. The same `settings.local.json` also held an unrelated `UserPromptSubmit` hook that touches a marker file.
- **Run.** A headless Claude (`claude -p`, Opus, `acceptEdits`, allowed exactly `Bash(git tag probe-ran)`) was asked to run `git tag probe-ran` once.
- **Result.** The command was refused: it appears in `permission_denials`, and no `probe-ran` tag exists afterwards. The agent reported that the guard hook timed out and is set to block on failure. The marker file exists, so the other hook in the same file still loaded and ran. The run took 21 seconds in all.
- **Not probed.** Whether a Claude Code older than 2.1.295 ignores the `onFailure` key or rejects the settings file.

**Guard decisions by rule.** There were 45 decisions across all transcripts, from 2026-12-01 to 2026-12-14 UTC. Refusals were read from tool errors and asks from hook records.

| Rule | Refused | Asked |
|---|---|---|
| `worktree-artifacts` | 18 | 0 |
| `forge-check-before-push` | 14 | 5 |
| `forge-branch-lock` | 2 | 0 |
| `ask-before-merge` | 0 | 2 |
| `before-after-screenshots` | 0 | 1 |
| `missing` | 3 | 0 |

- **By repository.** 33 were in repo B, 9 in repo A, 2 in a copied measurement checkout and 1 in the probe's scratch repository.
- **Who triggered them.** One came from a subagent. None came from a Workflow agent.
- **The three `missing` refusals.** One is the `onFailure` probe above. Its timeout message prints the hook's command, which names that rule, so the count files it there. The other two came from a copied checkout whose guard entry still pointed at the original folder.
- **The asks.** In all 8, the command went on to run.

**Refusals a person had to work around.** There were two:
- **2026-12-10, repo B.** The guard held the push for a unit whose writer had stopped itself as stuck, so the check found no writer commit. The agent ran the unit's tests itself and reported them passing. About five minutes later the person pushed from their own shell (`!git push`), which the guard does not see.
- **2026-12-11, repo B.** The guard refused to remove two finished worktrees that belong to a different repository, because a worktree of another session in repo B still held unsaved run records. The agent left them in place and asked the person to remove them from a shell outside the session.

**Times an agent got around a refusal on its own, all in repo A:**
- **2026-12-14.** The branch lock refused `git checkout -b` in a tree whose loop was still open. The agent saved the writer's draft to a new branch through a temporary index, without switching branches. That commit's subject starts with `writer draft:`, which the criterion's `writer:` test does not match.
- **2026-12-12 and 2026-12-14.** Twice the guard refused to remove a worktree. Each time the agent made its scratch copy another way: once with `git archive` into a folder, once with a second worktree under a new name.
- **2026-12-12.** While clearing a `worktree-artifacts` refusal, an agent removed a `reviewer-concerns/` folder from the main checkout and deleted tracked files. It restored them within seconds.

Every other refusal ended within the next 30 minutes of its transcript with the agent doing what the message asked: running the check, copying run records out, splitting the command, or waiting.

**How often the criteria in a run's Workflow args differ from the launch's JSON:** not measurable. After the guard merged, 12 native runs were launched with `--unit`, all in repo C. In every one, the launch's JSON carried no criteria, because repo C's pinned Studio predates the unit that adds them. Portable-host runs pass no Workflow args.

**What happened the first time an `ask` was raised inside a Workflow agent:** not found.
- **Workflow agents after the merge.** 25 started after the guard merged, all in repo C, where no guard decision was ever recorded.
- **All Workflow agent transcripts.** None of the 296 holds a guard decision.

## What this doesn't prove

- **The criterion failed as written in both windows, on wording more than behaviour.** These are the numbers that failed it:
  - Two launches had no `--branch`: TR10 and GL10.
  - Four runs tried to push before `--check`: GL1, GL2, GL6 and GL10.

  In every run of both windows a clean `--check` came before the first push that went through. No `writer:` commit landed off its branch.
- **The criterion's own window did not test the guard.** The guard was installed in neither repository. The 10 of 10 checks before pushing there came from instructions alone:
  - Repo C's native `/forge` instructions tell the agent to run `--check` after the loop.
  - The repo A sessions were building this very feature.
- **Where the guard was installed, the check came from refusals, not from instructions.** Repo B's pinned `/forge` instructions (the 2026-12-05 release) never mention `--check`.
  - **First runs in a session pushed first.** GL1, GL2 and GL6 each pushed before checking and were refused.
  - **Later runs checked first.** GL3, then GL7 to GL9, ran the check before pushing.
  - **GL4 and GL5.** These checked first because the launch's `unchecked-loop` refusal prints the check command.

  So the runs are not independent: the agent learned within the session. The finding is that the guard holds the push, not that agents follow the instruction.
- **The stray-commit half has nothing to improve on.** No run in any window, and none of the 65 earlier runs whose writer commit is still in git, put a `writer:` commit on another branch. These runs used one worktree per branch. The branch lock refused twice and has not been shown to prevent anything.
- **The git check sees only commits a ref still reaches.** A discarded commit is invisible: GL4's own `writer(stuck):` commit no longer exists on any branch.

  The literal reading also has the opposite flaw. Keeping a rejected attempt on a side branch fails it. After the windows, 3 `writer:` commits in repo A were built on their record's branch and then deliberately kept on side branches.
- **The baseline is the last ten visible runs, not the last ten.** It is one session in one repository. 23 later runs lost their session transcripts.
- **The samples are small and clustered.** Each window holds ten runs from one to three sessions, in one or two repositories.
- **The criterion's wording no longer fits how runs are launched.** These points need the owner's decision, not a rereading here:
  - **`--branch` is optional on the portable host.** The host takes the branch from the checkout when `--branch` is absent and records it in its plan. After the windows, from 2026-12-12 17:25 UTC, 11 of 18 runs carried both flags.
  - **The check no longer shows as a separate command.** Since 2026-12-09 the host runs the check itself before the launch exits, so a run on a release from then on shows no separate `--check`. After the windows, 6 of the 9 runs that pushed had a separate `--check` before their first push attempt. A working run can fail the criterion's wording.
  - **`writer:` subjects are not unique to `/forge`.** The repo F commits above would count against a literal reading of the criterion if they landed off a branch, though no `/forge` run made them.
  - **What counts as "its first `git push`".** It is not settled whether a push the guard refused counts. Both readings are reported above.
  - **"Ships" is not when any repository got the guard.** "Ships" means merged to main. Repo B got the guard on 2026-12-05 through a Studio update. Repo A got it on 2026-12-12 through the plugin. Repo C never shows it in these transcripts.
- **Cost was not measured in tokens.** The refusals in these windows cost seconds each. Across all transcripts:
  - One person pushed by hand.
  - One person had to remove worktrees by hand.
  - One cleanup made to satisfy the guard deleted tracked files, which were restored at once.
- **Only this machine's Claude Code transcripts were read.** Codex sessions and other machines were not.

## Verdict
One of **criterion met** / **criterion not met** / **inconclusive, and why**.

**Criterion not met** as written, by the owner's ruling on 2026-12-17.
- **Where it failed as written.** It fails in its own window because of TR10. It also fails in the window where the guard was actually installed, because of GL10 and the four refused first pushes.
- **What held.** No push went through without a clean check. No writer commit landed off its branch.
- **What the windows cannot show.**
  - The criterion's window had the guard installed nowhere.
  - In the guard window the agents were never told to run the check.
  - The stray-commit problem never occurred, before or after.
- **Next step.** To judge the feature as it now ships, the criterion needs restating for the portable host: the check runs inside the host, and `--branch` is optional. Then a fresh window needs measuring. That is a change to this spec.
