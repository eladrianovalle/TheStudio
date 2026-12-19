# The /forge editor sees the running game — Verification Results

**Spec:** [`forge-editor-sees-the-game.md`](./forge-editor-sees-the-game.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> This feature works if and only if, in the busiest game install, on a cohort of past portable-host units fixed before any run (every unit whose record holds at least one criterion about what is on screen or how play behaves graded `unverifiable`, and that replays cleanly; at least five units, or the result is *insufficient evidence*), replaying the editor with the writer's commit held fixed: (1) with the feature on, at least half of the cohort's criteria that the off arm leaves `unverifiable` are graded `pass` or `fail` with evidence citing a frame captured at the delivered commit; (2) a person shown the same frames, console and end state, before seeing the agent's grade, agrees with at least nine of every ten of those grades; and (3) on three units, a clean copy of the writer commit with one deliberate, visible break to a marked criterion's subject is either graded `fail` or repaired by the editor with the delivered commit's capture graded `pass`.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | FILL_ME | FILL_ME | FILL_ME | FILL_ME |
| With the feature | FILL_ME | FILL_ME | FILL_ME | FILL_ME |

## What this doesn't prove

FILL_ME

## Verdict

FILL_ME
