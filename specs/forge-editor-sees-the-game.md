---
feature: The /forge editor sees the running game
slug: forge-editor-sees-the-game
ticket: https://github.com/eladrianovalle/TheStudio/issues/386
# status: draft → approved (a human approved it) → shipped (built AND verified)
status: approved
studio_run: studio/output/tech/run_tech_20261213_184517
# verification_due: the date the evidence is due (YYYY-MM-DD). Required once this spec is
# `approved`, and only if it carries a `## Verification` section — no section, no deadline.
verification_due: 2027-01-13
# Leave the two below EMPTY until this spec flips to `shipped`, and keep their notes on
# comment lines like these. An inline `# ...` after the colon is read as the VALUE, and
# `shipped_changed` has no vocabulary check to catch it — so a spec could otherwise
# satisfy the gate having edited nothing.
# shipped_impact: one of none | minor | major — how much it changed downstream
# shipped_changed: one line, in plain words, on what this actually changed
shipped_impact:
shipped_changed:
---

# The /forge Editor Sees the Running Game — Architecture Spec

## In Plain Language

`/forge` builds a unit with two agents. A writer builds it, and an editor checks it against the
spec's acceptance criteria one by one. For a game, many of those criteria are about what a player
sees and how play behaves. A game repository can already tell `/forge` how to look at its product,
through an observe command (`specs/forge-observe-command.md`), and the agents are told to run it.

In the busiest game install that does not work for the editor. Every unit that install built on the
portable forge host ended flagged, 34 of 34. Across 63 graded editor passes the editor graded 162
criteria pass, 21 fail and 192 unverifiable. 133 of the 192 cite the observe or browser command
failing inside the editor's sandbox, 130 of them on Codex. Studio has since let the sandbox open a
local server, but a probe on 2026-12-13 showed the deeper wall: no setting short of full access
gives a browser in the Codex sandbox a WebGL context, even a software one. The editor has no GPU,
and it never will inside that sandbox. The same probe on the host rendered WebGL every time.

So the host, which has the GPU, does the looking. For each criterion the spec marks, the host plays
the game from a fresh start using the repository's own capture command and records a short run:
frames over time, the console, and where the game ended up. The editor grades from those files and
must cite a frame. If the editor changes the code, the host records the run again on the changed
code and a fresh read-only look grades it, so a fix can earn its pass. The host's own test run
becomes the one that counts, so a test the sandbox cannot start stops overturning a pass. Studio
keeps one small record per capture, so a later session can tell whether it worked, whether the
criterion passed, and what it cost.

## Architecture at a Glance

```mermaid
flowchart TD
    Spec["spec criterion ending in<br/>(observe: `scenario args`)"] --> Plan["forge.py resolve_unit<br/>acceptance_captures in the plan"]
    Plan --> Host["forge_host.mjs"]
    Host --> W["writer"]
    W --> G1["host gate + commit<br/>writer_sha · host result stands"]
    G1 --> C1["host capture per marked criterion<br/>at writer_sha, outside any sandbox"]
    C1 -->|frames, console, end state, gate runs| E["editor turn<br/>edits, grades, cites frames"]
    E --> G2["host gate on the edits<br/>host result stands"]
    G2 -->|delivered SHA = writer_sha| X["exit gate<br/>citation rule inside it"]
    G2 -->|delivered SHA changed| C2["host capture at the delivered SHA"]
    C2 --> A["one read-only assessment<br/>marked grades + final verdict"]
    A --> X
    C1 --> R[("attempt record captures[]<br/>+ copy beside the evidence")]
    C2 --> R
    X --> R
```

The spec names what to capture per criterion. The launcher carries that into the plan. The host
runs the writer and its gate as today, then records one run per marked criterion and hands the
editor the files and the gate's per-suite results. If the editor's edits are kept, the host records
again on the delivered code and one read-only assessment grades the marked criteria and gives the
final verdict. The exit gate accepts a pass on a marked criterion only when it cites a frame from
that criterion's capture at the delivered commit. Every capture leaves a record.

## How It Works (Technical)

### Components and changes

**`studio/spec_rules.py` and `studio/forge.py`.** A criterion names its capture with a trailing
marker, ``(observe: `<arguments>`)``, for example
``- [ ] The title screen shows the logo above a Start button (observe: `title --seconds 3`)``. The
marker is parsed once, in the shared spec resolver (`spec_rules.unit_criteria`), into an argument
vector with shell-style quoting, so `"forest clearing"` stays one argument. `forge.py`'s
`resolve_unit` (`studio/forge.py:77-84`), the portable launcher's own resolver, carries the result
into the plan as `acceptance_captures: [{criterion_index, argv}]`. The criterion text keeps its
marker, so the editor's verbatim criterion matching is untouched. An unparsable marker (unbalanced
quotes, empty arguments) refuses launch with a message naming the criterion. Studio does not
restrict the arguments' characters: they are passed literally, and the repository validates its
own scenarios. A marker with no `observe_command` configured does not refuse launch; its capture is
recorded as not configured.

**`studio/forge_host.mjs`, the host result.** Today both stages compute
`passed: verified.passed && reportedPass` (`studio/forge_host.mjs:672`), so a test the role's
sandbox cannot run vetoes the host's pass. That becomes the host's result alone, for the writer and
the editor. The role's own report is kept as `record.role_test = {command, exit_code, passed}`,
because `--test` can name a different in-loop command from the gate the host runs. The writer's
other entry conditions (stuck, MVI claim, static checks) are unchanged. The editor prompt's recovery
line (`studio/forge_host.mjs:104`) says a local runner failure is reported, not a reason to request
recovery; a load-bearing or product concern still is. The editor prompt lists the gate's runs at
`writer_sha` (suite, command, exit code). In a replay, where the writer stage returns early without
a gate (`studio/forge_host.mjs:647-657`), the host runs the gate once on the replayed revision to
supply them.

**`studio/forge_host.mjs`, capture.** A host function `capture(commit, tree)` runs once per entry in
`acceptance_captures`:

1. `validateChanges([])` first: the checkout is where the host expects and clean.
2. A new empty directory, `<git common dir>/studio-captures/<attempt uuid>/<tree>-<criterion index>/`.
   The attempt UUID (`state.attempt`, `studio/forge_host.mjs:372`) keeps two worktrees running the
   same unit, and retries, from touching each other's evidence. Nothing is cleaned recursively at
   launch. The common git dir survives a linked worktree's removal.
3. The configured command prefix runs through the shell as configured, followed by the marker's
   arguments each shell-quoted, with `cwd` the unit checkout and `STUDIO_CAPTURE_DIR` set to the
   directory. It runs in its own process group, and the group is killed whenever the capture
   ends: when the command exits, successfully or not, and at a fixed 15-minute timeout. A dev
   server the command started and left behind cannot keep the port for the next criterion.
4. `capture.json` is read and validated (contract below). Every path resolves, through symlinks, to
   a regular file inside the directory.
5. `validateChanges([])` again, also after a timeout or invalid output. Unexpected visible files
   stop the run with their names and the existing recovery message (`studio/forge_host.mjs:340`).
   The host does not guess who wrote them. Ignored files, such as an engine cache, are left alone.
6. The capture's record is appended to `state.captures` and saved.

When `delivered SHA ≠ writer_sha` (compared directly, since the host sets `committed` even with no
paths, `studio/forge_host.mjs:694-695`) and the unit has marked criteria, the host captures each marked
criterion again at the delivered SHA and starts **one read-only assessment** on the editor's runtime
and model, through the existing adapters' `readOnly` path (`studio/forge_claude.mjs:83`,
`studio/forge_codex.mjs:83`). It is nested under the editor's record, not a third role: no role
config, no handoff file, no status-filter exception. It receives the editor's usability objections,
its retained grades for unmarked criteria, the delivered SHA and the fresh evidence. It returns the
marked criteria's grades and one authoritative `mvi_verdict`. Today the exit gate requires the
editor's `mvi_verdict` (`studio/forge_loop.mjs:394`), so without this a repaired unit would still
ship flagged. A failed or malformed assessment keeps the host-tested commit, records the error, and
flags the affected criteria through an explicit path, not the outer catch
(`studio/forge_host.mjs:716`).

At the end the host writes a copy of `captures[]`, the final grades and the per-call usage of
every role call in the attempt (writer, editor and assessment, retries included) beside the
evidence, in `studio-captures/<attempt uuid>/record.json`, so the outcome and its cost survive a
removed worktree with the attempt record inside it.

**`studio/forge_loop.mjs`.**
- `editorPrompt(unit, writer, evidence)` gains a host-evidence block per marked criterion: outcome
  and reason, the commit, each frame as `elapsed_ms` and absolute path in order, the console-log
  path, the end state, and the rules: open every frame in order before grading; do not run the
  observe command for a marked criterion; a pass must name a frame path from the list; if the
  capture failed, decide fail or unverifiable as the approved observe spec says. If the editor
  keeps edits it leaves the marked criteria out of its verdicts and records any usability objection;
  the assessment grades them on the delivered code.
- **Older specs keep working.** Unmarked criteria keep today's observe lines, and `editorCommands`
  (`studio/forge_host.mjs:121-131`) keeps the observe entries, so a Claude editor can still run the
  command itself where its runtime can. A unit can mix both kinds.
- **The citation rule lives inside the fingerprinted gate.** `unconfirmedCriteria` and
  `passesExitGate` take the validated frames for this attempt, criterion and delivered commit. A
  pass on a marked criterion counts only when its evidence contains one of those frame paths as a
  whole token, not a substring of a longer name. Exactly one effective verdict per marked
  criterion; duplicates leave it unconfirmed, so a passing sibling cannot satisfy `graded.every`
  (`studio/forge_loop.mjs:388`). Because the gate's source is part of the request digest
  (`specs/blind-measurement.md:134`), changing the grading policy moves the digest on purpose.
- Rendering and dispatch get the same resolved evidence. Today `renderEditor`
  (`studio/forge_host.mjs:191`) and dispatch (`studio/forge_host.mjs:580`) each build the request,
  and measurement pre-renders before launch (`studio/editor_measure.py:665`). An evidence-bearing
  request is prepared once and the same evidence goes to both. A request with no evidence gets no
  host-evidence block and no other change from this unit; it differs from today only by Unit 1's
  gate runs and revised recovery line.
- The merged grades are what the host writes as the editor handoff (`studio/forge_host.mjs:698`),
  which measurement reads (`studio/editor_results.py:558`).

**Adapters: usage for writable roles.** Token usage is collected today only on the read-only path
(`studio/forge_codex.mjs:47`, `studio/forge_claude.mjs:135`), so the writer and editor cost nothing
on record. Both adapters record usage on every call, retries included, and record it as unknown
when the provider does not report it.

**`studio/commands/spec.md`.** The criteria rule (`studio/commands/spec.md:268-271`) gains the
marker: a player-visible criterion ends with it, takes its arguments from the repository's own
capture docs, and states what is visible in a fresh run rather than a comparison with an earlier
build.

**Docs.** `IMPLEMENTATION_LOOP_SPEC.md` (capture contract, assessment, host-result rule),
`CLAUDE_CODE_USAGE.md` (how a repository adopts the manifest), `ARCHITECTURE.md` (capture
directory, `captures[]`), `README.md`'s `/forge` row, `CHANGELOG.md`, and a dated note in
`specs/forge-observe-command.md` that marked criteria now use host captures.

### Contract: `capture.json`, written by the repository's command

When `STUDIO_CAPTURE_DIR` is set, the command starts the product fresh, plays the scenario its
arguments name, and writes:

```json
{
  "version": 1,
  "frames": [
    {"elapsed_ms": 0, "image": "frame-000.png"},
    {"elapsed_ms": 1500, "image": "frame-001.png"}
  ],
  "console_log": "console.log",
  "end_state": {"scene": "title", "errors": 0}
}
```

| Field | Rule |
|---|---|
| `version` | `1`. |
| `frames` | At least two, `elapsed_ms` non-negative integers, strictly increasing, from the fresh start, with a positive span. `image` is a path relative to the manifest, inside the directory, to a `.png`, `.jpg` or `.webp`. The repository chooses how many and when. |
| `console_log` | Relative path to a readable text file. Empty is valid; absent is not, so silence and a missing log can be told apart. |
| `end_state` | A JSON object the repository chooses. The prompt quotes it, cut at 2,000 characters. |

Exit 0 with a valid manifest is a complete recording. A non-zero exit with readable frames is a
partial recording: it is shown to the editor with stderr, can support a `fail` (frames up to a
crash), and cannot support a `pass`. Without `STUDIO_CAPTURE_DIR` the command behaves as it does
today, so a writer can still run it while iterating.

This amends one line of the approved observe spec, "No Studio-owned capture folder"
(`specs/forge-observe-command.md:170`). That line guarded against captures inside the tree being
committed. This folder is outside the tree, host-owned and empty at the start, which is what rules
out a stale manifest.

### Data model: one entry in `captures[]` of the attempt record

| Field | Meaning |
|---|---|
| `criterion_index` | Which criterion. The criterion texts are stored once per attempt, so a later spec edit cannot change what a record meant. |
| `commit` | The SHA captured. `writer_sha` or the delivered SHA tells which tree. |
| `outcome`, `reason` | `complete`, `partial` or `failed`; the reason distinguishes not configured, timed out, process failure, no manifest and invalid manifest, with the validation message or the last 2,000 characters of stderr. |
| `exit_code`, `duration_ms` | Exit code when there was one; wall time of the capture. |
| `frame_count`, `span_ms` | What was recorded. |
| `evidence_dir` | The capture directory. |
| `verdict`, `citation` | The final grade of this criterion on the delivered commit's capture, and the frame path its evidence cited, or why none counted. |

With the per-call usage the adapters now record, copied into `record.json`, a later session can
answer the owner's three questions from plain JSON: `outcome` for whether it worked, `verdict` for
whether the criterion passed, and `duration_ms` and usage against the off arm for whether it was
worth it. No reporting command is built.

### Dependencies

- A repository observe command that honours `STUDIO_CAPTURE_DIR` and writes the manifest. For the
  first adopter that is a change to its existing browser capture tool, in its own repository.
- A host with the display or GPU the game needs. The host gate already runs the game's tests there.
- `replay-editor` (`studio/forge_host.mjs:765`) and the measurement case shaping in
  `studio/editor_measure.py`, for the verification.

## Key Decisions

- **The host captures; the sandbox stays as it is.** Probe, 2026-12-13, codex-cli 0.172.0 on macOS:
  with today's config the Codex sandbox opens a local server, but Chromium either dies at launch or
  starts single-process with no WebGL1 or WebGL2, across default, no-Chromium-sandbox, SwiftShader,
  `swiftshader-webgl`, in-process GPU, Metal and full Chromium. On the host every variant drew. Only
  `danger-full-access` is left, and `studio/tests/test_editor_rendering.py:31` and
  `studio/tests/host_replay.test.mjs:434` forbid it. Running the editor on Claude was rejected
  because forge requires opposite runtimes, so Codex would write and hit the same wall.
- **The spec names what to capture.** Letting the writer choose means the graded party picks its
  own evidence; letting the editor request captures is a second protocol.
- **Studio owns a small common part; the repository owns the game.** The owner asked for "some
  common metrics that are recorded by studio/motora" while "the details belong to each repo". Studio
  owns the manifest shape, its validation and the per-capture record. The repository owns starting,
  driving and sampling its game.
- **Frames over time, not video.** Both editor runtimes read images today; neither has shown video
  input. At least two frames with a positive span, because a single still is what the outside
  evidence says does not help: in GameDevBench (arXiv 2602.11103, Table 2, pass@1 over 132 Godot
  tasks, no spread reported) runtime video lifted agents 7.6 to 14.4 points while screenshots alone
  moved them −0.8 to +3.8.
- **Edits get validated.** The owner: "there needs to be a way to validate the edits". One
  conditional read-only assessment on the delivered code, not a third role, and only when the code
  changed and a marked criterion exists. No-edit runs cost one editor call, as today.
- **The host's test result counts, for both roles.** The owner chose it for the editor; the writer
  shares the line and the same wall, and both reviewers agreed to extend it.
- **The citation rule is part of the fingerprinted exit gate**, so a policy change cannot reuse an
  old measurement's digest.
- **Older specs keep both paths.** Unmarked criteria behave as today, so nothing breaks on upgrade.
- **No "before this unit" capture.** A criterion states what is visible in a fresh run. A repository
  that keeps a reference image can take it as an argument and report the difference in `end_state`.
  The approved observe spec keeps its own before/after verification unchanged.

## Non-Goals / Cut Scope

- Video, encoders, image diffing, reference images, thresholds, frame thinning.
- Any sandbox change, and running the editor outside a sandbox.
- A third configurable role, a grader handoff file, or duplicate grading of marked criteria.
- A character allow-list on arguments, and a public capture-timeout setting until a measured cold
  run shows the fixed timeout is wrong.
- Host captures for the writer, and captures of the base commit.
- A metrics or reporting command, and byte counts in the record.
- Pruning old capture directories.
- Making a sandboxed writer see a WebGL game: a repository with a GPU game should put the writer on
  the runtime that can.

## Risks & Open Questions

- **The final review rejected the design before these fixes.** Its findings, all checked against
  the code, are folded in above: the launcher's own resolver, the stale overall verdict after a
  repair, the citation rule outside the digest, unit-wide cleanup across worktrees, missing
  writable-role usage, a single frame counting as a recording, and the split build units. No
  reviewer has read this revised text yet; the pull request review is that read.
- **Image cost.** Frames times marked criteria, twice when edits are kept. The contract has no cap.
  The per-call usage and `frame_count` are recorded so the first adopter's runs can show whether a
  delivery limit is needed and where.
- **Capture time.** Captures run one at a time, each from a fresh start. The approved observe spec
  records cold engine imports over ten minutes (`specs/forge-observe-command.md:195`). The fixed
  15-minute timeout needs the adopter's cold and warm measurements.
- **A path can be cited without being opened.** The citation rule proves which evidence was
  available, not that it was looked at. The planted-break arm measures that.
- **Fresh start is the repository's promise.** The manifest cannot prove it. The verification's
  precondition checks it.
- **Captures accumulate** in the common git dir with no pruning.
- **Both runtimes opening frames by absolute path outside the checkout** is asserted for Claude's
  Read in the observe spec and unshown for a Codex thread under the host. Unit 2 proves it on both.

## Verification

Tests show the host captures, validates, records and gates. They cannot show that an editor in a
real unit graded from what the game did, so this feature carries a criterion agreed before the
build.

- **Pass criterion.** This feature works if and only if, in the busiest game install, on a cohort
  of past portable-host units fixed before any run (every unit whose record holds at least one
  criterion about what is on screen or how play behaves graded `unverifiable`, and that replays
  cleanly; at least five units, or the result is *insufficient evidence*), replaying the editor
  with the writer's commit held fixed: (1) with the feature on, at least half of the cohort's
  criteria that the off arm leaves `unverifiable` are graded `pass` or `fail` with evidence citing a
  frame captured at the delivered commit; (2) a person shown the same frames, console and end state,
  before seeing the agent's grade, agrees with at least nine of every ten of those grades; and (3) on
  three units, a clean copy of the writer commit with one deliberate, visible break to a marked
  criterion's subject is either graded `fail` or repaired by the editor with the delivered commit's
  capture graded `pass`.
- **Baseline.** The off arm runs today's Studio with no markers, on the same commits and clean
  checkouts. It is taken on today's code so the 2026-12-11 loopback fix is not credited to this
  feature. Measured starting point on 2026-12-13, for motivation only: 34 of 34 portable-host units
  flagged; 162 pass, 21 fail, 192 unverifiable across 63 graded editor passes; 133 of the 192 cite
  the sandbox, on a Studio copy from 2026-12-04.
- **Method.** Inventory replayable handoff and commit pairs before fixing the cohort. Both arms use
  identical checkouts, pins, game dependencies and capture tool. Markers go into the resolved replay
  input, never the checked-out spec, which would dirty the tree. The host gate runs once on each
  replay revision and both arms get its results. Planted breaks use an amended writer commit with a
  matching handoff and parent (`studio/editor_measure.py:398`, `:515`).
- **Precondition.** The adopter's command writes the manifest, and capturing after leaving the game
  in an advanced state still shows the documented initial state.
- **Also reported, not gating.** Paired counts per criterion, disagreements, capture outcomes,
  median `duration_ms`, and usage in tokens per unit, off against on. The first ten live units after
  shipping are reported as a follow-up.
- **Where the evidence goes.** `specs/forge-editor-sees-the-game-eval-results.md`. This repository
  is public: per-criterion rows, unit ids, commits and criterion text stay in the adopter's own
  repository; the results file publishes aggregates.
- **Stop condition.** While that file still says `FILL_ME`, nobody may call this feature working and
  this spec stays `status: approved`.

## Build Plan

### 1. `host_gate_result_stands` — a test the sandbox cannot run no longer overturns the host's pass

What gets built: the host-result change at `studio/forge_host.mjs:672` for both roles, `role_test`
on each role record, the gate's per-suite runs in the editor prompt (run once on the replayed
revision in a replay), the revised recovery line, per-call usage on writable roles in both adapters,
and the docs for it. Usable alone: it closes issue #386's class for units with no visual criteria.

**Acceptance criteria:**
- [ ] When a role that is otherwise eligible and has not requested recovery reports failing tests, and the host gate passes on its exact changes, the host commits them and the handoff's `tests.passed` is true.
- [ ] When the host gate fails, the outcome is what it is today whatever the role reported: the editor's edits are recovered and the writer does not pass the entry gate.
- [ ] Each role record holds the role's own reported command, exit code and result beside `host_test`.
- [ ] The editor prompt lists each gate run at `writer_sha` with suite, command and exit code, in a normal run and in `replay-editor`, and says a local runner failure is reported rather than a reason to request recovery.
- [ ] The writer and editor records carry token usage on both runtimes, retries included, or mark it unknown.

### 2. `editor_sees_recorded_run` — the editor grades a visual criterion from a run the host recorded, and a fix it makes can earn its pass

What gets built: the marker parse in the shared resolver and `forge.py`, host capture and manifest
validation, `captures[]` and its copy beside the evidence, the host-evidence editor prompt with
older specs unchanged, the conditional read-only assessment with the final verdict, the citation
rule inside the fingerprinted gate, shared evidence for rendering and dispatch, the `/spec` criteria
rule, the docs, and a probe of both runtimes reading frames by path from a linked worktree.

**Acceptance criteria:**
- [ ] `motora forge --spec … --unit … --plan` shows each marked criterion's argument vector, keeps a quoted multi-word argument whole, and an unparsable marker refuses before any role starts.
- [ ] With a fake observe command, an unchanged passing game ships unflagged with each marked pass citing a frame at `writer_sha`, and a broken game the editor leaves broken ships flagged.
- [ ] A game the editor fixes is captured again at the delivered commit and graded by one read-only assessment whose grades and final verdict decide the exit gate, so it ships unflagged; a usability objection from the editor still flags it; a run with no edits makes one editor call and no assessment.
- [ ] A failed, timed-out, manifest-less or invalid capture (fewer than two frames, a non-increasing time, a missing console log, a path leaving the directory) records its outcome and reason, leaves no child process, and its criterion cannot pass; a complete capture whose command exits 0 leaving a server child behind leaves no child process and the next criterion's capture can bind the same port; a capture that leaves a visible file in the checkout stops the run naming it.
- [ ] Two linked worktrees running the same unit keep separate evidence, `record.json` holds the usage of every writer, editor and assessment call including retries, and an uncited pass, a pass citing a writer frame after kept edits, or a duplicate verdict on a marked criterion leaves the unit flagged, with the exit gate's digest different from today's.
- [ ] On each editor runtime, from a linked worktree with the editor's real permissions, a role given two frames by absolute path reports what changed between them in order and a value present only in the console log.
- [ ] The editor measurement's reference request carries a marked criterion with a complete capture, so rewording the host-evidence prompt moves both providers' prompt fingerprints.

**Out of scope:** the adopter's manifest-writing command, which lands in its own repository.
