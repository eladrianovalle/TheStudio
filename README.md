# Studio

Studio is a discipline layer for AI coding agents. It runs structured advocate/contrarian debates on your decisions, keeps agents focused and honest while they implement, and ships slash commands that automate the chores around all of it: auditing tests, un-staling docs, slimming context files, and keeping installs current.

Studio prepares the run, then dispatches each role through the signed-in Codex and Claude Code CLIs. The starting host writes the proposal or code. The other reviews it in a fresh session. Role execution requires Python, Node.js and both CLIs. In a plain terminal the writer defaults to Claude. Pass `--runtime codex` to start on Codex.

---

## Quick Start

```bash
# 1. Clone this repo
git clone <repo-url> && cd TheGameStudio

# 2. Run a single-phase debate (market, design, or tech)
python studio/run_phase.py prepare --phase market --text "A cozy farming sim with time travel"

# 3. Hand the generated instructions.md to your AI assistant
#    It will produce advocate_1.md, contrarian_1.md, summary.md (ending in a ## Hand-off section)

# 4. Finalize the run, naming its next step: spec, note or none
python studio/run_phase.py finalize --phase market --run-id <run_id> --status completed --handoff note
```

**With Claude Code**, use slash commands instead:
```
/motora:run-phase --phase market --text "A cozy farming sim with time travel"
/motora:run-phase --phase design --text "A cozy farming sim" --mode questions
/motora:run-studio-phase --text "Evaluate our multiplayer architecture" --roles +engineering +qa
```

**Use it in any project:** install the Studio plugin for Claude Code once, then run `/motora:studio-setup`
in the project. It pins the project to a Studio release and configures it. See
[Cross-Repo Usage](#cross-repo-usage).

---

## Slash Commands

Claude Code exposes Studio’s slash commands directly. In Codex, ask for the same workflow by name. The project’s `AGENTS.md` says how to run the same instructions there; `motora init` writes that line.

**Run debates**
| Command | What it does |
|---------|--------------|
| `/motora:run-phase` | Single-phase advocate/contrarian debate (market, design, or tech) |
| `/motora:run-studio-phase` | Multi-role debate across disciplines (alignment → depth → polish) |
| `/motora:spec` | Map a feature's architecture into an approved source-of-truth spec (plain language + technical + diagram) before you build it. The run ends by opening the spec as a PR — that PR is the review, and merging it is the approval. On a drawn board the spec names the frame it plans with a `frame:` line |

**Build**
| Command | What it does |
|---------|--------------|
| `/motora:forge` | Build one MVI unit through the writer/editor loop, gated on tests-green; when the unit carries acceptance criteria, the editor grades them one at a time; set `[gate] observe_command` and both agents also capture and look at the running product; end a criterion with ``(observe: `<arguments>`)`` and the host records that run outside the sandbox for the editor to grade from; every delivered build, flagged or not, ends with one commit holding its record under `.studio/deliveries/`, so a clean clone can read what was built and how it was judged |
| `/motora:smoke` | Stand up a live, running version so you can hand-test it (stack-agnostic) |
| `/motora:create-verification-skill` | Run once when agents can't launch, drive or capture your running product: writes a verification skill and feature map into `.claude/skills/verify-<app>/`, proves it end to end, and leaves it uncommitted for you to review. Adapted from Lauren Tan's pstack (MIT) |

**Keep the project honest**
| Command | What it does |
|---------|--------------|
| `/motora:detest` | Audit your test suite against AI-TDD methodology and fix the violations |
| `/motora:unstale` | Find and fix stale docs, wrong counts, and dead links (stack-agnostic) |
| `/motora:maintain-verification-skill` | Keep a verification skill and feature map honest as the product changes: reads every feature from source, drives every feature live from a fresh worktree of `origin/main`, and opens at most one PR of proven corrections. Run it by hand or daily ([schedule](./studio/docs/CLAUDE_CODE_USAGE.md#keeping-a-verification-skill-current)). Adapted from Lauren Tan's pstack (MIT) |
| `/motora:offload` | Slim a bloated CLAUDE.md by moving reference content into companion docs |
| `/motora:handoff` | Save the in-flight thread to a durable note so you can `/clear` safely — or resume one |
| `/motora:message-draft` | Draft a message you'll paste and send (Slack, Discord, GitHub, email): point and ask first, linted, saved to a file so the copy keeps its line breaks |
| `/motora:correct` | Run `/motora:correct` right after you correct an agent. It names the mistake as one rule, checks whether the rule was already written down, fixes it at the strongest level that works (a design that rules it out, then a refusal in code, then a test, prose last), shows the new check failing on the real past mistake, and records the rule in the repository's rule table. With no argument it sweeps recent history for mistakes that happened twice. Only you can start it; agents can't |
| `/motora:sprint-review` | Review every finished spec that still says `approved` with you, one row each; answer yes, edit or hold, and the answers land in one ready-for-review pull request |
| `/motora:board` | In a repository whose `.studio/board.json` declares a design board: see every note marked ready to build with its status, approve status comments back to the board, and say `build N` to take a ready note to a draft pull request built by `/motora:forge`. It writes to the board only after your yes; see [BOARD_BUILD.md](studio/docs/BOARD_BUILD.md). On a drawn board (`"adapter": "scene"`) it prints `motora frames list` and the next steps, and `build` or `build <address>` does the steps `motora frames next` marks for an agent, ending in a draft pull request that holds its own link |

**Set a project up**
| Command | What it does |
|---------|--------------|
| `/motora:studio-setup` | Pin a project to a Studio release if it has no pin, then configure roles, personas, the `/motora:forge` gate commands, and cleanup |

Every command works in any project that has a pin, once the plugin is installed. See [CLAUDE_CODE_USAGE.md](./studio/docs/CLAUDE_CODE_USAGE.md) for full arguments.

**Find before you grep.** If your repo has a code index or symbol search, `/motora:forge` and `/motora:spec` reach for it to *locate* code instead of grepping around blind. The index says where, not what — the agent opens the real file at the line it was handed and quotes from there, never from the index's own summary or excerpt, which can lag the code it describes. Studio names no particular tool and installs nothing; your repo brings its own, and a repo without one works exactly as it did before.

---

## The Discipline Layer

Studio isn't only a debate runner. It's a way to hold AI agents to a standard. Install it and these travel with your project:

- **Coding principles**: seven rules that counter common LLM failure modes, from "think before coding" and "make surgical changes" to writing docs, code, and progress updates for a human reader, and getting a feature's architecture approved before building it. Neither `motora init` nor `/motora:studio-setup` writes them into your project's CLAUDE.md; to hold your own agents to them, copy [CODING_PRINCIPLES.md](./studio/docs/CODING_PRINCIPLES.md) there.
- **MVI (Minimum Viable Interaction)**: every increment ends in something usable. "Build a skateboard, not a wheel." The Product, Engineering, and Design contrarians enforce it. See [MVI_METHODOLOGY.md](./studio/docs/MVI_METHODOLOGY.md).
- **AI-TDD**: scenario-first tests, humans own the assertions, and mutation verification proves the tests actually bite. The Test Engineer role enforces it. See [AI_TDD_METHODOLOGY.md](./studio/docs/AI_TDD_METHODOLOGY.md).

---

## How It Works

```
prepare ──→ instructions.md ──→ AI assistant executes ──→ finalize
   │                                    │                      │
   │  Creates run directory,            │  Advocate argues      │  Logs results,
   │  role menu, personas,              │  for the idea.        │  updates indexes,
   │  iteration rules                   │  Contrarian attacks   │  runs quality checks
   │                                    │  it. Loop until       │
   │                                    │  VERDICT: APPROVED    │
```

### Collaborative by Design

Agents don't run autonomously to completion. When they hit gaps or forks, they **flag decision points** inline, and the orchestrator pauses to ask you:

- **P0 (Blocking):** Run pauses. You answer before agents continue.
- **P1 (Important):** Agent states an assumption. You can override.
- **P2 (Context):** Logged for reference, no interruption.

Your decisions accumulate in `decisions.md` and become hard constraints for all subsequent agents. **Clarity Scores** track per-topic confidence and automatically reduce question density as topics settle: early runs produce many questions, later runs focus only on genuine new gaps.

### Four Phases

| Phase | What It Does | Output |
|-------|-------------|--------|
| `market` | Viability analysis: audience, competition, GTM | `advocate_N.md`, `contrarian_N.md`, `summary.md` |
| `design` | Game design: core loop, mechanics, scope | Same |
| `tech` | Technical architecture: stack, performance, ops | Same + `implementation.md` with tests |
| `studio` | Multi-role debate: all disciplines in the room | Per-role files + `integrator.md` |

---

## Multi-Role Studio Runs

The `studio` phase brings multiple disciplines into a structured debate. The default `studio_core` pack includes these roles:

| Role | Advocate Focus | Contrarian Focus |
|------|---------------|-----------------|
| **Marketing** | Viral hook, audience segmentation, GTM | TAM realism, UA cost scrutiny |
| **Product** | Roadmap sequencing, staffing, success metrics | Priority tradeoffs, ownership gaps |
| **Design** | Experience pillars, core loop | Scope control, UX clarity |
| **Art** | Visual north star, references | Production feasibility, tooling readiness |
| **Engineering** | Architecture, integrations, performance | Ops toil, technical risk |
| **Test Engineer** | Scenario-first test design, mutation verification | Self-mocking tests, hallucinated assertions |
| **QA** | Validation strategy, telemetry | Coverage gaps, environment readiness |

### Role Dependencies

Engineering automatically brings Test Engineer into the room (`engineering → test_engineer`). Override with `-test_engineer` if explicitly unwanted.

### Three-Tier Scoped Debate (Default)

Studio runs use a scoped debate flow to manage token usage and debate quality:

```
┌─ ALIGNMENT ─────────────────────────────────┐
│ All roles in parallel. ~500 words each.     │
│ "Should we go this way at all?"             │
│ Catches fatal flaws cheaply.                │
├─ DEPTH ─────────────────────────────────────┤
│ Each role sequentially. Full deliverables.  │
│ "How exactly should we do this?"            │
│ Starts focused thanks to alignment context. │
├─ POLISH ────────────────────────────────────┤
│ All roles in parallel. ~300 words each.     │
│ "Anything still broken across disciplines?" │
│ Final cross-check before integrator.        │
├─ INTEGRATOR ────────────────────────────────┤
│ Synthesize all roles into unified roadmap.  │
│ Own advocate/contrarian duel.               │
└─────────────────────────────────────────────┘
```

Use `--no-scopes` for flat mode (all roles at full depth, no tiers).

Scope configuration lives in `config/scopes.toml` and can be overridden per-project.

---

## CLI Reference

```bash
# Prepare a run
python studio/run_phase.py prepare --phase <market|design|tech|studio> --text "description"

# Prepare in question-surfacing mode (pre-flight decision collection)
python studio/run_phase.py prepare --phase design --text "description" --mode questions

# Prepare with role pack and overrides
python studio/run_phase.py prepare --phase studio --text "..." \
  --role-pack studio_core --roles +product +engineering +qa

# Finalize a completed run
python studio/run_phase.py finalize --phase <phase> --run-id <run_id> \
  --status completed --handoff note

# Validate document quality and code
python studio/run_phase.py validate --phase <phase> --run-id <run_id>

# Decision management
python studio/run_phase.py check-decisions --file path/to/advocate_1.md
python studio/run_phase.py record-decisions --run-dir <run_dir> --decisions-file answers.json
python studio/run_phase.py extract-decisions --run-dir <run_dir>
python studio/run_phase.py inject-context --run-dir <run_dir> --scope alignment --role marketing --stance advocate

# Clarity scores
python studio/run_phase.py show-clarity
python studio/run_phase.py set-clarity --topic core_loop_design --score 0.9
python studio/run_phase.py set-clarity --topic core_loop_design --reset
python studio/run_phase.py recompute-clarity --phase studio --run-id <run_id>

# Cross-run stats (diagnostics + fine-tuning feedback loop)
python studio/run_phase.py stats                  # dashboard: shipped features, verdicts, decisions, session health, usage
python studio/run_phase.py frames list            # a drawn board's frames and units with their states, read from one commit (also: frames show, next, save, check, and say, ready, take, handin, drop, change, send, accept, decide, link to write one event)
python studio/run_phase.py stats --phase studio   # filter to one phase
python studio/run_phase.py stats --json           # machine-readable aggregate (includes a shipped_specs key)

# List the files a spec names, and which changed since it was approved
python studio/run_phase.py spec-drift <slug>

# Build a spec unit with the current host as writer and the opposite host as editor
python studio/run_phase.py forge --spec <slug> --unit <unit_id>
# Use a Codex writer and a Claude editor, with an optional editor model pin
python studio/run_phase.py forge --writer-runtime codex --editor-model <model> --spec <slug> --unit <unit_id>

# Pin a project to a release, and see which release runs there (run inside the project)
python3 /path/to/TheGameStudio/studio/plugin/claude/bin/motora init --to <tag>
python3 /path/to/TheGameStudio/studio/plugin/claude/bin/motora where

# Preview / execute storage cleanup
python studio/run_phase.py cleanup --dry-run
python studio/run_phase.py cleanup

# Setup wizard (configure roles, personas, the /motora:forge gate commands, cleanup)
python studio/run_phase.py setup --target . --status
python studio/run_phase.py setup --target . --defaults

# Offload analysis (analyze CLAUDE.md for offload opportunities)
python studio/run_phase.py offload --target .
python studio/run_phase.py offload --target . --apply

# Outbound run digest (Slack / n8n webhooks — see studio/docs/INTEGRATIONS.md)
python studio/run_phase.py notify --run-dir <run_dir>            # post digest to enabled webhooks
python studio/run_phase.py notify --run-dir <run_dir> --dry-run  # print payloads without posting
```

---

## Cross-Repo Usage

**Pinned release:** a repository holds one line, `.studio/VERSION`, naming a Studio release tag. The launcher, `motora`, downloads that tag once into `~/.cache/studio` and runs it from there, so two repositories on one machine can run different releases, offline once cached:

```bash
cd ~/my-game-project
python3 /path/to/TheGameStudio/studio/plugin/claude/bin/motora init --to <tag>   # writes .studio/VERSION
python3 /path/to/TheGameStudio/studio/plugin/claude/bin/motora where             # which release runs here
```

To change release, edit that line. The slash commands for a pinned repository come from the Studio plugin for Claude Code: add this repository as a plugin marketplace and install `motora` at user scope (the launcher and the plugin share that name because other software, such as Android Studio, already installs a `studio` command), and every repository gets `/motora:forge`, `/motora:spec`, `/motora:studio-setup` and the rest, each one running the prompt of the release that repository pins. `/motora:studio-setup` pins a repository that has no pin yet. The plugin also registers Studio's hooks (the session brief, the finish-check, the `git`/`gh` command guard and board capture), and each one runs the release pinned by the repository the session is working in. See [API.md](./studio/docs/API.md#14-the-launcher).

To install the plugin from a terminal:

```bash
claude plugin marketplace add eladrianovalle/TheStudio
claude plugin install motora@motora
```

Claude Code does not update plugins from this marketplace by itself. After a new Studio release, run `claude plugin marketplace update motora` and `claude plugin update motora@motora` and restart the session to pick up a new command or hook, or turn on auto-update for the marketplace in `/plugin`.

**Migrating a legacy install:** a repository the old installer set up runs `motora migrate` once to move to a pin. See [Migrating a legacy install](./studio/docs/CLAUDE_CODE_USAGE.md#migrating-a-legacy-install).

**Alternative:** Set `STUDIO_ROOT` and run manually:

```bash
export STUDIO_ROOT="/path/to/TheGameStudio/studio"
cd ~/my-game-project
python $STUDIO_ROOT/run_phase.py prepare --phase tech --text "Build lobby system"
# Artifacts land in ./my-game-project/.studio/output/tech/run_tech_<timestamp>/
```

The first run in that project auto-scaffolds its `.studio/` and creates a bridge doc there. Override with `--artifact-root`, the `STUDIO_ARTIFACT_ROOT` env var, or `STUDIO_PROJECT_ROOT` to name the project. Priority: flag > `STUDIO_ARTIFACT_ROOT` > `STUDIO_PROJECT_ROOT` > cwd detection.

The plugin's SessionStart hook opens each session with a short brief: it names one unit an approved spec planned that nothing ever built, with the `/motora:forge` command that continues it. Silent when there is nothing to say — offline-safe, and never able to break a session. Nothing checks for a newer Studio: to update, edit the tag in `.studio/VERSION`. Opt out of the brief with an empty `.studio/update-check.off`. See [CLAUDE_CODE_USAGE.md](./studio/docs/CLAUDE_CODE_USAGE.md#the-session-brief-automatic-at-session-start).

The plugin registers a second, separate hook: the **finish-check**. It runs when a turn ends
and holds the first stop open once: it hands the assistant one paragraph asking it to re-read its own
message for work it said it would do and then didn't — work nothing is blocking — and the turn
continues. The second stop goes through, and a turn whose final message is under 600 characters is
let through without being checked at all. Know
the cost before you roll it out: **most turns in every repo now take one extra model round-trip.** Opt out with an empty
`.studio/finish-check.off`. To reword the paragraph for one repo, write your own in
`.studio/finish-check.txt` — Studio never writes or overwrites that file. **If you already have this
hook registered globally** (a `hooks.Stop` entry in `~/.claude/settings.json`, which is how it ran
before Studio shipped it), remove that entry *before* you install the plugin, or both copies fire on the
same stop and race each other. See
[CLAUDE_CODE_USAGE.md](./studio/docs/CLAUDE_CODE_USAGE.md#the-finish-check-automatic-at-the-end-of-a-turn).

---

## Run Directory Anatomy

Runs land under the active output root: `studio/output/` when you run from this repo, and
`<your-project>/.studio/output/` when you run from a project that pins Studio.

```
<output root>/
  market/
    run_market_20260314_034202/
      instructions.md          # Generated prompts and personas
      advocate_1.md            # Advocate's proposal
      contrarian_1.md          # Contrarian's critique + VERDICT
      summary.md               # Run summary
      run.json                 # Metadata, quality checks, storage stats
  studio/
    run_studio_20260314_034202/
      instructions.md
      advocate--marketing--S1-01.md    # Alignment scope
      contrarian--marketing--S1-01.md
      advocate--engineering--S2-01.md  # Depth scope
      contrarian--engineering--S2-01.md
      advocate--qa--S3-01.md           # Polish scope
      contrarian--qa--S3-01.md
      integrator.md                    # Integrated roadmap
      decisions.json                   # Accumulated decision points + answers
      decisions.md                     # Human-readable settled decisions
      clarity.json                     # Per-topic clarity scores
      summary.md
      run.json
```

### run.json Metadata

| Key | Meaning |
|-----|---------|
| `run_id` | Unique identifier (`run_<phase>_<timestamp>`) |
| `phase` | `market`, `design`, `tech`, or `studio` |
| `status` / `verdict` | `COMPLETED` + `APPROVED`/`REJECTED` after finalize |
| `studio_roles` | `{pack, overrides, invited, completed, missing}` |
| `quality` | Finalize-time quality checks: `{checks_run, warnings, errors}` |
| `scope_stats` | Per-scope output stats: `{files, total_chars, total_words, avg_words}` |

---

## MVI (Minimum Viable Interaction)

Every task, sprint, and milestone must end in something **usable**, not a partial component that becomes useful later.

> "Build a skateboard, not a wheel." Each increment is rideable.

- **Tasks** produce an interactable result, not isolated backend/frontend pieces
- **Sprints** end with a working flow, not a layer of the stack
- **Milestones** are demonstrable without caveats like "once we also finish X"
- **Roadmaps** are sequences of increasingly capable MVIs. If cancelled at any point, something usable exists

Product, Engineering, and Design contrarians enforce MVI. See [MVI_METHODOLOGY.md](./studio/docs/MVI_METHODOLOGY.md).

---

## AI-TDD Discipline

All tech phase implementations follow AI-assisted test-driven development:

- **Scenario-first**: Generate Given-When-Then scenarios before any test code
- **Context boundary**: Declare exact stack, ban incompatible frameworks
- **Assertion ownership**: AI writes setup and boilerplate; humans own assertions
- **Mutation verification**: Deliberately break production code to verify tests catch it
- **Anti-pattern detection**: Reject self-mocking tests, hallucinated assertions, implementation-coupled tests

The **Test Engineer** role enforces these in every run that includes engineering. See [AI_TDD_METHODOLOGY.md](./studio/docs/AI_TDD_METHODOLOGY.md).

---

## Quality Checks

Finalize runs quality checks on every advocate/contrarian artifact (warnings only, never blocks):

- **Verdict presence**: Warns if contrarian files lack `VERDICT: APPROVED/REJECTED`
- **Rubber-stamp detection**: Flags files under 200 characters
- **Format validation**: Checks markdown structure, title presence, list formatting
- **Scope stats tracking**: Measures output per scope (chars, words, file count)

Results are stored in `run.json["quality"]` and `run.json["scope_stats"]`.

---

## Cleanup & Storage

Automatic on every `prepare` call:

- **TTL**: Runs older than 30 days are purged
- **Budget**: Total storage capped at 900MB; oldest runs deleted first

Configure in `config/studio_settings.toml`. Use `--skip-cleanup` to bypass.

---

## Project Structure

```
studio/
  run_phase.py              # CLI entrypoint: prepare, finalize, validate, cleanup, decision, clarity, stats, where, init, migrate, setup, offload, notify
  stats.py                  # Pure cross-run aggregation + formatting + shipped-spec/session-health roll-up (backs `stats`)
  session.py                # Pure builder for the session.json health record finalize writes per run
  plugin/claude/bin/motora  # Launcher: runs the release a repository pins in .studio/VERSION, from a user cache
  plugin/claude/commands/   # The plugin's command files: each asks the pinned release for its prompt
  pin.py                    # Engine side of a pin: where, init, pin eligibility, engine identity
  migrate.py                # motora migrate: moves a legacy install to its pin; --dry-run reports without writing
  served_prompts.py         # `prompt`: serves each command body to the plugin's command files
  config_loading.py         # Shared TOML loader (the built-in tomllib), used by every config reader
  run_phase_roles.py        # Role system: manifest, packs, dependencies, file naming
  role_overrides.py         # Project-local role customization (.studio/roles/*.json)
  persona_overrides.py      # Project-local phase persona overrides (.studio/personas.toml)
  scopes.py                 # Three-tier scope allocation + CONTRARIAN_MANDATE (contrarian editor/evidence-gate)
  design_mandate.py         # Design-phase critique guide: AI-slop blacklist + Goodwill Reservoir, grounding and novelty text (design phase only)
  decision_points.py        # Inline decision point parsing, formatting, persistence
  findings.py               # Contrarian FINDING-block parsing → findings.json (sibling of decision_points)
  verifier.py               # Independent finding verifier: re-check Medium findings from only the quote, write back
  clarity.py                # Per-topic Clarity Score tracking and question density control
  question_mode.py          # Pre-flight question surfacing (--mode questions)
  claude_paths.py           # Which files under .claude/ a legacy install owns, so forge roles and setup leave them alone
  setup.py                  # Setup wizard: project config (roles, personas, forge gates, cleanup)
  offload.py                # CLAUDE.md analyzer: section classification, pointer scoring, canary tokens
  cleanup.py                # TTL + budget-based artifact cleanup + loose file removal
  rerun.py                  # Rejection context injection for iterate-on-failure
  verdict.py                # APPROVED/REJECTED extraction
  impl_loop.py              # Implementation writer/editor loop config (LoopConfig; run as a script for knobs)
  delivery_record.py        # The record /motora:forge commits for each delivered build (.studio/deliveries/)
  editor_measure.py         # Builds the proved case trees the /motora:forge editor is measured on (not shipped to installs)
  integrations/             # Outbound run-digest webhooks (slack_digest.py → Slack/n8n)
  validators/               # DocumentValidator + CodeValidator
  studio.manifest.json      # Role definitions
  role_packs/*.json          # Curated role sets (studio_core, etc.)
  config/scopes.toml         # Default scope configuration
  config/studio_settings.toml # Cleanup settings
  config/implementation_loop.toml # Implementation writer/editor loop defaults
  docs/                     # Guides, role prompts, architecture
  tests/                    # pytest suite
```

---

## Testing

```bash
cd studio && python -m pytest tests/ -v
```

The tests cover prepare/finalize lifecycle, role resolution with dependency injection, TTL/budget cleanup with boundary conditions, loose file cleanup, scope allocation, rerun detection, fresh-run/cross-phase context reset, verdict extraction, document validation, code validation, decision point parsing, contrarian FINDING-block parsing and the independent finding verifier, the design-phase critique guide (AI-slop blacklist + Goodwill Reservoir) gating, doc-parity (CLI/config docs vs source), the spec-verification convention (an approved spec must carry a `## Verification` section, a spec may not be called shipped while its evidence file is unfilled, or has one of its headings dropped or left unanswered, every hand-copy of the evidence skeleton's rules must still match the live one, and an approved spec whose `verification_due` date has passed reds the suite without any `shipped` claim at all), clarity scoring, role overrides, phase persona overrides, cross-repo artifact routing, cross-run stats, the shipped-features block read off spec frontmatter, session-health records, CLAUDE.md offload analysis, unstale audit configuration, smoke test configuration, setup wizard configuration, and Slack/n8n run-digest webhooks.

Python 3.11+ required. stdlib only (see `pyproject.toml`).

The suite puts the real `node` program first on `PATH` for its own run, so a version manager's `node` shim cannot move the machine's real `claude` and `codex` ahead of the stand-ins the tests supply.

---

## Documentation

- [CLAUDE_CODE_USAGE.md](./studio/docs/CLAUDE_CODE_USAGE.md): slash commands, decision points, clarity scores, question mode
- [ARCHITECTURE.md](./studio/docs/ARCHITECTURE.md): system design and extensibility
- [AGENTS_REFERENCE.md](./studio/docs/AGENTS_REFERENCE.md): role definitions and debate flow
- [MVI_METHODOLOGY.md](./studio/docs/MVI_METHODOLOGY.md): Minimum Viable Interaction methodology
- [AI_TDD_METHODOLOGY.md](./studio/docs/AI_TDD_METHODOLOGY.md): AI-assisted testing methodology
- [TEST_DRIVEN_GUIDE.md](./studio/docs/TEST_DRIVEN_GUIDE.md): tech phase TDD workflow
- [INTEGRATION_GUIDE.md](./studio/docs/INTEGRATION_GUIDE.md): cross-repo setup
- [INTEGRATIONS.md](./studio/docs/INTEGRATIONS.md): outbound Slack/n8n run-digest webhooks
- [STUDIO_BRIDGE_TEMPLATE.md](./studio/docs/STUDIO_BRIDGE_TEMPLATE.md): template for downstream repos

---

## License

Studio is licensed under the GNU Affero General Public License, version 3 (`LICENSE`). You can use it,
change it and share it. If you share a changed version, or let people use one over a network, you
publish your changes under the same license. Versions published before this license was added were
released under the MIT license and stay available under it.

Contributions need the contributor agreement in `CLA.md`, which you accept with one comment on your
first pull request.

## Measuring the forge editor

Measure one provider at a time, from a terminal, in a fresh Studio worktree of the branch being measured: `python studio/editor_measure.py run --provider claude` (or `--provider codex`). It checks that the provider's CLI is installed and signed in, builds the case trees under a new folder with a random name in `~/checkouts/`, starts the real `/motora:forge` host on each tree with only the editor running, and records the run. A case whose editor could have seen the measurement voids the run, and nothing is written. Answer the cases that need a ruling with `python studio/editor_measure.py rule`. Measurements and the marks live in `studio/evals/forge_editor/results.json`.

Each provider has its own mark, set from two baseline runs of that provider, and the test suite fails, naming the provider, when that provider's editor or the cases changed since it was last measured, unless that provider is suspended. A provider whose runs on the current editor, pooled, are over its mark is suspended as the `/motora:forge` editor: `results.json` lists it under `suspended`, forge refuses it as the editor and names the other one, and the suite fails until the suspension is recorded, and again if it is not lifted once the provider measures within its mark. A suspended provider needs no new measurement when its editor changes: it stays suspended on the runs it was suspended on until it is measured again, and forge's refusal says when those runs were measured on an earlier editor prompt. A pull request that changes a provider's editor (its prompt, permissions, exit gate or pinned model) carries a fresh run for that provider; one that sets a mark carries its two baseline runs. Each baseline run must also have exactly one row per case in today's set, so a pull request that adds, removes or renames a case carries a fresh run and two new baseline runs for every provider, and both marks set again from them.
