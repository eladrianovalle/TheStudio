# Design board build path — Verification Results

**Spec:** [`board-build-path.md`](./board-build-path.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> - **Pass criterion.** This works if and only if both hold:
>   - **(a) Migration.** In the existing repository, a pinned old worktree running the legacy command
>     and an updated candidate worktree are replayed on two separate days on the same frozen inputs:
>     read records, main revision, units record, recorded `gh` responses, mirror source and play
>     settings. Statuses are identical on every row and there are zero duplicate proposals (a
>     proposal for content that is already current). Every other difference is listed and explained:
>     unit printouts, mirror difference, pending destinations and texts, link-only re-proposals
>     counted separately, and display wording. After cutover the installed `/board` is still present.
>   - **(b) Portability.** A second game repository, on its own real Miro board with its own tag and
>     comment prefix, runs `/board` in Claude Code. The table printed equals `cli status` output on
>     that session's reads. No board write and no git side effect happens before its yes. A draft PR
>     exists before `/forge` starts. A second session shows that note as **In PR**. `/forge`'s commits
>     land on that draft.

**Revised 2026-12-21, before anything was measured.** The spec's criterion now reads: "This works
if and only if (a) holds. Part (b) was dropped on 2026-12-21: no second game repository keeps its own
board, so portability goes unproven and is not claimed." Score against (a) alone. (b) stays above as
the criterion first written.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | The old command replayed against itself on the same frozen inputs, 11 steps each day | 2: 2026-12-26 and 2026-12-27 | Yes, for the baseline's own condition | 0 differences each day. |
| With the feature | The old command against the new one, engine v2026.12.27, on the same frozen inputs | 2: 2026-12-26 and 2026-12-27 | No | The statuses and duplicates part held on both days: 8 of 8 statuses identical and 0 duplicate proposals. The planned switch to the new command never happened, so the part about after cutover was never met. |

**Statuses.** There were 8 notes, all Built in both commands. The result was the same on both days.

**Every other difference**, the same on both days:

| Category | Result | Explanation |
|---|---|---|
| Unit printouts | Same members on 8 of 8 | No difference in members. |
| Mirror | No write proposed by either command | No difference. |
| Pending comments | 2 from the old command, 8 from the new one | 2 had different text, and 6 were proposed again only because the new wording differs. |
| Pending destinations | 0 different | No difference. |
| Link-only re-proposals | 0 | None to explain. |
| Proposed only by the old command | 0 | None to explain. |
| Comment wording | Differs | The old text gave more explanation: the merge date, the link and what happens if the words change. The new text is the status word and the play link. |
| Table layout | Differs | Display only. |

**Earlier attempts that failed**, before the fixes in v2026.12.27:

- 2026-12-21: the new command printed no table, because it refused 4 board reads as incomplete.
- 2026-12-26, engine v2026.12.24: the new command called all 8 notes Edited where the old one said Built, so
  0 of 8 statuses were identical.

**Extra checks on 2026-12-27.** These used constructed inputs altered from the frozen ones, and are not a
replay day:

- A mix of 2 Built, 3 Edited, 1 Ready and 2 In PR gave 8 of 8 identical statuses and 0 duplicate proposals.
- With one note moved outside its frame, both commands said it covers nothing and proposed one comment at the
  same position.

## What this doesn't prove

- **Anything after a switch.** The switch was cancelled, so the new command never replaced the old one.
- **Anything beyond one repository and one board.** The second-repository half was withdrawn on 2026-12-21,
  before it was measured.
- **Two independent days.** Both days replayed the same frozen inputs, so the second day repeats the first and
  is not new data.
- **Statuses other than Built on real data.** The real statuses were all Built. The others were seen only in
  constructed inputs.
- **A replay of untouched inputs.** Three reads were added after the freeze and converted to the old record
  shape. The GitHub responses were recorded a second time, after the play lines in merged pull request
  descriptions were edited.
- **The build half.** Taking a note to a draft pull request was not measured.
- **A live session.** A replay does not show whether an agent follows the printed calls or waits for a yes.

## Verdict

**Criterion not met.** The statuses and duplicates part of (a) held on both days. Its last sentence, "After
cutover the installed `/board` is still present", was never met, because the planned switch to the new command
never happened. The switch was cancelled on 2026-12-27, when the owner decided that Studio runs with no board.
Part (b), the second repository, was withdrawn on 2026-12-21 before it was measured.
