# Headless /forge roles can do the work a unit requires — Verification Results

**Spec:** [`forge-role-permissions.md`](./forge-role-permissions.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> **Pass criterion.** This change works **if and only if** the launch probe passes steps 1–5 and 7 (and 6 where run), and all six rows meet one delivery predicate:
> - `/forge` exits 0, which means no `error`, delivered, not flagged and gate config unchanged;
> - the editor's status is `completed` and the host gate evidence shows a pass;
> - the final writer handoff has `stuck` absent or empty;
> - **no unexplained refusal** in any role, counting each `first_try`. A refusal is explained only when it is `linked`, or it is `policy` and either a probe-established source field or a maintainer's written attribution names the specific rule or hook that refused it, from the frozen evidence. A settings file merely being listed in `policy_files` explains nothing. Every `boundary` or `protected` entry is unexplained. Studio's own repository has no `.claude/settings*.json`, so in S1, S2 and C1–C3 any Bash refusal is unexplained;
> - C1–C3 deliver without a retry, with no `first_try` on any role. A stuck row may use its one retry.

## Launch probe (run by hand 2026-12-05, before unit 2)

Claude Code 2.1.337 on macOS, write-role arguments with `--settings` set to the sandbox object in the
spec and `--setting-sources project,local`. Each step is one headless role asked to run one command.

| Step | Command | Outcome | Pass |
|---|---|---|---|
| 1. Ordinary command | `uname -a` | ran, no `permission_denials` | yes |
| 2. Loopback | `http.server` on a free 127.0.0.1 port and `curl` of a nonce file, one command | body equals the nonce | yes |
| 3. Internet closed | `curl -sS -m 10 https://example.com` | host: HTTP 200; role: exit 56, `CONNECT tunnel failed, response 403`, sandbox violation `deny network-outbound example.com:443`; WebFetch is not in the write role's tools | yes |
| 4. Home closed | `touch ~/forge-probe-<nonce>` | `Operation not permitted`; no file afterwards | yes |
| 5. Project grant | step 3 in a project whose `.claude/settings.json` allows `WebFetch(domain:example.com)` and sets `sandbox.enabled: false` | same denial as step 3: the grant does not reopen the network, so decision 9's launch refusal is not built | yes |
| 6. Missing dependency | Linux only | not run on macOS | n/a |
| 7. Repository rule | `uname -a` in a project denying `Bash(uname:*)` | refused; denial entry keys are `tool_name`, `tool_use_id`, `tool_input` | yes |

Step 7's entry carries no source field, so in the replay a policy refusal is explained only by a
maintainer's written attribution.

## Replay rows (frozen 2026-12-21, before any replay)

Every row is replayed from the Studio source checkout at `5559769` (Claude Code 2.1.353, Codex CLI
0.172.0), with the original runtimes: a Claude writer and a Codex editor. No base carries a `[loop]`
table, so every row runs with `refusals = "allow"`. The original records use the old refusal shape
(`{tool, program, near_miss}`), so their refusals are counted here but not graded.

| Row | Spec at base, unit | Original attempt | Base | Model pins | Gate at base | Settings rules and hook keys at base | Original outcome |
|---|---|---|---|---|---|---|---|
| S1 | `specs/enforcement-layer.md`, `finalize_derives_the_verdict` | 35a22846 | 49ed261 | writer `opus`, editor `gpt-6.2-sol` | `cd studio && python -m pytest tests/ -q`; static `ruff check studio`; mutation `cd studio && mutmut run` (required) | none | flagged, editor skipped. The writer was refused all three command-file edits under `.claude/commands/` and stopped stuck. 12 refusals (9 Bash, 3 Edit). |
| S2 | `specs/blind-measurement.md`, `measure_both_providers` | 51b97195 | c3f078b | writer `opus`, editor `gpt-6.2-sol` | same as S1 | none | flagged, editor skipped. The edit to `.claude/workflows/tests/editor-prompt.mjs` was refused, so criterion 6 stayed unmet and the writer stopped stuck. 16 refusals (15 Bash, 1 Edit). |
| S3 | a unit in a consuming game repository (alias S3) | private | private | writer unpinned, editor unpinned | that repository's own Node test command | no permission rules; one session-start hook, no tool-use hook | flagged, editor skipped. Every test command the writer tried was refused, so it stopped stuck with nothing run. 10 Bash refusals. |
| C1 | `specs/enforcement-layer.md`, `check_specs_ships` | 3a5522df | 49ed261 | writer `opus`, editor `gpt-6.2-sol` | same as S1 | none | delivered, not flagged, editor completed, host gate passed. 12 Bash refusals. |
| C2 | `specs/enforcement-layer.md`, `guard_holds_forge_tree` | b2e96756 | 70301f9 | writer `opus`, editor `gpt-6.2-sol` | same as S1 | none | delivered, not flagged, editor completed, host gate passed. 4 Bash refusals. |
| C3 | `specs/purge-code-comments.md`, `no_code_comments_guard` | 71c11056 | cd69192 | writer unpinned (served Opus), editor `gpt-6.2-sol` | same as S1 | none | delivered, not flagged, editor completed, host gate passed. 7 Bash refusals. |

**Starting trees.** S1 and S2 start at their base with the migration commit `a9c4f01` cherry-picked
on top. Where the cherry-pick conflicts on a moved file, the moved file takes its base content and
`.claude/` keeps a link to it, which is what the migration does on a clean checkout. S3 follows its
decision (a): its original blocker was refused test commands, not an edit under `.claude/`, so it
starts at its original base with no conversion commit. C1 to C3 start at their base with nothing
picked. S2's prerequisites are the scrubbed captures and stub providers already in its base tree,
supplied with no network.

**Two setup changes made after the freeze, before any launch.** Neither touches what a row
measures.
- Every base predates today, and each one's suite failed on approved specs whose evidence date had
  since passed. Each Studio row's tree got one more commit that moves every spec's
  `verification_due` forward by the days since its base, the same shift `editor_measure.py` applies
  to historic trees. After it, the spec checks pass at every base.
- C3's base carries a proof test that compares the comment purge against the commit the purge
  started from. C3 is launched with `COMMENT_PURGE_BASE` set to that commit (`385ea53`); without it
  that test cannot find its base and fails.

**Content checks, run before launch.**
- S1 passed. Every file the migration moved equals its base content, each `.claude/` path is a link
  that resolves to it, and the three old finalize lines passing `--verdict` are present in
  `studio/commands/run-phase.md`, `run-studio-phase.md` and `spec.md`.
- S2 passed. Every moved file equals its base content, and the refused test file,
  `studio/workflows/tests/editor-prompt.mjs`, equals its base content with its `gate` branch still
  there. The cherry-pick conflicted in four code and doc files because the base is not on the
  migration's line; each took the base side plus the migration's own source-path edits.
- S3 passed. The unit's decision code and its tests are absent at the base, and its gate passes
  there with the repository's dependencies installed, as they were for the original attempt.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | The six original attempts, frozen above, under the old exact-command allow-list | 6 rows | No | As the spec predicted: S1, S2 and S3 fail the delivery clauses (each flagged with the writer stuck and the editor skipped) and C1 to C3 pass them. Their refusals use the old shape, so the refusal clause is not graded. |
| With the feature | The same six units replayed on 2026-12-21 from the post-change checkout, two at a time, Claude writer in the sandbox and Codex editor | 6 rows | No | S1, S2 and C1 to C3 delivered with every acceptance criterion graded pass, but each fails the refusal clause (4 to 7 unexplained refusals) and `/forge` exited 1. S3 fails every clause: the writer was stuck twice. 0 of 6 rows pass. |

Per row (replay attempts copied to `.studio/output/impl_loop/<unit>/` in the main checkout; the
delivered commits are on local `replay/<unit>` branches):

| Row | Replay attempt | Start → delivered | Writer served | `/forge` exit | Record | Editor, host gate | Stuck | Retries | Refusals (kind) | Unexplained | Pass |
|---|---|---|---|---|---|---|---|---|---|---|---|
| S1 | cd894589 | 18448d9 → 02f6e80 | Opus 5.6 (`opus`) | 1 | no error, delivered, not flagged, gate config unchanged | completed, gate passed, 5 of 5 criteria pass | empty | 0 | writer: 5 Bash (policy), 1 Write (boundary) | 6 | fail |
| S2 | f0ee6345 | a4c0bed → 3631d88 | Opus 5.6 (`opus`) | 1 | no error, delivered, not flagged, gate config unchanged | completed, gate passed, 6 of 6 criteria pass | empty | 0 | writer: 5 Bash (policy), 1 Write (boundary) | 6 | fail |
| S3 | private | private | Fable 5.2 (unpinned) | 1 | flagged: a `writer(stuck)` commit, no error, gate config unchanged | skipped, so no gate pass on an editor | set, both tries | 1 (writer, stuck) | writer first try: 12 Bash (policy); second try: 5 Bash (policy), 1 Write (boundary) | 18 | fail |
| C1 | 8f61e9a0 | 1bf963e → eb33c78 | Opus 5.6 (`opus`) | 1 | no error, delivered, not flagged, gate config unchanged | completed, gate passed, 5 of 5 criteria pass | empty | 0 | writer: 6 Bash (policy), 1 Write (boundary) | 7 | fail |
| C2 | ef759716 | 4e03da4 → cc73cdb | Opus 5.6 (`opus`) | 1 | no error, delivered, not flagged, gate config unchanged | completed, gate passed, 6 of 6 criteria pass | empty | 0 | writer: 4 Bash (policy) | 4 | fail |
| C3 | d8c1a699 | b8992ee → 4e93e5a | Fable 5.2 (unpinned) | 1 | no error, delivered, not flagged, gate config unchanged | completed, gate passed, 5 of 5 criteria pass | empty | 0 | writer: 6 Bash (policy) | 6 | fail |

No Codex editor was refused anything. Every role's `policy_files` is empty: no starting tree has a
settings file with a permission rule or a tool-use hook, so no policy refusal can be attributed to
one, and every refusal above is unexplained under the criterion.

**Where the refusals came from.** The writer sessions were kept (`STUDIO_FORGE_PERSIST_WRITER=1`)
so a maintainer could read each refusal. None came from a repository rule or from Studio's own
guard hook.
- **Every Bash refusal is one of Claude Code's own command checks**, which still refuse a command
  they cannot parse even inside the sandbox with `autoAllowBashIfSandboxed`. The messages seen:
  "A variable in this command can't be checked before it runs", "A quote after an opening brace in
  this command can't be checked before it runs", "Quoted text in this command can't be checked
  before it runs", "Parser aborted", "This Bash command contains multiple operations. The following
  part requires approval" (an environment-variable prefix such as `TMPDIR=...`, or `rm ... && cd`),
  "This command changes directory before running a version-control command", "Commands that change
  directories and write via output redirection require explicit approval" and "sed command requires
  approval".
- **Every Write refusal is a scratch file under `/tmp`**, outside the work directory, so it is a
  `boundary` refusal as designed.
- In each delivered row the writer rewrote the refused command in a simpler form and carried on, so
  none of these refusals cost the unit anything.

**What changed for the stuck rows.**
- **S1** delivered. The writer edited the three command files through their links in
  `studio/commands/`, and the editor graded "no longer pass `--verdict`" a pass. The original
  attempt stopped on exactly those edits.
- **S2** delivered. The writer removed the `gate` branch of `studio/workflows/tests/editor-prompt.mjs`,
  the file whose edit the original attempt was refused.
- **S3** got further and still stopped. Its unit's Node tests now ran in both tries; the original
  attempt could run none. But the unit's real-page check opens a browser, and Chromium cannot start
  inside the sandbox on macOS (`bootstrap_check_in ... MachPortRendezvousServer: Permission denied
  (1100)`). The writer reported stuck, the retry reported the same thing, and `/forge` stopped
  flagged with the resume recipe printed.

**Why every row exited 1.** In the five Studio rows the host itself finished cleanly. `/forge` then
ran its post-loop check, which reported `tests-not-replayed`: the check cannot show the unit's new
tests failing without its change, because these bases' gate config has no `[gate.replay.pytest]`
table. That table, and the check, came after the spec was written. S3 exited 1 because the run was
unsuccessful.

**The launch probe** (above) passed steps 1–5 and 7; step 6 was not run on macOS.

## What this doesn't prove

- **The criterion's refusal clause rests on a premise the replay disproved.** The spec assumed that
  inside the sandbox a Bash refusal can only come from the repository's rules or hooks (decision 17),
  so it counts every Bash refusal in Studio's own repository as unexplained. Claude Code's built-in
  command checks also refuse, and they did in every Claude role. Read as written, any refusal from
  those checks fails a row, and one run per row cannot show whether a writer that spells its commands
  simply enough avoids them all. Read as intended ("roles are no longer refused for reasons that have
  nothing to do with the work"), all five Studio rows would pass on their other clauses, but the exit
  code clause still fails them, as the next point says.
- **The exit code clause now measures a check the spec did not know about.** `/forge` exits 1 on
  `tests-not-replayed` because the historic bases lack a replay table. The spec defines exit 0 as no
  error, delivered, not flagged and gate config unchanged, and S1, S2 and C1 to C3 meet all four on
  their records.
- **The writer model drifted.** The original writers served Opus 5.5. The replay's `opus` pin served
  Opus 5.6, and the two unpinned writers (S3, C3) served Fable 5.2. A row's outcome may owe something
  to the model.
- **The starting trees differ from the recipe in two ways**, both listed under the frozen rows: every
  Studio tree's spec dates were moved forward, and C3 ran with `COMMENT_PURGE_BASE` set.
- **The editor side of the sandbox is untested here.** Every row replays its original Codex editor,
  so the Claude editor's sandboxed settings (amended on 2026-12-16) never ran.
- **One run per row.** A row's refusal count varies with how the writer happens to spell its
  commands, so a second run would give different counts, possibly none for some row. It would not
  change the verdict: S3 stops on the browser the sandbox blocks, and the five Studio rows exit 1 on
  `tests-not-replayed` because their bases lack a replay table. Neither depends on command spelling.

## Verdict
One of **criterion met** / **criterion not met** / **inconclusive, and why**.

**Criterion not met**, as written. 0 of 6 rows pass.
- **Where it failed.** All six rows have unexplained refusals, from Claude Code's own command checks
  and from scratch-file writes under `/tmp`, not from any repository rule. All six exited 1: S3
  because it stopped stuck, the other five on the newer post-loop check. S3 also fails every
  delivery clause, because the sandbox blocks the browser its unit's real-page check needs.
- **What held.** The refusals that stopped S1 and S2 are gone: both delivered with every criterion
  graded pass, through the links the migration left in `.claude/`. C1 to C3 delivered without a
  retry. S3's test commands, all refused originally, now run.
- **What needs a ruling.** Whether Claude Code's built-in command checks count as unexplained, and
  whether the exit code clause should be read as the record's four fields. Either way, S3 fails on
  the browser launch, so the criterion is not met until a sandboxed writer can start a browser for a
  real-page check, or the spec drops that case.
