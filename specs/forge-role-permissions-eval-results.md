# Headless /forge roles can do the work a unit requires — Verification Results

**Spec:** [`forge-role-permissions.md`](./forge-role-permissions.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> **Pass criterion.** This change works **if and only if** the launch probe passes steps 1–5 and 7 (and 6 where run), and all six rows meet one delivery predicate:
> - `/forge` exits 0, which means no `error`, delivered, not flagged and gate config unchanged;
> - the editor's status is `completed` and the host gate evidence shows a pass;
> - the final writer handoff has `stuck` absent or empty;
> - **no unexplained refusal** in any role, counting each `first_try`. A refusal is explained only when it is `linked`, or it is `policy` and either a probe-established source field or a maintainer's written attribution names the specific rule or hook that refused it, from the frozen evidence. A settings file merely being listed in `policy_files` explains nothing. Every `boundary` or `protected` entry is unexplained. Studio's own repository has no `.claude/settings*.json`, so in S1, S2 and C1–C3 any Bash refusal is unexplained;
> - C1–C3 deliver without a retry, with no `first_try` on any role. A stuck row may use its one retry.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | FILL_ME | FILL_ME | FILL_ME | FILL_ME |
| With the feature | FILL_ME | FILL_ME | FILL_ME | FILL_ME |

## What this doesn't prove

FILL_ME

## Verdict

FILL_ME
