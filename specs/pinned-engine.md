---
feature: Ship Studio as a pinned engine with a thin Claude Code plugin
slug: pinned-engine
ticket: none
# status: draft → approved (a human approved it) → shipped (built AND verified)
status: approved
studio_run: studio/output/tech/run_tech_20261210_030923
# verification_due: the date the evidence is due (YYYY-MM-DD). Required once this spec is
# `approved`, and only if it carries a `## Verification` section — no section, no deadline.
verification_due: 2027-01-11
# Leave the two below EMPTY until this spec flips to `shipped`, and keep their notes on
# comment lines like these. An inline `# ...` after the colon is read as the VALUE, and
# `shipped_changed` has no vocabulary check to catch it — so a spec could otherwise
# satisfy the gate having edited nothing.
# shipped_impact: one of none | minor | major — how much it changed downstream
# shipped_changed: one line, in plain words, on what this actually changed
shipped_impact:
shipped_changed:
---

# Ship Studio as a Pinned Engine with a Thin Claude Code Plugin — Architecture Spec

## In Plain Language

Today an installer copies Studio into every repository that uses it. The whole of Studio's source
goes under `.studio/source`, its slash commands go under `.claude/commands`, and update and
staleness machinery keeps those copies current. Every repository carries Studio's code, and every
update rewrites it.

This spec replaces the copy with a pin. A repository keeps one line, `.studio/VERSION`, that names
a Studio release tag. A small launcher reads that line, downloads that release once into a cache in
the user's home directory, and runs it from there. Two repositories on one machine can pin different
releases, and each one runs its own. To move to a new release, you edit that one line.

A Claude Code plugin supplies the slash commands and the hooks. A plugin is an add-on that a user
installs once for every repository. Its commands are now named `/motora:forge`, `/motora:spec` and
so on. Each command asks the pinned release for its text, so the commands always match the pinned
version. Repositories keep their config, overrides, specs, threads and outputs under `.studio/`,
where they are today. A `motora migrate` command moves an existing install to a pin. It deletes only
files it can prove Studio shipped unchanged. It keeps the repository's old safety guard until the
plugin's guard has been seen working in that clone.

## Architecture at a Glance

```mermaid
flowchart LR
  subgraph Repo["Repository or worktree"]
    PIN[".studio/VERSION: one tag"]
    DATA[".studio/: overrides, specs, threads, output"]
    OBS["git dir: studio-guard-observed"]
  end
  subgraph Plugin["Claude Code plugin 'motora', user scope"]
    CMD["commands/NAME.md: one prompt line"]
    HOOKS["hooks.json and the guard wrapper"]
  end
  LAUNCH["Launcher bin/motora: in the plugin and in every Studio checkout"]
  subgraph Cache["User cache"]
    ENGINE["engines/KEY/TAG: read-only engine checkout"]
  end
  TERM["Terminal, CI, Codex"] -->|"python3 launcher"| LAUNCH
  CMD -->|"motora prompt NAME"| LAUNCH
  HOOKS -->|"motora hook EVENT"| LAUNCH
  HOOKS -->|"writes after a guard verdict"| OBS
  LAUNCH -->|"reads the pin"| PIN
  LAUNCH -->|"fills once per tag, then runs"| ENGINE
  ENGINE -->|"reads overrides, writes output"| DATA
  ENGINE --> FORGE["/forge host, outside the sandbox"]
  FORGE -->|"absolute engine paths, project root is --work-dir"| ROLES["Sandboxed writer and editor"]
  ROLES -->|"run the engine read-only"| ENGINE
  MIG["motora migrate"] -->|"matches the observation"| OBS
```

Everything runs through the launcher. A slash command asks the launcher for its prompt text. A hook
event goes through the launcher to the engine. A person in a terminal, a CI job or a Codex session
runs the same launcher file with `python3`. The launcher reads the repository's pin, makes sure that
release is in the cache, and runs it. The engine reads the repository's overrides and writes its
outputs into the repository, never into the cache.

`/forge` starts outside any sandbox. It finds the engine once and passes absolute paths to its
writer and editor roles, so the roles never need the plugin. The guard wrapper writes an
observation file into the worktree's git directory each time the plugin guard returns a verdict.
`motora migrate` reads that file before it retires the old guard.

## How It Works (Technical)

### Terms

- **Engine.** Studio's `studio/` directory at one release tag. It holds the code, the prompt bodies
  and the shipped defaults.
- **Pin.** The file `.studio/VERSION`, holding one release tag. It is tracked in git.
- **Launcher.** One stdlib Python file, `studio/plugin/claude/bin/motora`. It finds the project,
  reads the pin, fills the cache and runs the engine. It holds no Studio logic.
- **Cache entry.** One read-only checkout of one tag, under the user's cache directory.
- **Served body.** A command's prompt text, which the engine prints with `motora prompt <name>`.
- **Guard.** The `PreToolUse` hook that checks `git` and `gh` commands against the repository's
  policy, implemented by `command_guard.py`.
- **Observation.** The file `studio-guard-observed` in a worktree's git directory. The plugin's
  guard wrapper writes it after a guard verdict.
- **Legacy install.** A repository set up by the installer: `.studio/source`, `.studio/MANIFEST.json`
  and a JSON `.studio/VERSION`.
- **Source checkout.** A clone of Studio's own repository. It has no pin and runs its working tree.
- **Host.** The person or interactive session that starts `/forge`, outside every sandbox.

### Unknowns, proven first

| # | Unknown | Proven in | If it fails |
|---|---|---|---|
| U1 | A sandboxed `/forge` writer with no outbound network can run Python from a read-only engine checkout outside its worktree, both the entry point and the comment checker. The engine resolves the selected worktree's `.studio/` overrides and output. | Unit 1, recorded live by the host before unit 2 | Stop every later unit. Evaluate adding the cache root to the sandbox's read allowlist in `forge_claude.mjs`. Copying only the checker into the worktree does not close U1. |
| U2 | A plugin command body runs `` !`"${CLAUDE_PLUGIN_ROOT}/bin/motora" prompt <name>` `` under its `allowed-tools`. The qualified name takes literal arguments. `disable-model-invocation` holds. | Unit 3, recorded live by the host before unit 4 | The command body becomes "Run `motora prompt <name>` and follow what it prints." That costs one round trip per command and changes nothing else. The record says which form shipped. |
| U3 | The plugin's `hooks.json` honors `if: Bash(git *)` with the launcher unavailable, so a git command is blocked and an unrelated command runs. Exit 2 blocks. A `/forge` role started with `--setting-sources project,local` runs no Studio hook. A hook in a session that has entered a linked worktree runs with that worktree as its working directory. | Unit 4, recorded live by the host before unit 5 | If the matcher fails, or a hook does not run in the entered worktree, the plugin guard does not ship on that Claude Code version. Role isolation is enforced by `STUDIO_FORGE_ROLE` either way. |

### Components

| File | Responsibility | Unit |
|---|---|---|
| `studio/run_phase.py`, `studio/impl_loop.py` (`project_root`) | One resolver for the project root, used for artifacts and output | 1 |
| `studio/forge_host.mjs`, `studio/forge_claude.mjs`, `studio/forge_codex.mjs` | Opt-in writer session persistence; `STUDIO_FORGE_ROLE=1` in role environments | 1, 4 |
| `studio/tests/test_pinned_engine_live.py` | The live proof test, skipped unless `STUDIO_LIVE_PROOF=1` | 1, 3, 4 |
| `specs/pinned-engine-live-proofs.json` | The host's sanitized live records | host checkpoints |
| `studio/plugin/claude/bin/motora` | The launcher | 2 |
| `studio/run_phase.py` (`where`, `init`, `prompt`, `findings`) | New subcommands | 2, 3 |
| `studio/forge.py` | `pin_mismatch`; binds the host and roles to `--work-dir` | 2 |
| `studio/config_loading.py` and the standalone readers, `studio/pyproject.toml`, `.github/workflows/ci.yml` | Python 3.11 and `tomllib` only; CI on 3.11 | 2 |
| `studio/commands/*.md` | Served bodies, written to the `motora` convention | 3 |
| `studio/plugin/claude/.claude-plugin/plugin.json`, `studio/plugin/claude/commands/*.md`, `.claude-plugin/marketplace.json` | The plugin and its marketplace entry | 3 |
| `studio/hook.py` | Stdlib event dispatcher that imports no Studio module | 4 |
| `studio/plugin/claude/hooks/hooks.json`, `studio/plugin/claude/hooks/guard.sh` | Hook registration, the fail-closed guard wrapper, the observation | 4 |
| `studio/finish_check.py`, `studio/command_guard.py`, `run_phase.py check-updates` | Read the project from `STUDIO_PROJECT_ROOT`; no update nudge | 4 |
| `studio/migrate.py` | `motora migrate` | 5, 6 |
| `studio/setup.py` | Shipped inputs come from the running engine | 6, 7 |
| `studio/install.py`, `studio/generate_forge.py`, `studio/workflows/*.js`, `studio/commands/studio-update.md` | Removed | 7 |

### Path meanings

Each path has one meaning.

- **Engine directory `E`** is the directory of the running `run_phase.py`. It supplies code, prompt
  bodies and shipped defaults. Under a pin nothing overrides it, because the launcher removes
  `STUDIO_ROOT` from the environment.
- **Project root `P`** is the first of:
  1. `STUDIO_PROJECT_ROOT`, when it is set;
  2. the first ancestor of the current directory that holds a `.studio/VERSION` file;
  3. the git top level of the current directory, when it is a source checkout.

  `P` supplies `.studio/` overrides, specs, threads and writable outputs.
- **Artifact root** keeps today's precedence: `--artifact-root`, then `STUDIO_ARTIFACT_ROOT`, then
  derived from `P`. A pinned `P` has artifact root `P` and output root `P/.studio/output`. A source
  checkout keeps artifact root `P/studio`, output `P/studio/output` and specs in `P/specs/`, also
  when `P` is a linked worktree of it named by `STUDIO_PROJECT_ROOT` and another checkout's engine runs.

A function `project_root()` implements this. It replaces `_installed_repo_root` in `run_phase.py`
and the separate resolver in `impl_loop.project_artifact_root`.

### Data flow

**Interactive `/motora:forge`.**

1. Claude Code expands the plugin command's `!` line.
2. The launcher finds the cache entry on its fast path and runs `prompt forge`.
3. The model runs `motora forge --spec <slug> --unit <id> --plan`, then the same command without
   `--plan`. The plugin's `bin/` directory is on `PATH`, so `motora` resolves.
4. The engine resolves `P`, reads `P/.studio/implementation_loop.toml` and compares its own pin with
   the pin of `--work-dir`.
5. `forge.py` starts `node E/forge_host.mjs` with a Python 3.11+ interpreter and
   `STUDIO_PROJECT_ROOT` set to the validated `--work-dir`.
6. The host starts the sandboxed writer in that worktree. It passes absolute `E` paths for the
   checker and for the entry point. When the worktree is a source checkout, the entry point is that
   worktree's own `studio/run_phase.py`, so the writer runs the branch's code.
7. Attempt records land in `<work-dir>/.studio/output/impl_loop/<unit>/`. Nothing writes to `E`.

**Hooks.** Claude Code runs the registered command. The command runs the launcher, the launcher runs
`E/hook.py <event>`, and `hook.py` runs the event's script in its own interpreter with `runpy`, so no
second Python starts. Standard input reaches the script unread, and the exit status comes back unchanged.

**Source checkout.** It has no pin. The launcher runs its working tree, with no cache entry. Studio
uses its own plugin through its own marketplace.

**A clone without the plugin.** It has no slash commands and no plugin hooks. `/forge` roles still
work, because they never load the plugin. The plugin-free invocation below still works.

**Terminal, CI and Codex.** These run `python3 <launcher checkout>/studio/plugin/claude/bin/motora
<args>`, as the `motora` convention below says. Any checkout works, because the launcher follows the
pin and not the version of the checkout it sits in. CI clones it with
`git clone --depth 1 <remote> "$RUNNER_TEMP/studio-launcher"`.

### Interfaces and contracts

#### Launcher

`motora <engine-args...>`. The launcher has no flags of its own. It runs on any `python3` from 3.8.

| Variable | Effect |
|---|---|
| `STUDIO_REMOTE` | Where tags come from. Default: a constant holding Studio's public URL. |
| `STUDIO_CACHE` | Cache root. Default: `${XDG_CACHE_HOME:-~/.cache}/studio`. |
| `STUDIO_PYTHON` | Engine interpreter. Otherwise the current interpreter when it is 3.11 or newer, else the newest `python3.N` on `PATH` (N 11 or more) that runs and reports 3.11 or newer. Each candidate is run once to ask its version, so a version manager's shim for a version that is not selected is passed over. |

**Project discovery.** The walk starts at the current directory, for `hook` too. Claude Code runs a
hook in the session's working directory, which follows a worktree the session has entered.
`CLAUDE_PROJECT_DIR` stays at the checkout the session started in, so nothing in Studio reads it.
U3 proves this on each Claude Code version. Walking up, the first directory that holds
`.studio/VERSION` is the project. A directory with a `.git` entry, `studio/run_phase.py`, and a
`studio/studio.manifest.json` that contains the text `"engine_api"` is a source checkout, unless
`.git/studio-engine.json` marks it as an engine cache entry, which is never a project. The hook
commands make this same test in the shell. A source checkout runs its working tree directly.

**Before running the engine**, the launcher sets `STUDIO_PROJECT_ROOT`, `STUDIO_ENGINE_SOURCE`
(`pin` or `source-checkout`), `STUDIO_PIN_TAG`, `STUDIO_ENGINE_COMMIT` and
`PYTHONDONTWRITEBYTECODE=1`. Under a pin it also unsets `STUDIO_ROOT`.

**Dispatch.** `hook <event>` runs `E/hook.py <event>`. Every other argument list runs
`E/run_phase.py <args>`. Both use `os.execv`, so standard input passes through unread. The launcher
never reads a hook payload.

**No pin.**
- `init` and `prompt` use the tag in `--to`, or the launcher's `RECOMMENDED_TAG` constant.
  `lint-message` uses `RECOMMENDED_TAG`, so `/motora:message-draft`, whose body `prompt` serves from that
  tag, lints with the same release.
- `hook` exits 0 with no output.
- Everything else exits 70.

**Stop and PostToolUse never fetch, and the guard fetches within a limit.** `hook stop` and
`hook post-tool-use` exit 0 when their tag is not cached. `hook pre-tool-use` fetches it, so a session
that enters a worktree on another pin keeps its guard, but gives the fetch at most 6 seconds of its
10-second budget: a slower fetch is stopped, its partial fill removed, and the guard exits 2 with
`Studio guard (unavailable): not_cached: fetching tag <tag> from <remote> took longer than 6 seconds; any
motora command fetches it. Run motora where.` `hook session-start` and every other command fill the cache
with no limit.

**Legacy pin.** A `VERSION` whose content starts with `{` is the legacy record. `hook` exits 0.
`migrate` runs the engine of `--to`, or of `RECOMMENDED_TAG`. Everything else exits 71.

**Observed tag.** Under a legacy pin or no pin, `hook pre-tool-use` with `STUDIO_OBSERVED_TAG` set,
which only the guard wrapper sets, runs that tag's engine for the project the wrapper names in
`STUDIO_HOOK_PROJECT`, when the tag is cached, and exits 0 with no output when it is not. A malformed
tag is `bad_pin`.

**`STUDIO_FORGE_ROLE`.** When it is set, `hook` exits 0 with no output before any other work.

**The hook interpreter.** After it runs a pinned engine on Python 3.11 or newer, the launcher writes its
own interpreter's path to `<cache>/hook-python`, unless the file already holds it. The plugin's hook
commands read that file with shell builtins and run the launcher with that interpreter, so a hook does
not look `python3` up on `PATH`, where a version manager's shim can cost 100 ms. A missing file, or one
that names no executable, falls back to `python3`. A cache the launcher cannot write is not an error
here, and a temporary engine for `migrate` records nothing.

Tag errors are launcher errors for every subcommand, `migrate --to` and `init --to` included. Every
launcher error prints one stderr line, `motora: <reason>: <fix>`, and nothing on stdout.

| Exit | Meaning |
|---|---|
| 0 | `hook` with no project, a legacy pin, `STUDIO_FORGE_ROLE` set, or a non-guard event whose engine failed or whose tag is not cached. |
| 2 | `hook pre-tool-use` in a pinned project whose engine cannot run: `Studio guard (unavailable): <reason>. Run motora where.` |
| 70 | `no_project`: no `.studio/VERSION` above the start directory. |
| 71 | `legacy_pin`: run `motora migrate --to <RECOMMENDED_TAG>`. |
| 72 | `tag_not_found` (the fetch reports that the remote has no such ref), `fetch_failed` (naming the tag, the remote and git's last stderr line, and saying to check the remote or the network, or to set `STUDIO_REMOTE`), or `cache_unwritable`: the cache cannot be written; set `STUDIO_CACHE` to a writable directory or run any `motora` command once outside the sandbox. |
| 73 | `no_python`: no Python 3.11 or newer; set `STUDIO_PYTHON`. |
| 74 | `cache_invalid`: the cache entry fails the fast check, or the winner of a concurrent fill fails validation; delete `<path>`. |
| 75 | `bad_pin`: the pin is malformed, or the tag has no `engine_api`. |

#### Cache fill and fast path

The cache key is the first 12 hex characters of the sha256 of the remote URL, as UTF-8.

1. Create `<cache>/engines/<key>/.tmp-<pid>-<random>/` and run `git init` in it.
2. Run `git fetch --depth 1 --no-tags <remote> +refs/tags/<tag>:refs/tags/<tag>`.
3. Set `commit` to `git rev-parse refs/tags/<tag>^{commit}`. An annotated tag peels to its commit.
4. Run `git checkout --detach <commit>`.
5. Check that `studio/studio.manifest.json` has a supported `engine_api`.
6. Write `.git/studio-engine.json` as `{"tag", "commit", "remote", "engine_api"}` and no other key.
7. Make the files read-only, then run `git update-index -q --refresh`, so the index holds the files'
   new status times and a later `git status` does not read every file again.
8. `os.rename` the temporary directory to `<tag>/`. If the rename loses a race, discard the
   temporary copy and validate the winner. Its marker must parse, its tag must match, and `HEAD`
   must equal the marker's commit. Otherwise exit 74.

Before a fill, the launcher deletes each `.tmp-<pid>-*` directory whose process no longer runs, which a
fill killed mid-fetch leaves behind, and leaves every other one alone. It never fetches a cached tag
again. Release tags are published once and never moved.

**Fast path**, on every call: the entry exists, the marker parses, its tag equals the pin, and its
`engine_api` is supported. No git process runs and no network is used.

#### Pin file `.studio/VERSION`

- One line holding the tag. It matches `^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$`.
- Content that starts with `{` is the legacy record.
- It must be tracked. A pin that git would ignore is refused by `init` and by `migrate`. Both call
  one function, `pin_eligibility(project_root)`, which returns the refusal reason or none.

#### `motora where [--engine-dir]`

```json
{"schema":1,"source":"pin","tag":"v2026.12.10","commit":"<40 hex>",
 "engine_dir":"...","python":"...","project_root":"...","output_root":"...",
 "verified":true,"problems":[]}
```

- `source` is `pin` or `source-checkout`.
- Under a pin, `verified` is true when the cache entry's `git status --porcelain` is empty and its
  `HEAD` equals the marker's commit. Exit 0, or exit 4 with `verified:false` and the reason in
  `problems`.
- In a source checkout, `tag` is null, `commit` is the checkout's `HEAD`, `verified` is null, and
  the exit is 0.
- `--engine-dir` prints only `engine_dir`, runs no verification and exits 0. Served bodies use it to reach node helpers, for example
  `node "$(motora where --engine-dir)/board/cli.mjs"`.
- A served body never runs an engine Python file itself. Each Python helper it needs is a `motora`
  subcommand (`check-comments`, `lint-message`, `setup --suggest`, `setup --list-roles`), so the
  launcher picks the interpreter and the engine.

#### `motora prompt <name>` and the plugin command file

- The served set is every `E/commands/*.md` except `studio-update`.
- stdout is the body without its frontmatter. Exit 0.
- A name outside the served set exits 3, and stderr lists this tag's served names.
- Bad usage exits 64.
- Served bodies never contain `$ARGUMENTS`, `${CLAUDE_SESSION_ID}` or another placeholder Claude Code fills
  in only in a command file: it fills them in before the `!` line runs, so a body would get them as text.
  A body that needs the session id reads `CLAUDE_CODE_SESSION_ID`, which every Bash call has.

Each plugin command file has this shape:

```markdown
---
<the engine body's frontmatter, verbatim; allowed-tools gains Bash(${CLAUDE_PLUGIN_ROOT}/bin/motora prompt:*)>
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/motora" prompt <name>`

User arguments: $ARGUMENTS
```

If the `u2` record says `command_form` is `fallback`, the `!` line is replaced by
``Run `motora prompt <name>` and follow what it prints.`` and nothing else changes. A test renders
every file from the template for the recorded form, the bang-line form while no `u2` record exists,
and the engine body, and fails on any difference.

#### The `motora` convention

A served body writes every Studio command as `motora <arguments>`. One rule says how to run that,
on any host:

> Studio's instructions write every Studio command as `motora <arguments>`. Run it as written when
> `motora` is on your PATH. Otherwise let `<tag>` be the one line of the repository's `.studio/VERSION`,
> or `main` where there is none, and run
> `python3 "${XDG_CACHE_HOME:-$HOME/.cache}/studio/launchers/<tag>/studio/plugin/claude/bin/motora" <arguments>`.
> If that file is missing, first delete the folder `${XDG_CACHE_HOME:-$HOME/.cache}/studio/launchers/<tag>`
> if it is there, then run
> `git clone --depth 1 --branch <tag> <remote> "${XDG_CACHE_HOME:-$HOME/.cache}/studio/launchers/<tag>"`.

`<remote>` is the launcher's default remote. The launcher location is fixed. `STUDIO_CACHE` does not
move it. Each pin gets its own launcher, cloned from the pinned tag: a release always contains the
launcher, so the clone cannot come out without one, and moving the pin brings a fresh clone instead of
running whatever `main` held on the day of the first download. Deleting a folder that lacks the
launcher clears an interrupted clone, which would otherwise make every later clone fail.

The convention appears in two places:

- **The bridge template**, which new repositories get.
- **The Studio line in `AGENTS.md`**, which `migrate` writes. An older bridge may be edited by its
  owner and is left alone, so the `AGENTS.md` line carries the convention by itself. The line is:
  "Read `CLAUDE.md` first: its rules apply to Codex too. For Studio's `/motora:spec`,
  `/motora:forge`, `/motora:run-phase` and `/motora:run-studio-phase`, run `motora prompt <name>`
  and follow what it prints." followed by the convention text above. `migrate` rewrites the line an
  earlier release wrote, and `init` replaces it in place instead of adding a second line.

Instructions that the engine generates for an orchestrating session name the absolute interpreter
and the absolute `run_phase.py` of `E`. They work in any shell and live only in untracked run
directories.

#### `motora init [--to <tag>]`

- Resolves the git top level of the current directory and writes `<top>/.studio/VERSION`.
- Creates `<top>/.studio/output/`.
- Adds the `AGENTS.md` line. An `AGENTS.md` that is a link or not a regular file is left alone, and
  one stderr line, `motora init: agents_md_skipped: <fix>`, gives the line to add by hand.
- Success prints `{"schema":1,"status":"pinned","pin":"<tag>","project_root":"<top>"}` and exits 0.
- A refusal prints `{"schema":1,"status":"refused","refused_because":"<reason>"}`, exits 2 and
  writes nothing. The reasons are `already_pinned`, `not_a_git_repository`, `source_checkout` and
  `pin_ignored`. With `pin_ignored` one stderr line, `motora init: pin_ignored: <fix>`, says to ignore
  `.studio/*` instead of `.studio/`, add `!.studio/VERSION` after it, in `.gitignore` or
  `.git/info/exclude`, wherever `git check-ignore -v .studio/VERSION` finds the rule.
- Until unit 7, `init --target <dir>` still runs the legacy installer. Unit 7 removes `--target`.

#### First setup

The served `studio-setup` body discovers the project before its first `setup` call, including the
`--defaults` and `--status` branches:

1. Run `motora where`.
2. On exit 0, continue. This covers a pin and a source checkout.
3. On exit 70 with `--status`, report that Studio is not set up in this repository and that
   `/motora:studio-setup` sets it up. Stop. Nothing is written.
4. On exit 70 otherwise, run `motora init`. On exit 2, report `refused_because` and stop. On exit 0,
   continue.
5. On exit 71, tell the user to run `motora migrate --to <tag>` and stop.
6. Then `--defaults` runs `motora setup --defaults`, `--status` runs `motora setup --status`, and the
   wizard continues as today. `setup` targets the project the launcher found, so the wizard configures
   the repository root from any subdirectory.

Under a pin, `setup` reads shipped inputs (manifest, role packs) from `E` and project overrides from
`P`. A `.studio/source` left by a pending migration is never read.

#### `motora findings select <run_dir>` and `motora findings apply <run_dir> <verdicts.json>`

These wrap `verifier.select_rows_for_run` and `verifier.apply_verdicts_to_run`.

- `select` prints `[{"index": <int>, "quote": "<text>"}]` for the Medium-confidence findings.
- `apply` writes adjusted confidences and prints `{"schema":1,"updated":<int>}`, the number of
  findings it judged. A verdict for an index `select` would not list, or a second verdict for the
  same index, is refused with nothing written.
- Both exit 2 when `findings.json` is missing.

The served body `finding-verifier` spawns one fresh subagent per finding and gives it only the quote
and the demote rules. `finalize` prints `/motora:finding-verifier <run_dir>`.

#### Hooks

| Event | Engine runs | Project control | On engine failure |
|---|---|---|---|
| `SessionStart` | `run_phase.py check-updates --target P`: unfinished work, spec check, pack note, and, under a tag pin while an old Studio handler remains in `settings.local.json` or `.studio/MANIFEST.json` survives, one line saying what the migration waits for: `motora migrate` to retire a handler it recognizes, removal by hand of one it does not, a git or gh command through the plugin guard, customized entry points to port or delete, or one more `motora migrate`. No update nudge. | `.studio/update-check.off` | exit 0 |
| `Stop` | `finish_check.py`, reading `P/.studio/finish-check.txt` and `P/.studio/finish-check.off`. A source checkout keeps its current location. | those two files | exit 0 |
| `PreToolUse`, matcher `Bash`, one handler each for `if: Bash(git *)` and `if: Bash(gh *)`, `timeout: 10`, `onFailure: block` | `command_guard.py`. Policy comes from `P/.studio/guard.toml`, or `P/studio/.studio/guard.toml` in a source checkout. Repository identity comes from the git common directory of `P`. | none | exit 2 |
| `PostToolUse`, matcher `mcp__.*` | `node E/board/capture.mjs` when `P/.studio/board.json` exists | delete `board.json` | exit 0 |

**Control files in a linked worktree.** A linked worktree that has no copy of `guard.toml`,
`finish-check.txt`, `finish-check.off` or `update-check.off` reads the main worktree's copy, the first
worktree `git worktree list` names; under `.studio/*` with `!.studio/VERSION` a linked worktree has
none of them. Its own copy wins. A guard copy that an old registration runs from `.studio/source/`
reads `.studio/guard.toml` beside that folder, as the installer's guard did.

Each non-guard handler's command makes the guard's project walk, described below, in the shell,
but not its look for an earlier observation. Outside a
Studio project it exits 0 without starting Python, which matters because `PostToolUse` fires after every MCP
call in every repository, and so does a working directory that cannot be resolved. Inside one it runs the
launcher with the hook interpreter the launcher recorded, or with `python3` when there is no record, and exits
0 when neither is found or the launcher file is missing. With `<event>` one of `session-start` and `stop`:

```sh
d=$(pwd -P 2>/dev/null) && [ "${d#/}" != "$d" ] || exit 0; until [ -f "$d/.studio/VERSION" ] || { [ -e "$d/.git" ] && [ ! -e "$d/.git/studio-engine.json" ] && [ -f "$d/studio/run_phase.py" ] && LC_ALL=C command -p grep -q '"engine_api"' "$d/studio/studio.manifest.json" 2>/dev/null; }; do [ "$d" = / ] && exit 0; d=${d%/*}; d=${d:-/}; done; cache=${STUDIO_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/studio}; python=; { IFS= read -r python < "$cache/hook-python"; } 2>/dev/null; [ -x "$python" ] || { command -v python3 >/dev/null 2>&1 || exit 0; python=python3; }; [ -f "${CLAUDE_PLUGIN_ROOT}/bin/motora" ] || exit 0; exec "$python" "${CLAUDE_PLUGIN_ROOT}/bin/motora" hook <event>
```

The `post-tool-use` handler also exits 0 before starting Python when the project has no `.studio/board.json`:

```sh
d=$(pwd -P 2>/dev/null) && [ "${d#/}" != "$d" ] || exit 0; until [ -f "$d/.studio/VERSION" ] || { [ -e "$d/.git" ] && [ ! -e "$d/.git/studio-engine.json" ] && [ -f "$d/studio/run_phase.py" ] && LC_ALL=C command -p grep -q '"engine_api"' "$d/studio/studio.manifest.json" 2>/dev/null; }; do [ "$d" = / ] && exit 0; d=${d%/*}; d=${d:-/}; done; [ -f "$d/.studio/board.json" ] || exit 0; cache=${STUDIO_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/studio}; python=; { IFS= read -r python < "$cache/hook-python"; } 2>/dev/null; [ -x "$python" ] || { command -v python3 >/dev/null 2>&1 || exit 0; python=python3; }; [ -f "${CLAUDE_PLUGIN_ROOT}/bin/motora" ] || exit 0; exec "$python" "${CLAUDE_PLUGIN_ROOT}/bin/motora" hook post-tool-use
```

The guard handler's command checks for a Studio project before it depends on any plugin file. It
walks up from the hook's physical working directory (`pwd -P`, where the launcher's own search
starts) and stops at the first directory that holds `.studio/VERSION`, or that looks like a source
checkout: a `.git` entry with no `.git/studio-engine.json`, `studio/run_phase.py`, and a
`studio/studio.manifest.json` containing the text `"engine_api"`, searched under the C locale so the
answer is the same in every session. It is the launcher's own test, so the two never disagree.
Nothing else ends the walk, so a stray `studio/studio.manifest.json` below a pinned project is
passed over and the pinned project's policy still runs. The nearest pin or source checkout is the
project, as it is for the launcher. When the walk reaches `/` without a match, the command looks for
a guard this checkout ran before, still with shell builtins only: it walks up again to the first
directory with a `.git` entry, takes the git directory that entry is or names, and looks for
`studio-guard-observed` there, then in the common git directory the git directory's `commondir` file
names. With none it exits 0 before any plugin file is opened. With one, that directory is the
project and the file goes to the wrapper in `STUDIO_HOOK_OBSERVATION`, so a checkout of a commit from
before the pin, in any worktree, keeps the guard its repository last ran. When the working directory
cannot be resolved, it prints `Studio guard (unavailable): the working directory cannot be
resolved.` and exits 2. It hands the directory it finds to the wrapper:

```sh
d=$(pwd -P 2>/dev/null) && [ "${d#/}" != "$d" ] || { echo "Studio guard (unavailable): the working directory cannot be resolved." >&2; exit 2; }; s=$d; o=; until [ -f "$d/.studio/VERSION" ] || { [ -e "$d/.git" ] && [ ! -e "$d/.git/studio-engine.json" ] && [ -f "$d/studio/run_phase.py" ] && LC_ALL=C command -p grep -q '"engine_api"' "$d/studio/studio.manifest.json" 2>/dev/null; }; do [ "$d" = / ] && { d=$s; until [ -e "$d/.git" ]; do [ "$d" = / ] && exit 0; d=${d%/*}; d=${d:-/}; done; g=$d/.git; [ -d "$g" ] || { IFS= read -r g < "$g"; g=${g#gitdir: }; [ "${g#/}" != "$g" ] || g=$d/$g; } 2>/dev/null; o=$g/studio-guard-observed; [ -f "$o" ] || { c=; IFS= read -r c < "$g/commondir"; [ "${c#/}" != "$c" ] || c=$g/$c; o=$c/studio-guard-observed; [ -f "$o" ]; } 2>/dev/null || exit 0; break; }; d=${d%/*}; d=${d:-/}; done; STUDIO_HOOK_PROJECT=$d STUDIO_HOOK_OBSERVATION=$o exec sh "${CLAUDE_PLUGIN_ROOT}/hooks/guard.sh"
```

**The guard wrapper** `hooks/guard.sh` does these steps in order. Every path in them is relative to
`STUDIO_HOOK_PROJECT`.

1. If `STUDIO_FORGE_ROLE` is set, exit 0.
2. Find the engine identity. With no `.studio/VERSION` it is `source-checkout`. Otherwise it is the
   first line of `.studio/VERSION`, and a first line that starts with `{` marks a legacy pin. The
   wrapper does not judge the pin. The launcher does, in step 5.
3. Find the observed tag, for a checkout with no tag pin. On a legacy pin the wrapper asks git for
   the worktree's git directory and the common one and takes the first `studio-guard-observed` it
   finds there; with none it exits 0. With no pin the observation is the file in
   `STUDIO_HOOK_OBSERVATION`. The observed tag is the value of its `engine` line; when the file has
   no such line, or it names no tag, the wrapper exits 0. An observation from Studio's own checkout
   says `source-checkout`, which is never a cached tag, so it passes in step 6.
4. If the launcher file is missing: with an observed tag exit 0; otherwise print `Studio guard
   (unavailable): the plugin launcher is missing; reinstall the motora plugin.` and exit 2.
5. Pick the interpreter: the one named in `<cache>/hook-python` when that is an executable file,
   otherwise `python3`. If it cannot be found: with an observed tag exit 0; otherwise print `Studio
   guard (unavailable): python3 not found.` and exit 2.
6. Run `STUDIO_OBSERVED_TAG=<observed tag> <interpreter> "${CLAUDE_PLUGIN_ROOT}/bin/motora" hook
   pre-tool-use`. Its stdout is the guard's decision JSON and passes through. With an observed tag
   the launcher runs that tag's engine when it is cached and exits 0 with no output when it is not.
   On a pin it cannot read as one tag it prints `Studio guard (unavailable): bad_pin: <what to fix>.
   Run motora where.` and exits 2. On a non-zero status, print `Studio guard (failed): see the error
   above.` unless the status was 2, and exit 2.
7. With an observed tag exit 0, writing nothing. Otherwise write the observation, unless it already
   holds exactly the two lines it would write, then exit 0.

A checkout with no tag pin guards best-effort: when the engine it last observed cannot start, git and
gh pass, as they did before the migration, because a block there would hold every `git checkout`
back to a pinned commit.

**The observation.** The wrapper writes `$(git -C "$STUDIO_HOOK_PROJECT" rev-parse --absolute-git-dir)/studio-guard-observed`
through a temporary file and a rename. It holds exactly two lines:

```
engine <tag, or source-checkout>
git-dir <absolute git directory>
```

The git directory is per worktree and never tracked. Only the registered wrapper writes the file. A
direct `motora hook pre-tool-use` call writes nothing. The file matches a worktree when `engine`
equals that worktree's identity and `git-dir` equals that worktree's absolute git directory. It is
the only evidence `migrate` accepts that the plugin guard works there.

**Role isolation.** The `/forge` host sets `STUDIO_FORGE_ROLE=1` in every role's environment and
nowhere else. The host and its gate never see it. A role that loads the plugin anyway runs no plugin
hook. Roles keep the command guard through their own settings instead (decision 3): the host adds a
PreToolUse entry to each Claude role's `--settings` that runs the engine's `command_guard.py` with
the host-resolved `python3`, `STUDIO_PROJECT_ROOT` set to the validated `--work-dir`, and the payload
on stdin. That entry does not go through the launcher, so `STUDIO_FORGE_ROLE` does not silence it.
It keeps the forge branch lock, which stops a role from switching branches while its loop runs.

#### `/forge` across worktrees

`forge.py` resolves the pin of the `--work-dir` target. An engine's identity is its marker's tag, or
`source-checkout` when `E` has no marker. If the target's identity differs from the running engine's,
`forge` exits 2 before it launches anything:

`motora: pin_mismatch: running <a>, target pins <b>; run /motora:forge from <target>`

A target with no tag pin that is not a source checkout gets a line that names its state and its fix
instead, because running `/motora:forge` from a worktree nested in a pinned checkout finds that
checkout's pin again: `target <target> has no pin; merge the commit that pinned Studio into its
branch`, `target <target> still has the legacy install; ...` (or run `motora migrate` there), or
`target <target> has a .studio/VERSION that is not one release tag; ...`. The source checkout's own
engine accepts any target without a tag pin.

When the identities match, `forge.py` starts the host with `cwd` and `STUDIO_PROJECT_ROOT` both set
to the validated `--work-dir`, and with `STUDIO_ARTIFACT_ROOT` and `STUDIO_ROOT` removed. The host's
children, the roles included, inherit that binding. A role command therefore reads the target's
gate, role and persona overrides and writes only into the target. The gate inherits it too, so tests
that exercise discovery remove the `STUDIO_*` variables from the environments they build.

#### `motora migrate [--to <tag>] [--dry-run]`

`migrate` runs in the engine of the target tag. For a legacy pin, `--to` defaults to
`RECOMMENDED_TAG`. Under a tag pin, `--to` is optional and must equal the pin. A different value is
refused with `pin_differs`, because changing versions means editing `.studio/VERSION`.

Every step is idempotent. Every file write goes to a temporary file in the same directory, then a
rename.

| Step | Action | Writes |
|---|---|---|
| P | **Preflight.** Refuse on the first failing check, with zero writes. Then snapshot the sha256 of the preserved set. | none |
| C | **Classify** every manifest entry and every file under the deletion roots (below). Read the observation. | none |
| A | **Activate.** If `VERSION` is the legacy record, replace it with the tag. The plugin goes live while the old handlers and files remain, so both guards are active. | `VERSION` |
| S1 | Remove Studio's old non-guard handlers (`SessionStart` `check-updates`, `Stop` `finish_check.py`, `PostToolUse` `board/capture.mjs`) from `settings.local.json`. | settings |
| S2 | **Only if** the observation matches this worktree and the target tag: remove Studio's old guard handlers. | settings |
| S3 | **Only if** S2 is done, no customized entry point is waiting **and** no unrecognized handler names `.studio/source`: delete every file classified `deletable` under the three deletion roots, then empty directories inside those roots. Rewrite the `AGENTS.md` line only if it equals, exactly, a line the installer generated: the last release's, or the shorter one releases up to `rc-2026-11-30` wrote; otherwise report it. An `AGENTS.md` that is a symlink is left alone and reported as `unrecognized`. | files |
| S4 | When S3 is complete: delete `.studio/MANIFEST.json` and `.studio/update-check.json`. | files |
| Q | Hash the preserved set again. Any difference exits 1 with `post-check-failed`. | none |

**Preflight refusals**, as `refused_because` values:

| Value | Condition |
|---|---|
| `settings_symlinked` | `.claude/settings.local.json` is a symlink. Migration never writes through or over a link, so the owner removes the old hooks from the shared file. |
| `settings_not_json` | `.claude/settings.local.json` exists and does not parse. |
| `manifest_invalid` | `MANIFEST.json` exists and is not a JSON object mapping strings to 64-character hex digests. |
| `manifest_key_invalid:<key>` | A key is empty or absolute, contains a backslash, or has an empty, `.` or `..` component. |
| `symlinked_ancestor:<path>` | A deletion root, or a directory between a deletion root and a manifest entry inside it, is a symlink. |
| `pin_ignored` | `pin_eligibility` refuses: the pin is untracked and `git check-ignore` matches it. One stderr line names the fix: ignore `.studio/*` instead of `.studio/`, add `!.studio/VERSION` after it, and look in `.git/info/exclude` too. |
| `pin_differs` | `--to` differs from an existing tag pin. |
| `engine_self_check:<detail>` | The engine fails its self-check: `where` must verify, the output root must be `P/.studio/output`, and `prompt forge` must print a non-empty body. |

An unresolvable `--to` never reaches the engine. The launcher exits 72 or 75 with no JSON.

**Ownership and deletion roots.** Manifest keys that start with `.claude/` map to the same repository
path. Every other key maps under `.studio/source/`. Deletion is restricted to three roots:
`.claude/commands/`, `.claude/workflows/` and `.studio/source/`. Classification gives every entry and
every file under those roots one class:

- `deletable`: a regular file inside a root whose sha256 equals its own manifest entry.
- `kept_modified`: a file inside a root whose bytes differ from its own entry. Bytes that Studio
  shipped in an older release count as modified. There is no history lookup.
- `kept_unknown`: a file inside a root with no manifest entry. The unmanifested `finish_check.py` and
  `command_guard.py` land here.
- `kept_unsafe`: an entry whose path is outside the three roots, a symlink, or not a regular file.

A **customized entry point** is a `kept_modified` file under `.claude/commands/` or
`.claude/workflows/`, or a `kept_unknown` file there that names `.studio/source`, `run_phase.py`, or
the path or file name of any manifest-owned file under `.claude/commands/` or `.claude/workflows/`.
A path or file name counts only whole: `docs/api-spec.md`, `dashboard.md` and `docs/forge.md` do not
name `spec.md`, `board.md` or `forge.md`. A user command that runs
`node .claude/workflows/implementation-loop.js` is one. A link there is one when it points at a file
S3 would delete or a directory holding one, and a linked directory is one when any file inside it
names the legacy copy that way or any link inside it, however deep, points at such a file or directory.
While one is waiting, S3 deletes nothing. The legacy commands, workflows and source stay together, so
a customized command keeps working with everything it calls. Once the owner ports it, by deleting it
or restoring its shipped bytes, a re-run completes cleanup.

Immediately before each unlink, S3 opens the file with `O_NOFOLLOW`, hashes it again, and checks
every ancestor up to the project root with `lstat`. Any change keeps the file and reports it under
`kept_modified` or `kept_unsafe`.

**Settings matching.** A handler is Studio's only when its event, matcher and keys (`timeout`,
`statusMessage`, `if`, `onFailure`) match a template from the last installer release, and its
`command` fully matches that template's regular expression, where only the interpreter path and the
target path vary. `migrate.py` carries those templates, copied from `install.py` at that release.
Migration removes a matching handler from its group. It keeps sibling handlers, group order and
unknown keys. It drops a group only when the group becomes empty. A handler that contains a Studio
marker but matches no template is kept and listed in `settings_unrecognized`. While a kept handler's
command names `.studio/source`, cleanup waits for it as `unrecognized_handler:<locator>`, because
deleting the source would leave that handler failing every time it runs. Once the owner edits or
removes it by hand, a re-run completes cleanup.

**The preserved set** is everything under `.studio/` except `source/**`, `MANIFEST.json`, `VERSION`
and `update-check.json`, plus `CLAUDE.md`. A link in the set is compared as the link, not through it,
so a `CLAUDE.md` that links to `AGENTS.md` lets S3 rewrite the `AGENTS.md` line.

**Dry run** runs P and C, reports what the real run would do now, and writes nothing in any state,
an already-pinned clone included. In a dry run, `deleted` and `settings_removed` list what the real
run would remove. Filling the cache is the launcher's work, and its stderr line says so.

**Output:**

```json
{"schema":1,"status":"migrated","pin":"v2026.12.10",
 "deleted":[],"kept_modified":[],"kept_unknown":[],"kept_unsafe":[],
 "settings_removed":[],"settings_unrecognized":[],
 "agents_md":"rewritten","waiting_for":[],"refused_because":null,"preserved_mismatch":[]}
```

- `status` is `migrated`, `pending`, `planned`, `refused` or `post-check-failed`.
- `agents_md` is `rewritten`, `unrecognized`, `absent` or `waiting`.
- `waiting_for` holds `plugin_guard_observation`, one `customized_entry_point:<path>` per waiting
  entry point, and one `unrecognized_handler:<locator>` per kept handler whose command names
  `.studio/source`.
- Paths are relative to `P`.
- Exits: 0 for `migrated`, `pending` and `planned`; 2 for `refused`; 1 for `post-check-failed`.

**Recovery.** Every state between steps is a valid resting state. A re-run resumes at the first
incomplete step, because each step reads its precondition from the tree. A tag pin together with a
surviving `MANIFEST.json` is a migration in progress. A second clone that receives the pin through git
runs the same steps from S1, using whatever manifest and settings survive locally.

If a tracked `.studio/source` deletion reaches a clone whose old guard is still registered, that
guard fails closed with "missing". The plugin guard still runs there and writes its observation, and
the next `motora migrate` retires the old handler. A checkout of a commit from before the pin
commit, in any worktree of a clone whose old guard migrate has retired, runs the engine the plugin
guard last observed in that worktree or the main one. No state has zero guards while that engine is
cached.

#### Live proof records

The host writes `specs/pinned-engine-live-proofs.json`. The live proof test writes one section per
checkpoint and keeps the others.

```json
{"schema":1,
 "u1":{"candidate_commit":"<40 hex>","recorded_on":"YYYY-MM-DD","claude_code_version":"<version>",
       "engine_commit":"<40 hex>","attempt_record":".studio/output/impl_loop/<unit>/attempt-<id>.json",
       "checks":{"<name>":true}},
 "u2":{"candidate_commit":"...","recorded_on":"...","claude_code_version":"...",
       "command_form":"bang-line","checks":{}},
 "u3":{"candidate_commit":"...","recorded_on":"...","claude_code_version":"...","checks":{}}}
```

`candidate_commit` is the commit the host tested. Every string is sanitized: no absolute path, no
home-relative path, no repository name other than the test's own fixture names. The checks are:

- **`u1`**: `engine_commit_is_peeled_tag`, `writer_ran_engine` (the writer's own Bash call to the
  host-supplied interpreter and the checkout's `run_phase.py` exited 0), `writer_saw_override` (that
  call's output holds the worktree override's sentinel), `gate_saw_override`, `checker_passed`,
  `control_probe_reached_network` (the outbound probe succeeded outside the sandbox),
  `writer_probe_denied`, `attempt_record_in_worktree` and `engine_checkout_unchanged` (sha256 of
  every checkout file, before and after).
- **`u2`**: `each_pin_gets_its_own_body`, `literal_arguments` (arguments with `;`, `$(...)` and
  quotes arrive as text and run nothing), `correct_refuses_model_invocation` (a model's call
  through its Skill tool is refused and a person's typed command runs; the prompt names the command
  without its slash, because Claude Code lets a model run a guarded command that the person's own
  message writes as `/name`) and `finding_verifier_listed`. `command_form` is `bang-line` or
  `fallback`.
- **`u3`**: `matcher_blocks_git_with_launcher_unavailable`,
  `matcher_skips_unrelated_bash_with_launcher_unavailable`, `policy_denial_through_registration`,
  `observation_in_trusted_clone`, `no_observation_with_plugin_disabled`,
  `hook_runs_in_entered_worktree` and `forge_writer_runs_no_studio_hook`.

A section passes when every listed check is present and true.

### Data model on disk

```
<repo>/.studio/VERSION                         one tag line, tracked
<repo>/.studio/{*.toml,roles/,board.json,SETUP.json,specs/,knowledge/,output/,finish-check.*,update-check.off,update.toml}   unchanged
<repo>/.studio/{source/,MANIFEST.json,update-check.json}   legacy; removed only by migrate, only when hash-verified
<worktree git dir>/studio-guard-observed       engine identity and git dir, written by the guard wrapper
<cache>/engines/<key>/<tag>/                   read-only detached checkout
<cache>/engines/<key>/<tag>/.git/studio-engine.json   {"tag","commit","remote","engine_api"}
<cache>/engines/<key>/.tmp-<pid>-<random>/     fill in progress; deleted by a later fill once its process is gone
<cache>/hook-python                            the interpreter the hook commands run the launcher with
${XDG_CACHE_HOME:-$HOME/.cache}/studio/launchers/<tag>/   optional launcher checkout per pin, for the motora convention
```

`studio.manifest.json` gains `"engine_api": 1`. Tags without it are refused. `update.toml` stays,
unused. Nothing tracked in a consuming repository names a machine path.

### Failure modes

| Failure | Behavior |
|---|---|
| Offline, tag not cached | Exit 72 `fetch_failed`. The guard blocks git and gh with "unavailable": `fetch_failed`, or `not_cached` when the fetch outlasts its 6 seconds, naming the fix. Stop and PostToolUse are silent and never fetch. |
| Cache not writable, as in Codex's default sandbox | Exit 72 `cache_unwritable`. The guard blocks git and gh with "unavailable": `cache_unwritable`. Other hooks are silent. A tag cached outside the sandbox runs on the fast path. |
| Offline, tag cached | Works on the fast path. |
| Tag deleted upstream | Machines that cached it keep working. New machines get `tag_not_found`. |
| Cache entry edited by hand | The fast path does not notice. `where` reports `verified:false` and exits 4. Delete the entry. |
| Concurrent first use | One rename wins. The loser validates the winner or exits 74. |
| System `python3` older than 3.11 | The launcher searches, then exits 73. The guard fails closed for git and gh only. |
| Launcher missing, or no recorded hook interpreter and no `python3` | The guard wrapper exits 2, for git and gh in Studio projects only. Every other hook exits 0. |
| Newer plugin, older pin | An unknown command exits 3 and lists the names. An unknown hook event exits 0. |
| Legacy repository with the plugin installed | Plugin hooks exit 0. Plugin commands print the 71 message. |
| Worktree pins differ | `/forge` refuses with `pin_mismatch`. |
| Inherited `STUDIO_ROOT` | Dropped under a pin. Honored for source-checkout runs, as today. |
| Customized legacy command | Kept, with every legacy command, workflow and source file. Status `pending`. |
| Plugin never installed or trusted in a clone | The old guard stays: `pending`, `waiting_for: plugin_guard_observation`. |
| Stale observation (old tag, or another worktree's git dir) | Does not match. The old guard stays. |
| Checkout of a commit from before the pin, after migrate retired the old guard | The guard runs the engine the worktree's or the main worktree's observation names. If that tag is not cached, git and gh pass. |
| Plugin disabled after its guard wrote an observation | The observation still matches, so migrate can retire the old guard with no plugin guard running. Studio cannot see that a plugin was disabled. |
| Repository that removed its pin for good | The guard keeps running the observed engine there until `studio-guard-observed` is deleted from its git directory. |
| Pin ignored by git | `init` and `migrate` refuse with zero writes. |
| Malformed manifest key or symlinked ancestor | `migrate` refuses with zero writes. |
| Migration interrupted | A re-run resumes from the tree. No state has zero guards. |
| Unit 1's live proof fails | No later unit starts. |

### Dependencies

- `git` with `rev-parse --absolute-git-dir` and shallow tag fetches.
- Any `python3` from 3.8 for the launcher; Python 3.11 or newer for the engine.
- `sh` for the guard wrapper. Studio supports macOS and Linux, as today.
- Node.js for the `/forge` host and the board helpers, as today.
- Claude Code plugin support: `${CLAUDE_PLUGIN_ROOT}`, `bin/` on `PATH`, `!` lines, `hooks.json`.
  The live records name the Claude Code version they were proven on.

## Key Decisions

**The owner's seven decisions** (`decisions.md` in the run directory):

1. **No uv.** Studio owns a small stdlib launcher that clones each pinned tag once into a user cache
   and runs it with the machine's Python. It needs only git and Python, which Studio already
   requires. A dependency Studio does not own is a risk. Two tags cloned into a cache ran side by
   side with the source repository deleted. Rejected: requiring uv on every laptop, CI runner and the
   review host, even though `uvx` from a git tag was measured to work; and a per-version stdlib
   virtual environment with `pip install`, which adds packaging and would put Studio's flat module
   names into site-packages.
2. **Prompt bodies live in the pinned engine.** Each plugin command is one line that asks the pinned
   engine for its prompt, so each repository gets prompts that match its pin. Rejected: full bodies
   in the plugin. One plugin version serves a whole machine, so a repository pinned to an older
   engine would run newer prompts against an older command line, and nothing would catch it.
3. **`/forge` roles do not depend on the plugin.** The host finds the engine once, outside the
   sandbox, and passes absolute paths. Any hook a role needs goes in the role's own settings.
   Rejected: roles loading the plugin. Roles start with `--setting-sources project,local`, which does
   not load user-scope plugins, and making them load it would put unproven hook behavior inside the
   sandbox.
4. **Claude Code plugin only; the Codex plugin is deferred.** Codex `/forge` roles get the engine
   path from the host, as Claude roles do. Interactive Codex reads the `AGENTS.md` line, which calls
   the launcher. Rejected: a Codex plugin now, because nobody has measured Codex's plugin behavior.
   Revisit once someone does.
5. **The engine requires Python 3.11 or newer and uses the built-in `tomllib`.** Rejected: keeping
   Python 3.10 with the `tomli` fallback. On a clean 3.10 host the engine cannot read its TOML with
   the standard library alone, and 3.10 reached end of life in October 2026. Owning a TOML reader was
   the other way to keep 3.10.
6. **Commands use the plugin's prefixed names**, `/motora:forge` and the rest. Migration reports any
   customized bare command and keeps what it depends on until the owner ports it. Rejected: bare
   names such as `/forge`. They exist only as per-repository command files, which is the copy this
   feature removes.
7. **A clone keeps its old guard until the plugin's guard has been observed working there.** Running
   both for a while is acceptable. Running neither is not. Rejected: retiring the old guard during
   migration before the new one is observed. A clone where the plugin is not installed or not trusted
   would lose its guard without anyone noticing.

**Choices the debate settled:**

- **One fetch of the named tag, then a local peel to its commit.** That commit drives the checkout,
  the verification and the marker. The preliminary `ls-remote` is cut.
- **One project-root resolver.** Each path has one meaning. Under a pin the launcher drops
  `STUDIO_ROOT`, so the engine directory cannot be redirected.
- **The source checkout runs its working tree** with no cache entry, and keeps `studio/output` and
  top-level `specs/`.
- **The guard payload has one owner.** The launcher never reads standard input. `os.execv` hands it
  to `hook.py`, which runs `command_guard.py` in the same interpreter, so the payload arrives intact and
  the guard's stdout and exit status come back unchanged. Claude
  Code's `if` matcher separates git and gh from other Bash commands. U3 verifies that matcher with
  the launcher unavailable, and the plugin guard ships only on a version where it holds.
- **The registered wrapper writes the observation**, with the engine identity and the git directory.
  `migrate` matches both. The source checkout has its own identity, `source-checkout`, so the
  maintainer can observe the plugin guard there before removing its old handler.
- **Roles are isolated by `STUDIO_FORGE_ROLE`**, not by the hope that they never load the plugin,
  and they keep the command guard through the host-written entry in their own settings.
- **`/forge` binds the host and its children to the validated `--work-dir`.** A matching tag alone
  would let a role read the caller's overrides.
- **One executable convention for `motora ...`**, carried by the bridge template and by the
  `AGENTS.md` line, so an older owner-edited bridge does not strand Codex.
- **Migration classifies before it deletes.** It deletes only files whose bytes equal their own
  manifest entry, only inside the command, workflow and source roots, and never through a symlink.
  It matches settings handlers by their full installed shape. It writes the pin first. It keeps the
  legacy commands, workflows and source together while a customized entry point waits.
- **`init` and `migrate` share one pin-eligibility check.** A fresh clone of an ignored pin would
  otherwise have no version.
- **Pinned setup reads shipped inputs from the engine.** A `.studio/source` kept by a pending
  migration is never read.
- **The host runs the live proofs.** The sandboxed writer cannot make a network control call, and
  the ordinary gate skips the live test. The next unit grades the host's record.
- **The last installer release is the legacy distribution boundary.** Legacy repositories stay on
  it until they migrate. No pinned release carries a second command set.

**Decided after the build** (owner, 2026-12-11):

- **The launcher and the plugin are both named `motora`.** A trial on a copy of a real repository
  found that `studio` can already be another program on a developer's machine (Android Studio
  installs one), and Claude Code puts a plugin's `bin/` last on `PATH`, so a `studio ...` call in a
  command body ran that program instead of the launcher. The live proofs missed it because command
  files and hooks call the launcher by its full path. The plugin takes the same name, so
  `/motora:forge` and `motora forge` read as one tool, and a test keeps the two names equal and
  refuses a call by the old one. The same trial found that a typed `/forge` does not resolve with
  the plugin installed, so every engine message and command body names commands as
  `/motora:<name>`, and a test holds that too. Rejected: keeping `studio` and having the plugin's
  session-start hook put its `bin/` first on `PATH`, which works inside Claude Code but leaves
  terminals and Codex on the other program; and having each command file hand the model the
  launcher's full path, which depends on the model rewriting every call. The `.studio/` folder, the
  `STUDIO_*` variables, the cache folder and the product name Studio keep their names; renaming them
  is a separate decision.

**Changed in the finalize pass** (2026-12-11; a trial on copies of the real legacy installs and a
side-by-side against the old install found each one; the owner reviews them on the pull request):

- **The session-start line follows a migration until it is finished, and says what it waits for.**
  The line used to fire only while a handler naming `.studio/source/` remained. Migrate's first run
  removes the old non-guard handlers, and most installs have no old guard, so a half-finished
  migration went silent; where the line did fire it said "run `motora migrate`" even when migrate
  could not finish yet. `migrate.session_note` now picks one line: a recognized old handler, an
  unrecognized one that still runs the legacy copy (remove it by hand), waiting for the plugin
  guard's observation, customized entry points, or "run `motora migrate` to finish".
- **Cleanup waits while an unrecognized handler still runs the legacy copy.** An older installer
  wrote a SessionStart handler that matches no template. Migrate kept it, finished, deleted the
  file it runs, and every later session failed. Such a handler now appears in `waiting_for` as
  `unrecognized_handler:<locator>`. An unrecognized handler that does not name `.studio/source`
  still never holds cleanup.
- **A `pin_ignored` refusal names its fix.** Several installs ignore `.studio/` as a whole folder,
  where `!.studio/VERSION` alone cannot re-include the pin. Migrate and init print one line: ignore
  `.studio/*` instead, add `!.studio/VERSION`, and check `.git/info/exclude` too.
- **No manifest means Studio owns nothing under `.claude/`.** The command-name list unit 7 derives
  from `studio/commands/` only fed the no-manifest case, where it claimed a project's own
  `.claude/commands/spec.md` in a repository `motora init` set up, so `/motora:forge` roles were
  refused edits to it. The list is gone; a surviving legacy manifest still decides ownership. This
  retires the no-manifest rule `specs/forge-role-permissions.md` wrote for the installer.
- **A finding-verifier subagent that fails leaves its finding unverified.** The served body had
  counted a failure as `uncertain`, which writes the original confidence back as verified and
  stops `finalize` from reminding. `uncertain` is a verdict a subagent gives after reading the code.
- **The plugin command file template lives in its test.** The engine carried a renderer no code
  called; the test already builds every file from its own copy of the template.
- **The launcher's lines start with `motora:`**, the program a person types, and an unwritable cache
  (Codex's default sandbox, or any read-only cache root) is exit 72 `cache_unwritable` with one line
  naming the fix instead of a Python traceback. `fetch_failed` names the tag and the remote.
- **Hooks got cheaper without changing what they decide.** Measured on a machine where `python3` is
  a pyenv shim, every git or gh command cost about 200 ms through the guard and every MCP call in
  every repository about 130 ms. Now the non-guard hooks look for a project in the shell and exit 0
  outside one (the board capture also without `.studio/board.json`); hooks run the launcher with the
  interpreter it recorded in `<cache>/hook-python`, falling back to `python3`; `hook.py` runs each
  script in its own interpreter with `runpy`; the launcher imports lazily; the guard rewrites its
  observation only when it changed; `where --engine-dir` prints the path without verifying; and a
  fill refreshes the entry's git index after making its files read-only. The guard drops to about
  75 ms and an MCP call outside a board project to under 10 ms.
- **Served bodies run engine helpers through `motora`, never `python3 <engine file>`.** The old form
  skipped the launcher's choice of interpreter, so `/motora:correct` and `/motora:studio-setup`
  crashed where `python3` is older than 3.11, and `/motora:message-draft` lost its linter outside a
  project. They now call `motora check-comments`, `motora lint-message` and `motora setup --suggest`
  / `--list-roles`; `lint-message` runs outside a project on the recommended release, like `prompt`.
  `setup` targets the project the launcher found, so a session in a subdirectory configures the root.
- **`/motora:board` reads the session id from `$CLAUDE_CODE_SESSION_ID`.** `${CLAUDE_SESSION_ID}` is
  filled in only inside a command file, before the `!` line serves the body, so the first board
  step got an empty id. Checked live; a test refuses placeholders only command files receive.
- **The daily verification-skill job passes `--plugin-dir`.** `--setting-sources project` loads no
  user-scope plugin, so the documented job had no `/motora:maintain-verification-skill` (checked live).
- **`motora findings apply` refuses an index `select` would not list, or one given twice**, and
  writes nothing then.
- **Migration holds on what really reaches the legacy copy, and says how to get unstuck.** A user's
  command holds cleanup only when it names an installed file whole (a mention of `docs/api-spec.md`
  used to stop the migration for good), and a link under the command roots holds it when it reaches
  a file cleanup would delete, or when a link inside a linked directory there does. A `CLAUDE.md` that links to `AGENTS.md` no longer ends a finished run
  `post-check-failed`. Migrate also rewrites the shorter `AGENTS.md` line `rc-2026-11-30` wrote. While
  a migration is unfinished and migrate would refuse, the session line names the refusal and its fix.
- **`motora init` never writes through a linked `AGENTS.md`;** it prints the line to add by hand.
- **`/motora:forge` names why a target without a tag pin is refused** (no pin, a legacy install, a
  malformed pin, each with its fix), and a linked worktree of Studio's own checkout keeps its
  `studio/` layout and runs its own `studio/run_phase.py`.
- **A checkout from before the pin keeps the guard.** After migrate retired the old guard, a branch,
  bisect or sibling worktree from before the pin brought back a legacy pin or none, and every git
  and gh command passed unguarded. The guard now runs the engine named in the checkout's (or the
  main worktree's) `studio-guard-observed`, found with shell builtins; when that engine cannot
  start, the command passes rather than locking `git checkout` out.
- **The guard's fetch has a limit, and Stop and PostToolUse never fetch.** A guard fetching a tag it
  had not cached could be killed at its 10-second budget, blocking the command with no remedy and
  leaving a partial fill behind. It now gives the fetch 6 seconds, then blocks with `not_cached` and
  says any `motora` command fetches it; Stop and PostToolUse exit 0. A first cut that never fetched
  in the guard broke the live proof that hooks follow a worktree entered mid-session, so the guard
  still fetches. A fill clears the `.tmp-*` directories of dead fills.
- **Hooks exit 0 again when the plugin's launcher file is gone** (the guard still fails closed), and a
  launcher on an older `python3` runs every `python3.N` with N of 11 or more, newest first, and takes
  the first that works.
- **A linked worktree without its own `.studio/` control files reads the main worktree's**, so
  `guard.toml`, the finish-check message and the off switches keep applying when `.studio/*` is
  ignored. An engine cache entry is never a project.

**Rejected in the debate:** probing uv inside the sandbox; copying only the comment checker into the
worktree; accepting a transcript mention as proof; asking the plan preview for the attempt path;
deleting files that match any historical release (`legacy_blobs.json`, a full-history hash walk);
matching handlers by marker substrings; writing the pin last; reporting success with an ignored pin;
inferring a customized command's dependencies from its text; a payload filter in the launcher; an
observation written by the public dispatcher; `STUDIO_ENGINE`, `fetched_at`, a `direct` source
mode, a separate `engine.json`, a separate `session-brief` command, automatic
`enabledPlugins` and `extraKnownMarketplaces` writes, and a line-count target for the launcher.

## Non-Goals / Cut Scope

- The Codex plugin, uv, and Studio hooks inside `/forge` roles.
- `studio use`, tag listing, re-fetching a moved tag, and running tags that predate `engine_api`.
- An update nudge, staleness checks and auto-pull. Updating is editing `.studio/VERSION`.
- Further edits to the principles block in each repository's `CLAUDE.md`. The block stays as
  repository text.
- Writing `enabledPlugins` or `extraKnownMarketplaces` into anyone's settings.
- Installing or updating consumers from a checkout between unit 3 and unit 7.
- Deleting the unmanifested `finish_check.py` and `command_guard.py` copies. Migration reports them.
- Cleaning old cache entries. Deleting one by hand is safe.
- Removed with the installer: `install.py` (`init --target`, `check-install`, `update`, staleness,
  auto-pull, manifest building, `CLAUDE.md` injection, `install-guard`), `_installed_repo_root`,
  `impl_loop`'s second resolver, the `tomli` fallback, Python 3.10, `workflows/implementation-loop.js`,
  `workflows/finding-verifier.js`, `generate_forge.py` and the `studio-update` body.

## Risks & Open Questions

- **U1 can fail.** Then nothing after unit 1 is built. The fallback to evaluate is a read allowlist
  for the cache root in `forge_claude.mjs`.
- **The guard depends on Claude Code's `if` matcher when the launcher is unavailable.** If a later
  Claude Code version ignores the matcher, a broken launcher blocks every Bash command in Studio
  projects. That is loud and closed, not silent. Re-run the `u3` checks on each Claude Code upgrade.
- **Roles get the guard from the host, not the project.** Today's guard sits in `settings.local.json`,
  which roles load. After migration that handler is gone, so the host writes the guard into each
  Claude role's own `--settings`. If the host's entry and a not-yet-retired legacy handler both
  run in a role, the role is judged twice by the same policy, which is harmless. Codex roles have
  no Claude hooks today and gain none.
- **The observation proves an honest mistake did not happen. It is not a security boundary.** Anyone
  can write the file by hand.
- **A nearer project wins.** A legacy pin, a pin with no policy, or a source checkout written in a
  subdirectory of a pinned project changes the guard's answer below it, as it does for the launcher.
  The guard stops mistakes, not an agent that writes its own project files.
- **A source checkout is judged by text, not by parsing its manifest.** The registered command
  searches the manifest for the text `"engine_api"`, because it runs before any plugin file and
  where `python3` may be missing, and the launcher makes the same test. When the launcher parsed the
  manifest instead, a manifest git had left conflicted mid-rebase was a source checkout to the
  command and nothing to the launcher, which then found no engine, and the guard passed and wrote
  an observation. A manifest that spells the key with an escape is a source checkout to neither. No
  Studio release ships one.
  The text test is the narrower rule the owner chose on 2026-12-10, after an advocate/contrarian
  pass rejected two designs that closed the gap with more machinery; the finalize pass made the
  launcher use it too.
- **With the launcher missing, the wrapper reads only a pin's first byte.** A file that starts with
  `{` passes there as a legacy pin even when the launcher would have refused it as unreadable.
- **The observation holds the pin's first line as the shell read it.** A pin the launcher accepts
  with a carriage return or another line-break character after the tag is guarded, but its
  observation may not match, and `migrate` then keeps waiting.
- **Claude Code loads a user-scope plugin in a clone only after that clone is trusted.** Until then
  the clone stays `pending`, with both its commands and its old guard.
- **Tags must never move.** A re-pointed tag gives machines that cache it at different times
  different code. `where` reports the commit, and the marker records it. Nothing enforces the rule.
- **Checkouts between unit 3 and unit 7 cannot install consumers.** Their bodies call `motora`, which
  a legacy install does not provide. Legacy consumers stay on the last installer release until they
  migrate.
- **A pending clone runs two engines.** Its customized bare commands use `.studio/source`, while
  `/motora:*` uses the pin. The SessionStart line keeps the unfinished migration visible.
- **`migrate.py` carries the last installer release's handler templates.** A handler written by an
  older installer that differs from those templates is kept and listed in `settings_unrecognized`.
  While its command names `.studio/source`, cleanup waits until the owner edits or removes it, so the
  files it runs are not deleted under it.
- **No owner decision is open.**

## Verification
Added at the sprint review on 2026-12-12, when every unit had merged.

- **Pass criterion.** Two repositories that used the old installer have merged their pinned-release PR and run `motora migrate` to `status: migrated`. In each one, a `/motora:spec` run and a `/motora:forge` run complete from the pinned engine. Neither repository has `.studio/source`, `.studio/MANIFEST.json` or an old hook left, and its guard blocks a destructive `git` command.
- **Where the evidence goes.** `specs/pinned-engine-eval-results.md`.
- **Stop condition.** While that file says `FILL_ME`, this spec stays `approved`; once it is filled in,
  the next `/motora:sprint-review` brings it back.

## Build Plan

Each unit updates `README.md`, `CLAUDE_CODE_USAGE.md`, `API.md`, `ARCHITECTURE.md` and the bridge
template for the behavior it ships. `install.py` and its imports keep working until unit 7.

**Host checkpoints.** A live proof needs a real Claude Code session, real network for the control
probe, and for units 3 and 4 an installed and trusted plugin. The sandboxed writer has none of these,
and the ordinary gate skips the live test. So when unit 1, unit 3 or unit 4 finishes, the host runs
that unit's live section against the unit's final commit, from outside every sandbox, with the
Claude writer selected explicitly:

```bash
cd studio && STUDIO_LIVE_PROOF=1 python -m pytest tests/test_pinned_engine_live.py -k u1 -q
```

Use `-k u2` after unit 3 and `-k u3` after unit 4. The test writes its sanitized section of
`specs/pinned-engine-live-proofs.json`. The host commits the file with a subject that starts
`live proof:`. The next unit's first criterion grades that record, so the next unit cannot pass
without it. Do not start the next unit until the record is committed. If a section fails, stop and
follow the unknowns table.

**From unit 3 on**, the maintainer installs the plugin from this repository's marketplace at user
scope, so `motora` is on `PATH` here. The `.claude/commands` links in this checkout point at bodies
that now call `motora`.

**Maintainer step before unit 7.** Forge roles cannot edit `.claude/`, so a person does this:

1. Confirm that this checkout's `.git/studio-guard-observed` (the worktree's git directory) reads
   `engine source-checkout` and this worktree's git directory, after any git command in a Claude Code
   session with the plugin installed and trusted.
2. Remove this checkout's `install-guard` handler from `.claude/settings.local.json`.
3. Delete the `.claude/commands` and `.claude/workflows` links into `studio/`, and commit the
   deletion.

### 1. `cached_engine_sandboxed_writer` — A sandboxed /forge writer runs Studio from a read-only engine checkout outside its worktree and picks up that worktree's overrides

What gets built: `project_root()` and its two callers; an absolute `_entrypoint()`; opt-in writer
session persistence; `studio/tests/test_pinned_engine_live.py` with its `u1` section; the record
validator.

**Acceptance criteria:**
- [ ] One `project_root()` resolver backs `run_phase.get_artifact_root` and `impl_loop.project_artifact_root`: a pytest runs `run_phase.py` from a separate read-only checkout with the current directory in a fixture repository pinned by a tag line, in one of its subdirectories and in one of its linked worktrees, and every output lands under that worktree's `.studio/output`; `STUDIO_PROJECT_ROOT` wins over the current directory; Studio's source checkout still resolves to `studio/output` and top-level `specs/`.
- [ ] A pytest runs the checkout's `run_phase.py forge --plan --work-dir <linked worktree>` against the fixture: `gate.test_command` equals the worktree's override and `test_command` is its routed form, and the writer launch built from the checkout has the sandbox enabled with `failIfUnavailable`, network limited to local binding, a checker command naming the checkout's `code_comments.py` by absolute path, and an entry point that is the absolute interpreter plus the checkout's absolute `run_phase.py`.
- [ ] `forge_host.mjs` keeps the writer's session only when `STUDIO_FORGE_PERSIST_WRITER=1`, and a Node test asserts that without it the writer launch still carries `--no-session-persistence`.
- [ ] `test_pinned_engine_live.py` is skipped unless `STUDIO_LIVE_PROOF=1`; when enabled, its `u1` section builds a local bare remote with an annotated tag, checks out `refs/tags/<tag>^{commit}` read-only outside the worktree, runs the outbound probe outside the sandbox, runs a real `/forge --writer-runtime claude` on a one-file fixture unit whose worktree override prints a sentinel, derives every `u1` check from the writer's persisted tool calls, the host's attempt record and before-and-after sha256 sums of the checkout, and writes the sanitized `u1` section.
- [ ] A pytest validates `specs/pinned-engine-live-proofs.json` whenever the file exists (schema 1, 40-hex commits, an ISO date, every listed check present and true, no absolute or home-relative path), and the same validator rejects sample records that have a false check, a missing check or an absolute path.

**Out of scope:** the launcher, the cache, the plugin and hooks. The writer never runs the live
section and never writes the record; the host does both at the checkpoint after this unit.

### 2. `launcher_and_pin` — Two repositories on one machine run different pinned releases, offline once cached

What gets built: the launcher, the cache fill and fast path, `where`, `init` with
`pin_eligibility`, `pin_mismatch` and the `--work-dir` binding in `forge.py`, Python 3.11 with
`tomllib` only, and CI on 3.11.

**Acceptance criteria:**
- [ ] Entry: `specs/pinned-engine-live-proofs.json` has a `u1` section that passes the validator, its `candidate_commit` is an ancestor of `HEAD`, `git diff --quiet <candidate_commit> <this unit's base commit> -- studio` succeeds, and this unit's diff does not touch the file.
- [ ] Against a local bare `STUDIO_REMOTE`, an annotated tag and a lightweight tag each resolve to their `^{commit}` and run side by side from two fixture repositories; `where` reports each one's own `tag`, `commit` and every documented field; the marker holds exactly `tag`, `commit`, `remote` and `engine_api`; and `python3 <checkout>/studio/plugin/claude/bin/motora where` succeeds in a pinned fixture with only system directories on `PATH` and no plugin.
- [ ] With the fixture remote reachable, a tag it lacks exits 72 `tag_not_found`; after the remote is deleted, a cached tag runs with no git process started and an uncached tag exits 72 `fetch_failed`; two concurrent fills of one tag both succeed and leave one entry; an abandoned `.tmp-*` directory does not affect the next fill; and a modified cached file makes `where` exit 4 with `verified:false`.
- [ ] Tests trigger exits 70, 71, 73 (through a fake `STUDIO_PYTHON`), 74 and 75, each with one `motora: <reason>: <fix>` stderr line and empty stdout; under a pin an inherited `STUDIO_ROOT` does not change `engine_dir`; `init` from a nested directory writes the pin at the git top level, and refuses with exit 2 and zero writes when already pinned, outside git, in the source checkout, or when git would ignore the pin.
- [ ] `forge --work-dir` at a worktree pinned to another tag exits 2 with `pin_mismatch` and launches nothing; with two worktrees pinned to the same tag and different `.studio/implementation_loop.toml` and persona overrides, a forge run from A targeting B with a stub role runtime gives the host and the role `STUDIO_PROJECT_ROOT` equal to B, a `run_phase.py` command run by the role reads B's gate and persona overrides and writes only under B, and A's tree is byte-identical afterwards; the source checkout reports `source:"source-checkout"` and creates no cache entry.
- [ ] Config loading and the standalone readers import `tomllib` only, and a test runs them with `tomli` imports blocked; `studio/pyproject.toml` requires Python 3.11 or newer; CI runs on Python 3.11 with no `tomli` install and runs the Node tests from `studio/workflows/tests/`.

**Out of scope:** served bodies, the plugin, hooks and migration.

### 3. `served_prompts_and_plugin` — A clone with the plugin runs every /motora:* command from its own pin, including first setup and the finding verifier

What gets built: `prompt`; the plugin's command files, `plugin.json` and the root
`marketplace.json`; served bodies rewritten to the `motora` convention; the `AGENTS.md` line text and
the bridge template; first-setup discovery; `findings select` and `findings apply` with a new
`studio/commands/finding-verifier.md` body; the `u2` live section.

**Acceptance criteria:**
- [ ] `motora prompt <name>` prints the engine body without frontmatter or `$ARGUMENTS`, exits 3 listing this tag's served names for an unknown name and for `studio-update`, and exits 64 on bad usage; running each plugin file's prompt call (its `!` line, or under the fallback form the `motora prompt <name>` it names) with `CLAUDE_PLUGIN_ROOT` set, in two fixtures pinned to different tags, prints each tag's own body.
- [ ] The plugin has exactly one command file per served body, and the served set is every `studio/commands/*.md` except `studio-update`; each file equals the template for the `command_form` in the `u2` record (the bang-line form while no record exists), with frontmatter equal to the engine body's (including `disable-model-invocation` on `correct`) except that `allowed-tools` gains the prompt call; `plugin.json` and the root `marketplace.json` parse and the marketplace points at `./studio/plugin/claude`; `studio-update.md` stays in `studio/commands/`, every name in `install.py`'s command list resolves to an existing body, and `test_install.py` passes with only its assertions on legacy body wording removed.
- [ ] Every served body, and the instructions the engine generates in a pinned fixture with no `.studio/source`, contain no `.studio/source` and no relative-path call to `run_phase.py`; every `motora <sub>` they name is an existing subcommand; node helpers are reached through `motora where --engine-dir`; the check covers `studio/commands`, pack docs, `offload.py` and `run_phase.py` strings, and skips `install.py`.
- [ ] The generated `AGENTS.md` line and the bridge template both carry the `motora` convention text exactly as this spec gives it; in a pinned fixture with only system directories on `PATH` and no plugin, a test follows that convention: it runs the launcher file with `python3` to print `prompt forge`, takes the preview command from the printed body, runs it through the launcher the same way, and gets exit 0 with the plan JSON.
- [ ] A pytest runs the discovery commands written in the served `studio-setup` body, in order, in three fixtures: a fresh git repository with `--defaults` ends pinned with setup applied; `--status` in an uninitialized repository reports that Studio is not set up and writes nothing; and a fresh clone of a committed pin reports its status without running `init`; in the source checkout, discovery reaches `setup` without `init`.
- [ ] On a fixture `findings.json`, `motora findings select` prints only the Medium-confidence findings as `[{index, quote}]`, `apply` writes adjusted confidences back and prints `{"schema":1,"updated":N}`, and both exit 2 without `findings.json`; the `finding-verifier` body directs one fresh subagent per finding, given only its quote and the demote rules; `finalize` prints `/motora:finding-verifier`; and the live test gains a `u2` section, skipped unless `STUDIO_LIVE_PROOF=1`, that derives each `u2` check from a real Claude Code session with the plugin installed.

**Out of scope:** hooks; migration; deleting `studio-update.md` or any `.claude/` link.

### 4. `hooks_through_engine` — Registered plugin hooks act on the selected project, and the guard fails closed and leaves an observation only through its registration

What gets built: `hook.py`; `hooks.json` and `guard.sh`; `finish_check.py`, `command_guard.py` and
`check-updates` reading `STUDIO_PROJECT_ROOT`; `STUDIO_FORGE_ROLE` in the role launchers; the `u3`
live section.

**Acceptance criteria:**
- [ ] Entry: `specs/pinned-engine-live-proofs.json` has a `u2` section that passes the validator, its `candidate_commit` is an ancestor of `HEAD`, `git diff --quiet <candidate_commit> <this unit's base commit> -- studio` succeeds, and this unit's diff does not touch the file.
- [ ] Through the launcher, with the engine in a shared cache: repository A's `.studio/finish-check.txt` message is used and repository B's `.studio/finish-check.off` silences Stop; SessionStart keeps the unfinished-work, spec-check and pack context, never prints an update nudge, and adds the `motora migrate` line when an old Studio handler remains; board capture runs only when `P/.studio/board.json` exists; and in a non-project and in a legacy fixture every event exits 0 with empty output.
- [ ] With the engine in a separate cache clone, a `pr_base` policy in `P/.studio/guard.toml` denies `gh pr create --base other` invoked from a linked worktree and from a subdirectory, and for every payload in the guard's test fixtures the launcher's stdout and exit status equal those of `command_guard.py` run directly on the same bytes.
- [ ] The registered guard command exits 2 with its message, in a pinned project and in the source checkout, when the launcher is missing, when `python3` is absent from `PATH`, and when the engine fails, and in a pinned project whose pin is not one tag; it exits 0 outside a Studio project, in a legacy fixture, and whenever `STUDIO_FORGE_ROLE` is set; the `/forge` host sets `STUDIO_FORGE_ROLE=1` in every role's environment and not in its own or the gate's, and the launcher's `hook` exits 0 with no output when it is set; and each Claude role's `--settings` written by the host carries a PreToolUse guard entry that, with `STUDIO_FORGE_ROLE=1` set, still denies a fixture `pr_base` violation and, while a `/forge` loop record is live, a `git switch` in that loop's worktree (the forge branch lock).
- [ ] After a guard verdict through the registered command, the worktree's `studio-guard-observed` holds exactly `engine <tag>` (or `engine source-checkout`) and `git-dir <absolute git dir>`; no file appears after an "unavailable" exit, in a legacy fixture, or from a direct `motora hook pre-tool-use` call.
- [ ] With `CLAUDE_PROJECT_DIR` set to checkout A and every registered command run from a subdirectory of linked worktree B, where A and B pin different tags and carry different `finish-check.txt` and `guard.toml`: every event runs B's pinned engine, Stop prints B's message, the guard applies B's policy, and the observation is written only in B's git directory, naming B's tag.
- [ ] The live test gains a `u3` section, skipped unless `STUDIO_LIVE_PROOF=1`, that installs the plugin from this repository's marketplace into a trusted fixture clone and derives each `u3` check from real Claude Code sessions: one with the launcher made unavailable, one with a healthy policy, one with the plugin disabled, one that starts in the clone and enters a linked worktree pinned to another tag before running a git command, and one real `/forge` writer with the plugin installed at user scope.

**Out of scope:** retiring any old handler; migration.

### 5. `migrate_dry_run` — An owner sees exactly what migrating a legacy clone would delete, keep and wait for, with nothing written

What gets built: `studio/migrate.py` with the preflight, the classification, the observation match,
settings matching and the output contract; `--dry-run`.

**Acceptance criteria:**
- [ ] Entry: `specs/pinned-engine-live-proofs.json` has a `u3` section that passes the validator, its `candidate_commit` is an ancestor of `HEAD`, `git diff --quiet <candidate_commit> <this unit's base commit> -- studio` succeeds, and this unit's diff does not touch the file.
- [ ] Each preflight condition (an unparseable `settings.local.json`, an invalid manifest, a manifest key that is absolute, empty, holds a backslash or has an empty, `.` or `..` component, a symlinked deletion root or a symlinked directory between a root and an entry, a pin git would ignore, a `--to` that differs from a tag pin, and an engine self-check failure) gives `status:"refused"` with its `refused_because` value, exit 2 and a byte-identical project tree; an unresolvable `--to` gives launcher exit 72 or 75 with no JSON and an identical tree.
- [ ] On a legacy fixture, `--dry-run` lists under `deleted` only in-root regular files whose bytes equal their own manifest entry; a file restored to an older shipped version under `kept_modified`; unknown files, including unmanifested `finish_check.py` and `command_guard.py`, under `kept_unknown`; a valid key outside the three roots and a symlinked file under `kept_unsafe`; template-matching handlers under `settings_removed`; and a handler that carries a Studio marker but matches no template under `settings_unrecognized`.
- [ ] `waiting_for` lists `plugin_guard_observation` unless the observation's `engine` equals the target tag and its `git-dir` equals this worktree's git directory (a missing file, an older tag and another worktree's git directory each leave it listed), and lists `customized_entry_point:<path>` for each manifest-listed command or workflow that is modified or no longer a regular file, and each unknown file there that names `.studio/source`, `run_phase.py`, or the path or file name of a manifest-owned command or workflow.
- [ ] `--dry-run` writes nothing in any state, including an already-pinned clone and a clone mid-migration; its output has every field of the output contract with the documented types and values; it exits 0 with `planned`, and 2 with `refused`.

**Out of scope:** every write.

### 6. `migrate_legacy_install` — An existing clone switches to its pin without losing data, customizations or guard coverage, and recovers from any interruption

What gets built: steps A through Q of `motora migrate`; setup's shipped inputs from `E` under a pin.

**Acceptance criteria:**
- [ ] The pin is written first and non-guard handlers are removed next; old guard handlers are removed only when the observation matches the target tag and this worktree's git directory; fault injection after every step leaves at least one guard registered, and a re-run from each interrupted state reaches the same final tree.
- [ ] Only files classified `deletable` inside the three roots are removed, each hashed again and its ancestors checked with `lstat` immediately before unlinking; a file outside the roots whose bytes match its manifest entry survives; and the real run's `deleted`, `kept_*` and `settings_*` lists equal those of the dry run before it.
- [ ] A customized command that calls an unchanged legacy workflow, and separately an unknown user command whose only Studio reference is `node .claude/workflows/implementation-loop.js`, each leave every legacy command, workflow and `.studio/source` file in place with `status:"pending"`, and the workflow called still exists; after the unknown command is deleted and the customized one is deleted or restored to its shipped bytes, a re-run completes cleanup, and it rewrites the `AGENTS.md` line only when that line equals the last installer release's generated text.
- [ ] A user handler containing `check-updates`, placed in the same group as a Studio handler, survives with its position, and the settings file's unrelated keys are unchanged.
- [ ] Specs, threads, outputs, TOML overrides, roles, `update.toml` and `CLAUDE.md` are byte-identical after migration, and a forced change to a preserved file during the run yields exit 1 with `post-check-failed`.
- [ ] A fresh clone of the committed migration resolves its pin with `motora where`; an older clone with untracked remnants and old handlers re-runs idempotently from its surviving manifest; and in a pending fixture whose `.studio/source` and cache entry carry distinguishable role packs, `motora setup` saves roles resolved from the cache entry's pack.

**Out of scope:** this repository's own `.claude/` links and handler, which the maintainer step
handles.

### 7. `retire_installer` — Studio runs from source and from pins with no installer in the tree

What gets built: deletion of the installer and its leftovers; `studio_owned_claude_paths` in its own
module; documentation tests.

**Acceptance criteria:**
- [ ] No tracked file imports `install`; `install.py`, `generate_forge.py`, `workflows/implementation-loop.js`, `workflows/finding-verifier.js` and the `studio-update` body are gone; and `studio_owned_claude_paths` lives in its own module, used by `forge.py` and `setup.py`, with its command-name list derived from `studio/commands/`.
- [ ] `run_phase.py --help` lists no `update`, `check-install` or `install-guard`, and `init` has no `--target`; `forge --plan` and `setup` run in the source checkout and in a pinned fixture.
- [ ] Artifact and output roots equal their pre-change values for the source checkout (`studio/output`, top-level `specs/`) and for a pinned fixture, with `_installed_repo_root` and `impl_loop`'s separate resolver removed, and `setup` reads shipped inputs only from the running engine.
- [ ] A doc test fails if `README.md`, `CLAUDE_CODE_USAGE.md`, `ARCHITECTURE.md`, `API.md`, the bridge template, this repository's `CLAUDE.md` or its `AGENTS.md` mentions `.studio/source`, `/studio-update` or a bare Studio command name outside its migration section, and the bridge template states the `motora` convention.
- [ ] The tree has no `.claude/commands` or `.claude/workflows` link into `studio/`; no Node test reads a deleted file, because tests of deleted code go with it and the rest load from the modules that now hold the code; `cd studio && python -m pytest tests/ -q` passes on Python 3.11; and the Node tests pass from `studio/workflows/tests/`.

**Out of scope:** consuming repositories, which migrate on their own schedule with `motora migrate`.
