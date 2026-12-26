# Implementation Writer/Editor Loop Spec

> **Status:** `/motora:forge` runs through the portable host in `studio/forge_host.mjs`.
> The cadence lab continues to measure when an editor pass earns its cost.

> Refined once via a Product + Engineering role pass (see "Refinement log").

## Why

Studio already runs an advocate/contrarian debate at the **planning** level: the advocate piles
on, and the contrarian-as-editor carves the proposal down to its essence (`CONTRARIAN_MANDATE`,
`studio/scopes.py:32`). That writer→editor dynamic is the thing that produces tight output.

Implementation has no equivalent. Code is written in one pass by one agent, and whatever sprawl,
duplication, or dead scaffolding accumulates ships as-is. This spec brings the same cadence to
implementation: **one agent builds a complete unit of work; a second agent reviews it and
*applies* edits (cut, collapse, rename, restructure), then the unit is delivered.**

The goal is not more review for its own sake. It is a structurally-guaranteed second pass by a
fresh agent whose entire mandate is to remove what doesn't earn its keep, run at a cadence coarse
enough that the pass is worth its cost, and held to a measurable bar that decides whether the
pass stays on at all (see "Success / kill metric").

## Design principles

These were settled deliberately; each rejects a plausible alternative.

- **Pipeline, not debate.** In planning, advocate and contrarian genuinely disagree and an
  integrator resolves the tension; disagreement *is* the value. In code, two agents arguing
  about an implementation thrashes. So the editor **applies its edits directly** and does not
  hand the work back to the writer. There is no ping-pong, and there is **no re-run loop**: the
  writer runs once, the editor runs once, the unit is delivered. The only branch is a one-shot
  **revert** when an edit can't hold (see escalation).

- **Coarse cadence: fire at a checkpoint, not per edit.** The editor must re-read the unit plus
  a *bounded* slice of surrounding code (see read-scope) to edit safely. That re-read is the
  dominant cost of the loop, so it must buy enough to be worth it. The checkpoint is **one
  complete MVI unit AND tests green**, not "every N edits," not "every file."

- **Shared loop, host-owned execution.** The loop defines the prompts, handoff schemas and gates.
  The portable host supplies the agents and manages the worktree. Tests can exercise the same
  sequence with recorded handoffs.

- **In-memory handoff, anchored to a commit.** The writer→editor baton is an in-memory metadata
  object the orchestrator passes between stages (the natural shape in every agent runtime). It
  carries a `base_sha` (HEAD before the writer changed anything) and a `writer_sha` (the commit of
  the writer's passing state), which make the diff range, the unit boundary, and the revert
  restore-point all deterministic.

- **Editor diffs `base_sha..writer_sha`, then reads from disk.** The handoff carries metadata only.
  The editor computes `git diff <base_sha>..<writer_sha>` for an unambiguous picture of what the writer
  changed (no conflation with pre-existing uncommitted work, no bleed between sequential units in
  one tree, and every commit the writer made rather than only its last), then reads the touched
  files directly. A missing `base_sha` or one equal to `writer_sha` falls back to the parent of
  the writer's commit. Starting the range at `writer_sha` would produce an empty diff when
  `HEAD` is still on that commit.

## The portable core (provider-neutral data)

Everything in this section is runtime-agnostic. It is the asset; the executor is throwaway.

### 1. The handoff object

The object the writer stage returns and the editor stage consumes. Serializable by construction
(plain fields, no closures or methods), so the same object doubles as the per-unit record
persisted to the run directory.

```jsonc
{
  "unit_id": "unit_01",
  "title": "Users can create and view a profile (hardcoded storage)",
  "base_sha": "9f8e7d6",            // HEAD before the writer changed anything — where the editor's diff starts
  "writer_sha": "a1b2c3d",          // commit of the writer's passing state — diff end + revert point
  "files_touched": ["src/profile.py", "tests/test_profile.py"],
  "tests": {
    "command": "pytest tests/test_profile.py -q",   // unit-scoped, fast — run at the gate
    "passed": true,
    "exit_code": 0
  },
  "mvi_claimed": true,              // writer's DECLARATION that the unit is a complete thought — the handoff trigger
  "mutation_check": { "performed": true, "mutations_introduced": 2, "caught": true },  // REQUIRED; attested; counts PRODUCTION-code changes, never broken assertions
  // when it did not run, say why: { "performed": false, "reason": "not_configured" } — the check is disabled by
  // config, even if the writer escalated; "nothing_to_mutate" — no production code to change; "not_reached" — the writer stopped first
  "load_bearing": ["the retry in save_profile guards a real race; do not cut"],
  "stuck": "…",       // present ONLY when the writer stopped deliberately: the blocker, quoted. Absent normally
  "stage": "writer"   // "writer" | "editor"
}
```

The **editor** returns the same shape with `stage: "editor"`, its own `writer_sha` no-op (it
diffs against the writer's), updated `tests` (re-run after its edits), an `edits` summary of what
was cut / merged / renamed (and what, if anything, was lost), and `mvi_verdict`: its
**authoritative** judgment of whether the unit is a usable interaction, which can overturn the
writer's `mvi_claimed`. It also carries `unresolved_concerns`: valid critiques it could not act on
this pass (see "Reviewer Concerns" below), empty when there are none. It does **not** carry a
separate `behavior_preserved` flag: "tests stay green" plus the `load_bearing` escalation already
encode that invariant, so a third self-attested boolean was cut as redundant.

When the unit carries **acceptance criteria** — checkable statements of what "done" means, copied
verbatim from the approved spec into the unit's `acceptance_criteria` — the editor grades each one
and returns `criteria_verdicts`, one entry per criterion:

```jsonc
"criteria_verdicts": [
  {
    "criterion": "A deleted profile returns 404",           // verbatim from the spec's Build Plan
    "verdict": "pass",                                       // "pass" | "fail" | "unverifiable"
    "evidence": "test_deleted_profile_404s passes (profile.py:88)"  // what was actually checked
  }
]
```

`unverifiable` exists so the editor never has to invent a grade: it reads a diff and runs the
unit's tests, with no browser and no Play mode, and some criteria simply can't be checked from
there. A repo that sets `[gate] observe_command` (below) gives it one way to look: the editor may
then grade a player-visible criterion `pass` from a capture, naming the image's absolute path in
the evidence. A capture the unit broke is `fail`; a command that could not run for reasons outside
the unit is `unverifiable`. On the portable host, a criterion that ends in an observe marker is
graded from a run the host recorded instead ("Host captures for marked criteria", below). Anything short of `pass` means the unit ships **flagged** — nothing reverts, and there is no
retry. A run with no criteria (no spec pointer) returns the field empty and the editor judges
against the unit's `title`, exactly as it always did.

`load_bearing` is the writer's signal: these choices look cuttable but aren't. The editor must
not remove a `load_bearing` item without escalating (below).

`stuck` is the writer's escalation channel, and it is present only when the writer stopped on
purpose: the specific blocker, quoting the file, test, or interface it is about. Without it a
genuinely blocked writer had two ways out and both were bad — invent a `writer_sha` and pretend it
finished, or return no valid handoff at all, which aborts the run with `writer_failed` and explains
nothing. After a second validated escalation the host commits the writer’s partial work as
`writer(stuck): <unit_id>` (with `--allow-empty`, because "read and read, changed nothing" is the
likeliest blocker and leaves a clean tree), reports that SHA, reports `tests` honestly, and sets
`mvi_claimed: false`. So no field leaves `required`, the dead end is a commit someone can read, and
`git log --grep='^writer(stuck):'` is the escalation tally.

### 2. The gate: "MVI unit complete AND tests green"

The gate is the checkpoint, and it has **two distinct moments**, not one rule applied twice:

- **Entry gate (after the writer): purely mechanical.** Admits the unit to the editor when the
  writer has *declared done* (`mvi_claimed`) **and** the machine checks pass (tests green + the
  repo's static check).
  The writer's declaration is only a trigger: the writer is the one agent that knows when it has
  finished a complete thought, so it must be the one to say "hand it off." It is *not* a trusted
  MVI verdict.
- **Exit gate (after the editor): adds the authoritative judgment.** The edit must hold (tests
  still green) **and** the editor renders its `mvi_verdict`. The editor (the fresh, skeptical
  second agent) can overturn the writer's claim. If it judges the unit *not* a usable interaction,
  that is a surfaced finding (deliver flagged / escalate), never a silent pass. When the unit
  carries acceptance criteria, the gate also checks the grades **itself** rather than trusting
  `mvi_verdict` to reflect them: every criterion has to be matched, by its own text, to a passing
  grade that carries evidence.

So the writer never has to "define MVI" to hand off; it only has to declare it believes it's done.
The editor owns the verdict the gate actually trusts. Be honest about what is *machine-enforced*
versus *agent-attested*: conflating the two would manufacture exactly the false confidence the
"Tests green" criterion warns against.

The two things the writer says about itself are not the same kind of claim, and the entry gate treats
them differently on purpose. `mvi_claimed` is a claim about the work's **quality**, which only the
fresh editor can judge — so it can *request* the editor pass but never grant it. `stuck` is a claim
about the writer's **own state**, where no other agent has better access, so there is no second
opinion to defer to. It still extends no trust: an escalation opens no gate. It fails the entry gate
through the existing mechanics (`mvi_claimed: false`, red tests) and takes the existing
deliver-flagged path, adding no branch. A writer's declaration can never open a gate, only explain
why the gate stayed shut. The corollary is that `stuck` is deliberately *not* in the gate expression:
a green, claimed unit that also files an advisory `stuck` note still gets its editor pass, matching
the existing rule that a self-reported problem is not a delivery blocker.

**Machine-enforced (deterministic; the orchestrator branches on these):**

| Component | Criterion | Source |
| --- | --- | --- |
| Tests green | The configured tests exit 0. Portable Forge records the host gate result in `handoff.tests`. | `TEST_DRIVEN_GUIDE.md` |
| Static checks | Every command in the repo's configured `static_checks` runs clean, and `static_ok` is the AND across them — `ruff check {paths}` in a Python repo, `npm run lint` in a Node one that declares a lint script, `[]` skips the check entirely. `/motora:forge` replaces `{paths}` with the paths the unit is scoped to; a command without the token runs as written. A repo that declares a pack also runs `check-packs`, which the loader adds (see §4). (mypy is **out** of the gate: `mypy . --strict` blocks virtually any real repo; opt-in only.) | `impl_loop.py`, `forge.md` |
| Full suite at delivery | The complete test suite runs once before the unit is delivered, not on every gate check (keeps the inner loop fast). | n/a |

**Agent-attested (recorded signals, not enforcement; judged by the *editor*, the fresh agent,
not the writer about its own work):**

| Component | Criterion | Source |
| --- | --- | --- |
| MVI complete | Editor's exit-gate `mvi_verdict`: *"If we stopped here, could someone use what we've built?"* — judged against the unit's `title`, or, when the unit carries acceptance criteria, `true` only if the unit is usable as a complete interaction **and** every criterion passes. Overturns the writer's `mvi_claimed`. | `MVI_METHODOLOGY.md` |
| Mutation verified | Run the configured `mutation_command` (mutmut in this repo; scope in `setup.cfg`) on the touched code; survivors → strengthen tests and redo. Falls back to hand-mutating 2-3 places in the production code if mutmut is absent — never the assertions, which fail by construction and prove nothing. | `AI_TDD_METHODOLOGY.md` |
| No anti-patterns | No self-mocking tests, hallucinated assertions, green-checkmark traps. | `AI_TDD_METHODOLOGY.md` |
| Test output pristine | Green is not enough: a suite passing while it emits new warnings, deprecation notices or stray output is a finding. The editor fixes it in the pass or records it as a Reviewer Concern. | `AI_TDD_METHODOLOGY.md` |

What's genuinely reused from `CodeValidator`: its subprocess runner and `ruff`/`pytest`
invocation. The gate still needs **net-new glue** to aggregate `List[CheckResult]` → bool, run the
unit-scoped `tests.command`, and capture the attested signals. The mutation check now runs a
real tool (`mutation_command`) and reports its result, but it still sits in the attested half:
the writer runs it and reports, and no deterministic exit-gate blocks on survivors yet, so
calling it "non-negotiable" would still overstate it. A missing `static_ok` leaves the entry gate
open. If static checks are configured and the gate passes, the transcript reports the missing
result as unknown. A skipped mutation check with no reason also gets a transcript message.

#### Code comments

Forge checks each role's changes against its starting Git tree. A new or edited
comment in source or tests blocks delivery and identifies the file and line.
An existing inline comment can stay when the code beside it changes. Python
standalone explanatory strings count as comments. Interpreter shebangs, string
literals, project documentation, binary assets, and Unity metadata and serialized
assets are allowed.

The portable host checks the proposed tree before committing it. A blocked role's
edits stay in the worktree and the last verified commit stays on the branch.

Studio handles Python, TOML, and Git ignore files directly. JavaScript, TypeScript,
JSX, TSX, C, C++, C#, Rust, Go, Java, Kotlin, Bash, Ruby, Lua, CSS, HTML, YAML,
and JSON use the ast-grep CLI, version 0.51.3. Install it with
`npm install -g @ast-grep/cli@0.51.3`. An unknown source type, missing parser,
or parse failure blocks the run.

### 3. The mandates (prompts as data)

Authored the same way personas and roles already are: shipped defaults that a project-local file
shallow-merges over (mirrors `persona_overrides.py` and `role_overrides.py`).

- **Editor mandate** = the debate contrarian's mandate, pointed at code: default to deletion, name
  the specific cut (not "this is complex"), collapse rather than accumulate, guard the essence. The
  loop script prints it into the editor's prompt in full (`editorMandate()` in
  `forge_loop.mjs`), so the editor reads no file to find it. Those are the lines of
  `CONTRARIAN_MANDATE` that come before its FINDING-block format, which the editor has nowhere to
  put, and a test fails if the two copies differ by one character. `forge.editor_model` reads the
  selected provider's pin from `[editor]` in `implementation_loop.toml` unless `--editor-model`
  overrides it. The writer uses its runtime's default unless `--writer-model` is supplied.
  **Behavior preservation** lets the editor restructure and delete freely *as long as tests stay
  green*. The editor may not touch a
  `load_bearing` item without escalating. The editor also renders the authoritative `mvi_verdict`
  at the exit gate, which can overturn the writer's claim. When the unit carries acceptance
  criteria, it grades each one first — `pass`, `fail`, or `unverifiable`, with the evidence it
  actually checked — and is told to ignore what the handoff, the commit message, and the comments
  *say* the unit does: only the criteria and the running code count.

- **Writer mandate** = build exactly one complete MVI unit: a usable interaction, not a partial
  component (`MVI_METHODOLOGY.md`). No speculative scope. When it believes the unit is a complete
  thought, **declare done** (`mvi_claimed`). That declaration is the handoff trigger, not a
  verdict. Commit the passing state (this is `writer_sha`). Declare `load_bearing` choices so the
  editor knows what looks cuttable but isn't.

- **Escalation + revert (the only branch):** if the editor wants to cut a `load_bearing` item, or
  an edit can't keep tests green, it does **not** silently override. Revert is mechanical: the
  writer committed its passing state (`writer_sha`), so the orchestrator restores it with
  `git reset --hard <writer_sha>` (or `git checkout <writer_sha> -- <files_touched>`) and records
  the disagreement in `edits`. Without that commit there is nothing to revert to: the snapshot
  is what makes "keep the writer's version" executable at all. The editor graded the criteria on
  the tree that was thrown away, so after a revert none of its grades count and a unit with
  criteria ships flagged.

- **Reviewer Concerns (persist the disagreement, don't loop on it):** the pipeline is one-way by
  design — it never hands work back for another round, which is what keeps it from thrashing. The
  cost of that is a real critique the editor *can't* act on this pass (it would break green, hit a
  `load_bearing` item, or falls outside the unit) would simply vanish on revert. So the editor
  records each such critique in `unresolved_concerns` — the concern (quoting what it's about), why
  it couldn't be resolved (`breaks_green` | `load_bearing` | `out_of_unit_scope`), and the smallest
  follow-up that would — and the final check commits them in the `notes` of the unit's delivery record
  (`.studio/deliveries/<unit_id>/<attempt>.json`, described under the check below). They were an
  untracked `reviewer-concerns/<unit_id>.md` before that, which left the tree dirty, so the next launch
  on the branch was refused until someone moved the file, and which a removed worktree could still
  take with it. This is the
  same move gstack's plan-review loop makes when a writer/editor pair deadlocks: stop looping,
  persist the unresolved issue into the artifact so a human (or the next unit) sees it. It keeps the
  loop one-way without throwing away the second agent's most valuable output.

  One consequence of being untracked rather than gitignored: in a shared checkout (no `work_dir`),
  a later unit's writer runs `git add -A`, so a concerns file left behind by an earlier unit gets
  swept into that unit's commit. Nothing is lost — the file survives, which is the goal — but it
  lands *committed*, where the editor's own `git commit -am` deliberately leaves it uncommitted so
  it stays surfaced rather than buried. Deal with a concerns file before starting the next unit in
  the same tree. A per-unit worktree does not have this problem: each unit gets its own tree.

### 4. Config: `implementation_loop.toml`

Follows the `scopes.toml` + `ScopeConfig` pattern: same `[table]` shape, same
`tomllib` loader, same resolution chain (CLI flag → `.studio/` override → shipped default).
`LoopConfig` + `load_loop_config()` live in `studio/impl_loop.py`, co-located like
`ScopeConfig`/`load_scopes_config()` in `scopes.py`.

Below is **everything a repo may set**, not what ships. Studio ships `[loop]` and `[editor]`
only. **The `[gate]` commands come from the repo's own `.studio/implementation_loop.toml` and from
nowhere else**: a key that file leaves out is empty, not a guess, and nothing is detected at load.
A repo with no file, or with a blank `test_command`, is refused at load — and the refusal names the
file it read and says whether the key was blank or the file was missing.

`/motora:studio-setup` is what leaves that file behind, on every path: pre-filled where it recognises the
project (`impl_loop.STACK_MARKERS` → `resolve_profile` — a Python repo gets `pytest -q` plus
`ruff`, a Node repo with a `test` script gets `npm test`), and blank with instructions where it
does not.
The mutation gate is the one part it does not assume: `mutmut run` is written either way, but
`require_mutation_check` is on only for a repo that sets mutmut's `paths_to_mutate`, because
without it `mutmut run` guesses at a `src/` directory the repo may not have. Everywhere else the
gate is off, and the file says what to add to turn it on. It never modifies a file that is
already there. Detection is that one opening guess and nothing more; a wrong guess costs one
edit instead of a silently mis-gated build.

A project file is read **instead of** the shipped one, never merged with it — so copy over any
`[loop]`/`[editor]` value you want to keep. Those two tables match the dataclass defaults exactly,
which is the only reason that shadowing is harmless; `test_impl_loop.py` holds them to it.

```toml
[loop]
refusals = "allow"
deliver_on_gate_fail = true   # if the writer can't reach green, deliver flagged (uncommitted) rather than spin

[gate]                             # this file only; a key left out is empty, never a default
test_command = "pytest -q"       # what runs the unit-scoped tests here (a Node repo: "npm test")
static_checks = ["ruff check {paths}"]  # the lint commands to run; {paths} = the unit's paths, [] skips
require_mutation_check = true    # writer runs the mutation check on the touched code and reports it
mutation_command = "mutmut run"  # the tool that check runs (scope/runner in setup.cfg)
observe_command = ""             # optional: the repo's command that captures the running product; "" is off

[editor]
mandate = "contrarian"        # reuse CONTRARIAN_MANDATE; "off" disables the editor pass
read_scope = "touched+importers"  # bound the editor's reads: diff + files_touched + direct importers
output_budget = 400           # word cap on the editor's rationale (matches scope output budgets)
claude_model = "opus"
codex_model = "gpt-6.2-sol"
```

**Declaring a pack adds a static check.** `/motora:forge` reads the knobs through `impl_loop.load_knobs()`,
both from `python studio/impl_loop.py` and in the portable `forge.py`. When the config file has a
`[packs.<name>.<department>]` table, `load_knobs` appends one command to `static_checks`:
`"<python>" "<studio>/run_phase.py" check-packs --config "<the config file>"`, each path
double-quoted and refused if it holds a character that cannot be quoted safely. The file's own
`static_checks` is passed through as written, so deleting a line cannot turn the pack check off. A
`[packs]` table naming a pack Studio does not ship, a route the pack does not offer, or no
`asset_command` raises `LoopConfigError`, and `impl_loop.py` exits 1 naming the file and the shipped
packs before any agent starts. `[packs]` never becomes a `LoopConfig` field. What the check judges,
and who decides its verdict on each host, is in `packs/game/ASSET_PIPELINE.md` and
`specs/pack-mechanism.md`.

**The observe command contract.** `observe_command` is optional: empty or absent means off, and an
empty value never makes `/motora:forge` refuse. Studio stores the string and places it in both prompts; it
never runs the command or parses its output, and the repo owns everything else:

- **Arguments.** The agent appends free-form arguments chosen from the repo's own docs (which scene
  or saved state to load, what to capture). Studio defines no argument syntax.
- **Which code it observes.** The checkout in its working directory, so under `--work-dir` it sees
  the tree under build. It must never hard-code a project path.
- **Output.** Text on stdout. A line that is an absolute path to a file is evidence the agent opens
  with Read; every other line is a readout, such as a frame time.
- **Where captures go.** Outside the checkout only. The writer commits with `add -A`, and a capture
  inside a worktree dies with it.
- **Exit code.** 0 means it observed; non-zero means it did not, and stderr says why.
- **No backticks.** The string is placed in the prompts verbatim between backticks, so a backtick
  in it (a shell substitution, say) breaks their formatting. Put such logic in a script and name that.

Both agents are told that nothing the command writes may be committed: they note `git status
--porcelain` before running it, restore what it modified, remove what it created, leave ignored
files alone, and keep only a file it generated for one of the unit's own new files (such as a
`.meta`). A "before this unit" comparison is captured at `<writer_sha>^` by the repo's documented
method or in a separate worktree, never by moving the unit's checkout.

**Host captures for marked criteria (portable host).** A role's sandbox often cannot draw the
product: a browser in the Codex sandbox gets no WebGL context. So for a criterion the spec marks,
the host looks, and the editor grades from what the host recorded
(`specs/forge-editor-sees-the-game.md`).

- **The marker.** A criterion names its capture by ending in ``(observe: `<arguments>`)``, for
  example ``- [ ] The title screen shows the logo above a Start button (observe: `title --seconds 3`)``.
  `spec_rules.unit_criteria` parses the arguments as shell words, so `"forest clearing"` stays one
  argument, and `forge.py` carries them into the plan as
  `acceptance_captures: [{criterion_index, argv}]`, where `criterion_index` counts from 1 as the
  prompts number the criteria. The criterion keeps its marker in its text. A full stop may follow
  the marker; one in the middle of a sentence is plain text. A marker that does not parse (unbalanced
  quotes, no arguments, arguments outside one pair of backticks, no closing parenthesis) refuses the
  launch with `bad-observe-marker`, naming the criterion. Studio does not restrict the arguments: the
  repository's command validates its own scenarios.
- **When it runs.** After the writer's commit passes the entry gate, once per marked criterion at
  `writer_sha`. If the host keeps an editor edit, once more per marked criterion at the delivered
  commit. Never for the writer, and never on the base commit.
- **How it runs.** The host checks that the checkout is clean, makes a new empty directory
  `<git common dir>/studio-captures/<attempt id>/<writer|delivered>-<criterion_index>/`, and runs
  `observe_command` through the shell followed by the marker's arguments, each shell-quoted, in the
  unit checkout with `STUDIO_CAPTURE_DIR` set to that directory. The command gets its own process
  group, and the host kills the group when the command exits, whatever its exit code, and after 15
  minutes, so a dev server it left running cannot hold a port for the next criterion. Interrupting
  the host kills the group too. A process the command moved to a group of its own is the command's to
  stop. The attempt id
  keeps two worktrees building the same unit, and a retry, out of each other's evidence. Nothing in
  `studio-captures/` is pruned.
- **What the command writes.** With `STUDIO_CAPTURE_DIR` set, it starts the product fresh, plays the
  scenario its arguments name, and writes `capture.json` into the directory:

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

  `version` is `1`. `frames` holds at least two entries whose `elapsed_ms` are non-negative integers
  that increase from one to the next; each `image` is a `.png`, `.jpg` or `.webp` path relative to
  the manifest. `console_log` is a relative path to a readable text file, which may be empty but
  must exist, so silence and a missing log can be told apart. `end_state` is a JSON object the
  repository chooses; the prompt quotes it, cut at 2,000 characters. Every path, the manifest's own
  included, has to resolve, through symlinks, to a regular file inside the directory. Without `STUDIO_CAPTURE_DIR` the command
  behaves as the contract above says, so a writer can still run it while building.
- **Outcomes.** Exit 0 with a valid manifest is `complete`. A non-zero exit with a valid manifest is
  `partial`: the editor sees its frames and the end of stderr, and they can support `fail` but never
  `pass`. Everything else is `failed`, with a `reason` that starts `not configured` (the marker is
  there but `observe_command` is empty, which does not refuse the launch), `timed out`,
  `process failure` (with the exit code, or the signal that killed it), `no manifest` or `invalid
  manifest`, followed by the validation message or the last 2,000 characters of stderr.
- **A capture must leave the checkout clean.** After every capture the host checks again. A file
  the command left where `git status` shows it stops the run with `capture-left-files`, naming the
  files, and the recovery lines tell you to commit or stash them. Ignored files, such as an engine
  cache, are left alone.
- **What the editor is told.** Its prompt gains a host-evidence block: per marked criterion the
  outcome and reason, the commit, each frame's `elapsed_ms` and absolute path in order, the console
  log's path and the end state. It must open every frame in order before grading, must not run the
  observe command for those criteria, and must name a listed frame's path in a pass. Unmarked
  criteria keep the observe lines above, and a unit may mix both kinds: the observe lines and the
  general grading line then name only the unmarked criteria by number, so no criterion gets two
  instructions, and a unit whose criteria are all marked gets neither. A request with no marked
  criterion has no such block.
- **A fix gets graded on the code that ships.** An editor that keeps edits leaves the marked
  criteria out of its verdicts. The host records them again at the delivered commit and starts one
  read-only assessment on the editor's runtime and model. It is not a third role: it has no config,
  no handoff file of its own, and its record is `roles.editor.assessment` in the attempt record. It
  gets the delivered commit, the fresh evidence, the editor's grades for the unmarked criteria and
  the editor's own verdict and edit notes, and returns the marked criteria's grades and
  `mvi_verdict`. The editor handoff the host writes holds the merged grades, and its `mvi_verdict`
  is true only when the assessment's is and the editor's was: an editor that set `mvi_verdict`
  false raised a usability objection, and the unit ships flagged whatever the assessment found.
  A failed or malformed assessment keeps the host-tested commit, records its error under
  `assessment.error`, and leaves the marked criteria ungraded, so the unit ships flagged. A run
  whose editor kept no edit makes one editor call and no assessment.
- **The citation rule is in the exit gate.** For a marked criterion the gate counts a pass only when
  there is exactly one verdict for it, the capture at the delivered commit is `complete`, and one
  word of the evidence equals one of that capture's frame paths. A span inside backticks or double
  quotes is one word, spaces included; otherwise words split at whitespace and between a markdown
  link's text and target. Quotes, backticks, brackets, a `label:` prefix, trailing punctuation and
  a trailing `:<line number>` around a word are set aside.
  A frame recorded at `writer_sha` does not count once an edit is kept. The rule lives in
  `unconfirmedCriteria`, whose source is part of the editor request digest, so changing it moves the
  digest.
- **The record.** Each capture is one entry in `captures[]` of the attempt record:
  `criterion_index`, `commit`, `outcome`, `reason`, `exit_code`, `duration_ms`, `frame_count`,
  `span_ms`, `evidence_dir`, the frames, console log and end state the prompt listed, and, for the
  delivered commit's captures, `verdict` (the criterion's final grade) and `citation` (the frame
  path its evidence named, or why none counted). The attempt record also stores the criterion texts
  once, as `criteria`. When the run ends the host writes `studio-captures/<attempt id>/record.json`
  beside the evidence: the same `captures[]`, the final grades, the final `mvi_verdict`, and `calls`,
  the token usage of every writer, editor and assessment call including a retried one. It sits in
  the common git directory, so it outlives a removed worktree.
- **Replays and measurement.** `replay-editor` records the run itself at the replayed revision.
  `render-editor` takes the capture entries as `captures` on each item and renders the same
  request, so a digest can be reproduced from a run's recorded `captures[]`.
  `studio/tests/live/probe_frames_by_path.py` checks, against signed-in CLIs, that each runtime can
  open two frames by absolute path from a linked worktree with the editor's permissions and with the
  assessment's. Run it by hand, outside any sandbox:
  `cd studio && STUDIO_LIVE_CLAUDE=1 STUDIO_LIVE_CODEX=1 python -m pytest tests/live/probe_frames_by_path.py`.

Notes on what was cut vs the first draft:

- **`max_unit_iterations` removed.** The pipeline is one-way with a single revert branch; there is
  at most one editor pass, so the knob could only ever be 1: configurability for a loop the
  design forbids.
- **`test_command` is now the single source of truth for running tests.** The first draft also had
  `validator_checks = ["pytest", ...]`, duplicating the test run and implying `CodeValidator`
  consumes `test_command` (it does not: `run_pytest` hardcodes `pytest -v` + a path). Tests run
  via `test_command`; `static_checks` holds the lint/static commands only — commands, not tool
  names, so a leftover `"ruff"` is refused at load with the line to write instead.
- **`read_scope` added** because the real cost driver is the editor's *input* context, and the
  only prior knob (`output_budget`) caps *output*. Bounding reads is also what makes the
  cadence-lab token numbers meaningful.
- **`deliver_on_gate_fail`** must leave red code **uncommitted** and tag the failure in the unit's
  `impl--unit_NN--*.json` record, so a delivered-but-failing unit is never mistaken for a passing
  one. A writer that still reports stuck on its second try gets a commit for its partial work as `writer(stuck): <unit_id>`,
  because `writer_sha` is required and there is nothing honest to put in it otherwise. The rule's
  intent survives — that label, plus `mvi_claimed: false` and the blocker in `stuck`, means nobody
  mistakes it for a passing unit — and committing keeps the tree clean between units. Note `tests` is
  *not* part of that signal: an escalating writer reports whatever the suite actually did, including a
  green result it never got to influence, because `stuck` is what says it was blocked.

## Production executor

Both `/motora:forge` and `run_phase.py forge` use `studio/forge_host.mjs`, once `forge.py` has
refused an editor whose provider `studio/evals/forge_editor/results.json` suspends for being over its
measured mark (`suspended-editor`). The host calls
`runLoop` from `studio/forge_loop.mjs` with an agent callback that launches the writer on the
selected runtime and the editor on the opposite runtime. Each agent edits the worktree and
returns a structured handoff. The host tells each role the unit ID and stage its handoff must
return. It then verifies the role's identity and changed files, runs the configured gates, and
makes the Git commits. A role lists only the paths it changed. The host refuses the reply unless
those paths are exactly the ones `git status` shows, then hashes each file itself and refuses to
commit one whose content changed after that. The host's gate result is the one that counts for both roles: `handoff.tests`
is that result alone, so a role whose sandbox cannot start the tests no longer overturns a pass the
host measured. The role's own report is kept beside `host_test` in the attempt record as
`role_test: {command, exit_code, passed}`. The editor's prompt lists each gate run at `writer_sha`
with its suite, command and exit code, and tells it to report a local runner failure in `tests`
without requesting recovery. The writer's prompt says the host's run outside its sandbox decides, so a
test that cannot start in the sandbox, such as one that launches a browser, is reported in `tests`
and named in `load_bearing`, and is no reason to set `stuck`. In `replay-editor`, where no writer runs, the host runs the gate once
on the replayed revision to get that list, and `render-editor` takes it as `gate_runs` on each item.
If an editor change fails the host gate or the editor requests recovery, the
host rolls back the verified editor changes and tests the restored writer checkpoint. Each role
record carries `usage: {input_tokens, cached_input_tokens, output_tokens}` as the provider reported
it for that call, or `null` when it reported none; a retried call keeps its own under `first_try`. If the host
rejects a role's reply, it saves the reply in the attempt record, because headless sessions keep
no transcript by default. Set `STUDIO_FORGE_PERSIST_WRITER=1` to keep the writer's session so its tool
calls can be read afterwards. A rejected editor's verified changes are rolled back the same way. A rejected
writer's verified files are stashed, which leaves the tree clean for the next run, and the error
names the stash. Files that don't match the reply stay where they are. The host writes both role
handoffs and the attempt record under `.studio/output/impl_loop/<unit_id>/`. For a unit with marked
criteria it also records the product outside any sandbox, hands the editor the recorded files, and
grades a kept edit with one read-only assessment; the captures and their record live under
`<git common dir>/studio-captures/<attempt id>/` ("Host captures for marked criteria", above).

The host names the engine it runs from by absolute path. The writer's prompt gives the comment
checker as the host's interpreter plus the engine's `code_comments.py`, and gives Studio's entry
point as that interpreter plus the engine's `run_phase.py`. A writer can then run Studio from an
engine checkout outside its worktree, and that run reads the worktree's own `.studio/` overrides,
because the project is found from the current directory, not from where the engine lives.

### Cadence evaluation

Evaluation and test callers can import `runLoop` directly and supply their own `agent`, `phase`
and `log` callbacks. For example, the gate tests return recorded writer and editor handoffs and
inspect which role the loop requests next. The shared prompts and fallback calls describe commits
and recovery in terms of that callback. In production, the host adapts the prompts and records the
commit or recovery it performed before it returns the handoff to `runLoop`.

### Building in a git worktree (`--work-dir`)

Forge starts both provider processes and runs its Git and test commands in the selected
worktree. The default is the repository root. A separate worktree limits the blast radius of
edits. When a worktree is specified, each prompt tells the agent to enter it and pins Git
commands with `git -C`. Entering the directory also keeps tests, static checks and mutation
runs in the checkout being reviewed.

**The path is validated before the loop starts.** `/motora:forge` resolves and checks it during planning, before
a single agent spawns, and stops the run naming which of four reasons it hit: `missing` (nothing at
that path), `not-a-worktree` (a directory that exists but isn't inside a git worktree),
`different-repo` (a worktree of some other repository), or `unquotable` (a path holding a character
outside the set the prompts can safely render into `git -C "<path>"`). The accepted set is the rule:
letters, digits, and `/ . _ - ~` or a space, so a character nobody anticipated is refused rather than
waved through — at the price of refusing legitimate paths with a `+`, a `(` or an accent in them.
Checking first is what
makes the flag worth reaching for — a typo'd path costs nothing, instead of failing an hour in with
both agents already run.

The host checks the starting branch, HEAD and worktree before dispatch. It verifies the branch
and checkpoint again when it validates each role's changes.

### Compatibility with earlier native launches

The original native launcher used `impl_loop.py --branch <branch>` to record a run and
`impl_loop.py --check` to close it. These commands still handle existing launch records.

**The native launch record.** `--branch` needs a unit id
(`--unit`, or a `--spec` whose Build Plan has exactly one unit); without one it is a usage error that
tells a session running an older `forge.md` to restart. When every other check passes, the launch
writes `studio-forge.json` into the tree's git directory (`git rev-parse --absolute-git-dir`: `.git/`
for the main checkout, `.git/worktrees/<name>/` for a linked one), so `git add -A` and
`git reset --hard` never touch it. It holds thirteen fields: `unit_id`, `branch`, `tree`, `base_sha`,
`test_command` (the repository's `[gate] test_command`), `pack_check` (the `check-packs` command added
to the static checks, or `null` with no pack), `fact_check` (Studio's own
`check-engine-facts --base <base_sha>` when a `static_checks` entry's last word is
`check-engine-facts`, or `null`; a record written before the field existed reads as `null`), `suites` (the `[gate.suites]` tables as loaded at
launch), `gate_config` (the config file the launch read, relative to its repository's top level, or
`null` outside a repository), `gate_config_sha256` (that file's hash at launch), `started_at`, `checked_at` (`null` until a check finds problems) and
`problems`. A record written before `suites`, `gate_config` and `gate_config_sha256` existed reads as `{}`, `null` and `null`. The launch prints `launched_at` with the knobs, and
a direct call to `runLoop` returns `{ delivered: false, reason: 'not_launched' }` before spawning any
agent when its args carry none. A launch over a record nobody checked refuses with `unchecked-loop`
and prints the exact `--check` command for that tree; over a record it cannot read it refuses with
`unreadable-record`, naming the file; a record that was checked and kept its problems is replaced.
A launch holds an exclusive lock on `studio-forge.lock` beside the record from reading the record to
writing the new one, so two launches at once cannot both pass: the second refuses with
`launch-in-progress` instead of overwriting the first run's record. The lock is the portable host's:
holding it means creating the file exclusively, and releasing it means removing the file, so a
native launch or check refuses while a portable run owns the tree. The portable host in turn reads
the record under that lock before it touches anything, and refuses with `unchecked-loop` (printing
the `--check` command) while a native run there was never checked, or with `unreadable-record`. A process killed while holding it leaves the file, and
the refusal names it to remove.

**After the loop, `impl_loop.py --check [--work-dir <tree>]` says whether the unit is clean.**
The original slash command ran this check in its report step. It reads git and the record, and one field of the editor's handoff, `load_failure_vouches`, only through the digest the host put in the record. `run_phase.py forge` runs it itself for every attempt the host delivered, flagged ones included, which is after the host has released its lock; it waits a few seconds if a `motora frames` writer holds the lock at that moment. It prints the check's JSON on stderr, so stdout stays the attempt record, and exits with the host's code when that is not 0, otherwise with the check's. After a flagged delivery it then prints the restart instructions, which name the commit the record was published in. A run that stops before it delivers keeps its record unchecked, because its resume recipe starts with this check.

**The check publishes the delivery record.** A delivered attempt leaves one commit on its branch, with the subject `delivery: <unit_id>`, holding one new file and nothing else: `.studio/deliveries/<unit_id>/<attempt>.json`. The file says what was built and how it was judged: the spec and base, the delivered commit (`null` when the writer never passed the entry gate, so no code was committed), whether forge flagged it, each test the host ran with the commit it ran on (`null` for an edit that was discarded and for uncommitted work), the criteria with whether each was confirmed, the editor's grades, its unresolved concerns and the writer's reason for stopping in `notes`, and this check's own result. The fields and their rules are in `specs/frame-model.md`, sections 1.4 and 5; `delivery_record.py` builds the file. What a later reader can rely on:

- **The record is found by attempt id.** The host writes its attempt id into the loop record as soon as it holds the lock, and the check loads `.studio/output/impl_loop/<unit_id>/attempt-<id>.json` by that id. A loop record with no id, or whose attempt was not delivered, is checked as before and publishes nothing.
- **Nothing is published unless the tree is the one that was tested.** Before any test, the checkout must be on the launch branch with `HEAD` at the commit the host left, and, when code was committed, the index and working tree must match it, untracked files that are not ignored included, outside the run-record folders. The same comparison runs again after the tests, the pack check, the fact check and the replay. A branch or tip that moved gives `delivery-not-published`; a file that differs gives `tested-tree-differs`, naming the files. Either way the loop record is stamped with that problem, the edits and the saved attempt are left alone, and checking again once branch, tip and tree match publishes the record. With no code committed, the writer's uncommitted files are left where they are.
- **The file never changes.** Checking a published delivery again runs the tests as before and updates only the loop record. If a check died after its commit and before it finished the loop record, the next check finds the record already in `HEAD`, adds nothing, runs no test and finishes the loop record from the result the record holds.
- **Paths and session ids are removed**, except from criteria copied from this repository's committed spec, which are kept byte for byte. A path inside the repository becomes relative; any other absolute path becomes `<path>`, a session id `<session>` and any other UUID `<id>`.
- **`spec` is set only when the spec forge was given is this repository's file as committed at the base**, with the same unit id and criteria. Another repository's spec, an uncommitted spec edit and a title-only run record `null`. Only a record with a spec and a delivered commit lists, in `replaces`, the earlier such records for the unit that are in `HEAD` and not yet replaced.
- **A record commit is not a change to the unit.** `.studio/deliveries/` and `.studio/frames/` are left out of the changed files the gate routes on, the base replay steps over commits that touch only those two folders when it looks for the unit base and the pin, and an editor's vouch still counts when only such commits follow the delivered commit.

Two git checks run first: `wrong-branch` (the tree is not on the record's branch) and
`no-writer-commit` (no commit between `base_sha` and `HEAD` has a subject starting
`writer: <unit_id>`; a `writer(stuck):` commit does not count). Only when both pass does it run the
routed gate: it lists every file changed since `base_sha` (`git diff --name-only --no-renames -z
<base_sha>` plus untracked files that are not ignored, leaving out `.studio/output/impl_loop/`,
`reviewer-concerns/`, `.studio/frames/` and `.studio/deliveries/`), runs each recorded suite that covers one of them in the order the config lists
them, and runs the recorded `test_command` last when a changed file falls under no suite or nothing
changed. A rename counts as both its old and its new path. Each runs through the shell from the
tree's root with its output on stderr, and every one runs even after another fails; each red one is
its own `tests-failed`, naming the suite or "the default test command". Then the recorded pack check
runs when there is one, giving `packs-failed` (whose detail carries the first line `check-packs`
printed). The recorded fact check runs the same way, giving `facts-failed` on any non-zero exit, so a
package bump the editor committed fails the unit while one committed before `base_sha` only warns.
No other static check is run again. When the record's `gate_config` is among the changed files it adds `gate-config-changed`
and still runs the tests: the next launch on this branch would be gated by a config the unit wrote,
so a person should read that change. Checking again cannot clear it, because `base_sha` is fixed; the
fix line names the record file to delete once someone has read it, or relaunch. A per-unit `--test`
never reaches the check. It prints one JSON object, `{"clean", "unit_id", "branch", "delivery":
{"attempt", "record", "published_now"}` (only for a delivered attempt; `published_now` is the commit
this check made, or `null`), `"tests":
[{"suite", "command", "exit_code"}], "packs": {"command", "exit_code"} | null, "facts": {"command",
"exit_code"} | null, "problems": [{"name",
"detail"}], "base_replay", "scan"}`, where the default's `suite` is `null` and `tests` is `[]` when a git check
failed. `base_replay` is the report described under "The base replay" below, which can add the problems
listed there; each of those is printed with its own fix line. `scan` is the report described under
"The marker scan" below. Exit 0:
clean, record removed. Exit 1: not clean, record stamped with `checked_at` and `problems`, each problem
printed as a sentence on stderr; checking a stamped record checks again. The check holds the same
lock from reading the record to removing or stamping it, so a launch during a recheck refuses with
`launch-in-progress` instead of having its new record deleted or overwritten. Exit 2: nothing was
checked (no record, an unreadable one, the lock held by a run, a launch or another check, not a git tree,
a git listing that failed, bad arguments), and no test ran.

### Spec drift

A spec names files, and those files keep changing after the spec is approved. `spec_drift.py` says
which ones did, in three places: the `spec-drift` subcommand, one sentence at launch, and a
report-only `spec` block in `--check`. None of them refuses a launch or holds a unit.

- **Named paths.** Inside the spec's backticks, below its frontmatter and outside fenced blocks, each
  word that holds a `/` or ends in a file extension is a name, after any `::name` or `:line` is cut
  off. A slash command such as `/motora:forge` is not a name. A name that is a tracked file or folder
  is that path; otherwise it resolves to the one tracked path that ends with it. A name with `*`, `?`
  or a bracket is a pattern, a name that ends several paths is ambiguous, and anything else is no such
  path. Unresolved names are always printed in full. Expect some: a spec also backticks things like
  `pytest.mark.skip`, which read as a name with an extension.
- **Approval revision.** Merging is the approval, so it is read from git and stored nowhere. It is
  the newest commit on the first-parent history of `origin/HEAD` (else `main`) that the requested
  revision descends from and that changed the spec below its frontmatter. A commit that only flips
  `status`, or any commit on the build branch, does not move it. The names themselves are read from
  the spec at the requested revision, so a name added on the branch is listed too.
- **Statuses.** A file compares its blob and a folder its tree object, between the approval revision
  and the requested one: `unchanged`, `changed`, `new` or `gone`. A spec whose frontmatter is not
  `approved` or `shipped` is a draft and is listed at the requested revision as `named`. With no
  mainline, a shallow clone, an untracked spec or a spec the mainline never changed, the result is
  `approval: unknown` with the reason.
- **At launch.** `impl_loop.py --spec` and `run_phase.py forge --spec` print one sentence on stderr
  when a named path is `changed`, `new` or `gone`, with the count and the `spec-drift` command, or
  when approval is unknown. The launch JSON on stdout is the same either way.
- **After the run.** `--check` prints `spec`: `{"path", "approval", "reason", "unnamed_drift",
  "grade_baseline", "grade_baseline_reason"}`. The spec is the one approved spec at the unit base
  whose Build Plan holds the unit. `unnamed_drift` lists the files the delivered tree changes against
  the unit base that also changed between the approval revision and the unit base, and that no named
  file or folder covers. A file only the unit changed is never listed, and neither is the spec itself.
  `grade_baseline` is `graded` only when the portable host's attempt record shows a completed editor
  whose host test passed, the editor handoff is the one the host recorded and is not `reverted`, and
  the attempt's `last_verified_sha` is `HEAD`, or has only record commits after it, on a tree with no
  uncommitted change. Otherwise it is
  `unknown` and the reason starts with `native-run`, `no-editor-pass`, `reverted-edit`,
  `host-test-failed` or `work-after-grade`.

### The marker scan

After the base replay, `--check` runs `marker_scan.py` over the same test files the replay lists: the
ones the delivered tree (committed, staged, unstaged or untracked) adds or edits against the unit
base. When a git check failed it does not run. `scan` is `{"markers": [{"path", "line", "kind"}],
"assertions": [{"path", "test", "finding"}]}`, with a `reason` when nothing was scanned.

- **Markers hold the unit.** Each marker on a line the unit added is its own problem,
  `test-markers-added: <path>:<line> <kind>`, with a fix line. A new file counts whole; an edited file
  counts only its added lines, so a marker that was already there, or one the unit removed, is not named.
  Python is read as syntax, so text in a comment or a string is never a marker, and a name imported
  from `pytest` or `unittest` is followed to where it came from: `pytest.mark.skip`, `skipif` and
  `xfail`, calls to `pytest.skip`, `pytest.xfail` and `pytest.importorskip`, `unittest.skip*`,
  `unittest.expectedFailure` and `raise SkipTest`. A marker written across several lines is named on
  the line of its last name, and counts when the unit added any line of it. The other languages are
  matched after their comments, strings and JavaScript regex literals are blanked; the code inside a
  template literal's `${...}` is still read. JavaScript and TypeScript: `.only(`, `.skip(`, `.todo(`,
  `fdescribe(`, `fit(`, `xdescribe(`, `xit(`, `xtest(`, and an `only`, `skip` or `todo` option set to
  `true` or to a string in the options object of a `describe`, `it`, `suite` or `test` call, chained
  forms such as `test.each(...)(...)` included. A call that sets the runner up, `extend`, `use` or
  `configure`, is not read as options; a call on what `extend(...)` returns is. A runner kept under
  another name is not recognised. Type arguments, as in `test<Fixture>(...)`, are read in TypeScript
  files only, and only when the text between the angle brackets parses as a list of types
  (`typescript_types.py`); in a JavaScript file the angle brackets are comparisons. C#: `Ignore` or `Explicit` anywhere in an attribute
  list (reported as `[Ignore` and `[Explicit`), `Skip =` inside a `Fact(` or `Theory(` attribute,
  `Assert.Ignore(`, `Assert.Inconclusive(`. A bracket opens an attribute list only where a
  declaration can start: at the top of the file, or after `{`, `}`, `;`, a preprocessor line or
  another attribute list. Go:
  `t.Skip(`, `t.Skipf(`,
  `t.SkipNow(`. Java and Kotlin: `@Disabled`, `@Ignore`. A test file in any other language is not read
  for markers. There is no waiver: a skip that is right, such as one for a platform, still holds the
  unit until a person says to push.
- **Assertions are reported, never held.** For each Python test function that is new, or whose code
  differs from the unit base, the scan looks for assertions in its body and follows calls by name to
  visible nested helpers and same-file functions and methods. A bare call is followed to a function,
  never to a method. A call on `self`, `cls` or a class the file defines is followed only into that
  class and the base classes the file defines. `no-assertion` means it found
  none. `mock-only` means it found only mock-call checks: an `assert_called*`, `assert_awaited*`,
  `assert_any_call` or `assert_has_calls` method, or an assertion that checks `called`, `call_count`,
  `call_args` or their kin and calls nothing beside them but built-ins and `call(...)`. An assertion
  that also calls other code is real, and so is a comparison, chained or not, of tuples or lists in
  which one pair of elements has no mock in it. An `assert`, a call whose name starts with `assert`, `fail`, and `pytest.raises`, `warns` and
  `deprecated_call` count as real, and one real assertion keeps a test off the list. A helper defined
  in the file and never called does not count. An assertion in an imported helper is not seen, and
  `assert True` is. `--check` prints each listed test on stderr for a person to read. Every other test
  file, and a Python file that does not parse, gets one entry with `test` null and `not-assessed`.

### The base replay

After the routed gate and the pack check, `--check` runs `red_on_base.py`, which asks whether the
unit's new tests fail on the code the unit started from. When a git check failed it does not run, and
`base_replay` is `{"verdict": "not-run", "reason": ...}`. Otherwise it can add four problems:

- `tests-pass-on-base`: the verdict is `pass-on-base`, so every new case passed without the unit's
  change. A red case anywhere in the unit clears it, even beside a passing one (the spec's per-unit
  choice on a mixed result).
- `tests-not-replayed`: some added or edited test file has a `reason`, or the replay could not list
  the files at all. It names each file and its reason. A repository with no `[gate.replay]` table gets
  this for every unit that adds or edits a recognized test file (`no-runner`).
- `load-failure-not-vouched`: a new case is `red_on_load`, meaning its file could not load on the unit
  base, no accepted editor vouch covers it, and the delivered tree still holds it. It names each case
  and why its vouch was refused, and its fix line says the editor must vouch for the test or cut it; see
  "Load failures and the vouch" below.
- `declared-no-behavior-tests-red`: the unit declared `- **No new behavior:** <reason>` and a new case
  is red or red on load. Such a unit is asked for no vouch. A declared unit whose new cases all pass
  on base is clean. The declaration is read from the
  one approved spec under `specs/` or `.studio/specs/` whose Build Plan has exactly one entry for the
  unit, as that spec stood at the unit base, and the entry must hold exactly one such line with a
  reason; anything else grants nothing.

Each changed or gone `pinned_changed` file is printed on stderr for a person to read; it does not hold
the unit.

- **Unit base** is the record's `base_sha` with this unit's own `writer:`, `writer(stuck):` and
  `editor:` commits walked off its first-parent line, so a relaunch still replays from where the unit
  began. A subject counts only when the unit id is followed by something other than a letter, digit or
  underscore, so `writer: demo_extra` is not unit `demo`.
- **Pin** is the oldest `writer:` commit from the unit base to `HEAD`. Every commit on that
  first-parent line must be one of this unit's and have one parent; otherwise there is no pin and each
  file is `history-ambiguous`.
- **Test files** are the files the delivered tree (committed, staged, unstaged and untracked) adds or
  edits against the unit base that match a runner's `files`, `[gate.replay] test_files`, or a default
  name (`test_*.py`, `*_test.py`, `*.test.*`, `*.spec.*`, `*_test.go`, `*Test.cs`, `*Tests.cs`,
  `*Test.java`, `*Tests.java`, `*Test.kt`). Each entry says which pattern matched and whether it was
  only a default.
- **Runners** come from the gate config, and only while that file is unchanged since the unit base and
  still matches the launch's hash; otherwise every file is `config-changed` and nothing runs:

  ```toml
  [gate.replay.pytest]
  files = ["studio/tests/test_*.py"]
  cwd = "studio"
  argv = ["python", "-m", "pytest"]

  [gate.replay.node]
  files = ["studio/board/tests/*.test.mjs"]
  argv = ["node"]
  ```

  A table named `pytest` or `node` takes the shipped preset of that name, which appends the junit
  report flags and the file to `argv`; the command runs without a shell. A repository can also define
  a whole runner of its own, for a custom engine or another stack. `REPLAY_RUNNERS.md` lists every
  field, the strict `junit` report such a runner writes, and the `red_on_base.py try` command that
  tests a table. Tables are tried in file order and the first whose `files` matches a test file runs
  it. Node also writes a TAP report, because its junit report leaves
  out a failure that belongs to a `describe` suite rather than a case, such as a failing `after` hook;
  such a failure keeps the control from being green and is a `base-error` on base. A recognized file no runner covers is `no-runner`, naming its
  pattern, the runner it needs and whether Studio ships a preset for it. A file whose table cannot be
  used is `no-runner` too, naming the table and what is wrong with it, and no command starts.
- **Snapshots.** Each run gets its own `git worktree add --detach` in a fresh temporary directory
  named `studio-replay-<pid>-<unit>-…`, with hooks off, `PYTHONPATH` and `NODE_PATH` dropped, and
  `TMPDIR`, the report and Python's bytecode outside the snapshot. An added file runs at the pin (the
  **control**), then with the base run's copies. An edited file runs at the unit base without those
  copies and at the pin. The cases only the pin has are listed under `edited`
  as `new_cases`; those that passed at the pin then run on base like an added file's cases (the
  spec's choice on edited test files). A table's `setup` commands run in each snapshot first, and its
  `link` folders are copied in from the checkout and checked before that (`REPLAY_RUNNERS.md`). Each
  snapshot has one timeout for its copies, setup and run, the table's
  `timeout_seconds`, after which the whole process group is killed. Snapshots are removed by path when the run ends; a worktree left by a
  replay whose process died is listed under `orphans` with the command that removes it.
- **What the base run is built from.** The unit base plus the pin's contents for added or edited test
  files and test data. Test data is the files added or changed at the pin under a `fixtures`,
  `__fixtures__` or `testdata` directory, excluding recognized test files. A test whose setup needs a
  new file outside those directories still gets `base-error`. A test-data file deleted at the pin
  stays on base. Copies go only into the snapshot. A test-data file keeps the pin's executable bit,
  and one that is a symbolic link at the pin is copied as a link. A path that crosses a symbolic link on base
  gets `snapshot-failed`, naming the path. `test_data` lists the sorted test-data paths selected for
  copying, even if no base run starts.
- **A case counts** as `red` only when it passed in the control and failed in its test body on base
  (`<failure>` from pytest, `<failure type="testCodeFailure">` from Node); it is `passed_on_base` when
  base passes it. Exit codes are never evidence. Anything else leaves the file with one `reason`:
  `history-ambiguous`, `config-changed`, `no-runner`, `added-after-pin` (an added test file the pin
  lacks), `dependencies-changed` (a manifest or lockfile changed between unit base and pin, or, for a
  table with `link`, between unit base and the delivered tree; one
  inside a `fixtures`, `__fixtures__` or `testdata` directory is test data and does not count),
  `link-refused` (a `link` path or an entry in a copied folder is unsafe), `setup-failed` (a `setup`
  command failed, with the command and its last lines),
  `control-not-green`, `base-error` (naming setup, teardown, hook or process-exit, or a collection or
  load error that did not come alone), `absent-on-base`,
  `snapshot-failed`, `duplicate-identity`, `all-skipped` or `report-unusable` (no report, unreadable,
  timed out or killed).
- **Verdict** over added and edited test files: `not-assessed` while any has a reason, else `red` when
  a new case is red or red on load, else `pass-on-base` when a new case passed on base;
  `no-test-changes` when there is no new case. `mixed` is true when a failing new case sits beside a
  passing one.
- **`pinned_changed`** names each test file and each copied test-data file whose delivered content
  differs from the pin. It marks one present at the pin as `gone` when the delivered tree lacks it.

**Load failures and the vouch.** A new test that imports code the unit adds usually cannot load on the
unit base at all. That counts as failing there, under its own label, once the `/motora:forge` editor has
vouched for the test text that was replayed (`specs/replay-runners.md`).

- **The load rule.** With one file per run, a file failed to load on base when the base report holds
  exactly one entry, that entry is a load-phase error, there is no suite error, and none of the proof
  cases appears. Every proof case is then `red_on_load`, and the file's entry carries
  `load_failure: {"phase", "diagnostic"}`. Any other shape is a `base-error` as before. For pytest the
  signal is an `<error>` whose message starts `collection failure` (phase `collection`). For Node it is
  the file-process entry with exit code 1 and no signal, **and** one of Node's own module-loading errors
  in the TAP report: `Error [ERR_MODULE_NOT_FOUND]`, `SyntaxError: The requested module ... does not
  provide an export named ...`, or `Error: Cannot find module '...'` (phase `load`). The exit code alone
  is not enough, because Node writes the same entry for a missing import and for `process.exit(1)`.
  Measured on Node v26.13.1 on 2026-12-13: importing a module or a name the unit adds is `red_on_load`;
  a top-level `process.exit(1)`, a case registered before an exit, `process.exit(3)`, a `SIGKILL` and a
  real case beside a worker error are each `base-error: process-exit`. A Node version that words these
  errors differently gets no load credit: its files stay `base-error`. A file that prints the same text
  itself and exits 1 cannot be told apart, which is one reason the editor reads the text.
- **Cases.** Each entry in `files` and `edited` carries `pinned_blob` (the full id of the file at the
  pin) and `cases`, one `{"classname", "name", "outcome"}` per new case, with the outcome `red`,
  `red_on_load` or `passed_on_base`. `red` and `passed_on_base` list the same cases as display strings
  and `red_on_load` as `{"classname", "name"}`. The two name fields are never joined and split back,
  because `::` is legal inside either. `red_on_base.assessed_cases(base_replay)` yields every case once
  with its file, and the verdict, `mixed`, the problems and the backfill all read case outcomes from
  it. A report recorded before `cases` existed, such as the tracked backfill, is read from its display
  strings, each carried whole in `name`.
- **The preview.** After the writer's commit passes the entry gate, and inside its lock, the host runs
  the plan's `replay_command`: `impl_loop.py --replay --work-dir <tree>`. It refuses with exit 2 when no
  run holds the lock, when there is no readable loop record, or when one of `--check`'s git checks
  fails. Otherwise it runs the replay, prints `{"unit_id", "candidates"}` and writes nothing. There is
  one candidate per `red_on_load` case: `file`, `pinned_blob`, `runner`, `classname`, `name`, `phase`,
  `diagnostic` and `pinned_text`, the content of that blob. A unit that declares no new behavior gets
  none. A preview that fails, or prints something the host cannot read, gives the editor no candidates,
  and the final check holds what it finds.
- **The editor's request.** The host lists each candidate with its pinned text and asks for one
  `load_failure_vouches` entry per candidate: the five identity fields copied exactly, `verdict`
  (`vouched` or `not_vouched`), `behavior` and `wrong_result_rejected`. The editor judges the pinned
  text, not the file in the tree, so repairing a test in the same pass earns nothing. It is told to
  delete each test it sets to `not_vouched` from the file in the tree and not to rewrite it, because a
  rewritten test was never replayed. The field and the
  instructions are added only when there is a candidate, so a unit with none sends the request it sent
  before. `render-editor` and `replay-editor` take the same `candidates` and render them the same way,
  so the measured fingerprint is the one a real run sends.
- **The attestation.** The host drops vouches for cases it did not offer, saves the editor's handoff,
  and adds `editor_attestation` to this launch's loop record:
  `{"attempt", "unit_id", "disposition", "delivered_sha", "handoff_sha256", "offered"}`. `disposition`
  is the host's own outcome (`committed`, `unchanged` or `reverted`), `handoff_sha256` is the digest of
  the saved handoff file, and `offered` lists the candidates the editor was shown.
- **The check.** `--check` runs its own replay and is the only judge. It reads vouches only when the
  attestation is there, names this unit, has `delivered_sha` equal to `HEAD`, has disposition
  `committed` or `unchanged`, and the handoff file's bytes hash to `handoff_sha256`; it parses those
  same bytes. A `red_on_load` case clears when it is in `offered` and exactly one vouch equals it on
  `file`, `pinned_blob`, `runner`, `classname` and `name`, says `vouched`, and has both texts filled
  in. So a replaced handoff, a relaunch (the new record has no attestation), a recovered editor edit, a
  `HEAD` that moved, a vouch for another blob, two entries for one case, a native `--branch` launch and
  a case only the final replay finds each hold the case. `base_replay.vouches` lists every
  `red_on_load` case with `accepted`, the two texts, and the `reason` when refused;
  `base_replay.unmatched_vouches` echoes vouches that matched no offered case. A failed check keeps
  the attestation, so checking again after a fix that leaves `HEAD` alone still reads it.
- **The cut.** The replay runs the pinned text, which still holds a test the editor deleted, so
  `--check` looks at the delivered tree for each file with a `red_on_load` case that has no accepted
  vouch. The check runs a file's runner in a snapshot of `HEAD` only if `HEAD` has the file and its
  blob differs from the pin. Otherwise the case is held without starting another run. A case
  that run does not report is cut: `base_replay.vouches` lists it with `cut: true` beside the reason
  its vouch was refused, and it raises no problem. A case the run reports, with any outcome, is held.
  A run that ends with a reason, cannot load the file, fails a hook or stops pytest before it
  completes holds every such case of the file, and the problem gives that reason. A cut needs no
  attestation, so it clears on a relaunch and after `HEAD` moved while a vouched case beside it is
  held. A renamed test counts as cut, and its new name was never replayed; the check already lists
  every test file that differs from the pin for a person to read.

This guards against stale and misdirected evidence, not against a role that can write the git
directory. Whether the editor declines a hollow test is a judgment the suite cannot show; the eight
planted units in `studio/evals/forge_editor/cases/load_failure/` are for measuring it. They sit in a
subfolder because the files directly under `cases/` are the measured criteria-grading set, whose
fingerprint and marks they must not move. `studio/tests/test_load_failure_cases.py` proves each one's
new test is `red_on_load`, and that a wrong result passes the four hollow tests and fails the four
sound ones.

**The backfill** measures the replay on Studio's own past units before it gates anything.
`python studio/red_on_base.py backfill --rev <sha>` reads the history up to that fixed commit, groups
each unit's `writer:`, `writer(stuck):` and `editor:` commits into a chain by their parent links, and
replays each chain's last commit through the same `replay` routine `--check` uses, with the replay
tables from `studio/.studio/implementation_loop.toml` as they stand at `<sha>`. A unit whose history is
unclear is listed under its kind and never replayed: `squashed` (its id only in a commit body),
`interleaved` (another commit between its own), `several-chains`, `merge-in-chain` and `no-writer`. It
writes the tracked `studio/evals/red_on_base/backfill.json`. Each new case that passed on base is a
replay alarm and each changed pinned file a pin alarm; a person classifies each in that file as
`vacuous-test`, `characterization`, `legitimate-test-fix`, `weakened-test` or `tool-fault`, with a
`note`. A re-run keeps a classification only while the unit's base, pin, tip and replay outcome are
unchanged. The totals count `red_on_load_cases`; history has no vouches, so the backfill counts those
cases and does not treat a missing vouch as a hold.

`python studio/red_on_base.py summary [file]` exits 1 when the file is empty, an alarm is unclassified,
or its totals or alarms do not match a recount, and Studio's suite runs it on the tracked file.
Otherwise it prints the raw counts, the false-alert share (`legitimate-test-fix` and `tool-fault` over
all alerts, with characterization counted apart) and the needless-hold share (held units with no
`vacuous-test` or `weakened-test` alarm, over all units that would hold with choice (a) for both open
rules), each with its denominator or "no estimate" at zero, the units adding test files, the units
adding cases to edited test files, and the mixed count. The owner decided the spec's two open rules
from it.

`studio/tests/test_base_replay_deadline.py` requires `--check` to hold a unit whose new tests pass on
base. `studio/tests/test_new_tests_must_fail_on_base.py` fails while either choice in the spec's Risks
section reads `open`, cites no commit holding `backfill.json`, or differs from what was built. It
needs full git history, so CI checks out with `fetch-depth: 0`.

### Declaring suites for a repository with more than one stack

One `test_command` tests every unit
the same way, so a unit that only touched a web build would be checked with the Unity tests. Name each
stack's suite under `[gate]` in `.studio/implementation_loop.toml`:

```toml
[gate]
test_command = "./scripts/run-all-tests.sh"

[gate.suites.web]
command = "npm --prefix web run check"
paths = ["web/", "shared/schema.json"]

[gate.suites.unity]
command = "./scripts/run-editmode-tests.sh"
paths = ["unity/"]
```

A suite takes exactly `command` and `paths`. A path ending in `/` covers every file under that folder;
any other path covers one exact file. Paths are repository-relative, literal and case-sensitive: no
globs, no leading `/`, `./` or drive letter (`C:`), no `..`, and each one must exist as written,
so a typo such as `wbe/` is refused instead of sending every web change to the default. A file
shared by two stacks goes under both suites. `test_command` stays the backstop for any changed file no suite covers; prefer one that
covers every stack where that is affordable, because a new top-level folder lands there. A malformed
suite makes every `impl_loop.py` call exit 1 with a `bad-suite:` message naming the file and the suite.
Suites are frozen into the launch record, so a unit that edits the config cannot change what checks
it; `--check` flags the edit instead. Two limits: an older Studio install ignores `[gate.suites]` and
runs only `test_command`, and a config outside any repository cannot raise `gate-config-changed`. An
ignored config is covered: the launch records its hash and `--check` compares it. Without `--test`,
the writer and editor run the same routed gate: `--branch` prints `gate_command`, `"<python>"
"<studio>/gate_routes.py" --config "<config>" --base <base_sha>`, quoted like the pack check and
refused when a path cannot be quoted, and `/motora:forge` passes it as their `test_command`. `--config` reads
`[gate] test_command` and `[gate.suites]` from the live file and prints and exits as `--gate -` does,
so a writer that edits the config changes only its own advisory run; the frozen verdict and
`gate-config-changed` catch the edit. `--test X` replaces it in the agents' runs only (design:
`specs/gate-suites.md`).

**The portable host routes its verdict the same way.** `forge --plan` freezes `gate: {test_command,
suites, gate_config, gate_config_sha256}` when it builds the plan, the last being the hash of the tree's
config, so an edit to an ignored config is flagged here too. `gate.test_command` is the configured command; `--test`
fills it in only when the config names none, and otherwise only sets the top-level `test_command` the
agents run. Without `--test`, that top-level `test_command` is the same `gate_routes.py --config` runner
that `impl_loop.py --branch` prints. Claude writers and editors can run this runner and other Bash
commands inside Claude Code's sandbox. The launch uses `acceptEdits` and loads project and local
settings. Bash requires the sandbox to start and cannot retry outside it. The sandbox permits local
port binding, blocks internet access and adds no writable paths. Both roles also deny `WebFetch`.
The editor of a unit with marked criteria may also read its attempt's capture folder, which lies
outside the checkout; it cannot write there. The editor's measured fingerprint covers that permission with a fixed stand-in folder, so it moves when the permission changes but not with where the checkout sits.
The editor ran on an exact command allow-list until a measured comparison moved it into the sandbox
on 2026-12-16 (see that amendment in `specs/forge-role-permissions.md`).

`forge_host.mjs` reads `gate_routes.py` into memory when it loads, before any agent starts,
and every verdict (the writer's, the editor's and the recovery test after a reverted edit) writes that
copy to a temporary directory and runs `gate_routes.py --gate - --base <base_sha>` with `plan.gate` on
stdin, so a writer that edits `gate_routes.py` or the config cannot change what judges it. The runner
prints `{"runs", "unclaimed", "config_changed"}` on stdout, with command output on stderr, and exits 0
when every run passes, 1 when any fails and 2 on bad input or a failed git call. Each role's
`host_test` keeps every run; `handoff.tests` stays `{command, passed, exit_code}`, its command the
routed commands joined by `; `. An exit 2 or output that is not JSON stops the run with `Gate routing
failed; preserving checkout`. When the unit changed the gate config, the attempt record carries
`gate_config_changed: true`, the commits stay, and the host exits 1 so the report leads with it.

### Refusals, retry and resume

`[loop] refusals = "allow"` records repository policy refusals, including Bash denials, and accepts
a usable reply. With `"strict"`, a policy refusal stops the run. Protected paths always stop it.
A refusal through an in-repository link out of `.claude/` is recorded as `linked`. Outside paths
and network denials are `boundary`. Before dispatch, the host snapshots the names of project and
local settings files containing deny, ask or PreToolUse rules. These files are candidates for
investigation. The record and retry prompt omit denial command text.

A role with a refusal and an unusable reply, or a writer with a validated `stuck` handoff, gets
one retry. The host stashes verified writer edits or restores verified editor edits, then confirms
a clean tree at the last verified commit. Unverifiable files stay in place and stop the run.
The new role record retains the original under `first_try`. A second stuck writer produces one
`writer(stuck)` commit and its SHA in `stuck_sha`. A usable negative editor review stands, and
`replay-editor` always takes a single sample.

An error, a flagged or undelivered unit, or a changed gate config causes the host to save the
resume recipe in the attempt and print it to stderr. Run the check command on its own. If the host
committed work, the next command preserves the stopped tip on a branch, verifies the branch and
HEAD, then uses `reset --keep` to return to the original base. A successful reset relaunches the
whole unit so the editor reviews its full diff. A moved branch or refused reset prints
`not resumed` and leaves the work in place.

## Success / kill metric

The cadence lab needs a terminating verdict, or it runs forever and the feature has no measurable
outcome. Before tuning anything, capture a **no-editor baseline** (writer-only) so cut-per-token
has something to compare against. Then the editor pass earns its place only if, across a sample of
units, it delivers:

- **≥ one substantive simplification per unit** (a real cut/merge/restructure, not cosmetic), or a
  measurable reduction in delivered LOC / duplication over baseline, **and**
- at an editor-pass token cost **≤ ~50% of the writer pass** (tunable, but a stated ceiling).

Below that bar, the editor defaults to `mandate = "off"`: the loop ships dormant rather than
doubling per-unit cost for marginal gain. If the writer clears the entry gate and the editor is
off, the loop flags units that carry acceptance criteria because those criteria went ungraded.

## Cadence lab

The one parameter that needs empirical tuning rather than design is **gate granularity**: editor
pass per *MVI unit* (the default), per *file*, or per *feature*. Run real work through the
executor and watch:

1. **Cut-per-token** at each granularity (the success-metric numerator over editor token cost).
   Too little cut → the cadence is too fine and the re-read isn't earning its keep.
2. Whether `read_scope` is capturing enough context to edit safely without ballooning input.

Lock the granularity that maximizes cut-per-token into `implementation_loop.toml`. Because that
value lives in config, the tuning result survives any later port.

## Build phases

Each phase must end in something usable (the feature's own MVI rule applies to its build). Each is
gated on reviewing the one before it.

1. ✅ **Runnable loop on one unit**: the Claude Workflow shell + gate glue (run `test_command`,
   `ruff`, writer commit + revert), driving a real MVI unit end-to-end. *Done*. The loop built its
   own config loader as the first real run.
2. ✅ **Extract config + harden**: `studio/config/implementation_loop.toml` + `studio/impl_loop.py`
   (`LoopConfig` + `load_loop_config()`), patterned on `scopes.py`, with loader tests. Plus
   `runtime_knobs()`, read by running the module as a script, so the workflow consumes the config, and the
   `/motora:forge` command. *Done.*
3. ⏳ **Cadence lab**: capture the no-editor baseline, run real units, tune granularity against the
   success/kill metric, write the result back into config. *Pending*. Only ~2 data points so far.

The documentation contract is satisfied: `CLAUDE.md` (Architecture + Implementation Loop section)
and `CLAUDE_CODE_USAGE.md` (`/motora:forge` section) document the shipped loop.

> The original Claude Workflow was launched by `scriptPath` and received JSON-encoded args.
> Current builds use the production executor described above.

## Refinement log

One Product + Engineering role iteration applied to the first draft:

- **Eng (P0):** defined the revert mechanism (writer commit → `writer_sha` → `git reset`), which
  was previously non-executable; added `writer_sha` to the handoff as the diff base + unit
  boundary + revert point.
- **Product (P0):** reordered build phases so the first milestone is a runnable loop, not a
  config-only artifact that violates MVI.
- **Product (P0):** added the Success / kill metric + no-editor baseline so the cadence lab can
  terminate.
- **Both:** relabeled the gate into machine-enforced vs agent-attested (mutation/MVI are attested,
  not enforced). Split the gate into an **entry** moment (writer *declares done* + machine checks →
  triggers the editor) and an **exit** moment (editor's authoritative `mvi_verdict` can overturn
  the writer's claim), so the writer hands off without having to "define MVI" itself.
- **Both / Simplicity:** cut mypy from the gate, cut `max_unit_iterations`, removed the
  `test_command`/`validator_checks` redundancy, dropped `behavior_preserved`, trimmed the
  three-framework portability table to one sentence.
- **Eng (P1):** added `read_scope` to bound the editor's input context (the real cost driver);
  `deliver_on_gate_fail` must leave red code uncommitted + flagged.

## References

- `studio/scopes.py:32`: `CONTRARIAN_MANDATE` (the debate contrarian's mandate; the editor's prompt
  prints the lines before its FINDING-block format, and a test holds the copies equal).
- `studio/validators/code_validator.py`: `CodeValidator.validate_implementation()` returns
  `List[CheckResult]`; `run_pytest` is `pytest -v` + path, `run_ruff` is `ruff check .`,
  `run_mypy` is `mypy . --strict`. Gate reuses the runner + ruff/pytest; aggregation is net-new.
- `studio/scopes.py`: `ScopeConfig` / `load_scopes_config()` (the config pattern to mirror).
- `studio/persona_overrides.py`, `studio/role_overrides.py`: the shallow-merge override pattern
  for prompts-as-data.
- `MVI_METHODOLOGY.md`, `AI_TDD_METHODOLOGY.md`, `TEST_DRIVEN_GUIDE.md`: the gate criteria.

## Changing the editor prompt

Edit the prompt by hand on a feature branch and, in a fresh worktree of it, run `python studio/editor_measure.py run --provider claude` and `--provider codex` from a terminal. Commit the matching measurements with the prompt change. Once measurements exist, the suite requires a matching run before the branch can pass the entry gate, and a provider whose matching runs, pooled, are over its mark must be recorded as suspended, which keeps it from editing. A suspended provider needs no matching run: it stays suspended until it is measured within its mark.
