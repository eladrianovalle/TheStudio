---
description: "Use to see where every design-board note marked ready to build stands, to approve status comments and the document mirror back to the board, and to take a ready note to a draft PR built by /forge. Triggers include 'show the board', 'what is ready to build', 'build 3', 'resume 3' and 'post the statuses'. It reads the board only through calls the board tool prints, and writes nothing without a yes."
argument-hint: '[build N | resume N]'
hooks:
  PostToolUse:
    - matcher: "mcp__.*"
      hooks:
        - type: command
          command: 'node "$CLAUDE_PROJECT_DIR/.studio/source/board/capture.mjs"'
---

# Board: see where the ready notes stand, update the board, build a note

This command runs only in Claude Code, whose hook above saves each board tool result for the board tool to check.

Every step below runs the board tool as `node .studio/source/board/cli.mjs <step> --session ${CLAUDE_SESSION_ID}`,
written here as `board <step>`. The session id is the one the hook files the results under, so never
change it within a run. The board tool decides every board call. You make only the calls it prints,
exactly as printed, and nothing else on the board.

**Making requested reads.** When a step exits 1, it printed one line per read: the region's name,
a dash, the reason, then the call as JSON with a `tool` and an `input`. Print each request's region
and reason to the person first, then make each call exactly as printed, then run the same step again.
A file board needs no calls: its reads are made by the board tool itself.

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
5. Wait. Nothing is written without a yes, and a yes covers only the keys the person names.
6. On a yes, run `board approve --writes <keys>` with those keys, comma-separated.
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

The build path makes no board write. Status comments come from a later `/board` run.

1. Run `board select N` with the row number the person gave.
2. Run `board unit`, making any requested reads. On exit 2 the note or row moved: show the table
   again and stop. On exit 0 it printed the note, its region's items and the decisions region.
3. Check readiness. If the covered items leave player-visible behaviour undecided, or carry the
   configured `undecided_marker`, print numbered questions that cite the item ids and stop. The
   answers go on the board, and the next "build N" starts again at step 1.
4. Size the unit. It is feature-sized when it needs more than one independently verifiable unit, or
   touches a path in `feature_paths`; otherwise it is small. Write it to
   `.studio/board-state/${CLAUDE_SESSION_ID}/build-spec.md`:
   - **Small:** the unit spec in `/spec`'s shape with one `Build Plan` unit and its acceptance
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

**Feature:** run `/spec --id board-<id>` from a detached `origin/main`. Right after `/spec` opens its
PR, run `gh pr edit` on the draft to add a line `spec-pr: <number>` naming that PR, keeping the rest
of the body as it is. Then stop and tell the person to say "resume N" once the spec PR has merged.

## Resume N

1. Run `board select N`.
2. Switch to `board/<id>` and merge `origin/main` into it.
3. Run `board forge-plan --approve`. It refuses while the spec PR is unmerged.
4. Run `board forge-plan` and run the units as described below.

## Run the units

`board forge-plan` prints one `/forge` line per unit, in order. Run them one at a time, each exactly
as printed:

1. Run the `/forge` line.
2. Push the new commits to the draft as a fast-forward `git push`.
3. Post that unit's verdict as a PR comment with `gh pr comment`.
4. If `/forge` exited non-zero (flagged, not delivered, an error, or a changed gate config), push what
   it committed, post the verdict or the interruption, and stop. A later unit may depend on the
   criterion that failed.

The PR stays a draft. A person marks it ready and merges it; this command never does.
