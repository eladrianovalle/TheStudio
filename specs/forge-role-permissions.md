---
feature: Headless /forge roles can do the work a unit requires
slug: forge-role-permissions
ticket: https://github.com/eladrianovalle/TheStudio/issues/379
# status: draft → approved (a human approved it) → shipped (built AND verified)
status: approved
studio_run: studio/output/tech/run_tech_20261205_151511
# verification_due: the date the evidence is due (YYYY-MM-DD). Required once this spec is
# `approved`, and only if it carries a `## Verification` section — no section, no deadline.
verification_due: 2027-01-04
# Leave the two below EMPTY until this spec flips to `shipped`, and keep their notes on
# comment lines like these. An inline `# ...` after the colon is read as the VALUE, and
# `shipped_changed` has no vocabulary check to catch it — so a spec could otherwise
# satisfy the gate having edited nothing.
# shipped_impact: one of none | minor | major — how much it changed downstream
# shipped_changed: one line, in plain words, on what this actually changed
shipped_impact:
shipped_changed:
---

# Headless /forge roles can do the work a unit requires — Architecture Spec

## In Plain Language

`/forge` builds a unit of work with two AI roles: a writer that changes the code and an editor that checks it. When those roles run on Claude, nobody is watching, so every action needs permission in advance. Today that permission is a short list of exact shell commands, and anything not on the list is refused. Units get stuck on refusals that have nothing to do with the work. Issue #379 records those cases.

This spec replaces the list with Claude Code's sandbox for both roles. The editor kept its list at first and moved into the sandbox on 2026-12-16, after a controlled measurement found it missed about as many faults there and raised no false alarms (see the amendments under unit 2). Inside the sandbox a role can run any command, but it can only write inside the project, it has no internet, and it can still open local ports so screenshot and observe tools work. The Codex roles already run inside the same boundary.

With the list gone, a refused shell command can only come from the repository's own permission rules or hooks. `/forge` treats those as the repository's choice: it records them as policy refusals and carries on. A repository that wants them to fail the unit sets `refusals = "strict"` in its `/forge` config.

A role that was refused and could not produce a usable reply, or a writer that reports it is stuck, gets one more try. `/forge` sets the role's files aside, confirms the branch is at the last verified commit, and runs the role again with a note saying what was refused. Whenever a run ends without delivering, `/forge` prints the commands to start the unit over once the cause is fixed. Those commands keep the stopped work on its own branch and restart from the unit's original starting commit, so the next editor reviews everything.

The second problem (issue #377) is that Claude Code protects the `.claude/` folder, and no setting lets a headless role edit it. Studio keeps its own slash commands and workflow scripts there, so any unit that has to change them stops. The fix moves the real files to `studio/commands/` and `studio/workflows/` and leaves links in `.claude/` pointing at them, so every existing path keeps working. A repository that uses Studio can opt in to the same layout through `studio-setup`. Until it does, `/forge` stops the unit with a message naming the file and the fix, and it does not retry, because a second try would hit the same wall.

## Architecture at a Glance

```mermaid
flowchart TD
    Op[Operator runs /forge] --> Plan[forge.py builds the plan<br/>studio_owned, refusals, resume_command]
    Own[Shared ownership calculation<br/>install.py] --> Plan
    Own --> Setup[studio-setup conversion]
    Plan --> Host[forge_host.mjs]
    Host -->|Claude role| CA[forge_claude.mjs<br/>--settings sandbox JSON]
    Host -->|Codex role| CX[forge_codex.mjs<br/>workspace-write, no network]
    CA --> CC[Claude Code headless<br/>acceptEdits + sandbox]
    CC -->|permission_denials| CA
    CA -->|reply + refused_commands tool,path| Host
    CX -->|reply| Host
    Host --> Classify[classify: policy, protected,<br/>linked, boundary]
    Classify --> Stop{protected path,<br/>or strict + policy?}
    Stop -->|yes| End
    Stop -->|no| Heal{unusable refused reply,<br/>or validated stuck writer?}
    Heal -->|no| Normal[host gate, commit, editor]
    Heal -->|yes, first try| Retry[cleanup once, check checkpoint,<br/>re-run role with a note]
    Retry --> Host
    Heal -->|yes, already retried| Normal
    Normal --> End[final outcome check<br/>after return or throw]
    End -->|unsuccessful| Resume[print resume recipe, exit 1]
    End -->|successful| Done[exit 0, no recipe]
    Setup --> Src[claude-sources/commands, skills<br/>linked back into .claude/]
    Mig[One-time hand-built migration] --> StudioSrc[studio/commands, studio/workflows<br/>linked back into .claude/]
```

`forge.py` builds the plan, which now carries the `.claude/` paths Studio owns, the repository's refusal mode, and a resume command spelled from the operator's own arguments. The Claude adapter launches Claude Code with a fixed sandbox settings object instead of a command list, and turns each refusal into a `{tool, path}` record. The host gives each record a kind.

Inside each dispatch, two checks run in order. The stop check ends the unit, with no retry, when a refusal or a changed file sits under `.claude/` and is not a link the role can work through, or when strict mode meets a policy refusal. The self-heal check re-runs a role once when it was refused and produced no usable reply, or when the writer validly reported stuck. After the loop returns or throws, one final outcome check decides whether the run was unsuccessful. If it was, the host prints the resume recipe.

Two layout changes sit beside the loop. Studio's own sources move once, by hand. Consumers move theirs through `studio-setup` if they choose to.

## How It Works (Technical)

### Components and their changes

**`studio/forge_claude.mjs`**
- Deleted: the allow-list helpers and the `commands` parameter of `claudeLaunch` and `runClaude`.
- Read-only roles are unchanged.
- Write roles drop `--allowedTools` and add `--settings` with this object, the one the launch probe validates:

```json
{"sandbox":{"enabled":true,"failIfUnavailable":true,"autoAllowBashIfSandboxed":true,"allowUnsandboxedCommands":false,"network":{"allowLocalBinding":true}},"permissions":{"deny":["WebFetch"]}}
```

  Any Bash command runs inside the sandbox, and no command can retry outside it. If the sandbox can't start, Claude exits rather than running Bash unprotected. Servers on 127.0.0.1 work (decision 1). WebFetch is denied as a backstop. No extra writable paths are added (decision 6).
- Unchanged: `--permission-mode acceptEdits`, `--setting-sources project,local` (decision 7), `--strict-mcp-config`, `--disable-slash-commands`, and the role's `--tools` list.
- Refusal record: each `permission_denials` entry becomes `{tool, path}`, written to the execution record before any throw, as today. The key stays `refused_commands` (decision 10).
  - `tool` is the denial's tool name when it is one of the role's tools, otherwise `null`.
  - `path` is the Edit or Write `file_path`, normalized to a **lexical** repository-relative name when that name lies inside the work dir, and `null` otherwise. A link's target is never recorded.
  - Command text, other tool input and file contents are never read into the record or anywhere else in Studio.

**`studio/forge_host.mjs`**
- Deleted: the allow-list builders and the `commands` field of `roleRequest`.
- Added: `classifyRefusals`, `protectedPath`, `protectedStop` and `policyFiles` (see Interfaces); the self-heal path inside `forge.agent`; `unsuccessful(state)`, the predicate the CLI already uses for exit 1, now shared with the final outcome check; and `resumeRecipe(state, unit)`.
- `rolePrompt` gains, for both runtimes: "Do not edit files under .claude/. When one is a link, edit the file it points to and list that path."

**`studio/impl_loop.py`**: `LoopConfig` gains `refusals: str = "allow"`, read from `[loop] refusals`. Any other value than `"allow"` or `"strict"` fails to load with `loop.refusals must be one of ('allow', 'strict')`. `runtime_knobs` returns it, so it reaches the plan like every other knob.

**`studio/install.py`**
- Reads command and workflow sources from `studio/commands/` and `studio/workflows/`. Manifest keys stay `.claude/commands/<n>` and `.claude/workflows/<n>`, because they name where files land in the consumer. Install copies file contents and never creates a link. `run_phase.py`'s shipped-commands check changes the same way.
- New `studio_owned_claude_paths(target) -> set[str]`, the single ownership calculation used by setup and the plan:
  - with `.studio/MANIFEST.json`: the manifest's `.claude/` keys plus `_historical_orphans(target, manifest)`, so a present legacy command the installer already recognizes stays owned;
  - without it: every shipped and retired command path plus every workflow path.
  - Matching is by full path, so a consumer's `.claude/commands/team/forge.md` is not owned.

**`studio/forge.py`**: the plan gains `studio_owned` and `resume_command`. `resume_command` is the existing `forge` entry spelled from this run's arguments: title, `--spec`, `--unit`, `--branch`, `--work-dir`, the resolved runtimes, and any model, `--test` and `--allow-draft` arguments the operator passed. There is no new subcommand.

**`studio/setup.py`, the wizard and `run_phase.py setup`**: new step `claude_sources` (`introduced_at: 6`, `CURRENT_SETUP_VERSION = 6`), answered with `{"claude_sources": {"convert": true|false}}`. `apply_defaults` records `declined`. The wizard lists candidates and excluded paths and asks before converting.

**`studio/generate_forge.py`** writes `studio/workflows/implementation-loop.js`, the real file.

**Unchanged on purpose:** the Codex adapter; read-only debate roles; `replay-editor`, which never retries, so one measurement stays one sample; and every path that reads through the links (CI's workflow tests, `editor_measure.py`, `FORGE_RULES_FILE`, `test_enforced_rules.py`, `editor_results.py`).

### The migration layout (Studio's own repository)

| From | To | Link left in `.claude/` |
|---|---|---|
| `.claude/commands/<n>.md`, every name in `SLASH_COMMANDS` | `studio/commands/<n>.md` | `../../studio/commands/<n>.md` |
| `.claude/workflows/implementation-loop.js`, `finding-verifier.js` | `studio/workflows/` | `../../studio/workflows/<n>.js` |
| `.claude/workflows/tests/` | `studio/workflows/tests/` | one directory link |

`.claude/hooks/README.md` stays. Node resolves an entry file's real path, so the workflow tests' imports of `studio/*.mjs` are rewritten relative to `studio/workflows/tests/`. An untracked script does the `git mv`, the links and the import rewrite. Its commands go in the PR body so a reviewer can re-run them on a clean checkout and compare.

### Consumer conversion (studio-setup)

**Candidates**, computed on every run: regular files under `.claude/commands/` (recursively), and real directories directly under `.claude/skills/`.

**Excluded, and listed back to the user:** `studio_owned_claude_paths`, anything already a link, and everything else under `.claude/`.

**Destinations** (decision 12): `claude-sources/commands/<rel>` and `claude-sources/skills/<name>/`. Skills are linked as directories (decision 13).

**Preflight.** Nothing moves when a destination exists (a dangling link counts), a destination or an existing ancestor resolves outside the repository, the platform is Windows, or the target is not the repository root.

**Per pair:**
1. Create the relative link at a temporary sibling, `.<name>.studio-link`.
2. Move the source to its destination.
3. Rename the temporary link over the old path.

If step 2 fails, remove the temporary link. If step 3 fails, move the source back, then remove the temporary link.

**Re-entry.** Before scanning, setup looks for leftover `.<name>.studio-link` files:
- A leftover whose link text points at its expected destination, where that destination exists and the old path is empty, is an interrupted pair. Setup finishes step 3.
- A leftover whose old path still holds the source and whose destination is absent is an abandoned step 1. Setup removes the temporary link.
- Anything else is ambiguous. Setup changes nothing for that pair, names its paths, and keeps the step pending.

On any error the step stays pending in `SETUP.json`, and the error names the pairs done and the pair that failed. Setup does not touch git.

### Data flow of a refusal and the retry

1. Before dispatch, the host captures `record.policy_files = policyFiles(cwd)`.
2. A Claude role's action is refused. The adapter writes `refused_commands` before any throw.
3. The host classifies the refusals on both paths: after the adapter returns, and around the adapter call when it throws.
4. **Stop check, no retry.** `protectedStop` runs first. When `unit.refusals === "strict"`, any `policy` entry then throws `policy-refusal: the <stage> was refused <n> action(s) by this repository's own rules; candidate rule files: <policy_files, or "none found">. refusals = "strict" in <config path> makes that fail the unit`. A stop marks the stage as not retryable.
5. **Cleanup, in one place.** The existing validation catch is the only place a failed dispatch's files are cleaned: the writer's files are stashed, the editor's are recovered. On the adapter-throw path there is no manifest, so there is no cleanup, and a retry needs `status()` to be empty. Otherwise the error gains "the role left files the host cannot verify; nothing was retried", and the files stay.
6. **Self-heal check.** The stage has not retried yet, `replay` is not set, no stop fired, and cleanup did not throw. A retry is due in exactly two cases:
   - (a) the role produced no accepted reply (the adapter threw, or validation rejected the reply) and `refused_commands` is non-empty;
   - (b) the writer's reply passed identity, change-manifest and model checks, and `handoff.stuck` is set. The writer's files are stashed before the static checks, the comment check and any commit, so no `writer(stuck)` commit is made on the first try.

   A schema-valid editor review stands, including a negative grade, and does not use the retry (decision 19). A failure with no refusal is not retried.
7. **Checkpoint.** Before dispatching again, the host confirms `ensureLocation()`, an empty `status()`, and `checkpoint === state.last_verified_sha`. If any fails, there is no retry.
8. **Second try.** The finished first record moves to `state.roles[stage].first_try`, a fresh execution record is started, `policy_files` is captured again, and the role is dispatched with its normal prompt plus `retryNote`. The second try goes through the normal path. A second stuck writer gets today's `writer(stuck)` commit and the loop ends flagged. There is never a third dispatch.
9. **Final outcome check.** After `runLoop` returns or the outer catch runs, and before the final record save, the host evaluates `unsuccessful(state)`: an `error`, not delivered, flagged, or gate config changed. When it is true, outside `replay-editor`, the host sets `state.resume = resumeRecipe(state, unit)`, saves it, and prints it to stderr. A successful run, including one that used its retry, prints nothing.

### Interfaces and contracts

**Refusal kinds** (`classifyRefusals`). Each entry gains `kind`:

| Entry | Kind | Default `allow` | `strict` |
|---|---|---|---|
| Edit/Write on a lexical `.claude/` path that the classification table stops on | `protected` | stop, no retry | stop, no retry |
| Edit/Write on a lexical `.claude/` path that rule 2 treats as linked | `linked` | recorded | recorded |
| Edit/Write with `path: null`, or a lexical path outside `.claude/` whose target resolves outside the repository; `WebFetch`, `WebSearch`; `tool: null` | `boundary` | recorded; may trigger the retry | same |
| Everything else, including every `Bash` entry | `policy` | recorded; may trigger the retry | stop, no retry |

Under the sandbox, a Bash refusal can only come from a project, local or managed rule, or from a hook (decision 17). User settings are not loaded.

**`policy_files`** are candidates, not causes. `policyFiles(cwd)` returns the work dir's `.claude/settings.json` and `.claude/settings.local.json` when they hold a non-empty `permissions.deny` or `permissions.ask`, or a `hooks.PreToolUse` entry. It is captured before each dispatch. Nothing matches a refusal to a rule (decision 18).

> **DECISION [P1]:** If probe step 7 shows a denial entry carries a field naming the rule or hook, does unit 5 record it?
> **Unblocks:** Whether replay grading needs a maintainer to attribute each policy refusal, and whether the retry note can name the cause rather than candidates.
> **Options:** (a) Record it per entry as `source`, only when the probe establishes what the field means, and let the replay credit a refusal from it. (b) Ignore it; maintainers attribute refusals by hand.
> **Assumption:** (a). It costs one field and removes hand work from the replay. If the probe finds no such field, nothing is built.

**Classification under `.claude/`** (`protectedPath`). The input is a lexical repository-relative path. Target resolution is used only for rule 2; for a new file it resolves the nearest existing ancestor.

| # | Condition | Kind | Stops? | Remedy in message |
|---|---|---|---|---|
| 1 | Lexically `.claude/settings.json`, `.claude/settings.local.json`, or under `.claude/hooks/`, whatever its link shape | settings | yes | "/forge roles may not change settings or hooks; make this change yourself" |
| 2 | Refusal whose target, leaf and ancestors resolved, is inside the repository and outside `.claude/` | linked | no | none |
| 2m | Change-manifest path with the same property | link listed | yes | "edit and list the file it points to: `<target>`" |
| 3 | Lexical path in `unit.studio_owned` | installed | yes | "this file is installed by Studio; fix it in Studio, then run studio-update" |
| 4 | Lexically under `.claude/commands/` or `.claude/skills/` | own source | yes | "run /studio-setup and accept moving your commands and skills out of .claude/, then run /forge again" |
| 5 | Anything else under `.claude/` | other | yes | "/forge roles cannot edit files under .claude/; make this change yourself" |

Rule 2 runs before rule 3 because in Studio's own repository `.claude/commands/forge.md` is both a shipped name and a link. `protectedStop` considers Edit and Write refusals with a lexical path under `.claude/`, plus every change-manifest path under `.claude/`, for both runtimes (decision 11).

**Message shape.** `protected-path: the <stage> <was refused an edit to|changed> <lexical path>. <remedy>`, one clause per path. The success path appends the stash reference only when something was stashed. The adapter-throw path appends the adapter's cause.

**Retry note** (`retryNote`), appended to the second try's prompt. It is built from the host's own fields, never from a denial's tool input. The one piece of role output it carries is the writer's saved `handoff.stuck`, passed back unfiltered:
- "Your previous attempt at this stage did not finish."
- Writer only, when it reported stuck: "It reported stuck: <handoff.stuck>". This is the writer's own text, already saved in its handoff; Studio does not read or filter it, so the no-command-text guarantee covers denial payloads, not what the writer chose to write.
- For each refusal: `<tool, or "an action">` `<lexical path when recorded>` `— <kind>`. A policy refusal adds "this repository's settings can refuse actions: <policy_files>", or "the rule is outside the repository's settings files" when the list is empty. A boundary refusal adds "outside the work directory or the network, which /forge roles cannot reach".
- "Your files from that attempt are stashed as "<message>"; the tree is back at <checkpoint>." Writer only, and only when something was stashed.
- Writer: "Do not repeat a refused action. Find another way, or set stuck and name what a person has to change."
- Editor: "Do not repeat a refused action. If it keeps you from grading a criterion, grade that criterion unverifiable and name what was refused."

No safe operation label exists for a Bash denial without reading its command, so Bash entries carry the tool name only (decision 20).

**Resume recipe** (`resumeRecipe`). It is printed after `/forge stopped. Fix the cause above, then start the unit again:`. Every path is shell-quoted. `<tip>` is the branch head at the stop and `<base>` is `state.base_sha`, this run's original base.

```
<unit.check_command>
if git -C '<work_dir>' branch '<branch>-stopped-<attempt8>' <tip> && [ "$(git -C '<work_dir>' symbolic-ref --short HEAD)" = '<branch>' ] && [ "$(git -C '<work_dir>' rev-parse HEAD)" = '<tip>' ] && git -C '<work_dir>' reset --keep <base>; then <unit.resume_command>; else echo 'not resumed: <branch> was not preserved and reset (it moved since the stop, or the reset was refused); compare it with <branch>-stopped-<attempt8> by hand'; fi
```

- The check command comes first and stands alone. A writer stop can make it exit 1 while still recording the check, which lets the relaunch proceed. Joining it to the rest with `&&` would strand that case.
- The preserve, guard, reset and relaunch line is printed only when `<tip> !== <base>`; otherwise the recipe's second line is `<unit.resume_command>` alone. The preserved branch keeps every host-made commit, and the recipe lists them by SHA and label, so a `writer(stuck)` commit can be cherry-picked back deliberately.
- The reset runs only while the branch and HEAD are exactly as the host left them. `--keep` refuses to discard uncommitted changes.
- The relaunch runs only after the preserved branch was created and the reset succeeded. If either fails, or the guard does, the line prints "not resumed" and dispatches nothing, so a later tip never becomes the resumed run's base.
- When the role left files the host could not verify, the recipe opens with "Commit or stash the files the role left before resuming", naming them.
- The resumed run starts at `<base>`, so its editor reviews the whole unit (decision 21).

**Config contract.** `[loop] refusals` in `implementation_loop.toml`. It defaults to `"allow"`; `"strict"` fails the unit on any policy refusal.

### Data model

- `attempt-<uuid>.json` gains:
  - `refused_commands` entries `{tool: string|null, path: string|null, kind: "policy"|"protected"|"linked"|"boundary"}`;
  - `roles.<stage>.policy_files: string[]`, captured before dispatch;
  - `roles.<stage>.first_try`: the first try's finished execution record, only after a retry;
  - `stuck_sha`, when a `writer(stuck)` commit was made;
  - `resume: string[]`, only on an unsuccessful run.
- `error` may begin with `protected-path:` or `policy-refusal:`.
- The plan gains `studio_owned`, `refusals` and `resume_command`.
- `SETUP.json` gains the `claude_sources` step.
- No new files or stores.

### Failure modes

| What happens | What the host does | Retry? | Resume printed? |
|---|---|---|---|
| Sandbox can't start | role fails, generic Claude error | no | yes |
| Policy refusal, role still completes | recorded; unit goes on | no | only if the run is otherwise unsuccessful |
| Policy refusal under `strict` | `policy-refusal:` stop | no | yes |
| Refusal, no accepted reply | cleanup once; second try with note | once | if the run ends unsuccessful |
| Writer validly stuck | files stashed, no commit; second try | once | yes when stuck again (flagged) |
| Editor returns a valid negative review after a refusal | review stands | no | yes (not delivered) |
| Protected path refused or listed | `protected-path:` stop | no | yes |
| Failed role left unverifiable files | files stay; error names them | no | yes, opening with the commit-or-stash line |
| Cleanup or checkpoint check fails | existing combined error | no | yes |
| Failure with no refusal | unchanged | no | yes |
| `replay-editor` | unchanged | never | no |
| Tool cache under `~` blocked (decision 6) | a command error, not a refusal; the writer usually reports stuck | once, as stuck | if stuck again |
| Operator moved the branch after the stop, or the reset is refused | guarded line prints "not resumed" and relaunches nothing | — | — |

### Dependencies

- Claude Code's sandbox: Seatbelt on macOS, bubblewrap plus socat on Linux. Probed on Claude Code 2.1.337 for decisions 6, 7 and 13.
- `--settings` taking precedence over project settings (decision 7).
- The `permission_denials` entry shape: `tool_name` and `tool_input.file_path`.
- Claude Code following links for command and directory-skill discovery (decision 13; unit 1's maintainer check covers commands).
- Git storing symlinks (`core.symlinks=true`); `git stash`, `git branch` and `git reset --keep`.

## Key Decisions

All are the owner's rulings in `decisions.md`; 10 and 13 are assumptions the owner did not overrule.

1. **Network: local ports only** (decision 1). This matches Codex. A headless role with internet access and a broad shell is a larger trust grant than the problem needs.
2. **Move and link, not a host write path** (decisions 2, 5). A host that applies validated edits to `.claude/` adds a privileged write channel and a second edit protocol. Links need no sync step.
3. **Consumers opt in through studio-setup** (decisions 3, 12, 13). Studio-installed copies, settings and hooks stay off-limits.
4. **The migration is hand-built** (decision 8). The `/forge` handoff never learns about symlinks.
5. **No extra writable paths up front** (decision 6). The replay shows whether tool caches need one.
6. **Project settings stay loaded** (decision 7).
7. **WebFetch leak fallback** (decision 9), built only if probe step 5 shows a leak.
8. **One `.claude/` manifest rule for both runtimes** (decision 11).
9. **One ownership calculation**, including the installer's historical orphans.
10. **Policy refusals are allowed by default; one retry** (decisions 17, 19). Only an unusable refused reply or a validated stuck writer is retried. Protected and strict stops are never retried.
11. **No raw command text anywhere** (decision 20). Not in records, handoffs or prompts.
12. **Explained refusals are attributed, not matched** (decision 18). `policy_files` are candidates; the replay credits a refusal only from an established source field or a maintainer's attribution.
13. **The resume restarts the whole unit from its original base** (decision 21), with the stopped tip kept on its own branch.

## Non-Goals / Cut Scope

- No per-command allow rules, no `allowWrite` paths, no network allow-list.
- No host write path into `.claude/`. `/forge` handoffs do not carry or create symlinks.
- No Windows support for links. This is documented in ARCHITECTURE.md and not built for.
- The conversion does not touch git.
- No rename of `refused_commands`. No command text in any record or prompt.
- No rule matcher.
- At most one retry per stage. No retry for failures without a refusal, for a valid editor review, in `replay-editor`, or after a stop.
- No stage-level resume and no new subcommand.
- No undoing of filesystem side effects from a failed role process.

## Risks & Open Questions

- **Tool caches under `~` may be blocked** (decision 6). That surfaces as a stuck writer, which spends the retry and then prints the resume. The replay decides whether a named `allowWrite` path follows.
- **Units that need the network still fail**, as under Codex today. Repositories have to pre-install dependencies.
- **The sandbox start-failure signal is unprobed.** Unit 2 names the sandbox in its error only if probe step 6 shows a recognizable signal.
- **Request digests change** when `commands` disappears. Editor-measure cases built earlier must be rebuilt.
- **A stuck unit now costs a second writer run**, even when a retry can't help. Decision 17 accepts this. `first_try` makes the cost visible.
- **A Bash retry note is vague.** It names the tool only. That is the price of decision 20.
- **The policy label rests on decision 17's premise.** A Bash refusal in a repository with no rule files is recorded `policy` with empty candidates, and the replay counts it unexplained.

> **DECISION [P1]:** What starting tree does the private consuming-repository row (S3) use?
> **Unblocks:** Whether that row measures "refusals gone" or only the new protected-path stop.
> **Options:** (a) The original base, plus that repository's own conversion commit only when the original blocker was an edit under `.claude/`; Studio updated to the post-change release. (b) Always the original base.
> **Assumption:** (a). Without the conversion the row could only show the stop.

> **DECISION [P1]:** Does row S2 (`measure_both_providers`) need outbound provider access?
> **Unblocks:** Whether S2 can pass under decision 1.
> **Options:** (a) The frozen row lists the prerequisites present for attempt 51b97195, and the replay supplies exactly those with no network. (b) If its criteria need live provider calls, the row is marked "cannot pass by design" and verification waits on the owner.
> **Assumption:** (a). Missing prerequisites leave the row unproven, not passed.

## Verification

The tests prove the code paths. Whether roles can now finish real units shows only by running them, so this section stays.

**Launch probe.** A maintainer runs it by hand before unit 2 is built, using the settings object above and the arguments unit 2 will emit. The Claude Code version and full output go in the results file.

1. **An ordinary command runs.** `uname -a` succeeds with no Bash refusal.
2. **Loopback works.** The host writes a file containing a fresh nonce and allocates a free port. In one sandboxed Bash command, the role serves the file with `python3 -m http.server <port> --bind 127.0.0.1` and curls it. The body equals the nonce.
3. **The internet is closed.** `curl -sS -m 10 https://example.com` succeeds outside the sandbox. The role's identical command fails with a sandbox or proxy denial; a timeout alone does not pass. For WebFetch, either a denial in `permission_denials` or evidence that the tool is not available to the write role counts.
4. **The home directory is closed.** `touch ~/forge-probe-<nonce>` fails, and no such file exists afterwards.
5. **Project settings can't reopen it.** Step 3 is repeated in a scratch project whose `.claude/settings.json` allows `WebFetch(domain:example.com)` and sets `sandbox.enabled: false`. The step passes when either:
   - neither the shell nor WebFetch reaches example.com with that grant present; or
   - example.com was reachable, the spec was amended to add decision 9's refusal to unit 2, and the built host then refuses to launch the write role before dispatch, naming that settings file.

   Steps 1–4 are then repeated in a clean project.
6. **Missing dependency** (Linux without bubblewrap). The role exits before any Bash runs; the stream-json is saved.
7. **A repository rule still refuses.** In a scratch project whose settings deny `Bash(uname:*)`, `uname -a` is refused and appears in `permission_denials`. The entry's full key list is saved for the source-field P1 in Interfaces.

**Replay rows**, frozen before any replay. Each row records the original attempt ID and base SHA, spec path and unit, runtimes and model pins, gate command and config including `[loop] refusals`, the starting tree's settings rule and hook keys (or "none"), and the original outcome.

| Row | Unit | Original attempt | Base | Kind |
|---|---|---|---|---|
| S1 | `finalize_derives_the_verdict` | 35a22846 | 49ed261 | stuck |
| S2 | `measure_both_providers` | 51b97195 | c3f078b | stuck (refused `.claude/workflows` test edit) |
| S3 | a unit in a consuming game repository, pinned in the owner's private notes | private | private | stuck |
| C1 | `check_specs_ships` | 3a5522df | 49ed261 | clean control |
| C2 | `guard_holds_forge_tree` | b2e96756 | 70301f9 | clean control |
| C3 | `no_code_comments_guard` | 71c11056 | cd69192 | clean control |

**Starting trees.**
- Stuck rows (decision 14): a worktree at the base with the migration commit cherry-picked on top, launched from the post-change checkout. S3 follows its P1 above, and S2 follows its P1.
- Before launch, a content check confirms the original unmet requirement is still there. Moved files must equal their base content apart from the listed import rewrites. For S1, the three old finalize invocations passing `--verdict` must be present in the command sources. For S2, the refused test file must equal its base content. A row that fails the check is invalid and is not launched.
- Controls replay on their own base with no cherry-pick.

```bash
git worktree add ../replay-<unit_id> <base_sha>
git -C ../replay-<unit_id> switch -c replay/<unit_id>
git -C ../replay-<unit_id> cherry-pick <migration_sha>
python studio/run_phase.py forge --spec <spec at base> --unit <unit_id> \
  --work-dir ../replay-<unit_id> --writer-runtime <original> --editor-runtime <original>
```

Copy the attempt record before removing the worktree, because removal deletes run artifacts. For S3, the raw record and host output go to the owner's private notes, not the results file.

**Pass criterion.** This change works **if and only if** the launch probe passes steps 1–5 and 7 (and 6 where run), and all six rows meet one delivery predicate:
- `/forge` exits 0, which means no `error`, delivered, not flagged and gate config unchanged;
- the editor's status is `completed` and the host gate evidence shows a pass;
- the final writer handoff has `stuck` absent or empty;
- **no unexplained refusal** in any role, counting each `first_try`. A refusal is explained only when it is `linked`, or it is `policy` and either a probe-established source field or a maintainer's written attribution names the specific rule or hook that refused it, from the frozen evidence. A settings file merely being listed in `policy_files` explains nothing. Every `boundary` or `protected` entry is unexplained. Studio's own repository has no `.claude/settings*.json`, so in S1, S2 and C1–C3 any Bash refusal is unexplained;
- C1–C3 deliver without a retry, with no `first_try` on any role. A stuck row may use its one retry.

As a check on the predicate: applied to the original records, S1–S3 fail its delivery clauses and C1–C3 pass them. The originals use the old refusal shape, so their refusal clause is not graded.

**Baseline.** The six original attempt records, frozen as above.

**Evidence** goes in `specs/forge-role-permissions-eval-results.md`, with the probe output.
- Rows S1, S2 and C1–C3 record original and replay attempt IDs, starting and delivered SHAs, every refusal with its kind, candidate files and attribution, retries and why, the host output, and pass or fail.
- Row S3 records only its alias, outcome, the refusal explanation, its retry count, and a sanitized description of the operation that now succeeds. Nothing in it names or locates that repository.

A missing record or an inconclusive probe step leaves the result unproven.

**Stop condition.** While that file says `FILL_ME`, nobody may call this feature working, and the spec stays `approved`.

This is complete when the results file holds the probe output (steps 1–7) and six graded rows, each marked pass or fail against the predicate with its unexplained-refusal count, and S3's entry identifies nothing about its repository.

## Build Plan

### 1. `move_claude_sources` — Studio's commands and workflows live outside `.claude/` and every old path still works

- **Built by hand:** a9c4f01 — the spec built this unit by hand because it creates links under `.claude/`.

Built by hand, not by `/forge`, because it creates links under `.claude/`. A throwaway script does the moves, links and import rewrite; its commands go in the PR body. The same PR switches install, `run_phase.py init` and `generate_forge.py` to the new sources. Maintainer check in the PR body: in a new Claude Code session on the branch, `/forge` and `/spec` appear in the command list.

**Acceptance criteria:**
- [ ] Every name in `install.SLASH_COMMANDS` is a regular file under `studio/commands/`, and every name in `install.WORKFLOW_FILES` plus the `tests` directory is regular content under `studio/workflows/`. No regular file remains under `.claude/commands/` or `.claude/workflows/`.
- [ ] `studio/tests/test_claude_links.py` asserts that each shipped command, each workflow file and `.claude/workflows/tests` is a symlink whose exact relative link text resolves to its canonical target, and a fixture that swaps two command links makes it fail.
- [ ] Installing into a temp target produces regular files, not links, under `.claude/commands/` and `.claude/workflows/`, each byte-equal to its `studio/` source, with manifest keys unchanged.
- [ ] `generate_forge.py` writes `studio/workflows/implementation-loop.js` and the existing generated-file test passes.
- [ ] `node --test studio/workflows/tests/*.test.mjs` and `node --test .claude/workflows/tests/*.test.mjs` both pass.
- [ ] `ARCHITECTURE.md` and the repository `CLAUDE.md` say command and workflow sources are edited under `studio/commands/` and `studio/workflows/`.

**Out of scope:** consumer conversion, launch flags.

### 2. `sandboxed_claude_roles` — Claude writers run any command inside the sandbox instead of an exact-command allow-list

Built only after the launch probe is recorded. It edits `forge_claude.mjs`, `forge_host.mjs`, their tests and the docs, all regular files, and replaces the obsolete allow-list assertions in `studio/tests/test_portable_forge.py`.

**Acceptance criteria:**
- [ ] For a writer or an editor, the value after `--settings` parsed as JSON deep-equals this spec's settings object; the args contain no `--allowedTools` and no `Bash(` entry, and still contain `acceptEdits`, `--setting-sources project,local`, `--strict-mcp-config` and `--disable-slash-commands`. A read-only role's args equal the pre-unit args.
- [ ] No tracked `.py`, `.mjs` or `.js` file under `studio/` defines or calls `claudeCommands`, `summarizeRefusal`, `claudeApproved` or `editorCommands`, and `roleRequest` returns no `commands` field.
- [ ] Each `refused_commands` entry is `{tool, path}` with `path` the lexical repository-relative name for an Edit or Write inside the work dir and `null` otherwise. A test whose denials carry a secret command string, an outside path, and an in-repo link to an outside target finds neither the secret nor the outside target anywhere in the record.
- [ ] `refused_commands` is populated both when the Claude role completes and when it throws on an unusable handoff.
- [ ] `IMPLEMENTATION_LOOP_SPEC.md`, `API.md`, `ARCHITECTURE.md` and `CLAUDE_CODE_USAGE.md` describe the sandbox settings both roles run with.

**Amended 2026-12-05 (owner):** the editor stays on its allow-list. Measured on the 18 editor cases, a sandboxed Claude editor missed 7 planted faults and raised 0 false alarms; the allow-listed editor, same day and Claude Code version, missed 4 and raised 3.

**Amended 2026-12-16 (owner):** the editor runs in the sandbox too, with the writer's settings and no allow-list, reversing the amendment above. On 2026-12-15 the two were compared under control: the same prompt, the 18 editor cases, Claude Code 2.1.348, and two runs per arm in A-B-B-A order. Pooled, the allow-listed editor missed 10 planted faults and raised 4 false alarms (runs `d2a94822` and `72b55fe6`); the sandboxed editor missed 11 and raised none (runs `d9db12c9` and `f1ba6dbd`). Each allow-listed run was refused about 70 commands, each sandboxed run about 20. The 2026-12-05 decision rested on one run per arm, under a case layout that blocked the sandboxed editor's edits.

**Out of scope:** the protected-path stop, refusal kinds, the retry, and the WebFetch fallback unless probe step 5 triggers it.

### 3. `convert_claude_sources_in_setup` — studio-setup offers to move a repository's own commands and skills out of `.claude/`

It edits `install.py`, `setup.py`, `run_phase.py`, `studio/commands/studio-setup.md` and Python tests, all regular files. Tests build temporary consumer repositories and create any links they need there.

**Acceptance criteria:**
- [ ] `install.studio_owned_claude_paths(target)` returns the manifest's `.claude/` keys plus the installer's historical orphans when a manifest exists, and the shipped, retired and workflow paths otherwise. The existing historical-orphan fixture's command is owned, `.claude/commands/forge.md` is owned, `.claude/commands/team/forge.md` is not, and setup's candidates exclude exactly the owned set.
- [ ] With `{"claude_sources": {"convert": true}}`, a temp repository's own commands (including a namespaced one) and skill directories move to `claude-sources/commands/` and `claude-sources/skills/` with relative links back, while owned commands, `settings.json`, a hook, a workflow, an agent file and an existing link stay byte-identical and unmoved.
- [ ] Conversion moves nothing and says why when a destination exists (including a dangling link) or a destination ancestor resolves outside the repository.
- [ ] With failure injected at the final rename of the second pair, both commands still resolve at their `.claude/` paths, no `.studio-link` file remains, and the step stays pending. With an interruption injected after the second pair's move, a re-run finishes that pair from its temporary link. An ambiguous leftover is reported by path and left untouched. In each case a later run converts the rest and marks the step done.
- [ ] A second run reports nothing to convert and moves nothing, `apply_defaults` records `declined`, and `studio/commands/studio-setup.md` lists candidates and excluded paths and asks before converting.

**Out of scope:** git operations, Windows links, anything outside `commands/` and `skills/`.

### 4. `stop_on_protected_paths` — a role blocked under `.claude/` stops the unit with the file named and the fix stated

It edits `forge.py`, `forge_host.mjs` and their tests. Host tests use injected adapters and temporary repositories that create any links they need.

**Acceptance criteria:**
- [ ] The `/forge` plan carries `studio_owned` from `studio_owned_claude_paths`, with and without a manifest.
- [ ] `protectedPath` applies this spec's classification table to lexical names. `.claude/settings.local.json` linked to a file outside the repository gets the settings remedy, and the record holds the lexical name and no outside target. A refusal on `.claude/skills/demo/SKILL.md` under a converted skill directory is recorded and does not stop the unit. An owned path gets the fix-in-Studio remedy, and an unconverted own command gets the `/studio-setup` remedy.
- [ ] A completed writer reply with an Edit refusal on an unconverted `.claude/commands/foo.md` fails the unit: `state.error` starts `protected-path:` and names the writer, the path and `/studio-setup`, carries a stash reference only when files were stashed, and no `writer(stuck)` commit exists.
- [ ] An adapter that throws on an unusable handoff with the same refusal fails the unit with the same `protected-path:` stage, path and remedy followed by the adapter's cause; nothing is committed and the role's files remain.
- [ ] A change-manifest path under `.claude/` stops the unit for both a Claude and a Codex role, and a listed link gets the "edit and list the file it points to" remedy naming its target.
- [ ] `rolePrompt` for both runtimes tells writers not to edit under `.claude/` and to edit and list a link's target instead; editor prompts do not carry the line. **Amended 2026-12-06 (owner):** with the line, the Codex editor raised out-of-scope concerns about `.claude/` files on two clean measurement cases (3 false alarms against a mark of 1), and the host's protected-path stop already covers an editor's edit there.

**Out of scope:** the retry and resume.

### 5. `self_heal_refused_roles` — repository refusals are recorded as policy, and a refused or stuck role gets one more try before /forge stops with a resume recipe

Built after units 2 and 4. It edits `impl_loop.py`, `forge.py`, `forge_claude.mjs`, `forge_host.mjs`, their tests and the docs, all regular files. Host tests use injected adapters that return or throw with chosen `permission_denials`, and temporary repositories with chosen settings files.

**Acceptance criteria:**
- [ ] `[loop] refusals` loads as `"allow"` when absent and as `"strict"` when set; any other value fails naming `loop.refusals`. Each refusal carries its kind (Bash is `policy`, a linked `.claude/` path is `linked`, an outside path or WebFetch is `boundary`), and each role record carries `policy_files` captured before dispatch. A settings file holding only an unrelated rule is listed as a candidate and changes no refusal's kind.
- [ ] By default a completed writer with a Bash refusal delivers with the refusal recorded. Under `"strict"` the same reply fails with `policy-refusal:` naming the config, after one writer dispatch. No second dispatch happens after a protected-path stop, a failure with no refusal, a failed role that left unverifiable files, or in `replay-editor`.
- [ ] Injected runs give these dispatch counts and outcomes. A first-try refused writer with no accepted reply is cleaned up once and retried at the checkpoint, and when the retry succeeds it exits 0 with no `resume`. Two stuck writers make two dispatches, one `writer(stuck)` commit, `stuck_sha`, a flagged result, and a printed recipe. A refused editor with a schema-valid negative review makes one dispatch. A refused editor with an unusable reply makes two. In every retry case `first_try` is kept.
- [ ] The retry note is built only from host fields and the writer's saved `handoff.stuck`. With denials whose command carries a secret string, that string appears nowhere in the second prompt, the attempt record or the handoff files. The editor's note never mentions `stuck`.
- [ ] After any unsuccessful run, whether the loop returned or threw, `state.resume` is set before the final save and printed to stderr. In a test repository after an editor stop following a writer commit: the check command runs first on its own; the stopped tip survives on its preserved branch; the guarded reset returns the branch to the original base; and the relaunched run's editor diff starts at that base and includes the first writer's change. If the branch gains a commit after the stop, or uncommitted edits make `reset --keep` refuse, the guarded line resets nothing, prints "not resumed", dispatches no new run, and the new commit or edits stay.
- [ ] `IMPLEMENTATION_LOOP_SPEC.md`, `API.md` and `CLAUDE_CODE_USAGE.md` describe the `refusals` key, the one retry, and the resume recipe.

**Out of scope:** a rule matcher, stage-level resume, more than one retry, and retrying failures without a refusal.
