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

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | FILL_ME | FILL_ME | FILL_ME | FILL_ME |
| With the feature | FILL_ME | FILL_ME | FILL_ME | FILL_ME |

## What this doesn't prove

FILL_ME

## Verdict

FILL_ME
