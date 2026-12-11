---
description: "Use to see where every design-board note marked ready to build stands, to approve status comments and the document mirror back to the board, and to take a ready note to a draft PR built by /motora:forge. Triggers include 'show the board', 'what is ready to build', 'build 3', 'resume 3' and 'post the statuses'. It reads the board only through calls the board tool prints, and writes nothing without a yes."
argument-hint: '[build N | resume N]'
---

# Board: see where the ready notes stand, update the board, build a note

This command runs only in Claude Code, where the capture hook Studio installs saves each board tool result for the board tool to check.

Every step below runs the board tool. `board <step> [arguments]` here means
`node "$(motora where --engine-dir)/board/cli.mjs" <step> --session "$CLAUDE_CODE_SESSION_ID" [arguments]`: the session always comes
right after the step, and any arguments after the session. Every shell command you run has `CLAUDE_CODE_SESSION_ID` set
to the session id the hook files the results under, so pass the variable as written and never change it within a run. Where a
path below names `<session>`, use the id `printenv CLAUDE_CODE_SESSION_ID` prints. The board tool decides every board call.
You make only the calls it prints, exactly as printed, and nothing else on the board.

**Making requested reads.** When a step exits 1, it printed one line per read: the region's name,
a dash, the reason, then the call as JSON with a `tool` and an `input`. Print each request's region
and reason to the person first, then make each call exactly as printed, then run the same step again.
A file board needs no calls: its reads are made by the board tool itself.

**When the same reads come back.** If a step asks again for a read you already made since its last
request, the hook did not save it. Write nothing and stop. Tell the person to run `/motora:board` again, and
first to check that the Studio plugin is installed and enabled here: the plugin's capture hook is what
saves each read.

**On exit 2,** report the one line it printed and stop. If that line says the repository has no
`.studio/board.json`, tell the person this repository declares no board and stop.

## See the board

1. Run `board begin`.
2. Run `board status`. On exit 1, make the requested reads and run it again, until it exits 0 with
   the table.
3. Put the table first in your final message, exactly as printed. Rows are numbered; the person
   picks a note by its row number.

## Update the board

4. Run `board proposals`. On exit 1, make the requested reads and run it again. Exit 0 means the
   board is current. On exit 3 it printed each pending write as JSON: show the person each
   destination, the exact content and its key.
5. Wait. Nothing is written without a yes. One yes covers every entry shown; if the person names
   keys, it covers only those.
6. On a yes, run `board approve --writes <keys>` with the approved keys, comma-separated.
7. Run `board next`, one write per call:
   - Exit 3: it printed exactly one write call. Make that one call exactly as printed, then run
     `board next` again.
   - Exit 1: it needs fresh reads first, often to check whether a write landed. Make the requested
     reads and nothing else, then run `board next` again. No write happens until those reads are
     made.
   - Exit 0: every approved write is settled. Any entry it dropped because the board changed was
     printed with its difference; offer a new `board proposals` for those.
   On a file board, run `board next --apply` instead, which makes each write itself.

## Build N

The build path makes no board write. Status comments come from a later `/motora:board` run.

If `board status` has not run in this conversation, first run `board begin` and the status loop and
show the table, so N refers to the table the person sees.

1. Run `board select N` with the row number the person gave.
2. Run `board unit`, making any requested reads. On exit 2 the note or row moved: show the table
   again and stop. On exit 0 it printed the note, its region's items and the decisions region.
3. Check readiness. If the covered items leave player-visible behaviour undecided, or carry the
   configured `undecided_marker`, print numbered questions that cite the item ids and stop. The
   answers go on the board, and the next "build N" starts again at step 1.
4. Size the unit. It is feature-sized when it needs more than one independently verifiable unit, or
   touches a path in `feature_paths`; otherwise it is small. Write it to
   `.studio/board-state/<session>/build-spec.md`:
   - **Small:** the unit spec in `/motora:spec`'s shape with one `Build Plan` unit and its acceptance
     criteria. Add a `## Play line` section when the repository configures `play`, and a `## Gate`
     line only when the unit needs its own test command.
   - **Feature:** a first line `size: feature`, then the proposed list of units, one line each.
   Print it.
5. Wait for a yes on that exact text.
6. On a yes, run `board approve --build`.
7. Run `board record`, making any requested reads. On exit 2, report the line and stop.
8. Commit what `board record` wrote and nothing else: the units record and, for a small unit, the
   spec at `.studio/specs/board-<id>.md`.
9. Run `board publish`. It claims `board/<id>` and opens the draft PR.

**Small unit:** run `board forge-plan` and run the units as described below.

**Feature:** run `/motora:spec --id board-<id>` from a detached `origin/main`, describing the feature with the
approved list of units from `build-spec.md`. Right after `/motora:spec` opens its PR, read the draft's body
with `gh pr view board/<id> --json body` and run `gh pr edit board/<id>` with that body plus a line
`spec-pr: <number>` naming the spec PR. Name the draft by its branch: the checkout is now on the
spec's branch, and a bare `gh pr edit` would change the spec PR. Then stop and tell the person to say "resume N" once the spec PR has merged.

## Resume N

A resume usually starts a new conversation. N is a row number of the table shown now, or the note's
marker id, which the draft PR's branch `board/<id>` carries; prefer the id.

1. Run `board begin` and the status loop, and show the table.
2. Run `board select N`. The marker id is in `.studio/board-state/<session>/selection.json`
   as `markerId`.
3. Run `git fetch origin main`, switch to `board/<id>` and merge `origin/main` into it.
4. Run `board forge-plan --approve`. It refuses while the spec PR is unmerged.
5. Run `board forge-plan` and run the units as described below.

## Run the units

`board forge-plan` prints one `/motora:forge` line per unit, in order. Run them one at a time, each exactly
as printed:

1. Run the `/motora:forge` line.
2. Push the new commits to the draft as a fast-forward `git push origin HEAD:board/<id>`.
3. Post that unit's verdict as a PR comment with `gh pr comment`.
4. If `/motora:forge` exited non-zero (flagged, not delivered, an error, or a changed gate config), push what
   it committed, post the verdict or the interruption, and stop. A later unit may depend on the
   criterion that failed.

The PR stays a draft. A person marks it ready and merges it; this command never does.
