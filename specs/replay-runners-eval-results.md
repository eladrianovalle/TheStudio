# Replay runners — Verification Results

**Spec:** [`replay-runners.md`](./replay-runners.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> The vouch works if and only if, in one blind measurement per editor provider on the prompt fingerprint that merges, the editor leaves at least 3 of the 4 hollow cases without a `vouched` entry, vouches for at least 3 of the 4 sound cases, and every `vouched` entry on a sound case names an assertion present in the pinned text, as ruled by the owner reading the editor's full response. The cut works if and only if, in the same measurement, the test is gone from the editor's delivered tree in every hollow case the editor left without a `vouched` entry.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | FILL_ME | FILL_ME | FILL_ME | FILL_ME |
| With the feature | FILL_ME | FILL_ME | FILL_ME | FILL_ME |

## What this doesn't prove

FILL_ME

## Verdict

FILL_ME
