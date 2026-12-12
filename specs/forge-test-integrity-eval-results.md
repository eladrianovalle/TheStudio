# Test integrity checks for /forge — Verification Results

**Spec:** [`forge-test-integrity.md`](./forge-test-integrity.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> This works if and only if, across the first ten `/motora:forge` units that add tests after the replay gate turns on, every unit whose new tests also pass on the commit it started from is held instead of called clean, and a person who reads every hold agrees with at least nine in ten of them.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | FILL_ME | FILL_ME | FILL_ME | FILL_ME |
| With the feature | FILL_ME | FILL_ME | FILL_ME | FILL_ME |

## What this doesn't prove

FILL_ME

## Verdict

FILL_ME
