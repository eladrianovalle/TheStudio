# /forge Can Look at the Running Product — Verification Results

**Spec:** [`forge-observe-command.md`](./forge-observe-command.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> This feature works if and only if, replaying one past before/after rendering
> criterion from the first adopter with the writer's commit held fixed: the editor with
> `observe_command` unset grades it `unverifiable`; the editor with it set grades it from an image
> it opened with Read, named by absolute path in the evidence, in a way a person viewing the same
> image agrees with; and the editor with it set, on a copy of that commit with one deliberate,
> visible break to the criterion's subject, grades it `fail`.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | Run 2026-12-21. A fresh Opus editor, given `editorPrompt` rendered from Studio's `main` at `5559769` with no `observe_command`, graded a past unit of the first adopter's three.js game: one that gave the game's creatures a handmade finish. The replayed criterion says two named creatures' eyes still glow, brighter at night, and only those two keep a night outline. | 1 | **no** | It graded the criterion `pass`, not `unverifiable`. Its evidence names the stage code and a day/night unit test, and says "checked on uniforms and shader source, not on pixels". It never ran the capture tool, though the adopter's docs describe it. About 1.14M input tokens (mostly cache reads) and 18.5k output. |
| With the feature | The same commit and prompt with `observe_command` set (arm 2), and a copy of the commit with one planted, visible break to the glow (arm 3). Each arm ran in its own worktree with a fresh editor. | 1 + 1 | **arm 2 yes, arm 3 no** | **Arm 2:** captured the creature sheet at the parent and at its own delivered commit, by day and night. It opened 11 images with Read and graded `pass`, citing the night image by absolute path and commit. I opened the same images: both creatures' eyes glow and both carry the outline, so I agree. About 2.24M input and 23.7k output. **Arm 3:** the break, dimming every glowing eye to a hundredth, passed the adopter's whole web check. The editor spotted the line in the code, then captured the parent and the broken commit at night. It opened them and saw dark eyes where the parent's glowed, removed the line, added a test that fails with the break, captured again and graded `pass` on its repaired commit. Its evidence says the commit failed as delivered and names both images. I agree with every image it cited. But the spec asks for `fail`, and the grade on record is `pass`. About 1.04M input and 14.3k output. |

The baseline row reads "no", and for an unplanned reason: the editor did not grade `unverifiable`, it
passed the criterion on a test standing in for the picture. Neither arm was void, as far as these checks
reach. The launch used `/forge`'s own Claude flags, with no MCP servers, no slash commands or skills, and
only the project's and local settings. A further setting turned off every hook, which removed the
adopter's code-index hooks. A probe session in the same setup reported no code-index instructions. The
adopter's own docs on the capture tool stayed in place, as the spec says. The baseline never ran the
tool, so the key, not those docs, is what made the treatment arms look.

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

The criterion did **not** pass as written. Two of its three parts failed, and the reasons matter more
than the count.

- **The baseline was not `unverifiable`.** The spec assumed today's prompt makes an editor without the
  key grade a visual criterion `unverifiable` on demand. It does not: the prompt allows a grade "from the
  diff and the unit's tests", and the adopter's tests check the glow's material values, so the editor
  passed it from them. The original editor on this unit, in November, did the same. A baseline that
  already passes means the key's value here is not "turns unverifiable into graded". It is "turns a
  test-backed guess into a look", and arm 3 shows why that matters: the planted break passed every test.
- **The planted break was caught, then repaired, not graded `fail`.** The editor's mandate lets it edit,
  so it fixed the break and graded its own delivered commit. The later spec,
  `forge-editor-sees-the-game.md`, writes its own planted-break check to accept "graded `fail` or
  repaired with the delivered capture graded `pass`". This spec's criterion predates that wording and
  does not. Whether arm 3 counts is the owner's call; read literally, it fails.
- **Arm 3 did not show that the look alone catches a break.** The editor found the planted line by
  reading the code before it captured anything. The images confirmed the damage and the repair; they
  were not the first signal. A break hidden outside the diff's obvious lines would test looking alone.
- **Cost moved the wrong way.** Arm 2 used about twice the baseline's input tokens (2.24M against
  1.14M, mostly cache reads) and about 1.3 times its output, for 11 image reads and two extra checkouts.
- **The replay is a reconstruction.** The adopter's capture tool landed a week after the replayed unit,
  so the tool was added in a new parent commit and the writer's diff was replayed on top, unchanged.
  The config key was left out of the tree, so the baseline could not see it there. The prompt was
  rendered from Studio's current source; the agents ran on Opus through Claude Code with `/forge`'s
  launch flags, not through `/forge` itself.
- **The arms ran outside the OS sandbox.** `/forge` now runs a Claude editor inside Claude Code's
  sandbox. Run there, the same capture command fails: headless Chromium dies at launch. So in a real
  `/forge` run today the arm 2 editor could not have looked, and would have graded from tests as the
  baseline did. `forge-editor-sees-the-game.md` moves capture to the host for criteria marked with an
  observe marker, but it drops "before this unit" captures, which is what this criterion compares
  against. This file shows the editor uses a capture well when it can run one. It does not show that
  `/forge` can run one for an unmarked before/after criterion today.
- **Other context reached the agents.** With `project,local` setting sources, the owner's global
  instructions and the adopter's auto-memory still loaded. Neither mentions the capture tool, but a
  clean config directory would have been the stricter control.
- **One unit, one criterion, one run per arm, one model.** The capture page shows all the creatures
  side by side under fixed light; the live yard was never shown with creatures in it. Agreement on the
  images is one reader's, mine, not the owner's, and the adopter's own docs say a picture shows what
  is on screen, not whether it looks right.

## Verdict
One of **criterion met** / **criterion not met** / **inconclusive, and why**.

**Criterion not met** as written, on one replayed criterion on 2026-12-21. With the key set, the
editor captured, opened and cited the right images and graded as a person viewing them would. But
without the key it passed the criterion from tests instead of grading it `unverifiable`. On the
planted break it repaired the code and graded the repair `pass` instead of grading the break `fail`.
Inside `/forge`'s current sandbox the capture cannot run at all.
