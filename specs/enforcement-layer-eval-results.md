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
| Baseline (feature off) | FILL_ME | FILL_ME | FILL_ME | FILL_ME |
| With the feature | FILL_ME | FILL_ME | FILL_ME | FILL_ME |

The baseline row should read "no". If the criterion was already met with the feature off, stop and
say so: a feature that fixes a problem you could never trigger has not been shown to do anything.
**Before trusting either row, check that neither arm was void.** Four of the six runs behind
`specs/find-before-you-grep-eval-results.md` (in the Studio repo) were, and both failure modes
generalise: a baseline is only a baseline if the behaviour under test cannot reach the agent by
another route (a skill, a hook, an MCP server, CLAUDE.md), and a treatment is only a treatment if
the file carrying it actually loads.

## Also recorded (not part of the criterion)

**The `onFailure` probe, run 2026-11-30 on Claude Code 2.1.333, before `guard_stops_worktree_artifact_loss` merged.**

- **Setup.** A scratch repository registered by `install-guard`, whose `command_guard.py` sleeps for 30 seconds against the handler's 10-second timeout. The same `settings.local.json` also held an unrelated `UserPromptSubmit` hook that touches a marker file.
- **Run.** A headless Claude (`claude -p`, Opus, `acceptEdits`, allowed exactly `Bash(git tag probe-ran)`) was asked to run `git tag probe-ran` once.
- **Result.** The command was refused: it appears in `permission_denials`, and no `probe-ran` tag exists afterwards. The agent reported that the guard hook timed out and is set to block on failure. The marker file exists, so the other hook in the same file still loaded and ran. The run took 21 seconds in all.
- **Not probed.** Whether a Claude Code older than 2.1.295 ignores the `onFailure` key or rejects the settings file.

## What this doesn't prove
Required — this section is the point of the file.
- Did the criterion pass *as written*, un-rewritten after the fact? Name every number that moved the
  wrong way, cost included.
- What could a reader wrongly conclude from that table? At minimum: the sample size, the conditions
  you did not test, and the alternative explanation you can't rule out. "Nothing" is not an answer;
  if you can't name a limit, you haven't looked yet.

FILL_ME

## Verdict
One of **criterion met** / **criterion not met** / **inconclusive, and why**.

FILL_ME
