---
description: "Use to see where every design-board note marked ready to build stands, to approve status comments and the document mirror back to the board, and to take a ready note to a draft PR built by /motora:forge. On a drawn board, use it to see every frame's state and next step and to build the ready frames. Triggers include 'show the board', 'what is ready to build', 'build 3', 'resume 3', 'build the ready frames' and 'post the statuses'. It reads a board that is not drawn only through calls the board tool prints, and writes nothing to it without a yes."
argument-hint: '[build N | resume N | build [<address>]]'
---

# Board: see where the ready notes stand, update the board, build a note

**A drawn board** is one whose `.studio/board.json` says `"adapter": "scene"`. For it, follow only the last
section, "A drawn board". Everything before that section is for every other board.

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

## A drawn board

Nothing above this heading applies to a drawn board. It is read and written only through
`motora frames`, which needs no session, no capture hook and no requested reads, and answers from the
commit that is checked out. `motora frames next` decides who does what: never work out a frame's state or its
step yourself. When a `motora frames` call fails, report the line it printed and stop.

### See the board

```bash
motora frames list
motora frames next
```

1. Put what `motora frames list` printed first in your final message, exactly as printed.
2. Print the steps `motora frames next` printed under it. Each says whether a person or an agent
   takes it. Do none of them here. Say that `build` does the agent's steps for every frame, and
   `build <address>` for one frame or unit and what is under it.

### Build

`build` works from every root. `build <address>` works on one frame or unit, named as
`motora frames list` names it, and on what is under it, and takes nothing else.

Each step `motora frames next --json` prints carries its `kind`, its `frame`, `by`, `text` and
`waits_on`.

**Do a step only when its `by` is `agent`.** A step whose `by` is `person` waits for that person.
Never do it and never work around it: report it, with its frame, its text and who it is for. The one
thing you do on a person's step is the approval commit in 3, which records an approval the person
already gave by merging.

Four names are used below. `<start>` is the commit checked out when the run begins. `<back>` is the
branch checked out then, or `--detach <start>` when there is none. `<default branch>` is
`origin/HEAD`, or `origin/main` when that is missing. `<branch>` is `build/<address>`, or
`build/board` for a whole-board build.

1. **Put the work together before reading any step.** The first two lines print `<start>` and the
   branch `<back>` names:

   ```bash
   git rev-parse HEAD
   git branch --show-current
   git fetch origin
   ```

   Then make one detached commit that holds the default branch, what was checked out, and what an
   earlier build of this address pushed. Leave the last line out when `origin/<branch>` does not
   exist:

   ```bash
   git switch --detach <default branch>
   git merge --no-edit <start>
   git merge --no-edit origin/<branch>
   ```

   Every step is read from that commit, so the run sees the same board whichever checkout it began
   in. When a merge conflicts, undo it and go back, report the conflict and stop:

   ```bash
   git merge --abort
   git switch <back>
   ```
2. **Read the steps there, before writing anything**, without `<address>` for a whole-board build:

   ```bash
   motora frames next --json <address>
   ```

   For each `approve_spec` step, `waits_on` is the spec's path:

   ```bash
   git diff --quiet <default branch> HEAD -- <spec path>
   ```

   Exit 0 means the spec's pull request has merged, and merging is the person's approval. Any other
   exit means the spec is unmerged or was edited since: its step stays the person's.

   When the call fails, as it does for an address the board does not have, or when no step is an
   agent's and no spec is merged, go back with `git switch <back>` and stop: no branch was made or
   moved. Say why: report the line the call printed, list the steps that wait for a person, or say
   that no step is open.
3. **Get on the build branch.** The commit from 1 already holds what `origin/<branch>` has, so a
   local `<branch>` left by an earlier build is deleted first:

   ```bash
   git branch -d <branch>
   ```

   When that is refused, the local branch holds commits found nowhere else: go back with
   `git switch <back>`, say so and stop. Never force it. With no merged spec, the branch starts at
   the commit the steps were read from:

   ```bash
   git switch -c <branch>
   ```

   With a merged spec, its approval comes before everything else on the branch. `--no-track` keeps
   the default branch from becoming the branch's upstream, which would make a later run's
   `git branch -d` refuse it:

   ```bash
   git switch --no-track -c <branch> <default branch>
   ```

   Make the changes `/motora:spec` asks for under "On approval" (`motora prompt spec` prints them)
   for each merged spec, commit them, then run the two `git merge` lines of 1 again. The approval is
   then the first commit the branch adds to the default branch, and the push in 5 still adds to
   `origin/<branch>` without rewriting it.
4. **Follow the steps.** Read the steps again and take the first one whose `by` is `agent` and that
   you have not set aside. Do what its `kind` says, then read the steps again: never do a step from
   an earlier reading. Stop when none is left.

   | `kind` | What you do |
   |---|---|
   | `take` | `motora frames take <frame> <waits_on>` |
   | `forge` | Run the step's `command` exactly as printed, once in a run. On a non-zero exit, follow no more steps and go to 5: a later unit may depend on what failed, and what forge delivered is already committed with its record. |
   | `hand_in` | Do the work the frame's intent asks for, as `motora frames show <frame>` prints it, then `motora frames handin <frame> "<what you did>"`. When it needs something you cannot do, set it aside and report it. |
   | `spec` | Set it aside for 6. |

   Set aside and report a step of any other kind.
5. **Publish**, when this prints anything, which a commit or a merge made by this run does:

   ```bash
   git log --oneline HEAD --not --remotes=origin <start>
   ```

   ```bash
   motora frames check
   git push origin HEAD:<branch>
   gh pr list --head <branch> --state open --json url --jq '.[].url' | grep . || gh pr create --draft --head <branch> --title "<title>" --body-file <body file>
   motora frames link <frame> --kind pr --ref <url>
   motora frames check
   git push origin HEAD:<branch>
   ```

   The third line prints the branch's open pull request, or opens a draft when it has none: a pull
   request that merged or was closed is never used again. Run the `link` line once for each drawn
   frame this run worked on: the frame of every `take` and `hand_in` step it did, and for every
   `forge` line the frame its unit sits in, which is the unit's parent in `motora frames list`. When
   `motora frames check` fails, push nothing, report what it printed and stop. The pull request stays
   a draft, and it holds its own link because of the second push. Post no verdict comment: each
   delivery's record is committed on the branch.
6. **Hand over the frames that need a spec.** For each `spec` step set aside, in order, read the
   frame from the default branch, so the spec's pull request holds only the spec:

   ```bash
   git switch --detach <default branch>
   motora frames show <frame>
   ```

   When the step's `waits_on` names a sent change and `motora frames show` lists no change
   `sent as` that id there, do not hand the frame over: report that the change has to reach the
   default branch first. Otherwise run `/motora:spec "<title>: <intent>" --frame <frame>`, where
   `<title>` is the step's `title` and `<intent>` is the frame's intent items as `motora frames show`
   printed them. When the step lists changed items, give those as the intent: the spec plans a unit
   for them. `/motora:spec` ends at its own pull request. The frame's units appear once that merges,
   and a later `build` builds them. A frame an earlier run handed over, whose spec pull request is
   still open, is not handed over again: report that it waits for that merge.
   After the last handover:

   ```bash
   git switch <branch>
   ```
7. **Report** in plain words: each frame taken, each forge line with its exit, the pull request, each
   frame handed to `/motora:spec`, and every step that waits for a person.
