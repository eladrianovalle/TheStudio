# Design board build path — Verification Results

**Spec:** [`board-build-path.md`](./board-build-path.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> - **Pass criterion.** This works if and only if both hold:
>   - **(a) Migration.** In the existing repository, a pinned old worktree running the legacy command
>     and an updated candidate worktree are replayed on two separate days on the same frozen inputs:
>     read records, main revision, units record, recorded `gh` responses, mirror source and play
>     settings. Statuses are identical on every row and there are zero duplicate proposals (a
>     proposal for content that is already current). Every other difference is listed and explained:
>     unit printouts, mirror difference, pending destinations and texts, link-only re-proposals
>     counted separately, and display wording. After cutover the installed `/board` is still present.
>   - **(b) Portability.** A second game repository, on its own real Miro board with its own tag and
>     comment prefix, runs `/board` in Claude Code. The table printed equals `cli status` output on
>     that session's reads. No board write and no git side effect happens before its yes. A draft PR
>     exists before `/forge` starts. A second session shows that note as **In PR**. `/forge`'s commits
>     land on that draft.

**Revised 2026-12-21, before anything was measured.** The spec's criterion now reads: "This works
if and only if (a) holds. Part (b) was dropped on 2026-12-21: no second game repository keeps its own
board, so portability goes unproven and is not claimed." Score against (a) alone. (b) stays above as
the criterion first written.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | FILL_ME | FILL_ME | FILL_ME | FILL_ME |
| With the feature | FILL_ME | FILL_ME | FILL_ME | FILL_ME |

## What this doesn't prove

FILL_ME

## Verdict

FILL_ME
