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

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | FILL_ME | FILL_ME | FILL_ME | FILL_ME |
| With the feature | FILL_ME | FILL_ME | FILL_ME | FILL_ME |

## What this doesn't prove

FILL_ME

## Verdict

FILL_ME
