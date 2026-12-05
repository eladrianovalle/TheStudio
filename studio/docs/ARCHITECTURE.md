# Studio Architecture

Studio prepares run instructions, dispatches Claude Code and Codex for opposite sides of each debate or implementation loop, and packages their artifacts for reuse.

---

## 1. High-Level Flow

```
run_phase.py prepare
        ↓
<active_output_root>/<phase>/run_<phase>_<timestamp>/instructions.md
        ↓
AI assistant executes Advocate ↔ Contrarian loops
        ↓
Artifacts saved back into the run folder
        ↓
run_phase.py finalize
        ↓
<active_output_root>/index.md + <active_knowledge_root>/run_log.md updated
```

All intelligence lives inside the assistant’s execution. Studio’s job is to keep the prompts, roles, artifacts, and logs organized.

---

## 2. Core Components

| Component | Purpose |
| --- | --- |
| `run_phase.py` | CLI entrypoint: `prepare`, `finalize`, `validate`, `cleanup`, clarity, install, decision, `stats`, setup, offload, `notify`, `check-specs` and `check-packs` subcommands. `finalize` writes `findings.json` only when the run has none and never merges into it, to preserve verdicts the verifier wrote back. `setup --answers` accepts inline JSON, which lands in argv where any process listing can read it, so a setup step that ever needs a secret must take a file path. |
| `run_phase_roles.py` | Loads `studio.manifest.json`, applies role packs with dependency injection, applies project-local overrides, and normalizes per-role filenames. |
| `role_overrides.py` | Project-local role customization: loads `.studio/roles/*.json` overlays, validates structure, shallow-merges with manifest roles. |
| `persona_overrides.py` | Project-local single-phase persona overrides: loads `.studio/personas.toml`, per-phase shallow-merges over the shipped `PHASE_DETAILS` defaults. |
| `decision_points.py` | Inline decision point parsing (P0/P1/P2 blockquote format), formatting, `decisions.md` generation, run directory scanning. The blockquote shape agents are told to emit lives in constants here that `run_phase.build_instruction_doc` and `scopes.py` import, so prompts and the parser share one format. Tests parse the shared template and example. The parser accepts a question after the bold label or inside the bold span because agents write both. |
| `findings.py` | Contrarian finding parsing: the machine-readable `FINDING` blockquote format (owns `FINDING_BLOCK_TEMPLATE`, injected into contrarian prompts by `scopes.py`), parsed into `findings.json`, which `finalize` writes at the end of a run. Sibling of `decision_points.py` — a `Finding` mirrors a decision point. `findings.json` carries a `schema_version`; the loader reads that shape and the unversioned bare list every pre-2026-09 run wrote, so no archived run is orphaned. A row that is not a record, or lacks a field a `Finding` needs, is skipped rather than crashing finalize. |
| `verifier.py` | Independent finding-verifier core: selects Medium-confidence findings, applies a verdict, and writes the adjusted confidence back into `findings.json`. Pure, gate-tested logic behind the `.claude/workflows/finding-verifier.js` Workflow, whose fresh agent re-checks each finding from ONLY its quote — never the contrarian's reasoning (the anti-anchoring firewall). **`finalize` names the step**: when a run leaves Medium-confidence findings with no verdict, it prints the `/finding-verifier <run_dir>` invocation. Studio runs no agents itself, so without that line the step lived only in this doc and was never taken — every finding in every repo carried a null verified confidence. The verdict determines confidence (confirmed → High, unconfirmed → Low, uncertain preserves the original), which tracks whether the flaw is real. The Workflow pairs each verdict with the row index from selection. Eligible findings can run concurrently because each verifier sees only its own quote. The select step calls `verifier.select_rows_for_run` to avoid assembling invalid inline Python. It wraps the rows in a `findings` object to satisfy the tool schema. |
| `clarity.py` | Per-topic Clarity Score tracking from answered decisions. Controls agent question density and adapts to context scope. |
| `question_mode.py` | Pre-flight question surfacing (`--mode questions`): generates decision-collection instructions for advocate/contrarian. |
| `scopes.py` | Three-tier scope configuration: alignment → depth → polish, with output budgets and debate modes. Also home to `CONTRARIAN_MANDATE` (the shared contrarian editor + evidence-gate identity injected into every deliverable contrarian prompt). |
| `design_mandate.py` | `DESIGN_CRITIQUE_GUIDE`: the game-adapted AI-slop blacklist, the "would a designer be embarrassed?" self-gate, and the Goodwill Reservoir UX score. Injected into **design-phase** instructions only (`run_phase.build_instruction_doc`). Prompt-data sibling of `scopes.py`. |
| `cleanup.py` | TTL-based (30 days) and budget-based (900 MB) cleanup of run artifacts, plus loose file removal for legacy artifacts outside run directories. **A finalized run — any run `finalize` has been through, whatever status it recorded — is never deleted, by either rule.** Only unfinished prepares age out; when the budget cannot be met without touching a finalized run, cleanup reports how far over it is and leaves them alone. A run whose `run.json` cannot be read counts as unfinished, so it remains eligible for cleanup. |
| `rerun.py` | Detects rejection context from prior runs and generates rerun instructions. |
| `verdict.py` | Extracts APPROVED/REJECTED/UNKNOWN verdict from agent output. |
| `stats.py` | Pure cross-run aggregation, formatting, and the shipped-features roll-up (`aggregate_stats`, `format_stats`, `summarize_shipped_specs`, `summarize_session_health`, `_parse_usage_log`). Also owns `parse_frontmatter`, the single reader of a spec's leading `---` block — `spec_rules.py` and `run_phase._shipped_spec_records` both call it, so the gate and the dashboard can't disagree about what a spec says. `build_plan_section` (with `strip_fenced_blocks`) is the matching single reader of a spec's `## Build Plan`: it blanks fenced code blocks first and then takes the *last* heading that reads exactly `## Build Plan`, so neither a spec that quotes the plan format in a fenced example nor one keeping an earlier plan under a labelled heading (`## Build Plan (as originally proposed)`) can be read as the plan in force. `near_miss_build_plan_headings` covers the other side of that exactness: when the only Build Plan heading a spec has is one the exact match misses — a label, a lower-case word, a third `#`, a doubled space, up to three spaces of indentation — the plan under it would otherwise be invisible to every reader, so rule 7 names the heading and asks for the exact one. Three spaces is markdown's own bound, so an indented heading a reader sees rendered normally is refused rather than passed over; at four it is an indented code block, and a spec quoting the format in its notes stays quiet. `indistinguishable_build_plan_headings` is the one case where a second Build Plan heading is a defect even with the real one present: a label says the section is not the plan, but a doubled space, a lower-case word or a third `#` says nothing of the kind, so rule 7 names it before it reads any units. Saying nothing is the whole test, which is why the heading level is not part of it — `### Build Plan` beside the real one otherwise falls through both nets and its units are read by nothing. Both nets stop at level 2, though: a spec's frontmatter is YAML that carries its notes on `# ...` comment lines and nothing here strips it, so reading a single `#` as a heading would refuse a spec over a line no renderer shows. `near_miss_build_plan_section` reads a near-miss plan anyway for the id-collision check, which has to see the ids of `draft` and `shipped` specs that rule 7 never complains about; it is bounded by its heading's own depth, with a level-3 unit heading at that depth continuing the plan, so a `### Build Plan` does not swallow the sibling `###` sections after it. That continuation is level 3 only — the one depth a unit is written at — because at every depth it defeats the bound for the real heading too, where a ``## `stats.py` — what changes`` after the plan would read as more plan. The completion ledger reads the same section: `parse_build_plan` accepts any entry opener carrying a backticked `snake_case` id — the heading form rule 7 pins and the numbered-bold form most older specs use — because rule 7 fails a build only in Studio's own CI and is merely reported elsewhere, so a reader that demanded its shape would find nothing in almost every consuming repo's specs. `built_unit_ids` reads `writer:` / `editor:` ids out of a commit log and keeps `writer(stuck):` escalations in a separate set (built wins when a unit has both), `reconcile_units` sorts planned units into unbuilt, escalated, dropped and built, and `format_obligations` renders that block from the obligation queue plus what the ledger knows that the queue has no opinion about. `DROPPED_LINE` — the date-and-reason line that closes a unit without building it — is shared with rule 7 so the shape the suite demands and the shape the ledger reads cannot drift apart; it accepts an em dash, `--` or `-` as the separator, because a hand-typed hyphen that failed to match would leave the unit nagging with no hint why. `strip_fenced_blocks` closes a fence only on a run of backticks at least as long as the opener, because specs quote templates inside four-backtick fences so an inner three-backtick block does not end them. `built_unit_ids` matches commit bodies as well as subjects, with one optional list bullet, so GitHub's default squash body (`* writer: <unit_id>`) still reads as built. Backs the `stats` command; moved out of `run_phase.py` so the number-crunching has no I/O. |
| `obligations.py` | What this repository owes, derived and never stored: `derive()` turns approved specs (`SpecView`) plus a reconciled `UnitLedger` into a sorted list of `Obligation`s, and `format_queue` renders them. The queue first lists completed specs still at `approved`, which point at `/sprint-review` rather than asking for the flip, then completed specs whose measured evidence needs follow-up, then overdue blank evidence, then unbuilt units. Pure in the strict sense: no filesystem, no git, and no clock of its own — the caller passes `today`, which is what makes a deadline testable. It returns an empty list whenever `ledger.built_known` is False, inheriting the ledger's own rule that silence beats a lie. The evidence file's name, its skeleton placeholder and `parse_due` are the ones `spec_rules.py` imports. `run_phase._obligations_and_ledger` is the one place that reads the specs directory and git for it; `show_stats` prints the whole queue and `_unfinished_context` names the first one in the session brief. |
| `spec_rules.py` | Every way one spec breaks the spec convention, as text in and sentences out: `violations` (status, evidence file, `verification_due`, a shipped spec's evidence and outcome lines, and `build_plan_problems` for an approved spec's Build Plan shape) and `duplicate_unit_ids` across a directory's specs. Each message names the spec by the path the caller passes, so it opens from the project root in either specs layout. `violations` takes the lines `/spec`'s evidence skeleton prints as an argument, or `None` to skip the one check that needs them. A separate module from `obligations.py` because it needs `stats.py` at runtime and `stats.py` already imports `obligations`. `run_phase.py check-specs` and the session brief's spec sentence read the specs directory for it; `tests/test_spec_verification.py` proves it and fails Studio's own suite on any problem in `specs/`. |
| `message_lint.py` | The `/message-draft` linter, run as a script on a saved draft: checks the `Point:`/`Ask:` header, the 2,000-character ceiling, word, bullet and label counts, formatting that would break on the named platform's paste, and a short list of filler phrases, kept short on purpose: each is something a person would cut on a reread, not a style preference. Exits 1 when there is something to fix. Stdlib only, imports nothing from Studio. |
| `session.py` | Pure builder for the automatic `session.json` health record (`build_session_record` + `_summarize_decisions`). Mirrors `stats.py`: data-in/data-out, no I/O; `run_phase` finalize reads the run dir and hands the pieces in. Every field is counted from a file the run already produced, so nothing in the record waits on a human. An answer with no attribution counts as settled by the user; only an explicit `assumption` counts as a guess. |
| `config_loading.py` | The single shared TOML loader: picks `tomllib` (3.11+) or the `tomli` fallback (3.10) with one consistent error message. Imported by `run_phase.py`, `scopes.py`, `cleanup.py`, `persona_overrides.py`, `impl_loop.py`, and `integrations/slack_digest.py` so no module carries its own copy. |
| `forge.py`, `forge_host.mjs`, `forge_codex.mjs`, `forge_claude.mjs` | Resolve a portable build plan, supervise its Git checkpoints and tests, and launch each role in a fresh context on its selected runtime in the worktree. A Claude role runs with `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`: a background command that finishes after the role answers starts another turn and a second result, which the host refuses. The adapters keep provider output private: from Claude's print mode only the terminal result, which carries the validated handoff, leaves the adapter, and the Codex adapter takes routing evidence only from notifications for its own thread and turn, never raw model messages or tool output. Structured-output transports require every property, so the host sends an absent optional handoff field as `null`. It verifies the exact tree it will commit, even if the index changes after staging, and moves the named branch by compare-and-swap, so a branch switch cannot redirect the commit and an intervening commit is refused rather than overwritten. |
| `forge_loop.mjs`, `generate_forge.py` | The shared writer/editor prompts, schemas and gates, and the generator that packages them for the import-free Claude Workflow. |
| `impl_loop.py` | Implementation writer/editor loop config: `LoopConfig` + `load_loop_config()`. Projects the resolved config into runtime knobs (editor on/off, read scope, output budget, mutation/static gates, and the optional `observe_command` that lets both agents capture the running product) for the `implementation-loop.js` Workflow, read by running the module as a script (`python .studio/source/impl_loop.py`, or `python studio/impl_loop.py` in this repo). Both that script and `forge.py` get the knobs from `load_knobs()`, which adds one double-quoted `check-packs --config "<the config file>"` command to `static_checks` when the config declares a pack, leaving the file's own list as written; an invalid `[packs]` table raises `LoopConfigError`. `load_knobs()` also adds `suites` (the `[gate.suites]` tables, validated by `gate_routes.check_suites`, a refusal becoming a `LoopConfigError`) and `gate_config` (the config file relative to its repository's top level, or `null` outside one); neither `[packs]` nor `[gate.suites]` is ever a `LoopConfig` field. `--branch` freezes both into the loop record, and `--check` routes over them. `LEGACY_STATIC_CHECK_COMMANDS` refuses, with its replacement command, each of the three bare tool names Studio once wrote into `static_checks`, because a leftover name runs nothing while the gate reports clean; only those three, since refusing anything that looks like a name would reject someone's one-word script. `STACK_MARKERS` recognises Rust and Unity without serving them: without the Rust row, a Rust game whose `package.json` only describes CI tooling would be handed `npm test`, a pass that tests none of the game, and a Unity run needs a wrapper because the editor reports success even when it found no tests. A Node repo's lint command takes no `{paths}`, because appending paths to a script that names its own target widens the run. mutmut's `setup.cfg` is read with a raw parser, so a `%` in a path cannot crash the wizard, and a blank `paths_to_mutate` leaves the mutation gate off. |
| `gate_routes.py` | The gate's router: which test commands a unit's changes call for. `check_suites` validates `[gate.suites]` (each refusal starts `bad-suite:` and names the file and the suite; with a root it also refuses a path that does not exist as written). `changed_files` is the sorted union of `git diff --name-only --no-renames -z <base_sha>` and the untracked, non-ignored files, minus `.studio/output/impl_loop/` and `reviewer-concerns/`; `config_changed` asks whether the gate config is among them before that drop. `route` picks every suite covering a changed file, in file order, and the default last when a file is unclaimed or nothing changed; `run` runs each through the shell from the tree root with output on stderr, all of them even after a failure. A failed git call raises `RoutesError`. Stdlib only and imports nothing from Studio, so the portable host can later load it as one file. `impl_loop.py --check` imports it. Design: `specs/gate-suites.md`. |
| `finish_check.py` | The finish-check Stop hook Claude Code runs when a turn ends: it holds the first stop of any turn whose final message is 600 characters or longer open once, handing the assistant one paragraph (as the Stop hook's `additionalContext`, so Claude Code shows no error notice) asking it to re-read its own message for work it deferred that nothing was blocking, and lets the second stop through. Stdlib only and **imports no Studio module** — it must exit 0 on every path, and a module that can raise at import time would break a session before any guard could catch it. Reads three fields of the hook payload (`session_id`, `stop_hook_active`, and the length of `last_assistant_message`, never its words) and nothing else; the repeat guard is a marker file under the system temp directory, keyed by a hash of the session id to keep payload values from creating paths outside the marker directory. Using the system temp directory keeps per-turn state out of repositories that track `.studio/`. The marker directory is per-user, and a marker is trusted only after `marker_dir_is_private` confirms its owner and that group and others have no access, because on a shared `/tmp` anyone could create the directory first and spend another user's check. `os.getuid` and `os.O_NOFOLLOW` are read through `getattr`, so the import cannot fail where they do not exist; there the privacy check fails and the stop goes through. The 600-character cutoff is an unmeasured heuristic (short finals tend to be status lines): `finish_check_tally.py --min-final-chars 600` counts the checks it keeps, and only transcripts recorded before the cutoff can show what it skips. The cost is real and worth stating: **one extra model round-trip on most turns, in every repo**. `install.py` copies it to `.studio/source/finish_check.py` and registers it under `hooks.Stop` in `.claude/settings.local.json`; `init --no-finish-check` / `update --no-finish-check` or an empty `.studio/finish-check.off` switches it off, independently of the SessionStart nudge; the hook checks for that file itself, so creating it takes effect on the next stop. Design: `specs/shipped-finish-check.md`. |
| `command_guard.py` | Reads a Bash `PreToolUse` payload from stdin. For `git worktree remove`, it checks the worktree as seen from every directory the command could be in: the payload's working directory and each preceding `cd`, whether or not a subshell or pipeline kept it, then Git's `-C` options. It also reads a command that follows a shell keyword or prefix (`do`, `then`, `if`, `!`, `{`, `time`, `env`, `command`), and a removal whose target holds `$` or a backtick is checked against every registered worktree. It refuses a removal after more than 32 such directories. It checks untracked files, including ignored files, under `.studio/output/`, `studio/output/` and `reviewer-concerns/`. If a file lacks a surviving copy at its relative path in the main checkout, the guard emits a JSON denial with the prefix `Studio guard (worktree-artifacts):` and a copy command. It also reads the tree's `/forge` loop record (`studio-forge.json` in its git directory) for three rules: `forge-branch-lock` denies `git switch` and a branch-switching `git checkout`, and `forge-commit-branch` denies `git commit` off the recorded branch, both only while the record is unchecked and under `BRANCH_LOCK_HOURS` old; `forge-check-before-push` denies `git push` and `gh pr create` of the recorded branch while the record is unchecked, and asks (deny outside the `default`, `plan`, `acceptEdits` and `auto` permission modes) when the record was checked with problems or cannot be read. Two opt-in rules come from the repository's `guard.toml`, read beside the script (`.studio/guard.toml` when installed, `studio/.studio/guard.toml` in a Studio source checkout, which commits one with both on) and applied only to a tree whose git common directory is the script's own: `ask_before_merge = true` makes `gh pr merge` ask (deny outside those four modes), and `pr_base = "<branch>"` denies `gh pr create` and `gh pr edit` whose `--base`, `--base=` or `-B` names another branch. Everywhere, `no-pr-references` asks (deny outside those four modes) before `gh pr create` or `gh pr edit` whose `--title`, `--body` or `--body-file` names another pull request (`PR #N`, `pull request #N` or a `/pull/N` link). If a policy file exists and cannot be read or parsed, including when neither `tomllib` nor `tomli` imports, the guard denies `gh pr merge`, `create` and `edit` and names the file. It strips recognized heredoc bodies before tokenizing the command. Quoted punctuation and some heredoc delimiters can lead to incorrect decisions. The guard has an eight-second deadline on POSIX. Its shell wrapper reports a missing script or interpreter and turns a failed invocation into exit 2. See `specs/enforcement-layer.md`. |
| `finish_check_tally.py` | Grades the finish-check hook from Claude Code's own transcripts: every check is in `~/.claude/projects/` either as a refused stop (an `isMeta` hook-feedback record) or as a context note (a Stop `hook_additional_context` attachment), followed by what the assistant did before its window ends: at the next real user prompt, a queued turn, the next finish-check record in either the block or the context channel, or the end of the transcript. Prints, for every check outside the repo it is run from, whether that turn ran a tool and whether it changed something (an edit, a commit, a pull request, or a recognized Bash write), then checks the spec's 8-of-30 criterion over every window of 30. Bash writes include file redirects. The redirect check ignores `2>&1`, `>/dev/null`, heredoc bodies, and quoted strings so a `>` in a jq filter or grep pattern does not count. `--channel block` or `--channel context` keeps one form and `--min-final-chars N` keeps checks whose final message had at least N characters of text. Handing work to another agent is reported on its own line and never counted as a change, because that agent's work is in its own transcript, which the tally does not read. Stdlib only, writes nothing. This is the evidence behind `specs/shipped-finish-check-eval-results.md`. |
| `editor_measure.py` | Measures the `/forge` editor on one provider (`specs/blind-measurement.md`) on the trees described in `specs/judged-rules.md`, "A case". `python studio/editor_measure.py run --provider claude|codex [--root <dir>]` checks the provider's CLI is on `PATH`, has a status command, is signed in and runs the pinned editor model (exit 2 otherwise), builds, launches and records. `build` alone reads each case file under `studio/evals/forge_editor/cases/` and makes, under `<root>/<run id>/` (default root `~/checkouts`, run id a fresh 8-hex name created exclusively), a standalone repository on the unit's `impl/<unit_id>` branch holding the case's `writer:` commit and nothing later: no remote, no reflog, no `FETCH_HEAD`, no object for any later commit, and no `reviewer-concerns` file. A case with a `tree_sha` or a `patch` gets an amended commit that keeps the writer commit's message, author, committer and dates, so two builds give the same commit id. A case's `base_patch` changes the writer commit and its parent alike, for a file the writer did not touch, so the editor's diff is unchanged. Every spec's `verification_due` is moved forward by the days since the writer commit, in that commit and its parent, so a historic tree's evidence deadlines have not passed. It then proves the case (its test command and the suite CI runs pass, a defect case's probe fails, a clean case's probe passes, every criterion is in the spec as the tree has it, and the writer commit leaves that spec unchanged) and cleans up after the proof. The writer handoff, the replay plan, the expected prompt and the request digest from `forge_host.mjs render-editor` go into the manifest under `studio/output/editor_measure/<run id>/`, never into the tree. A case that fails any check, or an instruction file an editor would load that holds an `INSTRUCTION_TELLS` phrase, stops the build by name (exit 1); missing history or a bad root exits 2, and a root inside a git work tree or inside `realpath(/tmp)/claude-<uid>` is a bad root. A root or tree name holding a word like "eval" or "case", or a character the loop cannot quote, is refused, because the editor sees the path. Stdlib only. Like `finish_check_tally.py`, it is **not in `SOURCE_FILES`**: it measures Studio's own editor against Studio's own history, so it never ships to installed repositories. |
| `packs.py` | Packs: domain rules a repository opts into by declaring `[packs.<name>.<department>]` in its `.studio/implementation_loop.toml`. `declared_departments` validates that table against the shipped packs (an unknown pack, department or key, a blank `asset_command`, or a route the pack does not offer raises `PackConfigError`). `report_problems` is the pure judge of an asset report: ids, kinds, the repository's routes, required metrics, and each metric's value against its `max`/`min`. `check_packs` is the one runner with side effects, behind `run_phase.py check-packs`: from the git toplevel it snapshots the tree, runs the repository's `asset_command` through the shell, snapshots again, judges stdout, applies the code-only rule when the repository's routes leave out the pack's `allowed_by_route`, prints each problem and the pack's doc path, and saves the problems and stdout under `<git-dir>/studio/pack-reports/`, which is per-worktree and never an untracked file. `session_note` is the session brief's pack line, its own block in `_do_check_updates`: it names each declared pack's doc by a path that opens from the project root and repeats the count and first entry of the saved problems (or of a malformed `[packs]` table), running nothing but `git rev-parse --absolute-git-dir`. The tree snapshot fingerprints every dirty path's mode and bytes, because the writer's uncommitted change means a status listing alone would miss the command rewriting an already-modified file. Imports only `config_loading` and `impl_loop`. Design: `specs/pack-mechanism.md`. |
| `packs/<name>/pack.json`, `packs/<name>/*.md` | A pack's contract, data only (its departments, routes, asset kinds and the metrics each must report, and the binary-file extensions only one route may track), and the doc that tells an agent how to work within it. The doc is inert unless the repository declares the pack. `install.py` ships both through `PACK_JSON_GLOB` and `PACK_DOC_GLOB`. Studio ships one pack, `game`, whose art department knows `mesh` and `animation`. |
| `install.py` | Cross-repo installer: `init`/`check-install`/`update` copies source + slash commands into any project. Injects coding principles into target's `CLAUDE.md` via sentinel markers. Also writes three hooks in `.claude/settings.local.json` (per-user, gitignored): the SessionStart session brief and the Stop finish-check, each with its own flag and its own `.studio/` opt-out sentinel, and the `PreToolUse` command guard, which has no off switch. An update refreshes the guard when the source supplies the script, including on an already-current install. A hook's group is replaced where it stands, so a second run leaves the file byte for byte as it was. `finish_check.py` and `command_guard.py` are the two files it copies and deliberately keeps OUT of `MANIFEST.json`: manifest membership is what the clobber guard reads, and a guarded hook would let one local edit to it freeze that repo's entire update stream, so the copy is overwritten every run instead. **Before rolling the finish-check out, remove any global `hooks.Stop` registration of the same hook** (`~/.claude/settings.json`) — both would fire on the same stop and race one marker file, and the installer cannot detect the global entry. `RETIRED_SLASH_COMMANDS` names commands Studio once shipped and no longer does: add a name the day it leaves `SLASH_COMMANDS` and never remove one, because an entry costs a file check while a missing one leaves a stale command answering with pre-rename behavior and nothing saying so (issue #95). `update` sets both hooks before any early return, so `--no-hook` or `--no-finish-check` on an already-current repo still takes effect, and it refuses to run when the source cannot be resolved: the fallback snapshot has no `.claude/`, so the re-install and prune would delete every installed command (#113), and refusing is recoverable where deleting is not. `init`, `check-install` and `update` prefer the committed default branch when resolving a source checkout, to avoid copying files from in-progress branches. A stale source can use its upstream ref, and a supplied source directory or unavailable committed tree can use the source files directly. The opt-in source fast-forward runs only when HEAD is the default branch (a detached or feature-branch HEAD could otherwise move the wrong ref), the tree is clean, and git accepts it as a true fast-forward. |
| `offload.py` | CLAUDE.md analyzer: classifies sections, detects embedded constraints, scores pointer strength, generates offload reports, manages canary tokens. |
| `setup.py` | Setup wizard: project configuration after install. Tracks setup state in `.studio/SETUP.json` and authors the per-repo config files with incremental versioned steps: role overrides, phase personas (`.studio/personas.toml`), cleanup, the `/unstale` audit override (`.studio/unstale.toml`), the `/smoke` profile (`.studio/smoke.toml`), and the `/forge` gate commands (`.studio/implementation_loop.toml`). Its `suggest_*_from_stack` helpers keep marker detection separate from `impl_loop.STACK_MARKERS` so the wizard can suggest defaults when the gate would refuse to guess. A dated `WIZARD_STAMP` marks the generated gate file. Detection accepts any stamp date and requires a blank test command, so filling in the command keeps it from being treated as an unfinished template. |
| `validators/` | `DocumentValidator` and `CodeValidator` for post-run quality checks. |
| `integrations/slack_digest.py` | Outbound run-digest notifier. Posts a finalized run's status/verdict/summary to a Slack Incoming Webhook (Block Kit) and/or an n8n Webhook node (flat JSON), stdlib `urllib` only. Config from `.studio/integrations.toml`; fires via the `notify` subcommand and auto-fires on `finalize` (soft-fail). The Slack body prefers the run's short plain-language digest when it wrote one, because `summary.md` is often dense and gets truncated; the "Final doc" field gives the path to the full summary. |
| `studio.manifest.json` | Declarative description of phase-level personas, Studio role definitions, and role dependencies. |
| `role_packs/*.json` | Curated sets of Studio roles (e.g., `studio_core`). Operators pick a pack, then add/remove roles with CLI flags. |
| `config/scopes.toml` | Default scope configuration for studio phase runs. A project override at `.studio/scopes.toml` is read *instead of* this file, not merged into it. |
| `config/studio_settings.toml` | Shipped retention/cleanup settings (`[cleanup]` thresholds) read by `cleanup.py`. There is no `.studio/` override path for these; edit the shipped file. |
| `config/implementation_loop.toml` | Shipped defaults for the implementation writer/editor loop — `[loop]` and `[editor]` only. There is deliberately no `[gate]` table: the gate commands come from the repo's own `.studio/implementation_loop.toml` and from nowhere else, so a repo that has written no file — or written one with a blank `test_command` — is refused at load, with the refusal naming that file and saying whether the key was blank or the file missing. A project file is read *instead of* this one; its `[loop]`/`[editor]` keys fall back to `LoopConfig`'s built-in defaults, not to this file's values, while a `[gate]` key it leaves out is empty rather than defaulted. Detection (`impl_loop.STACK_MARKERS` → `resolve_profile`) survives as `/studio-setup`'s opening guess when it writes that file; the loader never calls it. Loaded by `impl_loop.py`. |
| `setup.cfg` | `[mutmut]` config for mutation testing: the tool the `require_mutation_check` gate and the weekly mutation CI run. Lists which pure-logic modules to mutate and the pytest runner. |
| `.studio/roles/*.json` | Project-local role overrides. Shallow-merge with manifest roles (override keys replace base, unspecified keys inherit). |
| `.studio/personas.toml` | Project-local single-phase persona overrides. Per-phase shallow-merge over the shipped `PHASE_DETAILS` defaults (loaded by `persona_overrides.py`, authored by the setup wizard). |
| `.studio/update.toml` | Optional per-repo update behavior. `[update] auto_pull_source = true` in the **source** repo's copy lets `update` fast-forward your Studio source checkout when it is cleanly behind origin (see `install.py`). |
| `.studio/finish-check.txt` | Optional per-repo wording for the finish-check hook's paragraph. **Studio never writes this file and never overwrites it** — it is the sanctioned place to customise the hook, precisely because the script itself is replaced on every update. Absent, empty, unreadable or oversized falls back to the paragraph shipped inside `finish_check.py`, which improves with each update. Read by `finish_check.py` relative to its own location, so it works whatever directory the hook is run from. |
| `.studio/unstale.toml` | Optional per-repo override for the `/unstale` audit (`[snapshot]` commands + `[audit]` globs). Read by the `/unstale` command; absent it self-detects the stack. Authored by the setup wizard. |
| `.studio/smoke.toml` | Optional per-repo profile for the `/smoke` command: a single `[smoke]` table pinning how to stand up a live version to hand-test (`kind`, `setup`/`build`/`launch`, `url`, `ready_probe`/`ready_log`, `golden_path`, `teardown`). Read by the `/smoke` command; absent it self-detects the stack. Authored by the setup wizard. |
| `.studio/integrations.toml` | Optional outbound-webhook config for run digests. `[slack]` and `[n8n]` tables, each with `enabled` and `webhook_url_env` (env var holding the secret URL); `[n8n]` also takes optional `auth_header`/`auth_value_env` for Header Auth. Loaded by `integrations/slack_digest.py`. The old `[outcomes] ledger_path` key is gone — outcome data now comes from spec frontmatter — and a leftover `[outcomes]` table is ignored. |
| Role `prompt_doc` (optional) | Per-role pointer to a long-form prompt doc, surfaced as a link in the Role Menu. Studio ships none. Projects supply their own and set the path via a `.studio/roles/*.json` override; unset renders as `-`. |
| Active output root (`output/` or `.studio/output/`) | Run folders containing instructions, advocate/contrarian artifacts, integrator plans, summaries, and metadata. |
| Active knowledge log (`knowledge/run_log.md` or `.studio/knowledge/run_log.md`) | Append-only log of finalized runs for easy reference across repos. |

No other services, runtimes, or APIs exist.

### Where Artifacts Land

`get_artifact_root()` in `run_phase.py` answers one question — *is this Studio's own repo, or a
project that installed Studio?* — and the run folder, the knowledge log, the specs directory, and
the project-local `.studio/*.toml` config all hang off the answer. An explicit `--artifact-root`
or the `STUDIO_ARTIFACT_ROOT` environment variable beats every case below. With neither set, these
four are tried in order:

1. **cwd is inside `studio/` itself** — either the source tree or an installed snapshot at
   `<repo>/.studio/source`. A snapshot resolves to the consuming repo root, never to the snapshot
   directory; the source tree resolves to `studio/`.
2. **cwd is elsewhere in the source repo** — `studio/` is not a snapshot and cwd sits somewhere
   under its parent, which only Studio's own repo can satisfy. The artifact root is `studio/`, so
   a run from the repo root files its work in `studio/output/`. This case has to come before the
   two consumer checks below: the source repo keeps its own bare `.studio/` for `update.toml` and
   `usage.log`, and those checks would otherwise read it as somebody else's project.
3. **A `.studio/VERSION` above cwd** — the marker `init` leaves in a repo it installed into. The
   search walks *up*, so a call from a monorepo subdirectory still lands on the real repo root.
4. **A bare `.studio/` in cwd** — a repo that was scaffolded but never `init`'d, so it has no
   `VERSION`. This one checks cwd only.

The last two look mergeable and are not. An installed repo is found by walking up for `VERSION`;
a merely scaffolded one is found only by looking at cwd. Collapse them and a scaffolded parent
directory would start capturing runs from every child.

If nothing matches, Studio falls back to cwd and warns once — a genuine first run in a fresh repo.
Downstream, everything keys off whether the artifact root *is* `studio/`. When it is, runs land in
`studio/output/` and no bridge doc is written, because a bridge doc exists to point a separate
project back at Studio. Otherwise runs land in `<repo>/.studio/output/` and the first run
scaffolds that repo's `.studio/` and its `docs/studio-bridge.md`.

`get_specs_dir()` hangs off the same answer with one twist worth knowing: in the source repo the
artifact root is `studio/`, but `specs/` sits *beside* it, so that branch climbs one level to the
repo root. Everywhere else it is `<repo>/.studio/specs`. This is where `stats` reads the shipped
features it reports.

---

## 3. Prepare Command Path

1. Operator runs `python run_phase.py prepare --phase ...`.
2. `run_phase.py` loads the manifest and, for Studio phase:
   - Determines which role pack to use (default or `--role-pack`).
   - Applies `--roles` overrides through `run_phase_roles.resolve_role_list`.
     - Examples: `--roles +product +engineering +qa` or repeated flags `--roles=+product --roles=+engineering --roles=+qa`.
   - Builds `RoleDetails` objects with titles, deliverables, prompt links, and escalation cues.
3. `run_phase.py` writes:
   - `instructions.md` including header, artifact checklist, Agent Roles, Iteration Loop, **Role Menu**, and **Integrator Duel** guidance.
   - `run.json` with metadata plus `studio_roles = {pack, overrides, invited}` when applicable.
   - Empty artifact placeholders (per-role filenames for Studio).
4. The active index (`<active_output_root>/index.md`) is regenerated immediately so other repos know a run is pending.

---

## 4. Execute via AI Assistant

`prepare` fixes the advocate runtime. `run_phase_roles.py` dispatches each role through `forge_host.mjs` using the same provider adapters as Forge with read-only access. `finalize` checks provider records against artifact contents and the matching proposal. Runs prepared before runtime recording retain their original artifact checks.

The assistant reads `instructions.md`, the bridge doc, and any prompt docs linked from the Role Menu.

### Simple Phases (market, design, tech)

Advocate → Contrarian loop until `VERDICT: APPROVED` or max iterations exhausted. Then implementation (tech) or summary.

### Studio Phase: Three-Tier Scoped Debate (Default)

Studio runs use a scoped flow configured in `config/scopes.toml`:

1. **Alignment** (all roles, parallel, ~500 words each): Directional check on approach, fatal flaws, and high-level tradeoffs. Catches bad directions cheaply before deep dives.
2. **Depth** (per-role, sequential, no word cap): Full deliverables per discipline. Starts focused because alignment context is available.
3. **Polish** (one consolidated reviewer, not per-role pairs, under 800 words, 1 pass): Cross-discipline gut-check. Flag remaining conflicts, no new proposals.
4. **Integrator duel**: Synthesize all scope artifacts into `integrator.md` with `### Integrator Advocate`, `### Integrator Contrarian`, `### Integrated Plan`.

File naming encodes scope: `advocate--marketing--S1-01.md` (alignment), `advocate--engineering--S2-02.md` (depth iteration 2), `polish--consolidated--S3-01.md` (polish).

Use `--no-scopes` for flat mode (all roles at full depth, original behavior).

### Scope Configuration

`scopes.py` provides `ScopeConfig` with fields: `name`, `focus`, `max_iterations`, `output_budget` (word cap, optional), `debate_mode` (`"all_roles"` or `"per_role"`). The `generate_scope_instructions()` function embeds scope guidance into `instructions.md`.

The assistant handles sequencing, decisions and synthesis. Each dispatched provider returns a role artifact.

---

## 5. Finalize Command Path

1. Operator runs `python run_phase.py finalize --phase ... --run-id ...`.
2. `run_phase.py` looks up `run.json`, ensures `summary.md` exists, and calls `_validate_artifacts`.
3. `_validate_artifacts` logic:
   - Non-Studio phases: glob `advocate_<n>.md` / `contrarian_<n>.md` / `implementation.md`.
   - Studio phase: iterate through the invited roles stored in `run.json["studio_roles"]["invited"]`, using `collect_role_artifacts` to confirm both advocate and contrarian files exist. Missing roles are recorded.
   - Verify `integrator.md` and `summary.md`.
   - **Quality checks** (single-pass, warnings only): verdict presence, rubber-stamp detection (<200 chars), format validation, and scope stats tracking per scope. Results stored in `run.json["quality"]` and `run.json["scope_stats"]`.
4. Finalize updates `run.json` with status, verdict, iterations, quality checks, scope stats, and for Studio: `completed` + `missing` role lists.
5. The active index/log (`<active_output_root>/index.md` and `<active_knowledge_root>/run_log.md`) are refreshed, giving downstream repos searchable entries with summary links.
6. One additive, soft-fail side effect (never gates finalize): `run_phase._write_session_record` writes the automatic `session.json` health record into the run dir (built by `session.build_session_record`). Finalize asks the reader for nothing.

---

## 6. Role Packs & Manifest

- **Manifest** defines the authoritative personas. Each role entry includes:
  - `title`
  - `advocate_focus` / `contrarian_focus`
  - `deliverables`
  - `escalate_on`
  - `prompt_doc` (optional pointer to a project-supplied Markdown file; Studio ships none)
- **Role packs** enforce consistent combinations. Example `studio_core` includes marketing, product, design, art, engineering, test_engineer, and QA.
- **Role dependencies** are declared in `defaults.role_dependencies` (e.g., `engineering → test_engineer`). After resolving overrides, `resolve_role_list` injects co-required roles immediately after their trigger role, unless the operator explicitly removed them with `-role`. This guarantees that test integrity is always debated when engineering is present.
- Operators select a pack via `--role-pack` and tweak attendance with `--roles` additions/removals. This keeps instructions concise while maintaining a single source of truth.
- **Methodology enforcement**: Product, Engineering, and Design roles enforce MVI (Minimum Viable Interaction): every milestone must end in something usable. Engineering and Test Engineer enforce AI-TDD. See `docs/MVI_METHODOLOGY.md` and `docs/AI_TDD_METHODOLOGY.md`.

---

## 7. Files & Artifacts

```
<active_output_root>/
  <phase>/
    run_<phase>_<timestamp>/
      instructions.md
      run.json
      advocate_<n>.md / contrarian_<n>.md / implementation.md (non-studio)
      advocate--<role>--<n>.md / contrarian--<role>--<n>.md / integrator.md (studio, flat)
      advocate--<role>--S1-<n>.md / S2-<n>.md / S3-<n>.md (studio, scoped)
      summary.md
```

Indexes:
- `<active_output_root>/index.md`: table view
- `<active_knowledge_root>/run_log.md`: chronological log with verdicts, iterations, and summary links

---

## 8. Extending Studio

| Need | How to Extend |
| --- | --- |
| New Studio role | Update `studio.manifest.json` + add a prompt doc + include it in a role pack. |
| Alternate role pack per repo | Check `role_packs/*.json` into the shared repo; downstream bridge docs specify which pack to use via CLI flags. |
| New phase | Add entries to `PHASE_DETAILS` in `run_phase.py`, define deliverables, and update docs/tests accordingly. |
| Automation | Wrap `run_phase.py prepare/finalize` in repo-specific scripts, shell aliases, or assistant-specific commands. |

No direct imports or service layers are required: just CLI calls and Markdown artifacts.

---

## 9. Source of Truth

1. Code: `run_phase.py`, `run_phase_roles.py`, manifest, role packs.
2. Docs: README, CLAUDE_CODE_USAGE, STUDIO_BRIDGE_TEMPLATE, API, INTEGRATION_GUIDE, AGENTS_REFERENCE, ARCHITECTURE (this file), CODING_PRINCIPLES, MVI_METHODOLOGY, AI_TDD_METHODOLOGY, SCOPES_GUIDE, VALIDATION_GUIDE, TEST_DRIVEN_GUIDE, STORAGE_MANAGEMENT.
3. Outputs: `<active_output_root>/index.md`, `<active_knowledge_root>/run_log.md`.

Whenever the workflow changes, update all of the above in one commit. Studio deliberately has no hidden runtime: everything is visible, reproducible, and assistant-agnostic.

## Editor measurements

`studio/editor_measure.py` checks the provider, builds the isolated repositories, launches `forge_host.mjs replay-editor` in each, and exposes the run, build, fingerprint, record and rule commands. `studio/editor_results.py` renders requests through the host, reads each provider's saved session (Claude's `<config>/projects/*/<id>.jsonl`, Codex's `<home>/sessions/**/rollout-*-<id>.jsonl`), voids a case whose editor could have seen the measurement, and scores the host's verdict. A run's manifest and launch states live under `studio/output/editor_measure/<run id>/`.

`studio/evals/forge_editor/results.json` keeps every run, each tagged with its `provider`, and one mark per provider (`mark.claude`, `mark.codex`), each set from two baseline runs of that provider. Runs from before the per-provider measurement have no `provider` and can never be a current run or a baseline. `studio/tests/test_editor_measurement.py` is the gate. For each provider it renders the editor's request for a fixed reference unit through `forge_host.mjs render-editor`, so the fingerprint covers the prompt, the permissions, the exit gate and the pinned model but not the checkout's path. It then fails, naming the provider, when no run carries that fingerprint, the pin and the current cases fingerprint, when that run or a baseline has a row that is unruled or ruled without a note, or when the run is over the provider's mark. So a change that moves a provider's editor lands in the same pull request as a fresh run for that provider, and a new mark lands with its two baseline runs.

## Rule table and `/correct`

`studio/tests/test_enforced_rules.py` is Studio's rule table: `ENFORCED` pairs each rule with the code that refuses it and the test that proves it, `NOT_YET_ENFORCED` and `JUDGED` hold the rest, and down-only counts keep each list honest. Run `/correct` right after you correct an agent; it is the command that adds to this table, and it ships to installed repositories, where it uses whatever table that repository's instruction file names. `studio/repeats.py` is behind `run_phase.py repeats report`: it reads the table with `ast` (never importing it, since it imports `pytest`), fetches reviews through two read-only `gh` calls, splits them into findings, and keeps each finding's rule in an append-only ledger under `~/.local/state/studio/repeats/<repository id>/`, outside every checkout, so a second run judges only new or edited findings. `studio/repeats_judge.py` holds the judge's prompt and `claude -p` call, and refuses any answer whose shape is wrong before the ledger sees it. Design: `specs/repeats-become-checks.md`. `studio/tests/test_exception_expiry.py` fails the suite on any tracked non-document line whose `until=YYYY-MM-DD` date has passed, is not a real date, or has no reason after it, so an exception a person adds cannot outlive its date unnoticed. Those checks run only in Studio's own suite.
