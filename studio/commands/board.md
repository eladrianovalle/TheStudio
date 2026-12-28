---
description: "Use on a board drawn in this repository to see every frame's state and next step, and to build the ready frames. Triggers include 'show the board', 'what is ready to build', 'build the ready frames' and 'build H'. It never draws on the board, and leaves every step that belongs to a person to that person."
argument-hint: '[build [<address>]]'
---

# Board: see where the frames stand, build the ready ones

A drawn board is a drawing committed in this repository. Its `.studio/board.json` says
`"adapter": "scene"` and names the drawing.

## A drawn board

The board is read and written only through `motora frames`, which answers from the commit that is
checked out. `motora frames next` decides who does what: never work out a frame's state or its step
yourself. When a `motora frames` call fails, report the line it printed once and stop.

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

**Before anything else, check that this repository has a drawn board:**

```bash
motora frames list
```

When that fails, report the line it printed and stop, with nothing fetched, switched or merged.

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

   Every step is read from that commit, so the run sees the same board whichever checkout
   that has a drawn board it began in. When a merge conflicts, undo it and go back, report the conflict and stop:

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
