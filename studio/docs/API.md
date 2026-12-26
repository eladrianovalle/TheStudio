# API Reference (run_phase.py)

Studio's command-line interface is `run_phase.py`. It prepares instructions, validates artifacts, and records runs. Claude Code supplies the packaged slash commands. The portable `forge` subcommand can also run a graded build with Codex, Claude, or both.

---

## 1. Commands

```bash
python /path/to/studio/run_phase.py <command> [options]
```

Supported commands:

| Command | Description |
| --- | --- |
| `prepare` | Creates a new run directory, instructions.md, and updates the active output index. |
| `forge` | Build with opposite runtimes. `--runtime` selects the writer. `--writer-runtime` and `--editor-runtime` select individual roles, which must differ. Use `--writer-model` and `--editor-model` for pins. Select an approved unit with `--spec` and `--unit`. Preview with `--plan`. An editor whose provider `studio/evals/forge_editor/results.json` lists under `suspended` (over its measured mark) is refused with `suspended-editor`, naming the provider, the runs it was suspended on (and saying when they were measured on an earlier editor prompt) and the other editor, before any role starts and under `--plan` too, whichever flag or starting host chose it. The plan lists each criterion that ends in an observe marker under `acceptance_captures` as `{criterion_index, argv}`, the arguments the host passes to `observe_command` when it records that criterion; a marker that does not parse stops here with `bad-observe-marker`, before any role starts. Claude writers and editors use `--permission-mode acceptEdits` and inline `--settings` with `sandbox.enabled`, `failIfUnavailable`, `autoAllowBashIfSandboxed` and `network.allowLocalBinding` set to true, `allowUnsandboxedCommands` set to false, and `WebFetch` in `permissions.deny`. Codex writers and editors start their app-server thread with `sandbox: 'workspace-write'` and `config: {sandbox_workspace_write: {network_access: true}, features: {network_proxy: {enabled: true, allow_local_binding: true}}}`. Codex's network proxy then lets them run and reach a local server while it refuses every outside address, since its domain list is empty. The proxy is an experimental Codex feature; `STUDIO_LIVE_CODEX=1 python -m pytest tests/live/probe_codex_network.py` checks it against the installed Codex. Read-only Codex roles use `sandbox: 'read-only'` with no network. The role record stores each denial in `refused_commands` as `{tool, path, kind}`. It records recognized role tools and lexical worktree-relative Edit or Write paths, using `null` for other values. After every delivered attempt, flagged or not, `forge` runs the final check, which commits the attempt's delivery record alone as `delivery: <unit_id>` at `.studio/deliveries/<unit_id>/<attempt>.json`; `forge` then exits with the host's code when that is not 0, otherwise with the check's (`IMPLEMENTATION_LOOP_SPEC.md`, "The check publishes the delivery record"). |
| `debate-role` | Read a role prompt from stdin. Pass `--run-dir DIR --output FILENAME` from the prepared instructions. The host writes Markdown and records the runtime, session and reviewed proposal digest. The gate exits 1 for unanswered P0s or P1s or a running role. A gate refusal makes no provider call and may create only empty lock files. In an `all_roles` scope, advocates of one `S{n}-{k}` round may run together, followed by its contrarians. Retry an interrupted role with the same command. A saved record is republished without the gate check. Question-mode runs bypass the gate. In a design deliverable run it exits 1 before any provider call while the run directory's `grounding.md` is missing or blank, and otherwise appends that file to the prompt under `Game evidence supplied by the orchestrator`. |
| `finalize` | Validates artifacts, updates `run.json`, refreshes the active index, and appends to the active run log. Requires `--handoff` and a `## Hand-off` section in `summary.md`. While `held-decisions` would refuse, only `--status stopped --handoff none` is accepted; anything else is refused before anything is written. |
| `cleanup` | Manually enforces run retention budgets (age + total size). |
| `validate` | Runs validators for a prepared/finalized run using validation config. |
| `record-decisions` | Records answered decisions into a run's `decisions.json`. |
| `check-decisions` | Parses decision points from a single agent output file. |
| `extract-decisions` | Extracts decision points from all agent files in a run directory. |
| `held-decisions` | Lists a run's P0/P1 questions that the owner has not answered, merged by identical question text, as JSON (`too_broad`, `running`, `held`, `optional`). Only a `decisions.json` row with the same question, a non-blank answer and `answered_by: user` releases one; an assumption does not. Reads role files outside code fences (not the assembled `integrator.md`) and `decisions.json`. `running` names every role with an attempt in `.roles/attempts.jsonl` that has not failed and whose file is not yet published. Exits 1 while any is held or running; a question-mode run reports neither. The `held` list, answers filled in, records as is with `record-decisions --decisions-file`. |
| `inject-context` | Generates the context block for the next agent in a scoped run. When `run.json` includes a scope list, it refuses scopes outside that list. |
| `show-clarity` | Displays current project clarity scores. |
| `set-clarity` | Overrides a topic's clarity score. |
| `recompute-clarity` | Recomputes clarity from a run's decisions. |
| `stats` | Cross-run diagnostics dashboard: shipped features read from spec frontmatter, verdict/approval rate, decision priority mix + answer rate, session health, planned work still owed against what git says was built, and prepare-usage counts. Supports `--phase`, `--json`, `--artifact-root`. |
| `offload` | Analyzes CLAUDE.md for content safe to offload to companion docs. Classifies sections, scores pointer strength, generates reports. |
| `where` | Reports the engine that runs here as one JSON object: `schema`, `source` (`pin` or `source-checkout`), `tag`, `commit`, `engine_dir`, `python`, `project_root`, `output_root`, `verified` and `problems`. Under a pin, `verified` is true when the cache entry has no changed file and its `HEAD` is the commit its marker records; otherwise the exit is 4 and `problems` says what to delete. In a source checkout `tag` and `verified` are null and `commit` is the checkout's `HEAD`. `--engine-dir` prints only the engine directory, without verifying it, and exits 0. |
| `init` | Pins the repository: writes the release tag (`--to <tag>`, or the tag of the engine that runs the command) to `.studio/VERSION` at the git top level, creates `.studio/output/`, adds the Studio command convention to `AGENTS.md` and prints `{"schema":1,"status":"pinned","pin":"<tag>","project_root":"<top>"}`. It refuses with exit 2, `{"schema":1,"status":"refused","refused_because":"<reason>"}` and no write when the repository is `already_pinned`, the directory is `not_a_git_repository`, it is Studio's own `source_checkout`, or git would ignore the pin (`pin_ignored`; one stderr line names the fix). An `AGENTS.md` that is a link or not a regular file is left alone, and one stderr line (`agents_md_skipped`) gives the line to add by hand. |
| `prompt` | `prompt <name>` prints a command's prompt body as this release ships it, without its frontmatter. The served names are every `commands/*.md`. A name outside that set exits 3 and lists the served names on stderr; anything but one name (and an optional `--to <tag>`, which the launcher reads when the repository has no pin) exits 64. Each plugin command file is one `prompt` call, so `/motora:<name>` always runs the body of the release the repository pins. |
| `migrate` | `migrate [--to <tag>] [--dry-run]` moves a legacy install to its pin and prints one JSON object. On a legacy install `--to` defaults to the launcher's recommended tag; under a tag pin it is optional and must equal the pin. **What it does, in order:** it writes the tag into `.studio/VERSION`, so the plugin goes live beside the old hooks. It removes the old SessionStart, Stop and board-capture hooks from `.claude/settings.local.json`. It removes the old guard hooks only once the plugin's guard has left `studio-guard-observed` for this tag in this worktree's git directory, so every repository takes two runs with a Claude Code session between them that runs a `git` or `gh` command. Then, once that observation exists and unless a customized command or workflow or a hook it does not recognize is waiting, it deletes the installed files under the three legacy directories (see [Migrating a legacy install](#15-migrating-a-legacy-install)) whose bytes still equal their `.studio/MANIFEST.json` entry, removes the directories that leaves empty (files the manifest never listed stay and are reported under `kept_unknown`: the old `finish_check.py` and `command_guard.py` copies and any `__pycache__`, for you to delete by hand), replaces the installer's `AGENTS.md` line with the pinned one, and deletes `.studio/MANIFEST.json` and `.studio/update-check.json`. Each file is hashed again just before it is deleted, and a file or a directory above it that changed in the meantime is kept. If the file that changed is a command or a workflow, cleanup stops there, the run ends `pending` and that file is listed in `waiting_for`, so an edited command keeps everything it calls. Every write goes through a temporary file and a rename. A run that stops partway leaves a usable repository with a guard still registered, and running `migrate` again finishes the job. It never changes anything else under `.studio/` or `CLAUDE.md`: it hashes them before and after, and a difference gives `status: post-check-failed`, exit 1, with the paths in `preserved_mismatch`. **The report:** `deleted` lists the files removed; `kept_modified` the ones whose bytes differ from their manifest entry; `kept_unknown` the files there with no entry; `kept_unsafe` an entry that is a symlink, not a regular file, or outside those three directories. `settings_removed` names each hook that matched what the installer wrote, as `hooks.<Event>[<group>].hooks[<handler>]` in the file as it was before the run, and `settings_unrecognized` each hook that mentions Studio's old scripts but does not match, which is left alone. Your own hooks keep their place, and so does every other key in the file. `waiting_for` says what holds the cleanup back: `plugin_guard_observation`; `customized_entry_point:<path>` for each command or workflow you changed, or wrote yourself around the legacy files; and `unrecognized_handler:<locator>` for each kept hook whose command still runs a file from the legacy copy. While one of those is waiting nothing is deleted, so it keeps working with everything it calls. Delete a changed command or restore its shipped bytes; edit a command or hook you wrote yourself so it no longer calls the legacy copy, or remove it; then run `migrate` again. `agents_md` is `rewritten`, `unrecognized` (the line is not the installer's own, so it is left alone), `absent` or `waiting`. `status` is `migrated`, `pending` (something is in `waiting_for`), `refused` or `post-check-failed`. Exit 0 with `migrated` and `pending`. Exit 2 with `refused` and nothing written, where `refused_because` is `settings_symlinked` (the settings file is a link, and migration never writes through or over one), `settings_not_json`, `manifest_invalid`, `manifest_key_invalid:<key>`, `symlinked_ancestor:<path>`, `pin_ignored` (git would ignore `.studio/VERSION`; one stderr line names the fix), `pin_differs` (`--to` names another tag than the pin) or `engine_self_check:<detail>`. While a migration is unfinished and one of the refusals that do not depend on the engine applies, the session brief names it and its fix instead of pointing at `migrate`. **`--dry-run`** reports what a run would do now, with `status: planned`, and writes nothing. |
| `findings` | `findings select <run_dir>` prints the run's Medium-confidence findings as `[{"index": <int>, "quote": "<text>"}]`. `findings apply <run_dir> <verdicts.json>` reads `[{"index": <int>, "verdict": "confirmed" \| "unconfirmed" \| "uncertain"}]`, writes each verdict and its adjusted confidence into `findings.json` (confirmed is high, unconfirmed is low, uncertain keeps the original) and prints `{"schema":1,"updated":N}`. It refuses, writing nothing, a verdict for an index `select` would not list or a second verdict for the same index. Both exit 2 when the run directory has no `findings.json`. `/motora:finding-verifier <run_dir>` drives the two around one fresh subagent per finding. |
| `check-specs` | Checks every spec in `--target`'s specs directory (`.studio/specs/` in a pinned repository, `specs/` in Studio's own) against the spec convention `/motora:spec` states: a known `status`, an evidence file and an unexpired `verification_due` for an approved spec with a `## Verification` section, a filled-in evidence file and `shipped_impact`/`shipped_changed` for a shipped one, an approved spec's Build Plan shape, and a `unit_id` no other spec plans. Prints each problem as a paragraph, grouped under the spec it belongs to by a path that opens from the project root, then the count. The check that a shipped evidence file says more than the skeleton printed reads the skeleton from the running engine's `commands/spec.md`. A spec file that cannot be read is skipped. Exits 0 when nothing is wrong or there is no specs directory, 1 on any problem. |
| `check-updates` | The session brief the SessionStart hook runs (you rarely call it by hand). Five independent sources, one JSON object, and silence when none has news. It never checks for a newer Studio. **An unfinished migration:** in a pinned repository where `.claude/settings.local.json` still registers a hook the old installer wrote, or `.studio/MANIFEST.json` is still there, one line says what the migration waits for: `motora migrate` to retire a hook it recognizes, removing by hand one it does not, a git or gh command run through the plugin's guard, the customized commands to port or delete, or one more `motora migrate` to finish; when migrate would refuse to run, it names the refusal and its fix instead. **Something the repository owes:** derives the obligation queue from your `approved` specs (read from `--target`, never from the working directory) and the `writer:`/`editor:` commits in your log, then names exactly one — the most important — with the spec that defines it, the count of everything owed, and either the command that discharges it (`/motora:forge --spec <spec-path> --unit <id>` for a unit nobody built, `/motora:sprint-review` for a finished spec still at `approved`) or, for a spec whose evidence file is what is owed, the edit that does. Nothing is stored and the list is never printed; an obligation stops counting when it is discharged or closed on purpose — a unit with `- **Dropped:** YYYY-MM-DD — <reason>` under it in the spec. **Specs that break the convention:** when `check-specs` would report anything, one sentence gives the number of problems, the number of specs, the first spec's path and the `check-specs` command, never the list. **The packs the repository uses:** when `.studio/implementation_loop.toml` declares a pack, one sentence names the pack's doc by a path that opens from the project root, and, when the last saved `check-packs` result has problems, adds how many and the first one; it runs nothing but `git rev-parse`, and a malformed `[packs]` table is reported the same way. **Engine facts that have fallen behind:** when `.studio/engine-facts.toml` records a version that `package.json` or `package-lock.json` no longer holds, one block names each such package, the version now locked and declared, and the ids of the facts verified against another version; it reads those three files, runs nothing, and adds nothing without a sheet or when the sheet or lockfile cannot be read. Each source is guarded on its own, so a failure in one can't silence the others. It uses no network, never changes files, and always exits 0 (a session-start hook must never fail your session). An empty `.studio/update-check.off` file silences the hook that runs it. |
| `setup` | Configure Studio for a project: role pack selection, role + phase-persona customization (`.studio/personas.toml`), unstale audit config (`.studio/unstale.toml`), smoke profile (`.studio/smoke.toml`), the `/motora:forge` gate commands (`.studio/implementation_loop.toml`, always written — pre-filled when the stack is recognised, a blank stamped template when it isn't, and never overwritten), cleanup settings. Supports `--target` (default: the project the command runs in, so a subdirectory configures its repository's root), `--status`, `--defaults`, `--answers`, `--role-pack`, `--roles`, `--list-roles` (every role with its title), and `--suggest unstale\|smoke` (the profile detected from the project's marker files, as JSON). |
| `check-packs` | Checks the assets of every pack this repository declares in `.studio/implementation_loop.toml` (or the file `--config` names). For each declared department it runs the repository's `asset_command` from the git toplevel, reads the report the command prints as JSON on stdout, and judges it against the pack's contract in `packs/<name>/pack.json`: the routes the repository allows, the metrics each asset kind must report, and every metric's `max`/`min`. When the department's optional `required_kinds` lists a kind, a report with no asset of that kind fails, naming the kind, an empty `{"assets": []}` included. It also fails a command that exits non-zero, one that changes the working tree (any path git does not ignore, named in the message), and, when the repository's routes leave out the pack's binary-asset route, any binary asset file git would commit. Each problem is printed as `<pack>.<dept>: <problem>`, followed by `See <the pack's doc>`, and every run saves `{"problems": [...], "stdout": "..."}` to `<git-dir>/studio/pack-reports/<pack>-<dept>.json`. Exits 0 when every report is clean or no pack is declared, 1 on any problem, and 2 when it could not check at all: an invalid `[packs]` table, a missing `--config` file, or a directory outside git. The game pack's rules and report format are in `packs/game/ASSET_PIPELINE.md`, along with the measuring tool it ships, `packs/game/tools/gltf_named_nodes.mjs`, which a repository's asset command runs to count the node names an optimized glTF model lost. |
| `check-engine-facts` | Checks the repository's engine fact sheet, `.studio/engine-facts.toml`, from the git toplevel. `--base REV` names the commit the change started from and defaults to `HEAD`. It searches every file `git ls-files --cached --others --exclude-standard` lists, tracked or untracked, for each fact's `pattern`, in the files the fact's `paths` globs cover and its `exclude` globs do not; a match prints `<path>:<line>: <fact id> matches <text>`, a `Fix:` line with the replacement, its source and the date and version it was verified against, and `See <the guide>`. It also compares what the sheet records with the manifest and the root `package-lock.json` (npm `lockfileVersion` 2 or 3, never `node_modules`), judging each recorded value alone: a package's `declared` and `locked`, and each fact's `verified_version`. A value that is wrong now fails when this change moved the package's version, naming the old and new versions and each fact to re-verify, or when this change wrote the value. A value that was already wrong at `--base` only warns, as does a fact older than `max_age_days`. Exits 0 when clean or on warnings only, 1 on a match or on drift this change caused, and 2 with `not assessed:`, the path and the cause when it could not judge: no sheet or an invalid one, a missing, version 1 or non-npm lockfile, a manifest the lockfile has no entry for, a recorded package the manifest or lockfile lacks, a `--base` that is not a commit, or a directory outside git. A repository registers it by hand as a `static_checks` entry, `motora check-engine-facts`. The sheet's format and what to do about each message are in `packs/game/ENGINE_FACTS.md`. |
| `repeats` | `repeats report [--since YYYY-MM-DD]` ranks the rules your rule table (`studio/tests/test_enforced_rules.py`) still lists as `NOT_YET_ENFORCED` by how often pull request reviews catch them broken: first by how many PRs had a Must fix finding under the rule, then by how many PRs had any. It reads the reviews and PR comments written by the logins in `reviewer_logins` of `.studio/repeats.toml` (`studio/.studio/repeats.toml` in a Studio source checkout), splits each into its Must fix and Consider findings, and asks `claude -p` (no tools, no MCP servers) which listed rule each new or edited finding breaks, asking again about a finding no rule matched once the table's rules change. It writes `report.md` beside its ledger in `~/.local/state/studio/repeats/<repository id>/` and prints the path. It only reads GitHub and writes nothing inside the checkout. Exits 0 when every finding is judged, 2 on a refusal (no config, or a rule table it cannot read without running it), and 75 when a rate limit, another run's lock or a refused judge answer left work for the next run. |
| `check-comments` | `check-comments --base <commit> [--tree <rev>]` lists every code comment the change from `--base` to `--tree` (default `HEAD`) adds to tracked code in the current repository, exits 1 when it finds any and prints nothing when it finds none. It is the check `/motora:forge` runs before delivery, for `/motora:correct` and anyone else to run by hand. |
| `spec-drift` | `spec-drift <slug-or-path> [--rev <rev>] [--pr-body <file>]` lists the files a spec names, read at `--rev` (default `HEAD`). For a draft it prints `named <path>` for each name that resolves there. For a spec whose frontmatter says `approved` or `shipped` it prints `<spec> approved at <commit>` and each path as `unchanged`, `changed`, `new` or `gone` since that commit, or `approval: unknown (<why>)` when the repository has no mainline, the clone is shallow, the spec is untracked or the mainline never changed it. Names it cannot resolve follow as `unresolved (pattern)`, `unresolved (ambiguous, N matches)` or `unresolved (no such path)`. `--pr-body` writes the draft listing into that file as a fenced code block, so a name such as `src/<name>.py` renders in full, between `<!-- studio:spec-paths <path> <blob> -->` and `<!-- /studio:spec-paths -->`, replacing an earlier section and leaving the rest of the file alone. Exits 0 with a result, `approval: unknown` included, and 2 when the spec or git cannot be read. How names are read and how the approval revision is found: the spec drift section of `docs/IMPLEMENTATION_LOOP_SPEC.md`. |
| `frames` | Reads a drawn board, one whose `.studio/board.json` declares `"adapter": "scene"`, the drawing's path in `board`, and optionally `seats` (each seat's holders, as git `user.name` values), `watch` (`tick` or `manual`) and `notify` (`slack` or `off`). Studio checks the last two and acts on neither. Everything is read from the commit `HEAD` names: the output starts with that commit, the branch and the drawing's blob, and adds one line when uncommitted edits to the drawing or the declaration are being ignored. `--json` prints the same as one object. `frames list` prints every live frame with its title, parent, child count, state (`draft`, `ready`, `in_progress`, `delivered`, `approved` or `sent_back`, with a count per child state) and whether it is held, and under each frame the units its spec plans, as `unit.<unit_id>`. An In progress frame also shows how long it has been In progress, and the ones with no event for more than a day are listed last; `--json` carries the two times (`in_progress_since`, `last_event_at`), never an age. A spec gives its units to a frame with a frontmatter line `frame: <frame id>`; two specs naming one frame, or one unit id planned twice, get a diagnostic naming both and those units stay `draft`. `frames show <address>` takes a frame id or a unit's `unit.<unit_id>`. For a unit it prints the spec, the criteria, every delivery record with its label (`current`, `replaced`, `covers older criteria`, `no code to review`, `no spec from this repository`) and the decisions on it. For a frame it prints its state, the basis a decision would name, its units, hand-ins, decisions and links, each open or waiting change with every item, part and parent it altered, what differs when the frame was changed while held, its children, its owner seats with their holders and the frame each role is inherited from, its intent items, with text bound to a shape read once as that shape's text, and its conversation: each event with its time, who wrote it, their role, and the agent runtime or `in person`, each answer under its question, then the questions still open. A frame whose parent is not a live frame is shown as a root; a parent cycle, a duplicate id, an id a file board would refuse and an owner entry naming no declared seat each get a diagnostic, and the other frames stay readable. `frames save <file\|-> --from <blob\|none> [--tip <commit>] [--branch <name>]` commits the new drawing and nothing else, also where an ignore rule covers its path, leaves other staged work staged, and prints the commit and blob. A save that changes a held frame is refused whole, naming each frame and item, and commits nothing: a frame is held while a ready mark of its own stands or it reads `in_progress`, `delivered`, `sent_back` or `approved`, and it then keeps its items and their text, its parent and its parts, and cannot be deleted. Moving, resizing or renaming it is free, and so is any edit to a `draft` frame, a dropped one, or a container that reads `ready` only through its parts. `frames change` opens a change under which a held frame's items, parts and parent can be saved; the frame itself still cannot be deleted. `--from` is the blob the drawing was loaded from (`none` for a first drawing): the committed, staged and working versions must all equal it. It refuses, changing nothing, on a stale version, a branch or tip other than the one loaded from, a held `studio-forge.lock` and a `/motora:forge` run that was never checked. Saving bytes that are already committed succeeds and adds no commit. `frames next [<address>]` prints the next steps for one frame or unit and what is under it, or for every root: each with its kind, its frame, whether a person or an agent takes it, and the id it waits on. A unit whose spec is approved gets its `motora forge --spec <path> --unit <id>` line, in plan order; every review is a person's step; an open question leaves only `answer it` for its frame and that frame's units; an open change leaves only `send the change, or say it needs no build`. Each event writer commits one event file, `.studio/frames/<address>/<event id>.json`, and nothing else, with the same refusals as `save` and also where an ignore rule covers the folder: `frames say <frame id> <text> [--question \| --answer <question id>]` (a note, a question or an answer), `frames ready <frame id> [--mode build\|hand]`, `frames take <frame id> <ready event id>`, `frames handin <frame id> <text>`, `frames drop <frame id> <text>`, `frames change <frame id>`, `frames send <frame id>`, `frames accept <frame id>`, `frames link <address> --kind <kind> --ref <ref> [--re <event id>]` and `frames decide <address> approve\|send-back\|ruling [<text>] --on <basis> [--overrides <decision id>]...`. `say`, `link` and `decide` also take a unit's address; the rest are written on a drawn frame. `decide` needs a holder of the sign-off seat. `--on` is the basis `show` printed (an attempt id, a hand-in's id, or the digest of a frame's approved parts, whose format is in `studio/docs/FRAME_DIGEST.md`), and `--overrides` lists every standing decision this one replaces; a stale basis, or a standing opposite decision left unlisted, is refused with the current view. Opposite decisions that both stand read `delivered`, as a disagreement, until one decision overrides both. An approval needs the person; a twin may only send back a unit's delivery that forge did not flag, and never once a person's approval stands. An approval that leaves every counted child of the frame above approved also approves that frame, in a second commit, when the approver holds its sign-off. A frame's own approval is refused while a change is open on it or a sent change still waits for its work; a send-back is always accepted. A `ruling` is a note from either owner or their twin and changes no state. Each takes `--tip`, `--branch`, `--json` and `--id <uuid>`: repeating an id with the same content adds no commit, and different content is refused. The event is written in git's `user.name`; run inside Claude Code or Codex it is a twin's, and names that runtime. Anyone may `say` and `link`. The rest need a holder of the frame's intent seat, and `drop`, `change`, `send` and `accept` need that person, not their twin. A question closes only on an answer from a holder of the intent seat, in person. `ready` is refused on a frame that holds a unit or a part not dropped, unless the frame itself was dropped; `take` must name a `ready` event that still stands; `handin` is refused on a frame with a unit or a part and needs a taken `hand` mark the first time; `drop` is refused once the frame or anything under it has a hand-in or a delivery that can be reviewed. `change` takes back the mark of a `ready` frame nobody has taken, leaving it `draft` and free; on any other held frame it opens a change, which holds `take`, `handin` and the frame's own approval until `send` or `accept` ends it, and is refused on a free frame. Every writer and `save` takes `--build <frame id>=<checkout>`, once for each build running in a checkout of its own that has not merged: the frame it names and every frame under it that is not `draft` there are then held here, `change` on one opens a change instead of taking a mark back, and `drop` on one, or on a frame above or below it, is refused. Every writer takes `--design <checkout>` in a build checkout: a frame's own approval and a hand-in then wait for a change the design checkout has open, and a hand-in lists the sent changes it sees there. Studio reads each named checkout's `HEAD`, reads it again just before it commits and starts over if it moved, commits only in its own checkout, and refuses a checkout it cannot read, an address its drawing lacks, and two builds naming the same frame or one above the other. `frames check [--base <ref>]` reads the commits after the merge base of `HEAD` and the base, which is the last-fetched default branch for `origin` or the only configured remote (the remote's `HEAD`, else its `main`) when `--base` is left out. It prints the commit it used and fails if an event file or a delivery record under `.studio/deliveries/` was edited or removed, or if an added event's ownership path differs from the drawing, the spec and the seats in the commit before it. It also fails when a held frame was changed in a commit made outside `save` with no change open (opening and ending a change clears it), and when a frame is gone from the drawing while a ready mark, a hand-in or a spec with an open unit still holds it, or while a held part still names it as its parent (putting the frame back clears it). It flags event files introduced or altered by a merge itself. It fetches nothing, and with no remote it asks for `--base`. Exits 1 on any refusal or failed check. `/motora:board build` drives these steps on a drawn board: it follows `frames next --json`, does only the steps whose `by` is `agent`, and runs `frames check` before each push; `/motora:spec` writes the `frames link ... --re <sent change id>` that answers a waiting change. |
| `lint-message` | `lint-message <draft> [--platform slack\|discord\|github\|plain]` checks a `/motora:message-draft` draft: the `Point:`/`Ask:` header, length, formatting the paste would break and filler. Exits 1 when there is something to fix. The launcher runs it outside a Studio project too, on its recommended release. |
| `notify` | Posts a run digest to enabled Slack/n8n webhooks (config in `.studio/integrations.toml`). Auto-fires on `finalize` when a target is enabled (soft-fail). Supports `--run-dir`, `--dry-run`, `--artifact-root`. |

---

**Forge refusal and recovery records.** Set `[loop] refusals` to `"allow"` (default) or
`"strict"`. A strict policy refusal sets a `policy-refusal:` error. Each dispatched role records
candidate settings files in `policy_files`. The host retries a refused role with an unusable reply,
or a validated stuck writer, once at the verified checkpoint. The second execution record retains
`first_try`. A second stuck writer records `stuck_sha`. Editor replay uses a single dispatch.

An unsuccessful run saves the resume recipe in `resume` and prints it to stderr. Run the check
command separately. If the host made commits, the guarded relaunch command preserves their tip
on a stopped branch and resets the original branch to the unit base with `reset --keep`.
Branch movement or a refused reset prints `not resumed` and skips the launch.

### 1.1 `prepare` arguments

| Flag | Required | Default | Description |
| --- | --- | --- | --- |
| `--phase {market,design,tech,studio}` | ✅ | - | Studio phase to run. Controls artifact checklist and instruction copy. |
| `--text "..."` | ✅ | - | Idea, objective, or question you want Studio to tackle. |
| `--max-iterations N` | ❌ | `3` | How many Advocate↔Contrarian loops the assistant should run before stopping. |
| `--budget "$0-20/mo"` | ❌ | `$0-20/mo` | Advisory note printed in instructions (not enforced). Primarily used by `studio` phase. |
| `--role-pack PACK` | ❌ | Manifest default | Studio-only: selects a curated pod from `role_packs/`. |
| `--roles [+role|-role ...]` | ❌ | `None` | Studio-only: include/exclude roles relative to the selected pack. Supports `--roles +product +engineering +qa` and repeated flags (`--roles=+product --roles=+engineering --roles=+qa`). Use `-role` only when you explicitly need to remove a role. |
| `--scopes PATH` | ❌ | `.studio/scopes.toml` if present | Optional scopes config for iteration budget allocation. |
| `--no-scopes` | ❌ | `False` | Disable scope-based allocation for this run. |
| `--depth {lite,full}` | ❌ | `full` | `lite` keeps only the first configured scope (alignment), capped at the smaller of its `max_iterations` and `--max-iterations`, and ends without the depth and polish scopes or a single-discipline Implementer step. Cannot be combined with `--no-scopes`. |
| `--skip-cleanup` | ❌ | `False` | Skip automatic retention cleanup before preparing the run. |
| `--runtime {claude,codex}` | ❌ | Current host, otherwise Claude | Advocate runtime for the entire run. The other runtime reviews. |
| `--mode` | ❌ | `deliverables` | Output mode: `deliverables` (default) produces specs; `questions` surfaces open questions. |
| `--artifact-root` | ❌ | None | Override where artifacts are written. Defaults to cwd (external repo) or Studio root. |
| `--cleanup-dry-run` | ❌ | `False` | Preview cleanup candidates without deleting files. |
| `--json` | ❌ | `False` | Emit a machine-readable `{run_id, run_dir, instructions, phase, ...}` object as the final line of stdout, instead of the prose summary and tips. |

**Output files (under the active output root):**
- Studio-local execution: `<studio>/output/<phase>/run_<phase>_<timestamp>/`
- External-repo execution: `<origin_repo>/.studio/output/<phase>/run_<phase>_<timestamp>/`

Inside each run directory:
- `instructions.md`
- `run.json` (see schema below)
- Empty placeholders for artifacts:
  - Non-studio phases → `advocate_<n>.md`, `contrarian_<n>.md`, `summary.md` (plus `implementation.md` for full tech deliverable runs)
  - Studio phase → `advocate--<role>--<n>.md`, `contrarian--<role>--<n>.md`, `integrator.md`, `summary.md`

`prepare` also regenerates `<active_output_root>/index.md` so downstream repos can discover pending runs immediately.

---

### 1.2 `finalize` arguments

| Flag | Required | Default | Description |
| --- | --- | --- | --- |
| `--phase {market,design,tech,studio}` | ❌ | derived from `--run-id` | Phase associated with the run. Redundant with `--run-id`, which already encodes it, so it's optional. |
| `--run-id run_<phase>_<timestamp>` | ✅ | - | Identifier printed by `prepare`. |
| `--status STATUS` | ❌ | `COMPLETED` | Free-form label (“completed”, “abandoned”, etc.). `stopped` is special: it marks a run that ended early, and `finalize` then requires only `summary.md` and records the iterations its role files show (0 with none). |
| `--handoff {spec,note,none}` | ✅ | - | The run's next step for every status. A non-blank `## Hand-off` section in `summary.md` supplies the text. `spec` prints `Next: /motora:spec "<first line of the section>"` and the summary's absolute path. `note` prints the section for the person who acts next. `none` means the run ends here and the section says why. While `held-decisions` would refuse for an unanswered P0/P1 or a running role, only `--status stopped --handoff none` is accepted. |
| `--verdict VERDICT` | ❌ | the debate's | Omit it on a completed run: `finalize` records the verdict the last contrarian file ends with (`integrator.md` for `studio`) and refuses a different one. Used as given when the run is `stopped` or its debate has no verdict line. |
| `--iterations-run N` | ❌ | auto-count | Override the iteration count for statuses other than `stopped`. |
| `--summary PATH` | ❌ | auto-detected | Provide a custom summary path if you store it elsewhere. |
| `--artifact-root` | ❌ | None | Override where artifacts are written. Defaults to cwd (external repo) or Studio root. |

`finalize` enforces the artifact checklist (see Section 3). Missing files raise a `FileNotFoundError` describing the gaps. It asks you for nothing: there is no rating prompt and no nudge, at a terminal or anywhere else.

`finalize` writes `session.json` into the run directory — the automatic, judgment-free session-health record (schema in Section 4.1) — soft-fail, so a failure there prints a warning but never breaks finalize.

`finalize` also collects the contrarian's `FINDING` blocks out of the run's markdown and writes them to `findings.json`, the file the independent finding verifier reads (see `specs/contrarian-finding-verifier.md`). Two rules keep re-running safe: a run with no findings gets no file at all, and an existing `findings.json` is left untouched — the verifier writes adjusted confidences back into that same file, so re-extracting over it would throw its verdicts away.

The `[outcomes] ledger_path` key that used to make `finalize` append an outcome record to a local JSONL ledger is **gone**, along with the `rate`, `export-outcomes`, and `import-outcomes` commands. Outcome data now comes from the `shipped_impact` / `shipped_changed` lines in a spec's frontmatter, which `stats` reads directly. A leftover `[outcomes]` table in `.studio/integrations.toml` is ignored; existing `rating.json` and `outcomes.jsonl` files are simply no longer read.

---

### 1.3 `stats` arguments

| Flag | Required | Default | Description |
| --- | --- | --- | --- |
| `--phase {market,design,tech,studio}` | No | `None` | Filter the run-derived blocks to a single phase. Shipped features are not narrowed: a spec belongs to the repo, not to a phase. |
| `--json` | No | `false` | Emit the aggregated stats dict as JSON instead of the text dashboard. |
| `--artifact-root PATH` | No | auto | Override artifact root (where `output/` and `.studio/usage.log` live). |

Reads every run's `run.json`, `session.json`, and `decisions.json` under the output root, plus `.studio/usage.log` and the specs directory, and aggregates: total/by-phase/by-status run counts, verdict distribution + approval rate, decision priority mix + answer rate, session health, and prepare-usage counts. Pure aggregation and formatting live in `stats.py` (`aggregate_stats()`, `format_stats()`, `summarize_shipped_specs()`).

The dashboard's **"Shipped features (from specs/)"** block counts the specs whose frontmatter says `status: shipped`, tallies their `shipped_impact` (`none`/`minor`/`major`), and lists the most recent eight `shipped_changed` lines. The specs directory is `specs/` in the Studio repo and `.studio/specs/` in a repo that installed Studio (`run_phase.get_specs_dir()`); `*-eval-results.md` files are skipped. Nothing here is typed into a command — a feature appears the moment `/motora:sprint-review` flips its spec to `shipped`, which the spec-verification test refuses unless both lines are filled in.

A repo with no spec at `shipped` prints the one-line empty state instead (`No shipped features recorded yet …`). With `--json`, the emitted dict gains a `shipped_specs` key holding the same summary (`records`, the `impact` tally, and `recent_changed`).

The **"What this repository owes (approved specs vs. git)"** block lists actions in the order used by the `check-updates` session brief. The brief names the first one.

1. **Finished but still approved.** A completed spec that promised no verification, or whose author declared **criterion met** in the sibling `<slug>-eval-results.md`, waits for `/motora:sprint-review`, which flips finished specs to `shipped` with the human in one pull request. The row says to leave the frontmatter alone until then.
2. **Evidence needs follow-up.** For completed work, **criterion not met** calls for revising the spec or rerunning the evaluation. **Inconclusive** asks the maintainer to resolve the uncertainty. An unclear or conflicting result asks them to clarify the declaration under `## Verdict`. The queue gives the evidence path even before the deadline.
3. **Evidence overdue.** On or after `verification_due`, a missing, unreadable, whitespace-only or `FILL_ME` record prompts the maintainer to fill it in.
4. **Planned and never built.** An unbuilt unit carries the `/motora:forge` command to build it and the `- **Dropped:** YYYY-MM-DD — <reason>` line to close it on purpose. A unit built without `/motora:forge` takes `- **Built by hand:** <commit> — <reason>` instead, and counts as built once that commit is in the repository.

Under the queue the block keeps the states that are not obligations: a unit whose writer stopped on purpose (a `writer(stuck):` commit and no build), a count of the units closed on purpose, and a rough count of built ids no spec mentions anywhere — rough because units built before `/motora:forge` read a spec's plan land there too. Nothing is stored: the answer is re-derived every run, so it cannot hold a stale "done". With nothing to report it prints one line saying so. When git cannot be read at all — no work tree, no `git` on PATH, a shallow clone such as CI's `fetch-depth: 1` — the block is not printed at all, because an unknown built set reconciles nothing: reporting no unbuilt units would read as "nothing was ever built". The derivation is pure and lives in `obligations.py` (`derive()`, `Obligation`, `SpecView`, `format_queue()`) over `stats.py`'s reconciliation (`parse_build_plan()`, `built_unit_ids()`, `reconcile_units()`, `format_obligations()`); `run_phase._obligations_and_ledger()` is the one place that reads the specs directory and git for it.

With `--json`, the emitted dict gains two keys for the same queue:

- `obligations`: one entry per obligation, in queue order, each with `kind` (`stale_status`, `evidence_follow_up`, `evidence_overdue` or `unbuilt_unit`), `subject`, `spec_file`, `detail`, `command`, `silence` and `units_off_default_branch`. It is `null` when git cannot be read (the case where the text block is left out), which is a different answer from `[]`: that one means git was read and nothing is owed.
- `default_branch`: the branch `origin/HEAD` points at; without it, whichever one of `origin/main` and `origin/master` exists, and `null` when both or neither do. Local branches are never read, because the question is what has merged, not what a local copy happens to hold.

`units_off_default_branch` is set only on a `stale_status` entry: `[]` means every unit the spec still plans has a `writer:` or `editor:` commit on `origin/<default_branch>`, a list names the units that do not (a unit built only on an unmerged branch), and `null` means it cannot tell because `default_branch` is `null` or that branch's history cannot be read. The search is the same one the built set uses, so a squash merge whose body keeps `* writer: <unit_id>` counts as merged. Units closed on purpose are never listed. Every other kind carries `null`.

The dashboard also renders a **"Session health"** block, computed from each run's `session.json` (see Section 4.1) by `stats.summarize_session_health`. It reports three auto-measured signals over the finalized sessions on record: assumed-P0 rate (P0s guessed instead of asked), convergence (median iterations + rejection rate), and clarity gain per session. With enough sessions it splits earlier vs. recent to show the trend. With `--json`, the emitted dict gains a `session_health` key holding this summary.

---

### 1.4 The launcher

`studio/plugin/claude/bin/motora` runs the release a repository pins. Run it with any `python3` from 3.8:
`python3 <any Studio checkout>/studio/plugin/claude/bin/motora <arguments>`. It walks up from the current
directory to the first `.studio/VERSION`, reads the tag in it, downloads that tag once into a cache and runs
that copy's `run_phase.py` with the arguments unchanged. The checkout the launcher file sits in does not
matter: the pin decides what runs. In Studio's own checkout, which has no pin, it runs the working tree and
touches no cache.

| Variable | Effect |
| --- | --- |
| `STUDIO_REMOTE` | Where tags are fetched from. Defaults to Studio's public repository. |
| `STUDIO_CACHE` | Cache root. Defaults to `${XDG_CACHE_HOME:-~/.cache}/studio`. |
| `STUDIO_PYTHON` | The interpreter that runs the engine. Otherwise the launcher's own interpreter when it is 3.11 or newer, else the newest `python3.N` on `PATH` (N 11 or more) that runs and reports 3.11 or newer; one that fails to run, such as a version manager's shim for a version that is not selected, is passed over. |

A cached tag is never fetched again and needs no network and no git. Before it runs the engine, the
launcher sets `STUDIO_PROJECT_ROOT`, `STUDIO_ENGINE_SOURCE`, `STUDIO_PIN_TAG`, `STUDIO_ENGINE_COMMIT` and
`PYTHONDONTWRITEBYTECODE=1`, and under a pin it removes `STUDIO_ROOT`. Without a pin, `init` and `prompt`
run the tag in `--to`, or the launcher's recommended tag, and so does `migrate` on a legacy pin;
`lint-message` runs the recommended tag. If
`migrate` would fill a cache inside the project, it uses a temporary engine outside the project instead.
A malformed `--to` for `migrate` exits 75 under a tag pin too. When it cannot run the engine it prints one line,
`motora: <reason>: <fix>`, on stderr and nothing on stdout:

| Exit | Reason |
| --- | --- |
| 70 | `no_project`: no `.studio/VERSION` above the current directory. |
| 71 | `legacy_pin`: `.studio/VERSION` is the old installer's JSON record. |
| 72 | `tag_not_found`: the remote has no such tag. `fetch_failed`: the fetch failed; the line names the tag, the remote and git's last line, and says to check the remote or the network, or to set `STUDIO_REMOTE`. `cache_unwritable`: the cache cannot be written, as inside a sandbox; set `STUDIO_CACHE` to a writable directory, or run any `motora` command once outside the sandbox. |
| 73 | `no_python`: no Python 3.11 or newer. |
| 74 | `cache_invalid`: the cache entry's marker is unreadable or names another tag. Delete the path it prints. |
| 75 | `bad_pin`: the pin is not one tag line, or the tag's `studio.manifest.json` has no supported `engine_api`. |

**The plugin.** `studio/plugin/claude` is a Claude Code plugin named `motora`, listed by the marketplace file
`.claude-plugin/marketplace.json` at the top of this repository. Install it once at user scope and every
repository gets `/motora:forge`, `/motora:spec` and the rest. Each command file under its `commands/` is the
engine body's frontmatter plus one line that runs `motora prompt <name>`, so the prompt comes from the release
the repository pins. The plugin's `bin/` directory is on `PATH` in a Claude Code session, which is where the
`motora` command comes from.

**Publishing a release.** A release is an annotated tag on `main`. The launcher's `RECOMMENDED_TAG` is the tag
that `init`, `prompt` and `migrate` use when no `--to` is given, so the change that lands a release sets it to the
new tag. After that change merges, tag the merge commit and push the tag:

```bash
git tag -a <tag> -m <tag> <merge commit>
git push origin <tag>
```

Until the tag is on the remote, those commands exit 72 with `tag_not_found`, and the migration that a legacy
repository's plugin commands ask for cannot run.

**The `motora` convention.** Studio's instructions write every Studio command as `motora <arguments>`. Run it as written when `motora` is on your PATH. Otherwise let `<tag>` be the one line of the repository's `.studio/VERSION`, or `main` where there is none, and run `python3 "${XDG_CACHE_HOME:-$HOME/.cache}/studio/launchers/<tag>/studio/plugin/claude/bin/motora" <arguments>`. If that file is missing, first delete the folder `${XDG_CACHE_HOME:-$HOME/.cache}/studio/launchers/<tag>` if it is there, then run `git clone --depth 1 --branch <tag> https://github.com/eladrianovalle/TheStudio.git "${XDG_CACHE_HOME:-$HOME/.cache}/studio/launchers/<tag>"`.
The same text is in the bridge template and in `pin.AGENTS_LINE`, the line for a repository's `AGENTS.md`.
A sandboxed agent, such as Codex in its default sandbox, can neither fill the cache nor clone the launcher, so cache the pinned release once outside the sandbox, by running any `motora` command there, before an agent works in the repository.

`hook <event>` runs the engine's `hook.py`. It exits 0 in silence outside a pinned project, on a legacy pin
and when `STUDIO_FORGE_ROLE` is set. `hook pre-tool-use` exits 2 with `Studio guard (unavailable): ...` when
a pinned project's engine cannot run. `stop` and `post-tool-use` never fetch a tag that is not cached; they
exit 0. `pre-tool-use` fetches it within 6 seconds and otherwise exits 2 with `Studio guard (unavailable):
not_cached: fetching tag <tag> from <remote> took longer than 6 seconds; any motora command fetches it. Run
motora where.` `hook session-start` and the other `motora` commands fetch with no limit.

| Event | What the engine runs | Project control |
| --- | --- | --- |
| `session-start` | `check-updates --target <project>` | an empty `.studio/update-check.off` silences it |
| `stop` | `finish_check.py` | `.studio/finish-check.txt` rewords it, `.studio/finish-check.off` silences it |
| `pre-tool-use` | `command_guard.py`, with the payload on standard input and its exit status returned unchanged | `.studio/guard.toml` holds the policy |
| `post-tool-use` | `node board/capture.mjs`, only when `.studio/board.json` exists | delete `board.json` |

A linked worktree that has no copy of one of these control files (`update-check.off`, `finish-check.txt`,
`finish-check.off`, `guard.toml`) reads the main worktree's copy; a copy in the worktree wins.

**What the command guard stops.** It runs before every `git` and `gh` command an agent types. `git worktree remove <path>` is denied while `<path>` holds untracked files under `.studio/output/`, `studio/output/` or `reviewer-concerns/` that have no copy at the same path in the main checkout, and the message gives the copy command. While a `/motora:forge` loop's record in a tree is under four hours old and unchecked, switching that tree's branch is denied, and so is a commit once the tree is off the loop's branch. A `git push` or `gh pr create` of the loop's branch is denied until its check has run, printing the check command once the record is older than four hours; after a check that found problems, or when the record cannot be read, it asks in the interactive permission modes and denies in every other mode. A repository can opt into more rules in `.studio/guard.toml` (`studio/.studio/guard.toml` in a Studio source checkout): `ask_before_merge = true` makes `gh pr merge` ask the same way, `pr_base = "main"` denies `gh pr create` and `gh pr edit` aimed at any other base branch, and `visible_paths = ["src/*"]` makes `gh pr create` ask the same way when the branch changes a matching path and the description embeds fewer than two pictures, a before and an after. They apply only to commands run in that repository or its worktrees, and a file that cannot be parsed stops those commands until it is fixed. A guard that cannot run refuses: a missing interpreter or launcher, a crash, a timeout or unreadable input stops the command with a `Studio guard` message.

An event this release does not know exits 0. Every event but `pre-tool-use` exits 0 even when its script
fails. The plugin registers these in `studio/plugin/claude/hooks/hooks.json`. Each registered command first
checks in the shell that it runs inside a Studio project, and the `post-tool-use` one that the project has
a `.studio/board.json`, so elsewhere a hook exits 0 without starting Python. It then runs the launcher with
the interpreter named in `<cache>/hook-python`, which the launcher writes after it runs a pinned engine on
Python 3.11 or newer, so a hook does not look `python3` up on `PATH` through a version manager's shim;
without that file it uses `python3`. The guard entry runs
`hooks/guard.sh`, which stops a `git` or `gh` command with exit 2 when the launcher is missing, neither the
recorded interpreter nor `python3` is found, the pin is not one tag or the engine fails, and after a verdict
writes `studio-guard-observed` in the worktree's git directory: `engine <tag or source-checkout>` and
`git-dir <absolute git directory>`. A direct `motora hook pre-tool-use` call writes nothing. A checkout with
no tag pin, such as a commit from before the pin or a legacy pin, keeps the guard when its worktree or the main
worktree has an observation: the guard runs the engine that observation names, and lets the command through
when that engine is not cached or cannot start. It writes no observation there.

### 1.5 Migrating a legacy install

The old installer copied Studio into `.studio/source` and wrote command and workflow files into
`.claude/commands/` and `.claude/workflows/`. `migrate` deletes only from those three directories.
The installer's own subcommands (`init --target`, `check-install`, `update`, `install-guard`) and its
`/studio-update` command are removed, and so are the bare command names such as `/forge`: a
repository that still has them keeps working on its installed copy until it runs `motora migrate`.

Migration takes two runs in every repository, whether or not it had the old command guard: the first
writes the pin and waits until a Claude Code session has run a `git` or `gh` command through the
plugin's guard in that checkout; the second deletes the installed files. It leaves what the installer
never listed in its manifest, the old `finish_check.py` and `command_guard.py` copies and any
`__pycache__` under `.studio/source`, and reports them under `kept_unknown` for you to delete by hand.
Some things need a hand edit, because migrate has no shipped bytes to compare them with: a command or
workflow you wrote that names
`.studio/source`, a hook naming it that matches no template the installer wrote, and any line in
`CLAUDE.md` or `docs/studio-bridge.md`, which migrate never edits, such as the old pointer to
`.studio/source/docs/DESIGN_BOARD.md`. A `pin_ignored` refusal means git ignores `.studio/VERSION`:
ignore `.studio/*` instead of `.studio/`, add `!.studio/VERSION` after it, and check
`.git/info/exclude`.

## 2. Environment Variables

| Variable | Description |
| --- | --- |
| `STUDIO_ROOT` | Optional override pointing to the Studio repo. If unset, `run_phase.py` uses its own directory. |
| `STUDIO_ARTIFACT_ROOT` | Optional override for where artifacts/logs are written. If unset, Studio writes to repo-local `.studio/` when run outside Studio, otherwise Studio root `output/` + `knowledge/`. |
| `STUDIO_PROJECT_ROOT` | Optional. Names the project whose `.studio/` overrides Studio reads and whose `.studio/output/` it writes, ahead of any detection from the current directory. `STUDIO_ARTIFACT_ROOT` and `--artifact-root` still win over it. |
| `STUDIO_FORGE_PERSIST_WRITER` | Optional. `1` keeps the `/motora:forge` writer's Claude or Codex session so its tool calls can be read afterwards. The writer session is ephemeral by default. |
| `STUDIO_SKIP_CLEANUP` | Optional flag (`1/true/yes/on`) to skip automatic cleanup before `prepare`. |
| `STUDIO_CLEANUP_DRY_RUN` | Optional flag (`1/true/yes/on`) to preview cleanup deletions without removing files. |

Set it once to avoid hard-coding absolute paths in other repos:

```bash
export STUDIO_ROOT="/path/to/studio"
python $STUDIO_ROOT/run_phase.py prepare --phase market --text "..."
```

Pin artifact location explicitly when running from shared environments:

```bash
export STUDIO_ARTIFACT_ROOT="/absolute/path/to/target/repo"
python $STUDIO_ROOT/run_phase.py prepare --phase studio --text "..."
```

No API keys or third-party credentials are required.

---

## 3. Artifact Checklist

| Phase | Required files |
| --- | --- |
| `market`, `design` | `advocate_<n>.md`, `contrarian_<n>.md`, `summary.md` |
| `tech` | `advocate_<n>.md`, `contrarian_<n>.md`, `summary.md`. Full deliverable instructions also call for `implementation.md` with tests. |
| `studio` | `integrator.md` (with duel sections), `summary.md`, plus per-role agent files. In the default scoped mode those are `advocate--<role>--S1-<nn>.md` / `S2-` / `S3-` (alignment / depth / polish) and the matching `contrarian--` files. Lite uses only the S1 files. With `--no-scopes` they are `advocate--<role>--<n>.md` and `contrarian--<role>--<n>.md`. |

`finalize` ensures these files exist inside the run directory. The one exception is a run finalized with `--status stopped`, which owes only its `summary.md`. You can add extra context (screenshots, spreadsheets, etc.) so long as they live in the same folder.

---

## 4. `run.json` Schema

Every run directory contains a `run.json` created by `prepare` and updated by `finalize`.

| Field | Type | Description |
| --- | --- | --- |
| `run_id` | string | `run_<phase>_<timestamp>` identifier. |
| `phase` | string | `market`, `design`, `tech`, or `studio`. |
| `input` | string | Text supplied via `--text`. |
| `budget_cap` | string | Only meaningful for `studio` phase. Empty otherwise. |
| `max_iterations` | int | Copied from `--max-iterations`. |
| `created_iso` | string | UTC timestamp (`YYYY-MM-DDTHH:MM:SS`). |
| `created_display` | string | Human-readable timestamp (`YYYY-MM-DD HH:MM`). |
| `status` | string | `PENDING` until finalized. |
| `summary_path` | string | Absolute path to `summary.md`. Auto-filled if blank. |
| `verdict` | string | Populated during finalize. |
| `iterations_run` | int or null | Auto-counted from artifacts unless overridden. |
| `handoff` | object (optional) | Added by finalize: `{ "kind": "spec" \| "note" \| "none", "text": str }`, the text being the `## Hand-off` section of `summary.md`. |
| `output_type` | string | `"deliverables"` or `"questions"` (from `--mode`). |
| `depth` | string | `"lite"` or `"full"` (from `--depth`). Absent on older runs, which read as full. |
| `studio_roles` | object or null | Studio-only metadata: `{ "pack": str, "overrides": list[str], "invited": list[str], "completed": list[str], "missing": list[str] }`. |
| `scopes` | object or null | Scope config snapshot: `{ "config_path": str, "scopes": [...], "total_iterations": int }`. |
| `storage` | object | Storage stats at prepare time: `{ "total_size_mb": float, "file_count": int, "oldest_artifact_days": float, "cleanup_suggested": bool }`. |
| `updated_iso` | string (optional) | Added by finalize to record the last change timestamp. |
| `scope_stats` | object or null | Per-scope output stats from finalize: `{ "<scope>": { "files": int, "total_chars": int, "total_words": int, "avg_words": int } }`. |
| `quality` | object or null | Quality check results from finalize: `{ "checks_run": int, "warnings": list[str], "errors": list[str] }`. |

You can safely parse this JSON for dashboards, scripts, or audits.

---

### 4.1 `session.json` Schema

`finalize` also writes a `session.json` into each run directory: an automatic, judgment-free **session-health** record. A Studio run is a planning session whose specs get built later, so its quality can't be judged at finalize; what *can* be measured is whether the debate converged, surfaced and settled the right questions, and reduced uncertainty. Every field is derived from files the run already produced (no human input). The record is built by `session.build_session_record` and written soft-fail, so a failure here never breaks finalize.

| Field | Type | Description |
| --- | --- | --- |
| `run_id` | string | Run identifier. |
| `repo` | string | Project name the run belongs to. |
| `phase` | string | `market`, `design`, `tech`, or `studio`. |
| `mode` | string | `deliverables` or `questions`. |
| `finalized_iso` | string | UTC timestamp of finalize. |
| `verdict` | string | Final verdict (`APPROVED`, `REJECTED`, …). |
| `convergence` | object | `{ "iterations": int, "max_iterations": int, "rejections": int }`: iterations to verdict and how many REJECTED verdicts preceded it. |
| `decisions` | object | `{ "surfaced": {"P0": int, "P1": int, "P2": int}, "answered_by_user": int, "answered_by_assumption": int, "unanswered": int, "p0_assumed": int }`. `p0_assumed` is the key signal: blocking questions the session guessed on rather than asking. |
| `clarity` | object | `{ "mean_before": float or null, "mean_after": float or null, "topics_touched": int }`: the de-risking delta. |

See `docs/SESSION_ANALYTICS_PLAN.md` for the design and the three health signals `stats` derives from these records.

---

## 5. `instructions.md` Structure

Generated instructions follow a consistent layout:

1. **Header**: phase, run directory, input text, iteration cap, creation timestamp, budget, and (for Studio) role pack + overrides.
2. **Artifacts list**: file destinations. Studio instructions highlight per-role filenames.
3. **Agent Roles**: Advocate, Contrarian, Implementer (non-studio) or Integrator (studio).
4. **Iteration Loop**: numbered steps for Advocate/Contrarian exchanges. Studio loop points to the Integrator duel hand-off after approval.
5. **Role Menu** (Studio only): table describing each invited role, deliverables, file naming, and a link to each role's `prompt_doc` when set (optional, project-supplied; `-` otherwise).
6. **Integrator Duel** (Studio only): explains `### Integrator Advocate`, `### Integrator Contrarian (VERDICT)`, and `### Integrated Plan` sections inside `integrator.md`.
7. **Summary & Packaging**: reminders to fill out `summary.md` and run the finalize command.

The assistant should read this file to know where to save each artifact.

---

## 6. Active `index.md`

Markdown table of every run. Columns:

| Column | Meaning |
| --- | --- |
| `Run ID` | Hyperlinks back to the run folder via relative paths. |
| `Phase` | Same as `run.json["phase"]`. |
| `Created (UTC)` | Value from `created_display`. |
| `Status` | `PENDING`, `COMPLETED`, etc. |
| `Input` | Sanitized version of the `--text` argument. |
| `Summary` | Auto-linked if `summary_path` exists, otherwise `_pending_`. |

Path depends on artifact root:
- Studio-local: `<studio>/output/index.md`
- External-repo: `<repo>/.studio/output/index.md`

Any automation that needs to list past runs should read this file or regenerate it by calling `run_phase.rebuild_index()`.

---

## 7. Active `run_log.md`

Append-only markdown log created by finalize. Each entry looks like:

```
## run_market_20251223_170045 (market) – COMPLETED
- Created: 2025-12-23 17:00
- Verdict: APPROVED
- Iterations: 2
- Summary: [summary](/absolute/path/to/summary.md)
```

Use it to brief stakeholders or link into downstream repos’ release notes.

Path depends on artifact root:
- Studio-local: `<studio>/knowledge/run_log.md`
- External-repo: `<repo>/.studio/knowledge/run_log.md`

---

## 8. Programmatic Usage (Optional)

While the CLI is the supported interface, you can import `run_phase.py` if you need tighter automation:

```python
import importlib.util
from pathlib import Path

script = Path(os.environ.get('STUDIO_ROOT', '/path/to/studio') + "/run_phase.py")
spec = importlib.util.spec_from_file_location("run_phase", script)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

run_id = module.prepare_run(module.SimpleNamespace(
    phase="market",
    text="Describe the idea",
    budget="$0-20/mo",
    max_iterations=3,
))

module.finalize_run(module.SimpleNamespace(
    phase="market",
    run_id=run_id,
    status="COMPLETED",
    summary=None,
    verdict="APPROVED",
    iterations_run=None,
    handoff="note",
))
```

Stick to the CLI whenever possible so scripts remain simple and any assistant can quote the same commands your teammates run manually.

---

## 9. Related Documents

- [README.md](../../README.md): big-picture overview and testing notes.
- [CLAUDE_CODE_USAGE.md](./CLAUDE_CODE_USAGE.md): Claude Code slash commands and workflow.
- [STUDIO_BRIDGE_TEMPLATE.md](./STUDIO_BRIDGE_TEMPLATE.md): copy into every dependent repo.
- [INTEGRATION_GUIDE.md](./INTEGRATION_GUIDE.md): repo-level onboarding checklist and helper scripts.

These docs, together with `run_phase.py`, define the entire Studio API surface.
