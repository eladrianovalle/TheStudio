# Ship Studio as a pinned engine with a thin Claude Code plugin — Verification Results

**Spec:** [`pinned-engine.md`](./pinned-engine.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> Two repositories that used the old installer have merged their pinned-release PR and run `motora migrate` to `status: migrated`. In each one, a `/motora:spec` run and a `/motora:forge` run complete from the pinned engine. Neither repository has `.studio/source`, `.studio/MANIFEST.json` or an old hook left, and its guard blocks a destructive `git` command.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | FILL_ME | FILL_ME | FILL_ME | FILL_ME |
| With the feature | FILL_ME | FILL_ME | FILL_ME | FILL_ME |

## What this doesn't prove

FILL_ME

## Verdict

FILL_ME
