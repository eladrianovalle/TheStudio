# Make Studio's debate commands usable again — Verification Results

**Spec:** [`debates-usable.md`](./debates-usable.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> - **Pass criterion.** Across the four replays, median tokens and median distinct questions asked
>   both fall versus the baseline arm, and a reviewer can act on all four treatment conclusions; a
>   justified 'none' counts.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | Four frozen past debates (one design run, three studio runs) re-run headless on this branch after unit 1, each in a copy of its game repository as it stood before the original run, with a scripted owner stand-in | 2026-12-09, one run per question (two invalid runs and one cut-off run set aside before measuring; see Notes) | Reference arm | Role tokens 1,275,602 / 3,959,734 / 1,960,531 / 2,837,022, median 2,398,776. Distinct owner questions 12 / 67 / 31 / 32, median 31.5. Blind review: all four actionable (two `spec`, two `note`). Set aside: one run that installed the wrong Studio, one that read the original debate's output from outside its copy, one with a role call killed mid-flight (the owner approved one re-run, whose result stands). |
| With the feature | The same four questions, same game copies, same stand-in, on the finished build (all eight units) | 2026-12-09, one run per question, all four complete on the first try | Yes | Role tokens 238,435 / 2,422,679 / 1,320,831 / 895,828, median 1,108,330 (down 54%). Distinct owner questions 2 / 14 / 10 / 3, median 6.5 (down 79%); no ask packs more than one question. Blind review of all eight summaries under shuffled labels: all four treatment conclusions actionable (two `spec`, two `note`). |

## What this doesn't prove

- **Four questions, one run each.** The medians rest on four pairs. They show the direction and its
  size on these questions, not a stable average.
- **Quality did not improve, it held.** The blind reviewer found all four baseline conclusions
  actionable too. The build makes debates cheaper and quieter for the owner without making their
  conclusions less usable; it does not show that they became more usable.
- **The stand-in is not the owner.** Fewer questions to a scripted owner suggests, but does not show,
  less of a real owner's time. The stand-in reused answers given earlier in either arm, so the second
  arm met fewer new questions; the count is of questions asked, whatever their source.
- **One recorded hand-off disagreed with its summary.** The single-iteration design run recorded
  `none` because its only round ended REJECTED, while its summary supports a `note` (run a full-depth
  debate next). The hand-off kind is the orchestrator's choice, and nothing checks it against the
  summary.
- **Lite depth can move cost to a second run.** That same design run recommends a full-depth run as
  its next step. If the owner takes it, part of the saving goes into the next run.
- **Routing was not exercised.** The replay launched each debate directly. Whether Claude offers a
  debate for the right questions, and only those, is untested.

## Verdict

Criterion met. Median role tokens fell from 2,398,776 to 1,108,330 and median distinct owner questions from
31.5 to 6.5, and a blind reviewer could act on all four treatment conclusions. The evidence covers
cost and owner load on four past questions; routing and conclusion quality beyond "still actionable"
need real use to judge.
