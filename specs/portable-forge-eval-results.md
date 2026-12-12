# Run Forge with independently selectable writer and editor runtimes — Verification Results

**Spec:** [`portable-forge.md`](./portable-forge.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> This works if and only if, on a machine with Codex and no Claude, `/motora:forge` builds one real Studio unit and a fresh editor grades it, and on a machine with both, one build writes with one runtime and edits with the other; in each run's record, a person can read the runtime and model requested, what actually ran, and whether a requested model pin was verified.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | FILL_ME | FILL_ME | FILL_ME | FILL_ME |
| With the feature | FILL_ME | FILL_ME | FILL_ME | FILL_ME |

## What this doesn't prove

FILL_ME

## Verdict

FILL_ME
