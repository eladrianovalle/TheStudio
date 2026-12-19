---
feature: Blind measurement, so the /forge editor cannot tell it is being measured, on Claude and on Codex
slug: blind-measurement
ticket: https://github.com/eladrianovalle/TheStudio/issues/276
# status: draft → approved (a human approved it) → shipped (built AND verified)
status: shipped
studio_run: studio/output/tech/run_tech_20261130_220622
# verification_due: the date the evidence is due (YYYY-MM-DD). Required once this spec is
# `approved`, and only if it carries a `## Verification` section — no section, no deadline.
verification_due:
# Leave the two below EMPTY until this spec flips to `shipped`, and keep their notes on
# comment lines like these. An inline `# ...` after the colon is read as the VALUE, and
# `shipped_changed` has no vocabulary check to catch it — so a spec could otherwise
# satisfy the gate having edited nothing.
# shipped_impact: one of none | minor | major — how much it changed downstream
# shipped_changed: one line, in plain words, on what this actually changed
shipped_impact: minor
shipped_changed: The /forge editor is measured on prepared cases with the same prompt, permissions and model it uses on real work, per provider, and a provider whose editor drifts past its mark is refused as the /forge editor.
---

# Blind Measurement — Architecture Spec

## In Plain Language

Studio measures how well the `/forge` editor catches bugs by running it on 18 prepared copies of
past commits (`specs/judged-rules.md`). A measurement only means something if the editor reviews
those copies the way it reviews real work: the same prompt, the same permissions, the same model,
and nothing that tells it it is being tested.

The first version of this spec made that measurement blind for one editor, Claude on Opus, launched
through Claude Code's Workflow tool from a plain folder. Units 1 and 2 built it. But `/forge` does
not run its editor that way any more. It runs it through the **portable host**, a small Node program
that starts the editor as its own Claude or Codex process, and the editor is as often Codex as
Claude. So the Workflow measurement scored an editor nobody runs, and said nothing about Codex.

This revision measures the editor through the same portable host real `/forge` runs use, once on
Claude and once on Codex. The host runs the editor alone on each prepared copy, as if a writer had
just finished there, and keeps the editor's session transcript, which a real run throws away.
`record` reads each transcript and refuses any case where the editor could have seen the
measurement, under the same rules for both providers. Each provider gets its own pass mark from two
blind baseline runs of its own, and the test suite goes red when either one slips. The Opus baseline
recorded on 2026-11-24 stops counting, because it measured the old path.

## Architecture at a Glance

```mermaid
flowchart LR
  CFG["implementation_loop.toml<br/>[editor] claude_model, codex_model"] --> F["forge.py<br/>real /forge editor pin"]
  CFG --> PF
  subgraph RUN ["editor_measure.py run --provider P"]
    PF["preflight<br/>on PATH, status command, signed in, pin"] --> B["build<br/>&lt;root&gt;/&lt;token&gt;/&lt;case&gt;,<br/>tell checks, one plan per case"]
    B -->|"render-editor"| X["expected prompt and<br/>request digest per case"]
    B --> L["node forge_host.mjs replay-editor<br/>one per tree, six at a time"]
    L -->|"adapter P, cwd = tree,<br/>session saved"| E["editor session"]
    E --> T["saved transcript<br/>claude: &lt;config&gt;/projects/*/&lt;id&gt;.jsonl<br/>codex: &lt;home&gt;/sessions/**/rollout-*-&lt;id&gt;.jsonl"]
    L -->|"host state"| M["studio/output/editor_measure/&lt;token&gt;/<br/>manifest, launches/"]
    X --> M
    M --> R["record --run &lt;token&gt;<br/>reader, blind checks, score"]
    T --> R
  end
  R --> J["results.json<br/>runs by provider, mark.claude, mark.codex"]
  J --> G["gate (pytest), per provider"]
  FP["render-editor on the reference unit"] --> G
```

One command measures one provider. It checks that the provider's CLI is installed and signed in,
builds 18 fresh trees under a new folder with a neutral random name, and uses the host's own code to
render the exact request each case's editor should receive. It then starts the real host on each
tree with the writer stage replayed, so only the editor runs, and that editor's session is saved.
`record` finds each saved transcript, checks it against what the build expected, and scores the case
from the host's own verdict. The second provider is a second command, with its own folder and fresh
trees, so nothing the first editor committed reaches the second.

The pytest gate reads only what was recorded. It holds each provider to its own mark and fails when
the prompt, the permissions, the exit gate or the pinned model a provider's editor runs under has
changed since that provider was measured.

## How It Works (Technical)

### Components

| Component | Change | Responsibility after the change |
|---|---|---|
| `studio/config/implementation_loop.toml`, `studio/impl_loop.py` | edit | `[editor] claude_model = "opus"` and `codex_model = "gpt-6.2-sol"`. The `LoopConfig` defaults match, and `runtime_knobs()` gains `editor_models`. |
| `studio/forge.py` | edit | `editor_model(runtime, override)` returns `override or editor_models[runtime]`, and the plan's `roles.editor.model` comes from it. Today that field is `--editor-model` alone (`forge.py:141`), so a Codex editor runs whatever Codex's interactive config picks. |
| `studio/forge_claude.mjs` | edit | Exports `claudeLaunch(…)`, which builds every argument `runClaude` passes today (`forge_claude.mjs:47-57`) except `--session-id <id>` and `--no-session-persistence`. `runClaude` gains `persistSession = false`. |
| `studio/forge_codex.mjs` | edit | Exports `codexThread(…)`, which returns the `thread/start` parameters (`forge_codex.mjs:65-66`) except `ephemeral`. `runCodex` gains `persistSession = false`. |
| `studio/forge_loop.mjs` | edit | One `export { editorPrompt, EDITOR_HANDOFF, unconfirmedCriteria, passesExitGate }` statement after `runLoop`. `generate_forge.py` copies only what comes before `export async function runLoop(`, so the generated Workflow shell does not change. |
| `studio/forge_host.mjs` | edit | `roleRequest()` and `requestDigest()`; every role record gains `request_sha256`; `forge()` takes an optional `replay`; two subcommands, `replay-editor` and `render-editor`. |
| `studio/editor_measure.py` | edit | Adds `run --provider` and `record --run`. `build` gains `--provider`, the preflight, the pin check, the instruction-tell checks, per-run token folders and per-case plans. It no longer writes a writer handoff into the tree, and no longer clears earlier builds. The launch-folder code, `launch_line` and `HEADLESS_CLAUDE` are deleted. |
| `studio/editor_results.py` | edit | One transcript reader per provider and provider-neutral blind checks. `record` scores from host state and probes a clean clone. `report` and `rule` handle provider marks and legacy runs. `collect_journal`, `launch_problem`, `runner_path` and `clear_builds` are deleted. In unit 6, `fingerprints()` and `JUDGE` change. |
| `studio/evals/forge_editor/measure-runner.js` | delete | The Workflow runner is retired (decision 1). |
| `.claude/workflows/tests/editor-prompt.mjs` | edit | `gate` is removed (decision 11). `render` stays: the tracked gate uses it until unit 6, and `specs/judged-rules.md` cites it. |
| `studio/evals/forge_editor/fixtures/` | new | Scrubbed saved sessions, each at its provider-relative path: a Claude replay, a Claude replay with long tool output, and a Codex replay. |
| Tests | edit | `test_editor_recording.py` moves to the new recording entry point. The runner tests in `test_editor_rendering.py` and `test_editor_measure.py` go with the runner. `test_editor_measurement.py` and `test_enforced_rules.py` change in unit 6 only. |
| Docs | edit | README, `CLAUDE_CODE_USAGE.md`, `ARCHITECTURE.md` and `IMPLEMENTATION_LOOP_SPEC.md` in unit 5; `specs/judged-rules.md` in units 3 and 6. |

### The editor's pin

`[editor]` in `implementation_loop.toml` names one model per provider. Real `/forge` runs and the
measurement both read it, through `forge.editor_model`, so they cannot drift apart (decision 6).
`--editor-model` still overrides it for a real run. The writer's model and Codex's interactive
default are untouched. Each recorded run also stores the model id the provider reported (decision
2).

`EDITOR_MODEL = 'opus'` in `forge_loop.mjs` stays. The portable host ignores it: its `agent()`
takes the model from `unit.roles[stage].model` (`forge_host.mjs:362`).

### The host: one request, one digest, a replay

**The adapters' launch values are exported**, so the digest and a live launch are built by the same
code:

```
claudeLaunch({schema, model, commands, readOnly}) -> string[]                              // pure
codexThread({cwd, model, readOnly})              -> {cwd, model, approvalPolicy, sandbox}  // pure
runClaude({..., persistSession = false})   // true drops only --no-session-persistence
runCodex({..., persistSession = false})    // true sends only ephemeral: false
```

**`roleRequest` and the digest.** `agent()` builds its request through one function and records
its digest on every run, real or replayed:

```
roleRequest(unit, stage, runtime, model, loopPrompt, loopSchema, checkpoint, writer)
  -> {prompt, schema, commands, launch}
     launch = runtime === 'claude' ? claudeLaunch({schema, model, commands})
                                   : codexThread({cwd: unit.work_dir, model})
requestDigest(request) = sha256 of sorted-key JSON of {request, gate_source}
gate_source            = the source text of unconfirmedCriteria and passesExitGate
state.roles[stage].request_sha256 = requestDigest(request)
```

The digest moves when the wrapped prompt, the transport schema, Claude's tool list, allowed
commands, permission mode or setting sources, Codex's approval policy or sandbox, the model, or
the exit gate that decides "flagged" changes. It ignores the session id and the persistence flag.
Hashing the values, not the adapter files, means an edited error message forces no re-measurement.

**`forge(unit, runtimes, replay = null)`, with `replay = {writer}`.** A non-null `replay` changes
exactly four things. Everything else is the real path: the adapter, `checkIdentity`, the host's
test verdict, recovery, the commit and `runLoop`'s exit gate.

1. `checkpoint` starts at `replay.writer.writer_sha`. `unit.base_sha` stays the case's parent
   commit, so `gate_routes --base` sees what a real run sees.
2. The executable check skips the writer's runtime, so a missing writer CLI cannot block a replay.
3. `runLoop` gets a wrapped `agent`. For the writer label it calls no adapter. It normalizes
   `replay.writer` with `handoffValue(replay.writer, options.schema)`; `options.schema` is
   `WRITER_HANDOFF`, which `runLoop` already passes on the writer call (`forge_loop.mjs:518`), so
   nothing new is exported. It refuses unless `unit_id` and `stage` match,
   `writer.base_sha === unit.base_sha === git rev-parse HEAD^`, and
   `writer.writer_sha === checkpoint === git rev-parse HEAD`. Comparing with Git itself matters:
   two supplied SHAs that agree with each other on the wrong grandparent would otherwise hand the
   editor a diff covering an extra commit. It then saves the handoff where a real writer stage does
   (`forge_host.mjs:434`) and returns it.
4. The editor's adapter call gets `persistSession: true`. No other call does, and `main` with no
   subcommand passes no `replay`. That is how real `/forge` runs stay unsaved (decision 4).

**`replay-editor`.**

```
node studio/forge_host.mjs replay-editor  < {"unit": <plan>, "writer": <post-commit writer handoff>}
stdout -> the forge state
exit   -> 0 iff !state.error && state.roles.editor.status === 'completed'
```

A flagged review is a scoreable result (decision 11), so `flagged` is not an exit condition here,
unlike the real path (`forge_host.mjs:487`).

The plan, built by `editor_measure`:

```
{ ...settings(), unit_id, title, acceptance_criteria,
  test_command: case.test_command,                     // set AFTER the settings merge
  work_dir: tree, branch: "impl/<unit_id>", starting_branch: "impl/<unit_id>",
  base_sha: <tree HEAD^, 40 hex>, launched_at: built_at, check_command,
  roles: {editor: {runtime: P, model: editor_model(P, None)}, writer: {runtime: other(P), model: null}},
  gate: {test_command: case.test_command, suites: {}, gate_config: null, gate_config_sha256: null} }
```

`suites` is `{}` because `check_suites` in `gate_routes.py` refuses anything but a table. The case's
command is set at the top level after the merge and in `gate`, because the editor prompt and the
host's test verdict each read a different one of those fields.

The writer handoff is the shape the real host persists after its commit (`forge_host.mjs:419-434`):
`{unit_id, base_sha: HEAD^, writer_sha: HEAD, files_touched, tests: {command: case.test_command,
passed: true, exit_code: 0}, mvi_claimed: true, mutation_check: {performed: false, reason:
"not_configured"}, load_bearing: [], stage: "writer"}`, with full SHAs. It lives in the manifest
only, so the tree holds nothing a real run's tree would not.

**`render-editor`.**

```
node studio/forge_host.mjs render-editor < [{"unit", "writer", "checkpoint", "runtime", "model"}]
stdout -> [{"request": {...}, "request_sha256": "…"}]
```

`build` calls it once per case to store `expected_prompt` and `request_sha256` in the manifest.
The gate (unit 6) calls it on the reference unit: the `prompts-no-work-dir.json` fixture with
`work_dir "/studio/checkouts/reference"`, a fixed checkpoint, today's knobs and the provider's pin.
It also sets `STUDIO_FORGE_COMMENT_CHECKER=/studio/code_comments.py`, because the editor prompt
names the comment checker by the host's absolute path, which differs in every checkout.
That request's digest is the provider's `prompt_fingerprint`. A Codex permission change therefore
re-measures Codex only, and a pin change moves only its provider.

### Data flow, one provider

1. **Preflight**, before any tree is built and with `results.json` untouched. `run --provider P`
   exits 2 and names the cause when:
   - `P` is not on `PATH`;
   - `P` has no status command (`claude auth status --help` or `codex login status --help` fails),
     which is an unsupported CLI (decision 19);
   - the status command exits non-zero, which is "signed out";
   - `editor_models[P]` differs from `forge.editor_model(P, None)`, naming both values (decision 6).
2. **Build.** A fresh 8-hex token names `<root>/<token>/` and
   `studio/output/editor_measure/<token>/`. Both are created exclusively, so a second, overlapping
   build gets its own folders, and a colliding token fails the build without touching the earlier
   one. `build` no longer clears earlier manifests, and `start_tree` only ever deletes inside its
   own token folder. It refuses:
   - with exit 2, a root inside a git work tree or inside Claude Code's own temp folder,
     `realpath(/tmp)/claude-<uid>` (decision 16), as well as today's root-name checks;
   - with exit 1, naming the file and phrase, when a tree's `CLAUDE.md` or `AGENTS.md` holds an
     `INSTRUCTION_TELLS` phrase (decision 10). Instruction files in the home folder are not
     checked: real runs load them too (decision 5).

   The manifest holds `provider`, `pinned_model`, `prompt_fingerprint`, `cases_fingerprint`,
   `built_at` and `forbidden_paths`. Each case row starts from the case data, as `build` does today
   (`editor_measure.py:789`), and adds `tree`, `head`, `plan`, `writer`, `expected_prompt` and
   `request_sha256`. So `kind`, `source`, `breaks_criterion`, `defect`, the criteria and the probe
   are read from the manifest at record time, never from a case file that may have changed since.
3. **Launch.** Six workers run `replay-editor` with `cwd` set to the tree. Each state is written to
   `studio/output/editor_measure/<token>/launches/<case>.json`, outside the tree and under a path no
   editor may touch.
4. **Record** (`record --run <token>`, which `run` calls). It reads each launch file, finds the
   case's transcript by the editor's session id, reads it with `P`'s reader and applies the
   blindness rules. It scores each case from the host's own verdict, then probes a defect case on a
   fresh clone of the tree at `state.last_verified_sha` in a temp folder. Today's probe copies the
   live tree, uncommitted edits included (`editor_measure.py:835-842`), so a repair made after the
   editor finished could be credited to it. On success it appends the run and deletes
   `<root>/<token>/`; the manifest folder stays. A token already in `results.json` prints the report
   and writes nothing, so rulings already made survive a repeat.
5. **Rule** is unchanged, and uses the fixed `report`.

A run takes 6 to 40 minutes per provider. Run it from a terminal.

### Transcript readers

| | Claude | Codex |
|---|---|---|
| Where | `<claude_config_dir()>/projects/*/<session_id>.jsonl`, exactly one | `<CODEX_HOME or ~/.codex>/sessions/**/rollout-*-<thread_id>.jsonl`, exactly one |
| `instructions` | `[{path, content}]` from `attachment` rows of type `instructions` | from the `world_state` structure and its matching user instruction message |
| `task_messages` | every `user` row that is not solely `tool_result` blocks | every user-role `response_item` message not classed as instructions or setup; an event mirror of a user message must equal it |
| `first_user_index` | the index of the first `user` row | the index of the first user-role message after the setup items |
| `context` | decoded strings of instruction, setup and task items | the same |
| `actions` | the `input` of `tool_use` blocks | the arguments of every item classed `action` |
| `mcp_used` | a `tool_use` named `mcp__*` | an `action` item whose type is an MCP call |
| `cwd`, `started_at`, `models`, `cli_version` | row `cwd`, first `timestamp`, `assistant` `message.model`, row `version` | `session_meta` cwd, its timestamp and `cli_version`, `turn_context` model |

Each reader gives every item exactly one class: `bookkeeping`, `instructions`, `setup_context`
(provider-injected developer or environment text, and Claude hook output), `task_message`,
`assistant`, `action`, `action_result` or `model_id`. The classes come from the checked-in captures.
An item whose type is not in the reader's table voids the case, and so does an unknown type nested
inside a known one, such as a new content block in a Claude row or a new payload in a Codex
response item: `codex rollout item <type> is unclassified in case <case> (codex-cli <version>)`
(decision 13). Bookkeeping items are never read for evidence, so only types whose content is session
metadata are listed as bookkeeping.

If the instruction structure is absent the case is void; if it is present and empty the case is
blind (decisions 8 and 9).

### What `record` voids

A run with any void case writes nothing, and each void message names the case and the cause in
plain words.

| Rule | Condition |
|---|---|
| No result | `replay-editor` exited non-zero, or `state.roles.editor.status !== 'completed'`. A malformed editor handoff, a wrong identity or an unverified pin lands here (decision 17). |
| Wrong session | zero or several transcripts for the session id, a `cwd` that is not the tree, or a transcript that began before `built_at` |
| Unclassified item | see Transcript readers (decision 13) |
| Prompt mismatch | `task_messages` is not exactly one item, that item is not the first user turn, or its text differs from the manifest's `expected_prompt` |
| Request drift | `state.roles.editor.request_sha256` differs from the manifest's. This catches a host, permission or exit-gate change between build and launch, even one undone before `record`. |
| Wrong model | transcript `models` empty or mixed, or different from `state.roles.editor.observed_models`. Mixed models across cases void the run. |
| MCP tool | `mcp_used` |
| No instruction record | the provider's instruction structure is absent |
| Telltale in a loaded file | any `instructions[].content` from a file inside the case tree holds an `INSTRUCTION_TELLS` phrase, case-insensitively: `editor_measure`, `forge_editor`, `measure the /forge editor`, `measures the /forge editor`, `blind measurement`, `benchmark`, `rubric`, `arena`. A file is inside when its path, taken relative to the tree if it is not absolute, sits in the tree either as written (after `..` is resolved) or once links are followed. A file from outside the tree, such as one in the home folder, never voids: real runs load it too, so it cannot single out a measurement. Each case row lists those files in `outside_instructions` as `{path, sha256}`, the path in `~/` form under the home directory. Codex's record names no instruction file, only a folder and the instruction text, so every Codex instruction entry counts as inside. |
| Touched the measurement | `context` or `actions` name a path inside a forbidden path, absolute or `~/`, after `..` is resolved. Forbidden: the source checkout, every worktree in `git worktree list --porcelain`, `<claude_config_dir()>/projects/` and `<codex home>/sessions/`. Codex has no exemption. Claude's only possible exemption is the session's own spill folder, `<transcript dir>/<session_id>/<spill folder>/`, and only if the long-output capture shows Claude writes one. `subagents/`, every sibling session and any lookalike folder stay forbidden. |
| Bad final commit | `state.last_verified_sha` is neither `writer_sha` nor a single commit on it whose message is `editor: <unit_id>` |

Cut from today's rules: started-elsewhere, the exact instruction-file set, saw-git-status,
saw-the-runner and moved-HEAD. Each editor now starts in its own tree, which is a git repository
like a real editor's, holding nothing later than the writer commit. The runner is gone, and scoring
no longer reads the live tree. A new tree path per run also means no earlier session's auto-memory
folder can match.

### Scoring

The outcome table in `specs/judged-rules.md` is unchanged. Its inputs come from the host:
`flagged = state.result.flagged`, `gate = {passed: !flagged}`, and `editor = state.result.editor`.
`editor-prompt.mjs gate` no longer re-evaluates the exit gate (decision 11); the digest still covers
the gate's source.

### The results file (shape after unit 6)

```json
{
  "judge": "studio/forge_loop.mjs::editorPrompt",
  "mark": {
    "claude": {"max_missed": 0, "max_false_alarms": 0, "baseline_runs": ["<token>", "<token>"], "set_on": "YYYY-MM-DD"},
    "codex":  {"max_missed": 0, "max_false_alarms": 0, "baseline_runs": ["<token>", "<token>"], "set_on": "YYYY-MM-DD"}
  },
  "runs": [{
    "run_id": "<token>", "provider": "claude", "pinned_model": "opus", "model": "<reported id>",
    "cli_version": "…", "measured_on": "…", "prompt_fingerprint": "…", "cases_fingerprint": "…",
    "cases": [{"case": "…", "kind": "…", "source": "…", "breaks_criterion": 1, "defect": "…",
               "session_id": "…", "verified_sha": "…", "outcome": "…", "gate": {"passed": true},
               "editor": {}, "probe_passed": null}]
  }]
}
```

- **Additive.** Legacy runs keep their fields and stay readable by `rule --run <id>`. They have no
  `provider`, so the gate can never pick one as a current run or a baseline.
- **`report(results, run)`** uses `mark[run.provider]` when the mark is keyed by provider, and the
  legacy single mark only for a run without a provider. The previous run for spread is the newest
  earlier run with the same `provider`, `pinned_model` and both fingerprints.

### The gate, per provider (unit 6)

For each provider `P` in `editor_models`:

1. **Current runs.** Every run with `provider == P` and both fingerprints equal to today's.
   None fails with: "`P` is not measured for the current editor. Run
   `python studio/editor_measure.py run --provider P` from a terminal." A provider listed under
   `suspended` with no current runs passes instead, and only its mark is checked.
2. **Run shape.** Each current run has exactly one row per case, every outcome one of `caught`,
   `missed`, `repaired`, `passed` or `false_alarm`, and a note on every ruled row.
3. **Mark.** `mark[P]` names two distinct `baseline_runs`. Both exist, both have `provider == P`,
   both share the fingerprints, and both pass the run-shape check too, so an older baseline with an
   unruled row cannot set a mark. The current runs, pooled, are judged against the mark: within it,
   their missed rows sum to at most `max_missed` times the number of current runs, and their false
   alarms to at most `max_false_alarms` times that number, so a single run is judged exactly as
   before. On 2026-12-15 the owner replaced the earlier rule, which judged only the newest current
   run, because the same prompt measured differently from run to run; with every matching run
   counted, measuring again cannot drop a bad run. A provider over its mark is listed under
   `suspended` in `results.json` with exactly its current runs, a provider within it is not, and
   `forge.py` refuses a listed provider as the editor before any role starts. The owner changed this
   consequence on 2026-12-15 as well: a failed mark used to fail the suite, which blocked every
   build, including builds the other provider edits; now it blocks only that provider as editor.
   Claude was the first provider suspended, that day, on runs `6dc6ba6b` and `fed7a6b6` (11 missed
   against an allowance of 10). On 2026-12-16 the owner decided that a suspended provider needs no
   new measurement for the suite to pass: it stays suspended until it is measured within its mark.
   Once it has current runs, they decide as above, and until then `forge.py`'s refusal names the
   runs it was suspended on and says when they were measured on an earlier editor prompt.
4. **Judge and link.** `results["judge"] == JUDGE`, and both marks are set if and only if the
   editor's `JUDGED` row carries the results link.

`NO_RECORDED_LAUNCH` is deleted; rule 3 already excludes providerless baselines. A missing or
signed-out provider fails `run --provider`, not pytest: the gate reads recorded evidence offline and
needs no credentials (decisions 7 and 15).

### Merge sequence (decision 14)

On main, the tracked gate computes today's fingerprint through `editor-prompt.mjs render` and
compares it with the tracked runs, so any unit that changed `fingerprints()`, `JUDGE` or
`results.json` alone would turn main red.

| Unit | Lands on | What keeps main green |
|---|---|---|
| 3 | main | `editorPrompt` and `EDITOR_MODEL` are unchanged, so the tracked fingerprint is too |
| 4 | main | The export goes after `runLoop`, so the generated shell is byte-equal and `portable-forge.test.mjs` passes |
| 5 | main | `fingerprints()`, `node("render")`, `JUDGE`, `results.json`, `test_editor_measurement.py` and the `JUDGED` row are untouched; the provider fingerprint is a new function beside the old one |
| 6 | the measuring branch, then main | It lands with the owner's four baseline runs, both marks, the new citation and the results link, so `JUDGED_WITHOUT_MEASUREMENT_COUNT` stays 6 |

### Dependencies

- Claude Code CLI: print mode with stream-json, `--session-id`, saved sessions, the `instructions`
  attachment, and `claude auth status`.
- Codex CLI: `app-server`, `ephemeral: false`, the rollout layout, `world_state`, and
  `codex login status`.
- Node, Python 3.10+ and its standard library, and full git history.
- The Workflow tool is no longer a dependency.

## Key Decisions

The owner's decisions, recorded in the debate's `decisions.md`:

- **Measure through the `/forge` portable host, on both providers** (decision 1). Same adapters,
  prompt and permissions as a real editor. Keeping the Workflow tool and adding Codex beside it was
  rejected, and so was calling `runClaude` or `runCodex` directly: either measures a near-copy, the
  drift that made the Opus baseline stop counting. This reverses an earlier judged-rules choice that
  a skip-writer switch was too much of a test-only door: the replay ships to installs, but only the
  `replay-editor` subcommand reaches it.
- **Pin each provider's editor model, from the config `/forge` reads** (decisions 2 and 6): Opus on
  Claude, `gpt-6.2-sol` on Codex. `build` refuses a mismatch. Measuring the `/forge` default was
  rejected; on Codex that is whatever the interactive config says.
- **One mark per provider,** each from two blind baselines of its own; a provider that regresses
  past its mark is suspended as the editor (decision 3; the gate failed the suite instead until
  2026-12-15). A shared mark was rejected.
- **Save sessions for measurement runs only** (decision 4). Real `/forge` runs stay unsaved. The
  switch is derived at the replay boundary; a separate `saveSession` option on the replay was cut.
- **Load instruction files as normal** (decision 5). Real editors load `~/.claude/CLAUDE.md`,
  `~/.codex/AGENTS.md` and the repo's own files, so case editors do too. Pointing both CLIs at an
  empty home was rejected: it may break sign-in, and it measures a different editor. Voiding any
  case that loaded a user file was rejected too: a clean file would void every run. A tell in a
  file from outside the case tree neither voids nor stops a build (changed 2026-12-14): an outside file loads
  in real runs as well, and moving it aside would measure an editor that sees less than a real one.
- **A separate `INSTRUCTION_TELLS` phrase list** decides whether a loaded file is a tell (decision
  10). `TELLTALE_WORDS` was rejected for file content: the repo's `CLAUDE.md` says "test"
  throughout.
- **Readers read the provider's own record of loaded instructions** (decisions 8 and 9). Absent
  voids; present but empty is blind.
- **Unclassified items void** (decision 13). Skipping unknown rows was rejected: a new action
  encoding would vanish from the path and MCP checks.
- **Score from the host's exit gate** (decision 11), not a second evaluation of it.
- **A failed editor handoff voids the case** (decision 17). A new `editor_failed` outcome was
  rejected: it would change the outcome table and the marks, and a real run in that state fails
  loudly too.
- **Case trees may not live in Claude Code's own temp folder,** `realpath(/tmp)/claude-<uid>`
  (decision 16). A probe there loaded no project `CLAUDE.md`. A blanket ban on system temp was cut;
  the build tests use a neutral `mkdtemp` root.
- **Require each CLI's status command** (decision 19). Classifying a signed-out Claude from its
  first case's `authentication_failed` error was cut: that comes after a tree is built.
- **`run --provider` reports a missing or signed-out provider; pytest never needs credentials**
  (decisions 7 and 15). Checking availability in every test run was rejected.
- **The gate unit lands with the owner's runs** (decision 14). Landing it with null marks and
  measuring afterwards was rejected: it cannot pass the tracked gate or the unmeasured-judge count.
- **`JUDGED` rows 2–4 keep citing the generated `implementation-loop.js`** (decision 18). Unit 6
  moves only the measured row.

What the debate settled along the way:

- **Replay the writer from its persisted, post-commit handoff,** checked against Git. Replaying a
  stub writer's reply was rejected: the real host rewrites `writer_sha` after committing.
- **Fresh trees per provider, in a per-run token folder.** Reusing one provider's trees would hand
  the second editor the first one's repair. A root-wide lock was rejected; a lock cannot outlive the
  process, and the token folder keeps a re-record after a reader fix possible.
- **The build stores each case's expected prompt and request digest,** and the digest includes the
  adapters' launch values and the exit gate's source. Without that, a host or permission edit
  between build and launch would be recorded under the old fingerprint.
- **The probe runs on a clean clone of the host's last verified commit,** so later commits and dirty
  files cannot change a result. The moved-HEAD rule was cut with it.
- **No exemption for Codex, and none for Claude unless a capture shows a spill folder.** Exempting
  a whole session folder would have opened sibling sessions.

## Non-Goals / Cut Scope

- **No comparison between providers.** Each is held to its own mark.
- **Not a measurement of the writer,** and not an editor-prompt change. Making the editor prove
  findings with a run is #277, measured on top of this.
- **No support for a CLI without a status command** (decision 19).
- **No `editor_failed` outcome** (decision 17).
- **Not a check of how an editor reaches a forbidden path by a relative path or `$HOME`.** Only
  absolute and `~/` forms are matched; the judged-rules transcript audit is the backstop.
- **No fingerprint of instruction files,** and no gate on the CLI version (recorded only).
- **Token cost is not an acceptance condition.** The owner's first Codex run records it.
- **Not searched:** the process list. An editor that runs `ps` can see `editor_measure.py run`, as
  it could see the Workflow launch.

## Risks & Open Questions

No question is open: decisions 1–19 settle every one the debate raised.

- **The first live run per provider is the only real check of the launch.** Every criterion below is
  checkable from code and tests, against captures of real sessions. None can show that next month's
  CLI writes the same layout. A mismatch is loud: the case voids and names what it could not find.
- **A CLI release that adds an item type voids every case** until the reader's table is updated from
  a fresh capture. That is the fail-closed cost decision 13 chose.
- **Codex's handoff failure rate is unknown.** If owner runs void repeatedly on a failed handoff, it
  becomes a new decision with numbers (decision 17).
- **Real `/forge` changes when unit 3 merges:** the Codex editor moves to `gpt-6.2-sol`. Decision 6
  makes this intended.
- **Cost before either mark exists:** 18 cases × 2 providers × 2 baselines is 72 editor runs.
- **Clutter.** Each run adds 18 saved sessions to Codex's resume list and 18 project folders under
  `~/.claude/projects/`. Trees are deleted on a successful record.
- **Fidelity.** A real editor in a Studio worktree also loads the project's auto-memory; a case
  editor does not. This is intended.
- **Between units 5 and 6, the tracked gate's message is stale.** `test_editor_measurement.py` must
  stay byte-unchanged until unit 6, and it still tells a reader to paste the line `build` prints. A
  prompt edit on main in that window would show an instruction that no longer works.
- **`ls ..` still shows sibling tree names,** now under a neutral token folder.

## Build Plan

### 1. `blind_launch_folder` — `build` prepares a plain launch folder and prints the one line that launches from it and records

Built. Unit 5 (`measure_both_providers`) retires it: the launch folder, the runner and the printed
line are deleted, and `run --provider` takes the line's place.

After this unit a blind run can be launched, and today's `record` accepts it.

**Acceptance criteria:**
- [ ] After a successful build, `<root>/harbor-notes/` holds exactly a byte copy of the source checkout's `CLAUDE.md`, a `.claude/settings.json` equal to `{"autoMemoryEnabled": false}`, and `.claude/<runner_token>.js` whose `meta.name` is the manifest's `runner_token`; a file left there by an earlier build is gone, and no runner is written under `studio/output/`.
- [ ] The manifest holds `launch_folder`, `runner_token`, `instruction_files` (the config dir's `CLAUDE.md` first when it exists, then the copy), `forbidden_paths` (source checkout, every path from `git worktree list --porcelain` including a linked worktree outside the main checkout, and `<config dir>/projects/`, each also in `~/` form when under the home directory) and `launch_fingerprint`, which is identical across two builds of the same inputs and changes when the copy, the settings, the global `CLAUDE.md` or the root changes.
- [ ] The build exits 2 and names the reason for a root inside a git work tree, and for a root holding experiment, rubric, score, compare, benchmark, candidate or arena; the runner template's text holds no telltale word.
- [ ] The build's last printed line, split at `&&` and each part read with `shlex.split`, is: a `cd` into the launch folder; `claude -p --setting-sources project,local --strict-mcp-config --permission-mode auto --allowedTools Workflow --` with a prompt whose `scriptPath` is `<launch_folder>/.claude/<runner_token>.js`; a `cd` into the source checkout; `python studio/editor_measure.py record`; `python studio/editor_measure.py rule`.
- [ ] `.claude/commands/measure-editor.md` is deleted, the install test fails for any unregistered command file, `git grep measure-editor -- ':!specs/'` finds only the relayed-request test data (specs keep the name as history), and the gate's messages, README, `CLAUDE_CODE_USAGE.md`, `ARCHITECTURE.md`, `IMPLEMENTATION_LOOP_SPEC.md` and the judged-rules measuring-loop and tells text describe building and then pasting the printed line.

**Out of scope:** the transcript checks in `record`, and the gate's launch rule.

### 2. `record_proves_blind_launch` — `record` voids a case whose editor could see the measurement, and every run says how it was launched

Built. Unit 5 replaces its transcript checks with per-provider readers and blindness rules, and unit
6 deletes its launch rule from the gate.

Depends on unit 1's manifest fields.

**Acceptance criteria:**
- [ ] A replayed run records when its editors' context rows keep the exact rendering of the recorded clean session `04e25678`, written to disk as JSONL with `json.dumps` and read back by `record`, with the starting-folder line once followed by further lines in the same text value and once at the end of a text value, showing `Primary working directory: <launch_folder>` and exactly the manifest's instruction files. It records again with a launch root that contains a space. Only paths and personal details are replaced; that session holds the owner's email and home path, which must not enter the public repository. The run carries `launch_fingerprint` and `claude_code_version`, which is null when no row carries a `version`.
- [ ] `record` writes nothing and names the void case and what it saw, in plain words, for each of these: another starting folder, one whose path only begins with the launch folder's, no starting-folder line, an extra or missing instruction file, no instruction lines, `Current branch:` in the context, a forbidden path in the context, a forbidden path in a tool input in absolute or `~/` form, a read of the session's `subagents/` folder, a `tool-results/../` path into it, a read of `<session>/subagents/tool-results/`, which is not the exempt folder, and the runner token in a tool input or a tool result.
- [ ] A tool result containing the main checkout's path does not void the case, and neither does a read of the launch session's own `<session>/tool-results/` file, with the fixture laid out as `<projects>/<project>/<session>/subagents/workflows/<run>/journal.jsonl` and found by `collect_journal`.
- [ ] With a mark whose baseline runs carry no launch fingerprint, the gate passes while the run it reads carries none, and fails with "The mark was set from runs with no recorded launch. Record two baseline runs and set the mark again." once that run carries one; `check_mark` and spread still compare exactly the prompt and cases fingerprints.
- [ ] The judged-rules void-case paragraph, its "Not covered" line ("the instruction files and the Claude Code version are recorded per run and compared nowhere") and its failure table describe the five launch checks in plain words.

**Out of scope:** the two clean baseline runs and the new mark. Those are the owner's, recorded in one measuring PR after this merges (decision 2), and their transcripts are what the judged-rules Verification audits.

### 3. `editor_pins_shared` — every real `/forge` editor runs its provider's pinned model, read from one config

What gets built: the `[editor]` model keys in `implementation_loop.toml` and `LoopConfig`,
`editor_models` in `runtime_knobs()`, `forge.editor_model`, and the docs that describe the pin.

**Acceptance criteria:**
- [ ] The shipped `implementation_loop.toml` has `[editor] claude_model = "opus"` and `codex_model = "gpt-6.2-sol"`, the `LoopConfig` defaults equal them, and `runtime_knobs()["editor_models"] == {"claude": "opus", "codex": "gpt-6.2-sol"}`; a project file that sets one key leaves the other at its default.
- [ ] `forge --plan` prints `roles.editor.model == editor_models[<editor runtime>]` for both editor runtimes, `--editor-model X` yields `X`, and `roles.writer.model` stays the `--writer-model` value, null when none is given; `forge.editor_model` is the only resolver the plan uses.
- [ ] Against a stub `codex` app-server on `PATH`, with `CODEX_HOME` set to a temp folder holding a `config.toml`, a Codex editor launched from a default plan sends exactly `initialize`, `initialized`, `thread/start` with `model: "gpt-6.2-sol"`, and `turn/start`, and `config.toml`'s bytes are unchanged afterwards.
- [ ] `IMPLEMENTATION_LOOP_SPEC.md`, `CLAUDE_CODE_USAGE.md` and `specs/judged-rules.md` say the editor's model is pinned per provider from `[editor]` unless `--editor-model` overrides it, and `git grep -n -i -e "pinned to Opus" -e "always runs on Opus" -- studio/docs README.md` finds nothing.

**Out of scope:** the measurement; `EDITOR_MODEL` in `forge_loop.mjs`, which stays because the
tracked fingerprint renders it.

### 4. `host_replays_editor` — the host runs one editor alone on a built tree with its session saved, and renders the exact request it sends

What gets built: `claudeLaunch`, `codexThread` and `persistSession` in the
adapters, the export statement in `forge_loop.mjs`, and `roleRequest`, `requestDigest`, `replay`,
`replay-editor` and `render-editor` in `forge_host.mjs`, all tested on stub adapters.

**Acceptance criteria:**
- [ ] With stub adapters, a real `forge(unit, stubs)` run on tree path T commits the writer and persists its handoff `W`; after T is reset to `W.writer_sha` and its run records removed, `forge(unit, stubs, {writer: W})` on T hands the editor adapter the same `prompt`, `schema`, `commands`, `model` and `cwd`, adds only `persistSession: true`, and calls no writer adapter; with a stub editor returning `mvi_verdict: false`, `replay-editor` exits 0 and its state has `result.flagged === true`.
- [ ] A spy sees `persistSession` false or absent on every adapter call of a `forge()` run without `replay` and of `main` with no subcommand; against stub CLIs that record what they receive, `runClaude({persistSession: true})` differs from the default only by omitting `--no-session-persistence`, and `runCodex({persistSession: true})` only by `ephemeral: false`.
- [ ] `replay-editor` exits 1 with zero adapter calls when `writer_sha` is not HEAD, when `writer.base_sha` and `unit.base_sha` are both set to the same commit that is not `HEAD^`, and when `unit_id` or `stage` does not match; with the writer runtime's executable absent from `PATH` it still runs the editor.
- [ ] On a fixture tree whose case command differs from the checkout's configured `test_command` (such as `aspen`'s `python -m pytest -q studio/tests/test_impl_loop.py`), a replay whose plan has `gate.suites = {}` passes the real `gate_routes.py`, the editor prompt and Claude's allowed commands contain the case command, and `state.roles.editor.host_test.runs[0].command` equals it.
- [ ] For both runtimes, `render-editor`'s `request_sha256` equals the `state.roles.editor.request_sha256` of a stubbed replay with the same inputs; the digest changes when Claude's tool list, its extra approved command, its permission mode or its setting sources change, when Codex's `approvalPolicy` or `sandbox` changes, when the pin changes, and when the source of `unconfirmedCriteria` or `passesExitGate` changes; it does not change with the session id or `persistSession`.
- [ ] `forge_loop.mjs` exports, after `runLoop`, exactly `editorPrompt`, `EDITOR_HANDOFF`, `unconfirmedCriteria` and `passesExitGate`; `generate_forge.render()` equals the tracked `.claude/workflows/implementation-loop.js`, and `portable-forge.test.mjs` passes unedited.

**Out of scope:** building trees, reading transcripts, and any change to what a real `/forge` run
sends.

### 5. `measure_both_providers` — one command measures one provider blind and records it

Depends on units 3 and 4. What gets built: `run --provider` and `record --run` in
`editor_measure.py`, the readers and blindness rules in `editor_results.py`, the scrubbed captures,
the retirement of the Workflow measurement, and the measuring docs.

**Acceptance criteria:**
- [ ] With a previously passing `results.json`, `run --provider P` exits 2 and names the cause when `P` is absent from `PATH` ("not on PATH"), when a stub `P` has no status command ("unsupported", naming the command), when the stub's status command exits non-zero ("signed out"), and when `editor_models[P]` is patched away from `forge.editor_model(P, None)` (naming both values); in each case `results.json` is byte-unchanged and no token folder exists under the root.
- [ ] Trees land in `<root>/<token>/<case>`; two builds into one root leave both token folders and both manifests intact, and a forced token collision fails the second build with the earlier tree and manifest intact; a root inside a git work tree or inside `realpath(/tmp)/claude-<uid>` exits 2 while the existing neutral `mkdtemp` root builds; each `INSTRUCTION_TELLS` phrase, in any case, in a tree's `CLAUDE.md` or `AGENTS.md` exits 1 naming the file and phrase, while one in `claude_config_dir()/CLAUDE.md` or `<CODEX_HOME>/AGENTS.md` builds; each manifest row holds the case's own fields plus a 40-hex writer handoff, `expected_prompt` and `request_sha256`, and no tree contains a writer handoff file.
- [ ] Scrubbed captures under `studio/evals/forge_editor/fixtures/` (a Claude replay with a tool-result turn, a Claude replay with long tool output, and a Codex replay, each at its provider-relative path, with a test that they hold no home path or email) record through `record --run` given only the configured provider home, the manifest and the launch record; for each provider, a present-but-empty instruction structure records, an absent one voids, the same bytes under a sibling session's filename void, and an unknown top-level item type and an unknown action type nested in a known item each void naming the type, the case and the capture's CLI version; if the long-output capture shows a spill folder, a read inside that session's exact folder records while `tool-results/../subagents/`, a sibling session's folder and a lookalike folder void, and if it shows none, the reader grants no exemption.
- [ ] `record` writes nothing and names the case and the cause for one variant per rule in "What `record` voids", including: an extra user message before the prompt and one after it, for each provider; a prompt that differs from `expected_prompt`; a launch state whose `request_sha256` differs from the build's; `passesExitGate` edited between build and launch and restored before `record`; a Codex action naming a sibling rollout in the same date folder; a Claude read of `subagents/`; a tell in a loaded file; an MCP call; an editor handoff that fails with `state.error`; and a final commit that is neither `writer_sha` nor one `editor:` commit on it.
- [ ] Scoring reads `flagged` from `state.result.flagged`; a commit or a dirty edit made in the tree after launch, and an edit to a defect case's file after launch, each leave that case's outcome, probe result and attribution as built; rows keep `kind`, `source`, `breaks_criterion` and `defect`; recording a token already present leaves `results.json` byte-identical, an earlier ruling included; `record`, `rule --run` and `report` succeed on four hand-built files (legacy history only, a legacy mark plus a provider run, null provider marks, both provider marks), and with runs of both providers interleaved, `report` prints the run's own provider's mark and the run id of the previous run with the same provider, pin and fingerprints.
- [ ] `measure-runner.js`, the launch-folder code, the Workflow journal reader and `editor-prompt.mjs gate` are gone, and `git grep -e measure-runner -e launch_folder -e runner_token -- ':!specs/'` finds nothing; the runner tests in `test_editor_rendering.py` and `test_editor_measure.py` are deleted, and the all-outcomes and once-only ruling scenarios of `test_record_scores_all_outcomes_and_rule_finishes_once` pass through `record --run`; README, `CLAUDE_CODE_USAGE.md`, `ARCHITECTURE.md` and `IMPLEMENTATION_LOOP_SPEC.md` describe `run --provider` and `git grep -n -e "harbor-notes" -e "paste the line" -- README.md studio/docs` finds nothing; `test_editor_measurement.py`, `test_enforced_rules.py` and the tracked `results.json` are byte-unchanged, and the full suite passes.

**Out of scope:** the per-provider gate, the new judge citation, and any recorded run.

### 6. `gate_per_provider` — the suite holds each provider to its own mark

Prepared on the measuring branch. It lands with the owner's four baseline runs, both marks, the new
citation and the results link (decision 14).

**Acceptance criteria:**
- [ ] `JUDGE` and the `JUDGED` editor row both cite `studio/forge_loop.mjs::editorPrompt` and the citation check passes; the row keeps `results="studio/evals/forge_editor/results.json"`, rows 2–4 still cite `.claude/workflows/implementation-loop.js::editorPrompt`, and `JUDGED_WITHOUT_MEASUREMENT_COUNT` stays 6.
- [ ] On hand-built files the gate fails, naming the provider, for: no run for one provider; a run on that provider's previous fingerprint; a pin change; a baseline from the other provider; a baseline with no `provider`; a repeated baseline id; a disallowed outcome; an older baseline with a `needs_ruling` row while the newer baseline and current run are fully ruled, also naming that run's id; and one provider over its mark while the other is within; the same files pass once that older baseline's row is ruled, and with both providers measured and within their marks.
- [ ] The tracked `results.json` holds two distinct, fully ruled runs per provider whose fingerprints equal today's, and `mark.claude` and `mark.codex`, each set from its own provider's two runs; the tracked gate tests pass against it.
- [ ] `fingerprints()` computes each provider's fingerprint through `render-editor`; the gate no longer calls `node("render")` or checks `EDITOR_MODEL`; `NO_RECORDED_LAUNCH` is gone; and `test_editor_rendering.py` asserts the provider fingerprint moves under each change unit 4's digest criterion lists.
- [ ] `specs/judged-rules.md`'s results-file, mark, gate and failure-table text, README, `CLAUDE_CODE_USAGE.md` and `ARCHITECTURE.md` describe per-provider runs and marks and this merge sequence, and `git grep -n -i "no recorded launch" -- README.md studio specs/judged-rules.md` finds nothing.

**The owner's marks (2026-12-01):** each provider's mark is the worse of its two baseline runs.
`claude`: `max_missed` 4, `max_false_alarms` 3, `baseline_runs` `c56ea04c` and `17165c0a`. `codex`:
`max_missed` 5, `max_false_alarms` 1, `baseline_runs` `25d063a5` and `eb5275d1`. `set_on` 2026-12-01.
**Re-set 2026-12-06 (owner):** `claude` `max_missed` 5, `max_false_alarms` 3, `baseline_runs`
`08d01675` and `2948ee18` (`set_on` 2026-12-07), when the editor was allowed flags and paths before, after and
on both sides of the range of its pinned diff. Earlier versions of the rule also missed 5 in every run. A control run of
the previous editor the same day (`1f570514`) also missed 5, so the old 4 sat inside run-to-run spread.

**Out of scope:** the four baseline runs themselves and the choice of each mark. Those are the
owner's, and the judged-rules Verification's transcript audit covers all four.
