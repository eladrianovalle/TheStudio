# Finish-Check Without the Error Notice — Verification Results

**Spec:** [`finish-check-context-channel.md`](./finish-check-context-channel.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> This feature works if and only if, over at least 150 context-channel finish-checks whose final message was at least 600 characters (from projects that also have a frozen block baseline), the share followed by a concrete change is at least 0.80 times the block-channel rate weighted by each project's share of those context checks.

## Frozen baseline (written 2026-11-18, before the hook changed)
Block channel, final message at least 600 characters. Run on 2026-11-18:
`python studio/finish_check_tally.py --since 2026-11-01 --exclude <Studio source checkout> --channel block --min-final-chars 600`.
530 checks from 2026-11-04 to 2026-11-18, 166 followed by a concrete change (0.313 pooled). Claude Code deletes
transcripts 30 days after their last write, so these numbers are never re-read from disk. Installs are labelled rather than named because this repository is public; the
mapping to transcript directories is kept outside it. Weight each row by that install's
context-check count when comparing.

This baseline is the comparison rate the criterion is relative to, so it cannot pass or fail that
criterion by itself. The template's "baseline row should read no" check under "What happened" does
not fit here: record this baseline in the baseline row with "n/a (comparison rate)" as its
"Criterion met", and grade only the row with the feature.

| Install | Checks | Followed by a concrete change |
|---|---|---|
| Install A | 180 | 50 |
| Install B | 84 | 30 |
| Install C | 69 | 29 |
| Install D | 60 | 8 |
| Install E | 50 | 18 |
| Install F | 50 | 20 |
| Install G | 18 | 4 |
| Install H | 9 | 6 |
| Install I | 6 | 1 |
| Install J | 3 | 0 |
| a temporary test project | 1 | 0 |

### Recount with the corrected tally (2026-12-02)
The frozen numbers above came from a tally that ended a check's window only at a typed prompt. So windows
ran on past queued and notification turns: some checks were dropped and others were credited with
edits from later turns. #344 fixed that. The same command, run on 2026-12-02 and limited to checks
from 2026-11-04 to 2026-11-18, gives **664 checks, 167 followed by a concrete change (0.252 pooled)**.
The frozen table stays as it was written. Compare the feature's checks against this recount,
because both have to be graded by the same tally. These transcripts start expiring on 2026-12-04, so
this recount cannot be repeated after that.

| Install | Checks | Followed by a concrete change |
|---|---|---|
| Install A | 188 | 43 |
| Install B | 104 | 30 |
| Install C | 80 | 31 |
| Install D | 76 | 7 |
| Install E | 55 | 17 |
| Install F | 121 | 29 |
| Install G | 20 | 4 |
| Install H | 9 | 6 |
| Install I | 6 | 0 |
| Install J | 4 | 0 |
| a temporary test project | 1 | 0 |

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
