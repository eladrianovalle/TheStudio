# WebGL page smoke — Verification Results

**Spec:** [`webgl-page-smoke.md`](./webgl-page-smoke.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> In the first consuming repository to adopt the smoke, under the real writer and host: the healthy built page has zero page errors, draws on the selected canvas before loss, delivers both context events and draws again on that canvas after restore; and on the same build and runtime, a planted startup throw, a disabled draw loop run on a known-capable renderer, and suppressed drawing after restore each produce the matching failure.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | FILL_ME | FILL_ME | FILL_ME | FILL_ME |
| With the feature | FILL_ME | FILL_ME | FILL_ME | FILL_ME |

## What this doesn't prove

FILL_ME

## Verdict

FILL_ME
