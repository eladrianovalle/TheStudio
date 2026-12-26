# Claude Code Usage Guide

Run Studio phase debates natively in Claude Code using slash commands.

## Quick Start

```
/motora:run-phase --phase market --text "A cozy farming sim with social deduction mechanics"
```

This triggers the full advocate/contrarian loop:
1. Prepares a run directory with instructions
2. Runs the first advocate, who opens its proposal with any open questions
3. Runs a separate contrarian after the advocate finishes and the owner answers any held P0s and P1s
4. Iterates until APPROVED or max iterations exhausted
5. With `--depth full` only: generates implementation deliverables (if approved). The default lite run skips this step
6. Writes the summary, ending in a hand-off that names the next step, and finalizes the run

The **Contrarian is an editor by default**: alongside flaws and edge cases it carries an always-on mandate to cut, merge, and simplify. The advocate adds, the contrarian carves out the essence. (This mandate is off in `--mode questions`, where the contrarian instead judges whether each surfaced question is *relevant* and must not drop genuinely-open questions.)

## Available Phases

| Phase | Advocate | Contrarian | Output |
|-------|----------|------------|--------|
| `market` | Market Growth Strategist | Reality Check & Editor | Audience profile, competitor analysis, GTM plan |
| `design` | Lead Systems Designer | Scope-Creep Police & Editor | Core loop, progression, mechanics, UX |
| `tech` | Technical Architect | Senior SRE & Editor | Architecture, stack, tests, implementation |

## Options

```
/motora:run-phase --phase tech --text "Build multiplayer lobby system" --max-iterations 5
/motora:run-phase --phase design --text "A cozy farming sim" --mode questions
```

- `--phase`: Required. One of: market, design, tech
- `--text`: Required. The idea or objective to debate
- `--max-iterations N`: Cap on advocate/contrarian rounds (default: 3)
- `--mode`: Output mode: `deliverables` (default) or `questions`

## How It Works

Claude and Codex take opposite sides in every pair. `prepare` records the starting host for all iterations. Pass an assembled prompt to `debate-role --run-dir <dir> --output <role-filename>` on stdin. Each reviewer receives the proposal saved by its matching advocate. A provider failure leaves the role pending. Repeat the same command after access returns. Completed roles can be replayed from their saved response without another provider call. In a design deliverable run, write `grounding.md` in the run directory before the first launch: the board region or game files you read and the excerpt, or what evidence is missing and why. `debate-role` refuses a design role without it and adds it to every design role's prompt.

Run `STUDIO_LIVE_DEBATE=1 python -m pytest studio/tests/test_debate.py -k test_live_debate` from the Studio source checkout to exercise both directions using the signed-in CLIs in temporary projects.

### Iteration Flow

```
Iteration 1:
  Agent(Advocate) → writes advocate_1.md
  Agent(Contrarian) → reads advocate_1.md → writes contrarian_1.md

  If VERDICT: REJECTED and iterations remain:

Iteration 2:
  Agent(Advocate) → reads rejection reasons → writes advocate_2.md
  Agent(Contrarian) → reads advocate_2.md → writes contrarian_2.md

  If VERDICT: APPROVED:
    → Implementation phase
    → Summary
    → Finalize
```

### Rerun Detection

If a previous run in the same phase was REJECTED, the prepare step automatically injects that rejection context into the new run's instructions. The advocate sees what failed last time and must address those concerns.

## Decision Point Protocol

All runs (except question mode) now include inline decision point surfacing. As agents produce their output, they flag decisions that need human input using a standard blockquote format:

```markdown
> **DECISION [P0]:** Should the mechanic be real-time or turn-based?
> **Unblocks:** Core loop design — fundamentally different gameplay
> **Options:** (a) Real-time (b) Turn-based
```

### Priority levels

| Priority | Meaning | Agent behavior |
|----------|---------|----------------|
| **P0** | Blocking | Orchestrator pauses for human input before continuing |
| **P1** | Important | The owner answers before agents continue |
| **P2** | Context | Optional for the owner to answer |

Decision points are automatically injected into `instructions.md` during `prepare`. After a run completes, you can extract all surfaced decisions from agent output files using `decision_points.extract_decisions_from_run()`, which produces a consolidated `decisions.md` grouped by priority.

---

## Pre-flight Decision Collection (`--mode questions`)

Use `--mode questions` as a pre-flight reconnaissance step, a "what don't I know yet?" workflow before committing to a full deliverables run. This is especially useful when an idea is too early for specs and you need to identify the key decisions first.

```
/motora:run-phase --phase design --text "A cozy farming sim with social deduction" --mode questions
/motora:run-studio-phase --text "Add AI critique engine" --roles +product +design --mode questions
```

### What changes in question mode

| Aspect | Deliverables mode (default) | Question mode |
|--------|----------------------------|---------------|
| Advocate output | Proposals, specs, plans | Prioritised question list (P0/P1/P2) |
| Contrarian output | Critique + VERDICT | Challenge priorities, surface missing questions + VERDICT |
| Integrator (studio) | Roadmap via duel | Consolidated, deduplicated question set grouped by theme |
| Implementation step | Yes (after approval) | No (output is the question set itself) |
| Rerun context | Injected from prior rejections | Skipped (questions aren't responses to rejections) |

### How questions are structured

Advocates produce 5-15 numbered questions, each tagged:
- **[P0]** (Blocking): cannot start work without an answer
- **[P1]** (Important): answer shapes the approach significantly
- **[P2]** (Nice-to-know): refines quality but work can begin without it

Each question must name the specific decision it unblocks. Anti-generic guardrails prevent questions that are answerable from the input text or that request missing data rather than exposing hidden assumptions.

Contrarians must challenge at least 30% of questions on priority level, surface 2+ unstated assumptions, and identify 2+ missing questions.

### When to use question mode

- Early-stage ideas where you're not sure what you're building yet
- Before a full deliverables run, to identify what decisions and information are missing
- When a deliverables run keeps getting REJECTED because the input is too vague
- To generate a structured brief that feeds into a subsequent deliverables run

**Tip:** Run question mode first to surface P0 decisions, resolve them, then run a full deliverables phase. The deliverables run will still surface new decision points inline as agents encounter them.

### Metadata

Question-mode runs set `"output_type": "questions"` in `run.json`. The `DocumentValidator.validate_question_mode()` method validates question-mode artifacts (checks for >= 3 question-form lines, no verdict tokens, non-empty content).

Usage is logged to `.studio/usage.log` with the mode and depth fields for observability.

### Pause-and-Ask (Collaborative Decisions)

In deliverable runs, `debate-role` and `finalize` refuse while a P0 or P1 awaits the owner's answer; the one way to close such a run is `finalize --status stopped --handoff none`. Follow the recovery steps in `instructions.md` to record the answers. Optional P2s can be offered in the same batch.

All your decisions accumulate in `{run_dir}/decisions.md` throughout the run. Later agents read this file and treat settled decisions as constraints they cannot re-litigate.

**Example flow:**
1. Advocate writes proposal, flags P0: "Real-time or turn-based?"
2. Orchestrator pauses: "Blocking Decision: Real-time or turn-based? Options: (a) Real-time (b) Turn-based"
3. You answer: "Turn-based"
4. Contrarian reads `decisions.md`, treats turn-based as a constraint
5. Subsequent iterations build on your decision

This works in both single-phase (`/motora:run-phase`) and multi-role (`/motora:run-studio-phase`) runs. In scoped runs:
- **S1 (Alignment):** Run advocates in parallel, then run their contrarians in parallel after the advocates finish and the owner answers any held questions.
- **S2 (Depth):** Run one role at a time so later roles can use the earlier answers.
- **S3 (Polish) + Integrator:** Receive all accumulated decisions as constraints

### Clarity Scores (Adaptive Question Density)

As decisions accumulate, Studio tracks **per-topic clarity scores**, a confidence metric that controls how aggressively agents surface new decision points.

| Score | Status | Agent behavior |
|-------|--------|----------------|
| 0.0-0.4 | Needs work | Actively surface decision points on this topic |
| 0.4-0.7 | Settling | Only flag genuine new gaps |
| 0.7-1.0 | Settled | Treat as constraint, do not re-litigate |

Scores are computed from: decisions answered / total decisions surfaced, with a mild penalty for contrarian challenges. They persist across runs in `.studio/clarity.json`.

**Viewing and overriding clarity:**
```bash
# Show current project clarity
python studio/run_phase.py show-clarity

# Override a topic score (if the system has it wrong)
python studio/run_phase.py set-clarity --topic core_loop_design --score 0.9

# Reset an override (back to computed score)
python studio/run_phase.py set-clarity --topic core_loop_design --reset

# Recompute from a specific run's decisions
python studio/run_phase.py recompute-clarity --phase studio --run-id run_studio_20260319_143000
```

**Context-adaptive scoping:** Studio detects whether you're analyzing something broad ("a cozy farming sim") or narrow ("build the inventory system") and tracks clarity accordingly. Broad runs produce more topics; narrow runs focus on what that feature needs.

**Natural scope progression:** Clarity maps to scoped debate tiers:
- **S1 Alignment** (low clarity) → many decision points
- **S2 Depth** (medium-high clarity) → fewer, only genuine gaps
- **S3 Polish** (high clarity) → rare, mostly confirmations

### Shipped Features & Cross-Run Stats

The agent **verdict** (APPROVED/REJECTED) tells you what the debate concluded. It doesn't tell you whether the run led anywhere. Studio used to ask you to type that in — a 1-5 rating, a "did it ship" flag — and in five months across ten repos nobody ever did, so all of that is gone. Nothing on the dashboard is a number a person has to remember to supply.

**What replaced it:** the one question worth answering — *did this feature ship, and what did it change?* — is answered in the feature's own spec, at the moment you know it. When a spec's work is finished, `/motora:sprint-review` goes through it with you and flips it to `status: shipped` along with two more lines of its frontmatter:

```yaml
status: shipped
shipped_impact: major          # none | minor | major
shipped_changed: cut the lobby scope from 6 screens to 2
```

`stats` reads those straight off `specs/*.md` (or `.studio/specs/*.md` in a repo that pins Studio). The spec-verification test refuses a `shipped` claim while either line is blank, so the record can't quietly rot.

**Be realistic about reach:** today this is effectively a Studio-source-repo feature. Every spec in the consuming repos is still at `approved`, so those repos print one line saying nothing has shipped yet, and will keep printing it until someone flips a spec there.

**You supply nothing for the rest, either.** Every finalize writes an automatic `{run_dir}/session.json`: a judgment-free session-health record (iterations to a verdict, decisions surfaced vs answered vs assumed, clarity gained). Finalize asks you for nothing and prints no prompt.

**View the cross-run dashboard:**
```bash
python studio/run_phase.py stats                # all runs
python studio/run_phase.py stats --phase studio # one phase
python studio/run_phase.py stats --json         # machine-readable
```

Example output:
```
Studio Cross-Run Stats
Total runs: 12
  By phase:  design=3, market=4, studio=4, tech=1
  By status: COMPLETED=11, PENDING=1

Verdicts (agent):
  APPROVED=8  REJECTED=3  UNKNOWN=1
  Approval rate: 73% (of decided runs)

Shipped features (from specs/):
  10 spec(s) at status: shipped
  Impact:  none=0 minor=6 major=4
  Recent changes:
    [retire-volunteer-metrics] deleted every dashboard number a human had to type in
    [doc-parity-tests] a new CLI command can no longer ship undocumented

Decision points:
  41 total — P0=6 P1=18 P2=17
  Answered: 33/41 (80%)

Session health (auto-measured at finalize):
  12 finalized session(s) on record
  Assumed-P0 rate: 17% (blocking questions the session guessed on)
  Convergence: median 2 iterations, 42% of sessions hit a rejection (both extremes are smells)
  Clarity gain: +0.28 mean (before -> after)

Usage (prepare log):
  12 prepares — design=3, market=4, studio=4, tech=1
  Modes: deliverables=10, questions=2
  Scoped: 4 / Flat: 8
```

A repo with no shipped specs sees one line instead of that block: `No shipped features recorded yet — a spec gains a line here when its frontmatter says status: shipped.`

**The fine-tuning loop:** `stats` surfaces *where* the system underperforms (assumed P0s, runs that never converged, unanswered decisions, features that shipped to no effect). Use those signals to adjust the knobs that actually shape runs: phase/role personas (`.studio/personas.toml`, `.studio/roles/*.json`), scope budgets (`.studio/scopes.toml`), and clarity thresholds. There's no model to train; calibration is judgment-driven, and what shipped is the evidence.

---

## Cross-Repo Usage

Studio can be invoked from any external repository. Artifacts land in the calling repo, not in Studio.

### Setup: the Studio plugin (`/motora:*`)

A repository that pins a release in `.studio/VERSION` gets its slash commands from the Studio plugin for Claude Code; nothing is copied into the repository. Add the Studio repository as a plugin marketplace, install `motora` at user scope, and the commands appear in every repository as `/motora:run-phase`, `/motora:spec`, `/motora:forge` and so on. Each one asks the pinned release for its prompt (`motora prompt <name>`), so two repositories pinned to different releases each run their own.

```bash
claude plugin marketplace add eladrianovalle/TheStudio
claude plugin install motora@motora
```

Claude Code does not update plugins from this marketplace by itself. After a new Studio release, run `claude plugin marketplace update motora` and `claude plugin update motora@motora` and restart the session to pick up a new command or hook, or turn on auto-update for the marketplace in `/plugin`.

`/motora:studio-setup` is the first command to run in a new repository. It runs `motora where`, pins the repository with `motora init` when it has no pin, and then configures it; with `--status` in a repository that is not set up it only says so and writes nothing.

Outside Claude Code (a terminal, CI, Codex), follow the `motora` convention in the bridge doc: run `motora <arguments>` through the launcher, and run `motora prompt <name>` to read a command's instructions.

The first run in a repository creates `.studio/output/` and `.studio/knowledge/`, and writes `docs/studio-bridge.md` from the bridge template.

### Migrating a legacy install

A repository set up by the old installer holds a copy of Studio under `.studio/source`, command files under `.claude/commands/` and `.claude/workflows/`, a JSON `.studio/VERSION`, and hooks in `.claude/settings.local.json`. That installer, its `/studio-update` command and the bare command names (`/forge`, `/spec` and the rest) are gone. Run `motora migrate` inside the repository to move it to a pin.

`motora migrate` writes the pin first, then retires the old hooks and deletes the installed files you have not changed; your specs, runs, overrides and `CLAUDE.md` are never touched. `.studio/source` itself stays: migrate deletes only files the installer listed in `.studio/MANIFEST.json`, and the installer never listed its copies of `finish_check.py` and `command_guard.py`, nor the `__pycache__` folders Python wrote there. They are reported under `kept_unknown`; once migrate reports `migrated`, nothing runs them, so delete them by hand. `motora migrate --dry-run` prints what a run would delete, keep and wait for, and writes nothing.

**It takes two runs, in every repository.** The first run writes the pin and retires the old hooks it can, but deletes nothing: it waits until the plugin's own guard has run once in this checkout, whether or not the repository had the old command guard. So run `motora migrate`, then let a Claude Code session in the repository run any `git` or `gh` command, then run `motora migrate` again. The first run reports `pending` with `plugin_guard_observation` in `waiting_for`; the second finishes. Until it is done, the session brief says what the migration waits for. If something makes `motora migrate` refuse, such as a `.claude/settings.local.json` that is a link, the brief names the refusal and how to fix it instead.

The second run also stays `pending`, and deletes nothing, while something of yours still depends on the legacy copy:

- **A command or workflow you changed** in `.claude/commands/` or `.claude/workflows/`: delete it, or restore the bytes Studio shipped.
- **A command or workflow you wrote yourself** that names `.studio/source`, `run_phase.py` or a shipped command or workflow by its whole path or file name: there are no shipped bytes to restore, so edit it to use the `/motora:` commands, or delete it. A link there counts too when it points at a file migrate would delete, or is a linked folder holding such a command.
- **A hook migrate does not recognize** whose command names `.studio/source`, such as a SessionStart hook an older installer wrote in another form: migrate leaves it alone and lists it under `settings_unrecognized` and `waiting_for`. Edit or remove it in `.claude/settings.local.json` by hand.

Then run `motora migrate` again.

**Fix by hand what migrate never edits.** It does not change `CLAUDE.md` or `docs/studio-bridge.md`. A line in either that names `.studio/source`, such as the old pointer to `.studio/source/docs/DESIGN_BOARD.md`, stops working once migrate deletes the file it names: point it at the release this repository pins (`motora where` reports where it sits) or remove it.

**If it refuses with `pin_ignored`,** git ignores `.studio/VERSION`, so the pin could not be committed, and the run prints the fix. Git cannot re-include a file inside an ignored directory, so if a rule ignores `.studio/` as a whole, change it to `.studio/*` and add `!.studio/VERSION` after it. `git check-ignore -v .studio/VERSION` names the rule, which may be in `.git/info/exclude`.

Until a legacy repository migrates, the plugin's hooks do nothing there and its commands tell you to migrate.

### Explicit artifact routing

Use `--artifact-root` to force artifacts to a specific location:
```bash
python "$STUDIO_ROOT/run_phase.py" prepare --phase market --text "..." --artifact-root /path/to/target
```

Or set `STUDIO_ARTIFACT_ROOT` as an environment variable.

Priority: `--artifact-root` flag > `STUDIO_ARTIFACT_ROOT` env > `STUDIO_PROJECT_ROOT` env > cwd-based detection.

### The session brief (automatic, at session start)

You don't have to go looking for work an approved spec planned and nobody built. The Studio plugin
registers a **SessionStart hook**. At the start of each
Claude Code session it runs `check-updates`, which has five things it might tell you — and says
nothing at all when it has none of them. It never checks for a newer Studio: a pinned repository
changes release when someone edits `.studio/VERSION`.

**1. A migration is unfinished.** In a pinned repository where `.claude/settings.local.json` still
holds a hook the old installer wrote, or `.studio/MANIFEST.json` is still there, one line says what
the migration waits for: `motora migrate` to retire a hook it recognizes, you to remove one it does
not, a git or gh command run through the plugin's guard, or the commands you customized. When
migrate would refuse to run here, the line names the refusal and its fix instead. See
[Migrating a legacy install](#migrating-a-legacy-install).

**2. Something this repository owes.** It works out everything unfinished — a unit an `approved`
spec planned that nothing built, a spec whose work is all done while its frontmatter still says
`approved`, a spec whose promised evidence is past its date — and names **one**: the most important,
with the command that discharges it or, when it is an edit, what to change. It says how
many there are in total and never prints the list. Nothing is stored: it re-derives the answer from
your specs and your git log every time, so it can never hold a stale "done" nobody can see is wrong.
For an unbuilt unit the two ways to make it stop are to build it, or to open a PR adding a line under
that unit in the spec:

```markdown
- **Dropped:** 2026-09-18 — superseded by `the_other_unit`.
```

Both the date and the reason are required — a bare "dropped" is a way to silence the nudge without
deciding anything. A unit someone built without `/motora:forge` has no `writer:` commit to find, so
say which commit built it instead:

```markdown
- **Built by hand:** 733efd5 — built before /motora:forge read this plan.
```

The unit then counts as built once that commit is in the repository, and as merged once it is on the
default branch. A commit id the repository doesn't have leaves the unit unbuilt. A spec left at `approved` with all its work done points at `/motora:sprint-review`, which
reviews every finished spec with you and flips the ones you approve in one pull request; leave its
frontmatter alone until then. Built work is
read from **all** branches, unmerged ones included, so a teammate who hasn't fetched can see a
different count. For the whole list, including work that was built without any spec planning it, run
`python studio/run_phase.py stats`.

**3. Specs that break the convention.** When `check-specs` would report anything about your specs —
an unknown `status`, a missing or expired evidence promise, a shipped spec with no outcome lines, a
Build Plan in the wrong shape, a `unit_id` two specs share — the brief adds one sentence with the
number of problems and specs, the first spec's path, and the command that prints them all. Nothing
here blocks anything in your repository; it is a report.

**4. The packs this repository uses.** When `.studio/implementation_loop.toml` declares a pack, the
brief names the pack's doc by a path you can open from the project root, so an agent reads it before
building an asset. If the last `check-packs` run found problems, it adds how many and the first one,
read from the result that run saved; it never runs the asset command itself. A `[packs]` table
Studio cannot read is reported the same way.

**5. Engine facts that have fallen behind.** When the repository keeps a fact sheet at
`.studio/engine-facts.toml` and a version it records no longer matches `package.json` or
`package-lock.json`, the brief names each such package, the version now locked and declared, and the
ids of the facts last verified against another version. It reads those three files and runs nothing.
It says nothing without a sheet, while every recorded version holds, or when the sheet or lockfile
cannot be read; `motora check-engine-facts` is the command that explains an unreadable one.

- **Quiet and cheap.** It uses no network; the unfinished-work part is a single `git log` with a
  five-second ceiling. It never changes your files, and can never slow down or break a session —
  if anything goes wrong it just stays silent. Each part is guarded separately, so a spec or a
  `[packs]` table it can't parse can't take the other parts down with it.
- **Not latched.** The obligation line names the same thing every session until somebody
  discharges it or closes it on purpose.
- **Turn it off.** An empty `.studio/update-check.off` file silences the whole brief.
- **One caveat worth knowing.** The brief runs only where the Studio plugin is installed. A teammate
  who clones your project without the plugin gets no brief and no error.

### The finish-check (automatic, at the end of a turn)

The plugin registers a second hook, separate from the session brief above and with its own
switch. This one runs at the *end* of a turn, and it **holds the first stop open once** unless the final
message is under 600 characters. It hands the assistant one paragraph asking it to re-read the
message it just wrote for work it said it would do and then didn't — work nothing was blocking — and
the turn continues. Then the second stop goes through, so a turn is never held up more than once.
The paragraph arrives as a refusal of the stop (`decision: block`), so Claude Code shows "stop hook
reported a problem" each time it fires. Handing it over quietly as the Stop hook's `additionalContext`
was tried and measured: the assistant acted on the quiet paragraph far less often, so the refusal came
back (`specs/finish-check-context-channel-eval-results.md`).

Holding the turn open is the whole mechanism. The instructions telling an assistant to finish what it starts live
in `CLAUDE.md`, which it reads *before* the work, when the loose ends are still hypothetical. The
finish-check asks at the one moment they are concrete and countable.

- **What it costs.** One extra model round-trip on most turns, in every repo, forever. That is not
  small, and it is worth deciding on deliberately rather than discovering later. The one saving is
  length: a final message under 600 characters goes through unchecked, because across 731 checks
  those turns almost never turned up deferred work. It never reads the message for meaning, because a
  keyword matcher is a worse judge of what was left undone than the model re-reading its own session.
- **Turn it off** without touching the session brief: an empty `.studio/finish-check.off` file
  disables it for that repository.
- **Reword it for one repo.** Write the paragraph you want in `.studio/finish-check.txt`. Studio
  never writes that file and never overwrites it; when it is missing, empty or unreadable the shipped
  paragraph is used instead, and that shipped one improves with each release.
- **Before you roll it out, remove any global registration.** If you wired this hook up by hand for
  every project — a `hooks.Stop` entry in `~/.claude/settings.json`, which is how it ran before
  Studio shipped it — delete that entry *first*. Otherwise both copies fire on the same stop: two
  processes racing the same marker file, one writing it while the other reads it and deletes it.
  Nothing spots the global one for you, so it has to go by hand.
- **Where it lives.** The plugin registers it and it runs from the pinned
  release, reading `.studio/finish-check.txt` and `.studio/finish-check.off` in the repository the
  session is working in, or in the main worktree when a linked worktree has no copy. Customise the
  paragraph, not the script.
- **It can't break a session.** Every path that isn't a clean "block this once" — unreadable input,
  an unwritable temp directory, any unexpected error — lets the stop through and exits 0.

Design and rationale: `specs/shipped-finish-check.md`.

### The plugin's hooks (pinned repositories)

The Studio plugin registers the hooks below, and each runs the release pinned by the repository the
session is working in. That is the directory the hook runs in, so a session that enters a linked
worktree gets that worktree's pin, messages and policy. Outside a pinned repository, and in a legacy
install, every one of them does nothing.

- **Session brief** and **finish-check**: described above.
- **Command guard.** Runs before every `git` and `gh` command and applies the rules in
  `.studio/guard.toml`, or the main worktree's when a linked worktree has none. It fails closed: when
  the plugin's launcher is missing, `python3` is not on `PATH`, or the pinned release cannot be
  fetched within a few seconds or cannot run, the command is stopped with a `Studio guard` message instead of going through
  unchecked; any `motora` command, such as `motora where`, caches the release. After each verdict it
  writes `studio-guard-observed` in the worktree's git directory, naming the release and that git
  directory, as the record that the guard works there. A checkout of a commit from before the pin
  keeps the guard: it runs the release that record names, in that worktree or the main one.
- **Board capture.** Runs after an MCP tool call, only when `.studio/board.json` exists.

`/motora:forge` roles run none of these: the host sets `STUDIO_FORGE_ROLE=1` in each role's environment and
the launcher's `hook` exits at once when it is set. Roles keep the command guard through a hook the
host writes into each Claude role's own settings, so a role still cannot switch its loop's branch or
open a pull request against the wrong base.

## Artifacts

When running from the Studio repo, outputs go to `studio/output/<phase>/run_<phase>_<timestamp>/`.
When running from an external repo, outputs go to `<repo>/.studio/output/<phase>/run_<phase>_<timestamp>/`.

```
run_market_20260307_143022/
  instructions.md    # Generated by prepare
  run.json           # Run metadata
  advocate_1.md      # Advocate proposal
  contrarian_1.md    # Contrarian review + verdict
  advocate_2.md      # Revised proposal (if rejected)
  contrarian_2.md    # Second review (if needed)
  implementation.md  # Deliverables (after approval)
  summary.md         # Run summary
```

## Manual Steps

If you prefer manual control over the process:

```bash
# 1. Prepare
python "$STUDIO_ROOT/run_phase.py" prepare --phase market --text "your idea"

# 2. Use the debate-role command in instructions.md for each advocate and contrarian

# 3. End summary.md with a ## Hand-off section, then finalize with the matching kind (spec, note or none)
python "$STUDIO_ROOT/run_phase.py" finalize --phase market --run-id run_market_... --status completed --handoff note
```

## Studio Phase (Multi-Role)

For multi-role studio phase runs with role packs and integrator duels:

```
/motora:run-studio-phase --text "Add AI critique engine" --roles +marketing +engineering
```

Options:
- `--text`: Required. The objective for the multi-role debate
- `--role-pack <name>`: Pod preset (default: studio_core)
- `--roles +role -role`: Include/exclude roles from the pack
- `--max-iterations N`: Cap per-role advocate/contrarian rounds (default: 3)
- `--mode`: Output mode: `deliverables` (default) or `questions` (see Question Mode above)
- `--no-scopes`: Flat mode — every role runs at full depth, sequentially, with no tiers

By default the debate runs in three scoped tiers: **alignment** (all roles, short, parallel) → **depth** (per-role, full, sequential) → **polish** (one consolidated cross-discipline reviewer, short, 1 pass). An Integrator duel then synthesizes the cross-functional plan. Tier budgets come from `scopes.toml` (override at `.studio/scopes.toml`); see `ARCHITECTURE.md` section 4 for the scoped flow and its file naming. See the [command file](../commands/run-studio-phase.md) for full details.

### Project-Local Role Overrides

Customize base manifest roles per-project by placing JSON files in `.studio/roles/<role_name>.json`:

```json
// .studio/roles/engineering.json
{
  "advocate_focus": "Focus on Next.js App Router and static export architecture.",
  "deliverables": ["Route structure validation", "Static export compatibility report"]
}
```

Override keys replace the base; unspecified keys inherit from the manifest. Valid keys: `title`, `advocate_focus`, `contrarian_focus`, `prompt_doc`, `deliverables`, `escalate_on`. Applied overrides are logged in `run.json` under `studio_roles.role_overrides_applied`.

---

## Implementation Loop (`/motora:forge`)

In a pinned project, run
`motora forge --spec <slug> --unit <unit_id>`
to build using the current host as writer and the opposite runtime as editor. In the source checkout
`python studio/run_phase.py forge` does the same. Set `--runtime` to select the starting host explicitly.
Forge reads the editor's pin from `[editor]` in `implementation_loop.toml`. The defaults are
`claude_model = "opus"` and `codex_model = "gpt-6.2-sol"`. Use `--editor-model` to override the
selected provider's pin for one run. The writer uses its runtime's default unless you supply
`--writer-model`. Any pin requires matching runtime evidence. Add `--plan` to inspect the target
branch, selections and criteria without starting either role. Forge refuses, under `--plan` too and
before either role starts, an editor whose provider is suspended for being over its measured mark (see
"Measuring the forge editor"), however that editor was chosen. The refusal names the provider and the
runs it was suspended on, and says when they were measured on an earlier editor prompt; build with the
other editor by naming it in `--editor-runtime`, or the suspended one in `--runtime`.

A build requires Node.js and the authenticated CLI for each enabled runtime. The
host starts a fresh context for each role, runs the configured tests in the worktree
and reports the last verified checkpoint. Claude writers and editors load the project's shared and local settings.
A Claude writer's or editor's Bash commands run inside Claude Code's sandbox. It can edit project files
and start local servers for observation. Install dependencies before the build because the sandbox
blocks internet access and the role denies WebFetch. The sandbox needs operating-system support
(Seatbelt on macOS; bubblewrap and socat on Linux); if it cannot start, the Claude role fails rather
than running unsandboxed.
Each attempt records the two role selections,
observed model identities when available, and stage outcomes under
`.studio/output/impl_loop/<unit_id>/`.

A refused Bash action is recorded as repository policy. By default, `[loop] refusals = "allow"`
lets a completed role deliver its work. Set `refusals = "strict"` in that table to stop on a
policy refusal. The attempt lists settings files that could contain a relevant rule or hook.

A refused role with an unusable reply, or a writer that reports being stuck, gets one retry from
the last verified commit. The host keeps the first attempt and identifies any writer stash in the
retry prompt. A valid negative review stands. Protected paths and unverifiable edits require
operator attention.

After an unsuccessful run, follow the resume recipe on stderr. If it includes a check command,
run that command on its own and read its result. When the host made commits, the guarded restart saves the
stopped tip on a branch, checks the current branch and tip, and runs `reset --keep` to the original
base before relaunching. If the guard or reset fails, the recipe prints `not resumed`.

The Claude Code `/motora:forge` command calls the same portable host.

Brings the advocate/contrarian cadence into **implementation**, the writer/editor analogue of the planning-phase debate. One agent writes a complete unit; a fresh editor agent refines it; then it's delivered.

```
/motora:forge Users can create and view a profile (hardcoded storage)
/motora:forge --spec unit-acceptance-criteria --unit criteria_contract
```

The host resolves the unit and verbatim criteria, checks the worktree and branch, and starts the writer. It runs the routed tests on the writer's changes before committing a passing checkpoint. The other provider receives the writer's handoff, diff and criteria. The host tests the editor's changes and can restore the verified writer checkpoint if an edit breaks a gate. The attempt records each grade, its evidence, reviewer concerns and the final checkpoint. An unverified or failing criterion flags the unit. The final check commits the delivery record at `.studio/deliveries/<unit_id>/<attempt>.json` when the delivered tree still matches. The record survives a squash merge. You can run the same forge command again after a flagged delivery with a clean checkout and a finished check.

With `--work-dir` the worktree is validated before the loop starts. The host reports `missing`, `not-a-worktree`, `different-repo` or `unquotable` for an invalid path. Both CLIs and their tests start in the selected worktree. A linked worktree limits the blast radius of edits. The worktree must pin the release that is running: if its `.studio/VERSION` names another tag, `/motora:forge` prints `motora: pin_mismatch: running <a>, target pins <b>; run /motora:forge from <target>`, exits 2 and launches nothing. A worktree with no pin, a legacy install or a malformed `.studio/VERSION`, often one on a branch cut before the pin, gets the same refusal with what fixes it: merge the commit that pinned Studio into its branch, run `motora migrate` there, or make the pin one tag. In Studio's own checkout, a linked worktree keeps its `studio/` layout and its writer runs that worktree's own `studio/run_phase.py`. When they match, the host, its gate and both roles run with `STUDIO_PROJECT_ROOT` set to that worktree, so they read its `.studio/` overrides and write only under it.

**Config**: `implementation_loop.toml` (override at `.studio/implementation_loop.toml`): `mandate = "off"` stops Forge at preflight; `read_scope` and `output_budget` tune the editor. `motora forge` reads the knobs from that file, and `motora forge --plan` prints them without starting anything.

**The gate commands come from your repository's own file, and from nowhere else.** Studio ships no `[gate]` table and works nothing out at run time: `.studio/implementation_loop.toml` is the one thing that says how `/motora:forge` gates this repo, and a `[gate]` key you leave out of it is empty — never another language's default. If that file isn't there, or its `test_command` is blank, `/motora:forge` **refuses to start** and says which of the two it is, names the file, and gives the exact lines to write — instead of running a command that was never going to work here and failing your unit for a reason that has nothing to do with your code. Set `[gate] test_command` — plus `static_checks`, `require_mutation_check`, `mutation_command`, `observe_command` if you need them — in that file. `static_checks` holds **commands**, not tool names: every one of them runs and they all have to pass. Write `{paths}` where you want the paths the unit is scoped to substituted in (`"ruff check {paths}"`), and leave the token out when the command already names its own target (`"make lint"`, `"npm run lint"`) — that one runs exactly as written. A leftover bare name like `"ruff"` is refused at load, with the line to write instead, rather than quietly running nothing. `/motora:studio-setup` always leaves that file behind, so the commands are somewhere you can read and edit them: filled in from your repo's marker files when it recognises the stack — `pytest -q` + `ruff check {paths}` for a Python project, `npm test` + `npm run lint` for a Node one that declares those scripts — and blank when it doesn't, every key the wizard writes present (it does not write the optional `observe_command`), with the sentence saying what it found and why it's no help, and a marker on the one line you have to write. The mutation gate is the one thing it will not assume for you: `mutmut run` is written either way, but `require_mutation_check` is turned on only if your repo sets mutmut's `paths_to_mutate` — without that, `mutmut run` goes looking for a `src/` directory you may not have and fails your unit over its own configuration. Everywhere else the gate is off and the file tells you what to add to switch it on. That guess happens once, at setup, where a wrong one costs you an edit rather than a mis-gated build. It signs the first line so a later run can tell its own untouched template from your file, and it never overwrites one you already wrote.

**Letting `/motora:forge` look at the running product (`[gate] observe_command`).** Optional; empty or absent means off, and `/motora:forge` never refuses over it. Set it to your repo's own command that captures the running product, say a screenshot of a named scene or a timing readout, and both agents are told to run it: the writer while it builds, the editor while it grades. The agent appends arguments it reads from your repo's docs (usually its `CLAUDE.md`), so say there which scene or state to load and how. The command observes the checkout it runs in and must not hard-code a project path; it prints readouts plus absolute paths to the files it wrote, which the agents open, and it writes those files **outside the checkout** (anything inside would be committed, or vanish with a worktree). Exit 0 means it observed. The editor may then pass a player-visible criterion from a picture, naming the image's path in its evidence; a capture the unit broke is `fail`, and a command that could not run is `unverifiable`. Neither agent may commit what the command wrote. Studio never writes capture code or compares images. Four things to know before you rely on it: a "before this unit" capture is taken in a fresh worktree that starts **cold**, so a game engine's first import can blow the agent's command time limit and grade `unverifiable` unless your docs give a cached method; an engine editor a person has open on the same project can **lock** it and fail the capture the same way; captures **do not keep themselves**, since a path outside the checkout is often a temporary folder, so keeping the picture a grade names is your repo's job; and if the key is later removed or its command breaks, criteria written for it grade `unverifiable` and the unit ships flagged.

**Letting the host record the product for the editor (`(observe: ...)` markers).** An editor in a sandbox often cannot draw your game: a browser in the Codex sandbox gets no WebGL context. So a spec can mark a player-visible criterion, and the portable `/motora:forge` host, which runs outside any sandbox, records it for the editor. End the criterion with ``(observe: `<arguments>`)``, for example ``- [ ] The title screen shows the logo above a Start button (observe: `title --seconds 3`)``; `motora forge --spec <slug> --unit <id> --plan` shows the arguments it read as `acceptance_captures`, and a marker it cannot read refuses the launch. To adopt it, make your `observe_command` honour one environment variable. When `STUDIO_CAPTURE_DIR` is set, the command starts the product fresh, plays the scenario its arguments name, and writes into that directory at least two frames over time, a console log, and a `capture.json` manifest listing them with an `end_state` object of your choosing (the exact shape is in `IMPLEMENTATION_LOOP_SPEC.md`, "Host captures for marked criteria"). When it is not set, the command behaves as before. The host runs it once per marked criterion after the writer's commit, kills anything it left running, and gives the editor the frame paths; the editor must cite one in a pass. If the editor changes the code, the host records again on the changed code and a read-only assessment grades those criteria, so a fix can earn its pass. Three things to know: the command must leave nothing visible in the checkout, or the run stops and names the files; each capture starts cold and has 15 minutes; and the recordings are kept under `<git common dir>/studio-captures/` and never pruned, with a `record.json` per run that says whether each capture worked, what the criterion was graded, and what the run cost in tokens. Criteria without a marker work as they always did.

**Failing code written for an older engine (`motora check-engine-facts`).** If your repository keeps a fact sheet at `.studio/engine-facts.toml`, add `"motora check-engine-facts"` to `[gate] static_checks`. The check scans for superseded APIs and checks whether the change introduced version drift. It compares the working tree to `HEAD` by default. Pass the starting commit as `--base` when checking changes already committed. When a `static_checks` entry ends with the word `check-engine-facts`, `/motora:forge` also runs Studio's own copy of the check once more after the editor, from the commit the unit started on, so a version bump the editor added fails the unit with `facts-failed`. A bump committed before the unit started still only warns. See [the engine facts guide](../packs/game/ENGINE_FACTS.md) for the sheet format and how to act on each result.

Full design, gate semantics, and portability rationale: [`IMPLEMENTATION_LOOP_SPEC.md`](IMPLEMENTATION_LOOP_SPEC.md).

## Drawn Boards (`motora frames`)

A board whose `.studio/board.json` declares `"adapter": "scene"` is a drawing, and `motora frames` reads
and writes it from the terminal. Every answer comes from the commit `HEAD` names. The arguments of each
step are in `studio/docs/API.md`.

- **See where things stand.** `motora frames list` prints every frame and unit with its state and whether
  it is held. `motora frames next` prints what each one waits for and whether a person or an agent takes
  that step; an agent does only the steps marked for an agent, and every review is a person's.
- **Give a frame its units.** A spec names its frame with a frontmatter line `frame: <frame id>`. Each
  Build Plan unit that is not dropped then shows under that frame as `unit.<unit_id>`, and reads
  `delivered` once `/motora:forge` has published a delivery whose criteria are the spec's.
- **Review.** `motora frames show <address>` prints the evidence and the basis. Decide with
  `motora frames decide <address> approve --on <basis>`, or `send-back "<why>"`. Approving the last open
  part of a frame also approves that frame when you hold its sign-off.
- **Change something already marked ready.** A frame is held from the moment it is marked ready, so
  `motora frames save` refuses an edit to it. Run `motora frames change <frame id>`, edit and save, then
  end the change with `send` (it needs building) or `accept` (it does not). `motora frames check` fails
  when a held frame was changed or deleted in a commit that did not go through `save`.
- **Builds in a checkout of their own.** A tool that runs a build in a second checkout passes
  `--build <frame id>=<checkout>` to every write in the design checkout, once per unmerged build, and
  `--design <checkout>` to every write in the build checkout. Without them each checkout follows its own
  commits, and a change made past a running build shows up after the merge as a change still waiting.
- **Build the ready work.** `/motora:board` prints `motora frames list` and the next steps.
  `/motora:board build` then does every step `motora frames next` marks for an agent, and
  `/motora:board build <address>` does them for one frame or unit and what is under it. It takes a ready
  frame, runs the forge lines in plan order and stops at the first that exits non-zero. A step that waits
  for a person is reported and never done, so a frame with an open question or an open change is left
  as it is and picked up by a later run. It reads the steps from one commit that joins the default
  branch, your checkout and what an earlier build of the same address pushed, so it sees the same board
  whichever checkout you start it in; when nothing is an agent's to do it puts your checkout back as it
  was. A spec whose pull request has merged while it still says `draft` is approved as the first commit
  the build branch (`build/<address>`, or `build/board`) adds to the default branch; an unmerged one
  stays your step. A local build branch holding commits found nowhere else stops the run and is never
  deleted. Before each push it runs `motora frames check`; it opens a draft pull request, or adds to the one
  still open for that branch, writes a `link` to it on each frame it worked on and pushes again, so the pull
  request holds its own link. A taken frame with no spec is handed to `/motora:spec` from the default branch
  with its id and intent, and its units are built by a later `build` once that spec has merged.
- **Spec a frame.** `/motora:spec "<feature>" --frame <frame id>` reads the board through
  `motora frames list` and then `motora frames show`, and writes the line `frame: <frame id>` into the
  spec. When the frame has a sent change waiting, it also writes
  `motora frames link <frame id> --kind spec --ref <spec path> --re <the sent change's event id>` on the
  spec's branch, which is what tells the board that the change's work is planned.

## Finding Code in the Repo

`/motora:forge` and `/motora:spec` carry the same rule. If the repo has a code index or symbol search, the agent uses it to **locate** code before grepping or opening files blind. But an index entry is a summary some tool wrote, and it can lag the file it describes — so the index only says *where*. The agent opens the real file at the line it was handed and quotes what it reads there. An index summary or an inlined source excerpt is never accepted as the quote; a quote taken from a summary counts as `(unverified)`, which the contrarian's own confidence rules already push to the bottom and drop unless it would be fatal.

Studio names no particular tool and installs nothing. Your repo supplies the index and names the command in its own `CLAUDE.md`. A repo without one behaves exactly as it did before — the instruction has nothing to point at.

## Utility Slash Commands

In addition to phase runners, these slash commands are available:

| Command | Purpose |
|---------|---------|
| `/motora:spec` | Maps a feature's architecture into an approved, source-of-truth spec before you build it. With `--frame <frame id>` on a drawn board it plans that frame ([Drawn Boards](#drawn-boards-motora-frames)). Runs a discovery-forward, single advocate/contrarian `tech`-phase pass — scope-paced as an alignment scope (the first advocate opens with the architectural unknowns, and the owner answers them before anyone else launches) then a depth scope (pressure-tests and finalizes the design) — then synthesizes one document that explains the feature in plain language *and* build-ready technical detail with a Mermaid diagram. The run **ends by pushing the spec as a pull request** at `status: draft` — that PR is the review, merging it is the approval, and the status flip is the first commit on the branch that builds the spec's first unit, never a pull request of its own, so a document never claims approval in the change that requests it. The PR body carries what the debate *rejected* and why, which is the part that keeps a settled question from reopening later, and the list of files the spec names, which `spec-drift --pr-body` writes so a reviewer sees any name that matches no file. Once merged it lives (tracked) under `specs/` (or `.studio/specs/` in a consuming repo), linked to its ticket. Its **Build Plan is a contract, not a summary**: every unit gets a snake_case `unit_id` and three-to-six checkable acceptance criteria, which is what `/motora:forge --spec <slug> --unit <id>` reads and grades the built unit against. Every spec also carries a `## Verification` section naming, up front, the pass criterion that shows the feature does its job where it is used, which passing tests do not show, and approval creates a `<slug>-eval-results.md` sibling for the evidence. Until that file is filled in, the spec stays `approved` and nobody may call the feature working; flipping it to `shipped` with placeholders left in — or with one of that file's headings dropped or left unanswered — fails CI. Approval also writes a `verification_due` date 30 days out, and once that date passes with the evidence still blank CI fails too — until you record what you found or move the date. Args: feature text, `--ticket`, `--id`, `--max-iterations` (default 2), `--plan`. |
| `/motora:smoke` | Stands up a live, running version of whatever the repo builds so you can hand-test it (web app on a URL, game in Play mode, service on a port, CLI). Stack-agnostic: self-detects how to run the project, or reads `.studio/smoke.toml` to pin the exact setup/build/launch, readiness check, and golden path. |
| `/motora:create-verification-skill` | Run once in a repo whose running product agents can't yet drive, typically when `/motora:forge` editors grade player-visible criteria `unverifiable`. It studies the repo, seeding read-only from `.studio/smoke.toml` and `[gate] observe_command --help`, and writes a verification skill (Launch, Doctor, Drive, Evidence, Cleanup, Helpers) plus a feature map of 3-5 features into `.claude/skills/verify-<app>/`. It adds one line to your `CLAUDE.md`, outside Studio's block, naming the files agents should Read before verifying anything a user sees, hears or runs. It proves the skill once in a fresh `git worktree`, with evidence kept outside the checkout, and replies with a fixed hand-off saying what it proved. Nothing is committed: you review the files and land them as one PR. It refuses when a `verify-*` skill already exists. Only you can start it (`disable-model-invocation: true`). Adapted from Lauren Tan's pstack (MIT); the notice travels inside the command file. |
| `/motora:maintain-verification-skill` | Keeps a verification skill and its feature map honest as the product changes. From a fresh worktree of `origin/main`, it reads every feature from source with read-only agents, drives every feature live, and fixes doc drift and harness gaps inside the skill's own directory, never product code. Broken product behavior is reported, not fixed. It ends `clean` (nothing to ship), `changed` (one ready-for-review PR on a `verify/maintain-<date>` branch) or `blocked` (it says why, including when an earlier maintenance PR is still open), and its last line is always `OUTCOME: clean|changed|blocked — <one line>`. Run it by hand or daily; see [Keeping a verification skill current](#keeping-a-verification-skill-current). Only you can start it (`disable-model-invocation: true`). Adapted from Lauren Tan's pstack (MIT); the notice travels inside the command file. |
| `/motora:unstale` | Comprehensive staleness audit: aligns all docs, code comments, memory, and project tracking to current reality. Stack-agnostic: self-detects Rust/Unity/Node/Python/Go from marker files, or reads `.studio/unstale.toml` to pin exact snapshot commands and audit globs. |
| `/motora:detest` | Audits the repo's test suite against AI-TDD methodology; finds anti-patterns, fixes them. |
| `/motora:offload` | Analyzes CLAUDE.md for content safe to move to companion docs, with canary token verification. |
| `/motora:handoff` | Writes the *state* of the work in flight to a small note in the repo, so a thread survives a `/clear` and can be resumed from something precise instead of an auto-summary. Two modes: `/motora:handoff [note]` saves (or overwrites) the note, tells you it's safe to clear, and ends with the exact `/motora:handoff resume <slug>` line to run later; `/motora:handoff resume <slug>` resumes that thread. A save **verifies reality first** — `git status`, branches, open PRs, the files it claims changed — because a note recording what was merely believed sends the next session confidently in the wrong direction. The note lands in the repo's own home for durable notes if `CLAUDE.md` names one, else `.studio/threads/<slug>.md` in a consuming repo, else `threads/<slug>.md` in the Studio source repo. |
| `/motora:message-draft` | Drafts a message you will paste and send yourself: a chat reply, a channel update, a PR comment, an email. Bottom line up front: two header lines, `Point:` (one sentence) and `Ask:` (one action, or `none`), then a lead carrying both, at most three bullets of evidence and a link, in 150 words or fewer. `--to slack\|discord\|github\|plain` sets the paste-safe formatting; every platform is held under 2,000 characters, the most one Discord message holds on a standard account. The draft is saved to `~/.studio/drafts/`, outside every repository, and checked by `motora lint-message`, which works in any directory (outside a Studio project it runs the release the launcher recommends, the one that served the command) and flags a missing header, length, formatting the paste would break, filler phrases and em-dash habits. It hands over the file's path, so copying never picks up the terminal's line breaks. It never sends anything. |
| `/motora:correct` | Run `/motora:correct` right after you correct an agent, with the correction in your words, or with no argument to sweep recent commits, reverts and REJECTED review comments for mistakes that happened twice. It names each mistake as one rule, looks it up in the rule table your instruction file names (Studio's is `studio/tests/test_enforced_rules.py`; a repo that names none gets a table kept in its instruction file), fixes it at the strongest level that works (a design that rules it out, a refusal in code ending with `Fix:` and `See <file>`, a test, prose last), shows the new check red on the real past mistake and green on the fix, and moves the rule in the table in the same commit, on a branch. It never adds an exception itself: it lists the lines a person should mark with the tool's own marker followed by `until=YYYY-MM-DD <reason>`. It does not push or open a pull request unless you ask. Agents cannot invoke it (`disable-model-invocation`). Adapted from pstack's `correct` skill (MIT); the notice ships inside the command. |
| `/motora:sprint-review` | The end-of-sprint meeting for finished specs. It reads `stats --json` and shows one row per spec whose units are all built but which still says `status: approved`: whether its work has merged to the default branch, its PRs, its verification verdict, anything still open, and a drafted `shipped_impact` and `shipped_changed`. Only a row fully merged and identical to the default branch takes an answer: **yes** (flip it with the drafts), **edit** (flip it with your own words) or **hold** (say what would make it a yes; that becomes the spec's `## Verification` criterion with a `verification_due` 30 days out and a fresh results file). Every answer is written in a temporary worktree branched from `origin/<default>`, so your checkout is never touched, and lands in one commit on one pull request, opened ready for review. It needs `gh` signed in and refuses while an earlier `sprint-review/*` pull request is still open. |
| `/motora:board` | Works a design board declared in `.studio/board.json`, through the board tool in the engine's `board/` directory. It prints the numbered table of notes marked ready to build (`Covers nothing`, `In PR`, `Ready`, `Built`, `Edited`), proposes status comments and the document mirror and writes only the keys you approve, one write per call, each after a fresh read of its destination. `build N` turns a ready note into a claimed `board/<id>` branch and a draft pull request: a small unit gets its spec and runs `/motora:forge`; a feature goes through `/motora:spec` first and `resume N` builds it after that spec merges. Each unit's verdict lands as a PR comment, a failed unit stops the build, and you mark the PR ready and merge it. Claude Code only: the Studio plugin's `PostToolUse` hook saves each board tool result, in every turn, for the board tool to check. The build path is described for people in [BOARD_BUILD.md](BOARD_BUILD.md). On a board drawn in Excalidraw (`"adapter": "scene"`) it uses none of that: it prints `motora frames list` and the next steps, and `build` or `build <address>` follows `motora frames next`, as [Drawn Boards](#drawn-boards-motora-frames) describes. |
| `/motora:finding-verifier` | Gives a run's Medium-confidence findings a second opinion. `finalize` prints the invocation when a run leaves any unverified. It lists them with `motora findings select <run_dir>`, spawns one fresh subagent per finding that sees only the quote and the verdict rules, never the contrarian's reasoning, and writes the adjusted confidences back with `motora findings apply`. Plugin only. |
| `/motora:studio-setup` | Pin the project if it has no pin, then configure it: role packs, role/phase-persona customization (`.studio/personas.toml`), unstale audit config (`.studio/unstale.toml`), smoke test config (`.studio/smoke.toml`), the `/motora:forge` gate commands (`.studio/implementation_loop.toml`), cleanup settings. |

## Keeping a verification skill current

A feature map goes stale as the product changes. `/motora:maintain-verification-skill` checks every feature against the source and the running product, and ships at most one pull request of proven fixes to the skill's own directory. pstack's guide says to run it at least once a day. There are two ways.

**By hand.** Type `/motora:maintain-verification-skill` in a session at the repo root. It works in its own worktree off `origin/main`, so your checkout's branch and uncommitted files don't matter.

**Daily on macOS, for a product that needs the local GPU or display.** Use a per-user LaunchAgent in `~/Library/LaunchAgents/`, never a LaunchDaemon. A daemon runs outside your login session, with no WindowServer, no Metal and no login keychain, so the product can't render and `claude` and `gh` can't authenticate.

The job runs this line from the repo root:

```
claude -p "/motora:maintain-verification-skill" --setting-sources project --plugin-dir /Users/<you>/.cache/studio/launchers/<tag>/studio/plugin/claude --settings /Users/<you>/.studio/verify-maintain/<repo>/settings.json --permission-mode auto
```

`--setting-sources project` keeps your own local and user permission rules out of the scheduled run. It also leaves out every user-scope plugin, the Studio plugin you installed included, so `--plugin-dir` loads the plugin from the launcher checkout the `motora` convention keeps in your cache, where `<tag>` is the line in your repository's `.studio/VERSION`; the command it supplies runs the release your repository pins, whichever checkout it comes from, so the job keeps working after the pin moves. If `~/.cache/studio/launchers/<tag>` is missing, create it once with `git clone --depth 1 --branch <tag> https://github.com/eladrianovalle/TheStudio.git ~/.cache/studio/launchers/<tag>`. `--settings` then adds the rules the scheduler needs, from a dedicated file outside the checkout, beside the log. Only this job passes that file:

```json
{
  "permissions": {
    "allow": [
      "Bash(<the skill's Launch command> *)",
      "Bash(<the skill's Drive commands> *)",
      "Bash(git push *)",
      "Bash(gh pr list *)",
      "Bash(gh pr create *)"
    ]
  }
}
```

Never put these rules in `.claude/settings.local.json`. Every session in the repo loads that file, and `--setting-sources` only picks which sources load, so it would hand push and PR rights to all of them.

Save the job as `~/Library/LaunchAgents/com.<you>.verify-maintain.<repo>.plist`, with real absolute paths in place of the `<...>` parts (launchd does not expand `~`):

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.<you>.verify-maintain.<repo></string>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>13</integer>
    <key>Minute</key>
    <integer>0</integer>
  </dict>
  <key>WorkingDirectory</key>
  <string>/Users/<you>/<path to the repo root></string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>ProgramArguments</key>
  <array>
    <string><absolute path that `which claude` prints></string>
    <string>-p</string>
    <string>/motora:maintain-verification-skill</string>
    <string>--setting-sources</string>
    <string>project</string>
    <string>--plugin-dir</string>
    <string>/Users/<you>/.cache/studio/launchers/<tag>/studio/plugin/claude</string>
    <string>--settings</string>
    <string>/Users/<you>/.studio/verify-maintain/<repo>/settings.json</string>
    <string>--permission-mode</string>
    <string>auto</string>
  </array>
  <key>StandardOutPath</key>
  <string>/Users/<you>/.studio/verify-maintain/<repo>/out.log</string>
  <key>StandardErrorPath</key>
  <string>/Users/<you>/.studio/verify-maintain/<repo>/err.log</string>
</dict>
</plist>
```

`PATH` names `/opt/homebrew/bin` because launchd starts jobs with `/usr/bin:/bin:/usr/sbin:/sbin`, and `node` and `gh` live in Homebrew's prefix. The first `ProgramArguments` entry is `claude`'s absolute path, from `which claude`, so the job does not depend on how launchd looks the program up; the native installer puts `claude` in `~/.local/bin`, which that `PATH` does not include. Before relying on the schedule, run it once with `launchctl kickstart gui/$(id -u)/com.<you>.verify-maintain.<repo>` and check that `out.log` ends with an `OUTCOME:` line. The logs sit outside the checkout so the pass never sees or stages them. Load the job with `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.<you>.verify-maintain.<repo>.plist`. Each run's last log line is `OUTCOME: clean|changed|blocked — <one line>`, so `tail -1` on `out.log` tells you how the last run went.

**When it runs.** launchd runs a missed job when the machine wakes, folding several missed runs into one. On a Mac that sleeps overnight, a job set for the small hours would start as you sit down to work, and the pass is heavy: a worktree, a dependency install, a dev server, a headless browser on the GPU. Pick a time the machine is awake and idle, or wake it a few minutes earlier with `pmset repeat wake`.

## Measuring the forge editor

Measure one provider at a time, from a terminal, in a fresh Studio worktree of the branch being measured, with full history: `python studio/editor_measure.py run --provider claude`, or `--provider codex`. A run takes 6 to 40 minutes. It first checks that the provider's CLI is on `PATH`, has a status command (`claude auth status`, `codex login status`) and is signed in, and that the editor model it will measure is the one a real `/motora:forge` editor on that provider runs; any miss exits 2 before anything is built. It then builds every case into `<root>/<run id>/<case>` (`~/checkouts/` by default), where the run id is a fresh random name, so two runs never share a folder. The build takes a few minutes, because it runs every tree's whole suite. A root inside a git work tree or inside Claude Code's own temp folder, or one whose path holds a word such as "eval" or "benchmark", is refused before anything is built, and so is a tree's own `CLAUDE.md` or `AGENTS.md` that mentions the measurement. Your global `CLAUDE.md` and Codex's `AGENTS.md` are not checked, since real runs load them too. The manifest, with each case's writer handoff, the exact prompt the editor should receive and a digest of its request, goes to `studio/output/editor_measure/<run id>/`.

Each editor is launched by `node studio/forge_host.mjs replay-editor` in its own tree, so it gets the same prompt, permissions and model as a real `/motora:forge` editor, and its session is saved. `record --run <run id>`, which `run` calls, reads each saved session and voids the run, writing nothing, when any case's editor was sent anything but the built prompt, ran a different request or model, used an MCP tool, loaded an instruction file from its own tree that mentions the measurement, or touched the checkout, a worktree or a saved-sessions folder. Each void names the case and the cause. Instruction files from outside the tree, such as your home folder's, never void a case; each case row lists them with a SHA-256 hash of their content. It scores each case from the host's own verdict and probes a defect case on a clean clone of the editor's last verified commit, then deletes the trees. Answer the cases that need a ruling afterwards with `python studio/editor_measure.py rule --run <id> --case <tree> --outcome caught|missed --note "<reason>"`. A void run means a fresh `run`. Measurements and the marks live in `studio/evals/forge_editor/results.json`.

Each provider has its own mark, set from two baseline runs of that provider, and the test suite holds each provider to its own. It fails, naming the provider, when the editor that provider runs (its prompt, permissions, exit gate or pinned model) or the cases have changed since that provider was last measured, unless that provider is suspended. Its runs on the current editor and cases are pooled against its mark: their missed rows and false alarms, summed, may be at most the mark times the number of those runs, so measuring again never drops a bad run. A provider over its mark is suspended as the `/motora:forge` editor instead of failing the whole suite, so builds the other provider edits keep working: `results.json` lists it under `suspended` with exactly those runs, `/motora:forge` refuses it as the editor, and the suite fails while that record and the measurement disagree, whether the provider is over its mark and not suspended on exactly those runs, or suspended while within its mark. Suspending and lifting are therefore both recorded changes, and the run report says when the run's provider is suspended. On 2026-12-16 the owner decided that a suspended provider needs no new measurement for the suite to pass: it stays suspended on the runs it was suspended on until it is measured within its mark, and once it has runs on the current editor they decide as above. The suite reads only what was recorded, so it never needs either CLI or a sign-in. A pull request that changes a provider's editor therefore carries a fresh run for that provider, measured on the pull request's branch; one that sets a mark carries its two baseline runs. Each baseline run must also have exactly one row per case in today's set, so a pull request that adds, removes or renames a case carries a fresh run and two new baseline runs for every provider, and both marks set again from them.

## Which unenforced rules reviews catch

`python studio/run_phase.py repeats report` (`motora repeats report` in a pinned repository) shows which rules still enforced only in prose the pull request reviews actually catch being broken, so you know which one to turn into a check first with `/motora:correct`. Before the first run, name the reviewer's GitHub accounts in `.studio/repeats.toml` (`studio/.studio/repeats.toml` in a Studio source checkout):

```toml
reviewer_logins = ["<reviewer login>"]
```

It needs `gh` and `claude` signed in. Each run reads every review and PR comment those accounts wrote (`--since YYYY-MM-DD` reads only newer ones), asks Claude which rule each new or edited finding breaks, asks again about a finding no rule matched once the table's rules change, and prints the path of `report.md`, kept with its ledger in `~/.local/state/studio/repeats/<repository id>/`. The report ranks every `NOT_YET_ENFORCED` rule, including those with no hits, by PRs with a Must fix finding and then by PRs overall, and quotes each hit with a link to its PR. Its counts are not measured yet: read each hit as a lead to check. A review with a verdict but no Must fix or Consider section is listed as unparsed, not guessed at. Exit 75 means a rate limit, another run or a refused judge answer left work for later; run it again.
