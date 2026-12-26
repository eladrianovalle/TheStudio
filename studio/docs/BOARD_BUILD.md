# Building from a design board

Tag a note with the repository's `marker_tag` when its design is ready to build.
The tag, board, adapter and status comment prefix come from `.studio/board.json`.

## Choose a note

Run `/motora:board` to see the numbered table. Find your note by its text or id. Its status
comes from a fresh board read, open pull requests and the build record on the main branch.

- **Covers nothing** means the note sits outside a region.
- **In PR** points to the open pull request for the note.
- **Ready** means the covered work has no build record on the main branch.
- **Built** means the covered work matches its record.
- **Edited** lists what has been added, removed or changed since that record.

Say `build N` with the row number of a ready or edited note. The selection pins the
note you saw. If the row now refers to another note, look at the table again.
Read the covered items and any decisions with the proposed unit. If the unit leaves
player-visible behaviour undecided, answer the numbered questions on the board and
select the note again.

## Approve the build

Review the small spec or, for a feature, the proposed list of units. Your yes approves
that text. The build checks the note, its region, the decisions and the status again
before recording the work. If the design changed, review a fresh proposal.

The build records the selection on a branch and opens a draft pull request to claim it.
For a small unit, `/forge` works from the approved spec on that branch. For a feature,
`/spec` prepares a separate spec for review. After its pull request merges, say
`resume N` to approve the merged spec and build its units in order. A failed unit
stops the build. Review the draft, mark it ready and merge it when the work is complete.

## Approve a board update

Building a note leaves its board content alone. Status comments and an optional
document mirror are separate proposals. Review each destination and the exact text
before saying yes. Each approved write needs a fresh read of its whole destination.
If it changed, review the revised proposal. If a write's confirmation is missing,
the next read checks whether it landed before another write proceeds.

On a board service that supports formatting, the mirror shows the document formatted:
headings and bold text are bold, list dashes become bullets, code marks are dropped, and a
link becomes its words followed by its address. The mirror counts as current when the
words match, so a difference in spacing or line breaks alone is not proposed. Statuses
compare words the same way, so changing only a note's formatting does not count as an
edit.
