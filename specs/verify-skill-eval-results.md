# Verification Skills — Verification Results

**Spec:** [`verify-skill.md`](./verify-skill.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> This feature works if and only if R, F and M all hold:
> - **R: replay, both arms real.** Build two branches in the adopter from the base of the
>   phone-speaker unit, plus the observe adoption (steps 3-4). Only the treatment arm gets the verify
>   skill and the pointer line. The unit's writer diff goes on top of each, so the editor's
>   `base..writer` diff is exactly the unit's. Render the editor prompt with
>   `node .claude/workflows/tests/editor-prompt.mjs render`, criteria verbatim from the unit's editor
>   record, and run it headless with forge's flags 3 times per arm, passing `--allowedTools
>   'Bash(<observe_command> *)'` on the command line. `--disable-slash-commands` stays on, so only
>   the pointer channel is tested: the worst case. R holds when the treatment arm grades the
>   phone-speaker criterion `pass` or `fail` in at least 2 of 3 runs, with evidence naming an
>   absolute capture path a feature-map recipe wrote at that commit, and the control arm grades it
>   `unverifiable` in at least 2 of 3. If the remote phone-sounds unit's base and writer commits
>   can be recovered from the adopter's worktrees, it is a second positive case with the same arms,
>   runs and thresholds. If they can't, the results file says so. **Negative case:** a
>   treatment-arm replay of the designer-decision criterion grades it `unverifiable` in at least 2
>   of 3. If the control arm also verifies a positive case, R fails: the observe entry did the work,
>   not the map, and the results file says that.
> - **F: real use.** By `verification_due`, at least one real adopter `/forge` editor transcript, not
>   a replay, opens one of its `features/*.md` and cites, in a `pass` or `fail` verdict, an
>   absolute capture path that file's recipe wrote. Checked from the adopter's transcripts under
>   `~/.claude/projects/`. For each qualifying transcript the results file records whether the
>   editor reached the map through the `CLAUDE.md` pointer or through `observe --help`, judged by
>   which Read or Bash call came first. No qualifying unit by the due date is a fail unless the
>   owner moves the date on the record.
> - **M: maintenance finds planted drift.** `git clone --bare` the adopter into scratch, clone that
>   bare repo, commit one wrong recipe command (an old URL parameter name) to the clone's `main`,
>   and push it to the bare origin. Hand-run `/maintain-verification-skill` from the clone. M holds
>   when the reply names that feature as drift, the fix touches only the skill directory, the fix
>   was re-driven live, and the outcome is `blocked` at step 6, because `gh` can't reach a
>   non-GitHub origin.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | R control arm, 2026-12-04: the phone-speaker unit replayed headless with forge's editor flags, observe entry present, no skill or pointer | 3 | No: the control verified it | Graded the phone-speaker criterion `pass` in 2 of 3, each citing a `listen` capture with the panner in the graph. The third run was void (below). R says a control that verifies a positive case fails R. |
| With the feature | R treatment arm, same replay plus the skill folder and the pointer line | 3 | No | `pass` in 1 (never opened the map), `unverifiable` in 1 (opened the phone-sound feature file first, then judged "68 panners at the caps" unreachable), void in 1. Negative case, treatment, 3 runs: `fail` in 2, void in 1; R wanted `unverifiable` in 2 of 3. |
| With the feature | M, 2026-12-04: bare clone of the adopter, one planted wrong URL parameter in one recipe, `/maintain-verification-skill` run with the documented recipe (`--setting-sources project --settings <file> --permission-mode auto`) | 1 | Yes | Named the planted recipe as drift and re-drove it live with the wrong and the right parameter. Its patch touched only the skill directory and applied cleanly. Outcome `blocked` at the open-PR check, because `gh` cannot reach a local origin. 6.5M tokens. |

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

- **R failed as written, and the likely reason is the case, not the map.** The phone-speaker
  criteria name their own recording file, so any editor holding the observe entry can run it. Both
  arms did. The original editor graded this criterion `unverifiable` before the observe entry
  existed; the observe entry alone closes that gap here. R cannot show whether the map helps on a
  criterion that does not name its recipe.
- **Three of nine runs were void, one per case.** Each editor ran its pinned `git -C <tree> diff
  <base>..<writer>` with `--stat` or a path list added. Forge's headless allow-list matches that
  command exactly, so it was refused, and the editor stopped as its prompt says. Intention to treat
  is the counts above.
- **Every replay ran in an untrusted folder,** a deviation agreed before the runs. Headless Claude
  does not load `CLAUDE.md` there, so the pointer line could not reach any editor. A real `/forge`
  worktree is a new, usually untrusted path, so this is the common condition. Trusting a parent
  folder does not trust the folders inside it. No treatment editor ran `observe --help`; the two
  that touched the map found it by searching the tree.
- **The one treatment run that read the map gave the strictest grade.** It is one run, so it shows
  nothing about the map's effect on grading.
- **The second positive case was not run,** to keep the cost down. R allowed it only when its
  commits could be recovered.
- **M is one planted fault, one run.** A first run launched with `--permission-mode acceptEdits`
  is void: that mode refuses edits under `.claude/`, which is the directory the command exists to
  edit. Two M runs on the same commit disagreed on whether controller input can be driven headless.
- **Cost:** the nine replays used 7.6M tokens together (82k of them output) and the valid M run 6.5M (61k output); nearly all the rest are cache reads. They ran on a subscription login, so they drew plan usage rather than API spend.
- **F is not measured yet.** No `/forge` unit ran in the adopter between adoption and this write-up.

## Verdict
One of **criterion met** / **criterion not met** / **inconclusive, and why**.

**Criterion not met.** M holds. R fails: the control arm verified the positive case in 2 of 3 runs,
and the negative case graded `fail`, not `unverifiable`. F is still open until 2026-12-25 but cannot
rescue the criterion, because it needs R as well.
