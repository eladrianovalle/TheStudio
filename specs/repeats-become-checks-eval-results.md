# Repeated Review Findings Become Proposed Checks — Verification Results

**Spec:** [`repeats-become-checks.md`](./repeats-become-checks.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> This feature works if and only if, on the owner-labelled set, the judge's false merges are at most 5%, its missed repeats at most 20% and its wrong rule assignments at most 5%, and the first proposal the owner labels ends in one mergeable PR whose proof is red on the cited past mistake and green on the fix.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | Nothing: the judge was never built | 0 | no | Units 2–4 were dropped on 2026-12-21 |
| With the feature | Nothing: the judge was never built | 0 | no | Only unit 1, the ranked report, shipped |

The baseline row should read "no". If the criterion was already met with the feature off, stop and
say so: a feature that fixes a problem you could never trigger has not been shown to do anything.
**Before trusting either row, check that neither arm was void.** Four of the six runs behind
`specs/find-before-you-grep-eval-results.md` (in the Studio repo) were, and both failure modes
generalise: a baseline is only a baseline if the behaviour under test cannot reach the agent by
another route (a skill, a hook, an MCP server, CLAUDE.md), and a treatment is only a treatment if
the file carrying it actually loads.

## What this doesn't prove
Required — this section is the point of the file.
- Did the criterion pass *as written*, un-rewritten after the fact? Name every number that moved the
  wrong way, cost included.
- What could a reader wrongly conclude from that table? At minimum: the sample size, the conditions
  you did not test, and the alternative explanation you can't rule out. "Nothing" is not an answer;
  if you can't name a limit, you haven't looked yet.

- Nothing was measured. The criterion is about the judge's error rates and the first labelled
  proposal, and neither the judge nor the proposals were built, so the criterion was never tested.
- "Not met" here means "never measured", not that a judge was tried and did badly. Nothing in this
  file says whether a judge would have met the bar.
- Unit 1's ranked report shipped and is unaffected, but this file does not show that the report
  is accurate or used.

## Verdict
One of **criterion met** / **criterion not met** / **inconclusive, and why**.

**Criterion not met**, because it was never measured: the owner ended the spec at unit 1 on
2026-12-21 and dropped the judge it depends on.
