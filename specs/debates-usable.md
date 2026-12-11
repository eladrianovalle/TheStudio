---
feature: Make Studio's debate commands usable again
slug: debates-usable
ticket: none
# status: draft → approved (a human approved it) → shipped (built AND verified)
status: shipped
studio_run: studio/output/tech/run_tech_20261205_162653
# verification_due: the date the evidence is due (YYYY-MM-DD). Required once this spec is
# `approved`, and only if it carries a `## Verification` section — no section, no deadline.
verification_due: 2027-01-04
# Leave the two below EMPTY until this spec flips to `shipped`, and keep their notes on
# comment lines like these. An inline `# ...` after the colon is read as the VALUE, and
# `shipped_changed` has no vocabulary check to catch it — so a spec could otherwise
# satisfy the gate having edited nothing.
# shipped_impact: one of none | minor | major — how much it changed downstream
# shipped_changed: one line, in plain words, on what this actually changed
shipped_impact: major
shipped_changed: Debates ask the owner far fewer questions, cost about half the tokens, hold every launch on open questions, and end with a stated hand-off.
---

# Make Studio's Debate Commands Usable Again — Architecture Spec

## In Plain Language

Studio has two debate commands: `/run-phase` (one discipline) and `/run-studio-phase` (every role
at once). People stopped using them. Measured on 2026-12-05 across the repositories that install
Studio, debate runs fell from 2–11 a month to none logged since October, while `/spec` kept being
used. Six causes were found. A debate ended in a summary with no next step. Nothing ever suggested a
debate. A run cost half a million tokens and stopped for dozens of questions. Design debates produced
weak ideas and always approved them. Design work moved to boards and conversation. And runs started
in scratch worktrees were never counted.

This spec fixes the parts Studio controls. Every finished debate has to name its next step: a `/spec`
to run, a note for a person to post, or a reasoned "nothing worth building". Debates run a short
"lite" version by default. Questions arrive in one batch per round. One rule in code decides when the
next agent may start: no blocking question is left unanswered by the owner, and no other agent is
still running unless the two were meant to run side by side. Design debates start from evidence about
the existing game that the orchestrating session hands them, and the reviewer judges whether the idea
is new. Runs started in a worktree are counted in the main checkout.

The commands are offered narrowly: only for "should we build this" and "what makes this fun"
questions. Success is measured by running four past design questions twice, before and after the build.

## Architecture at a Glance

```mermaid
flowchart TD
  Q["Owner question"] -->|"should we build / what's fun"| ROUTE{"/spec Step 1 or command trigger"}
  ROUTE -->|"architecture question"| SPEC["/spec run, ends in a draft PR"]
  ROUTE -->|"debate"| PREP["prepare --depth lite: run.json depth + scope debate_mode, usage line to main checkout log"]
  PREP --> GROUND["Orchestrator writes grounding.md (design phase)"]
  GROUND --> LAUNCH["debate-role: launch gate under a lock"]
  LAUNCH -->|"another role still running, not a parallel peer"| WAIT["Refuse: names the running roles"]
  WAIT --> LAUNCH
  LAUNCH -->|"P0/P1 without an owner answer"| REFUSE["Refuse: prints held questions and optional P2s as JSON"]
  REFUSE --> BATCH{"held count"}
  BATCH -->|"1 to 8"| ASK["One batched ask; record-decisions answered_by user"]
  BATCH -->|"9 or more"| BROAD{"Too broad?"}
  BROAD -->|"answer all"| ASK
  BROAD -->|"narrow"| STOP["finalize --status stopped --handoff none"]
  ASK --> LAUNCH
  LAUNCH -->|"clear"| PROVIDER["Provider call; attempts.jsonl started/ended with usage"]
  PROVIDER -->|"more roles"| LAUNCH
  PROVIDER -->|"last role done"| CHECK["held-decisions: same gate, no launch"]
  CHECK -->|"clear"| SUM["implementer / synthesis / summary.md with ## Hand-off"]
  SUM --> FIN{"finalize --handoff (required)"}
  FIN -->|"spec"| P1["prints one /spec invocation"]
  FIN -->|"note"| P2["prints the note once; /spec's note is its PR URL"]
  FIN -->|"none"| P3["reason recorded"]
```

The owner's question reaches a debate through a command trigger or through `/spec`'s Step 1, which
routes "should we build" and "what's fun" questions away from architecture. `prepare` records the
run's depth and each scope's debate mode, and counts the run in the main checkout. In a design run,
the orchestrating session first writes the game evidence into the run directory. Every agent then
starts through `debate-role`, the one place all three commands launch agents. It refuses while
another agent is still running (unless both belong to the same parallel round), and while any
blocking question raised anywhere in the run lacks the owner's answer. After the last agent,
`held-decisions` applies the same check before anything consumes the output: the implementer, the
`/spec` synthesis and pull request, or the summary. `finalize` applies it once more and refuses to
close the run without an explicit hand-off.

## How It Works (Technical)

### Components

| File | Responsibility | Unit |
|---|---|---|
| `studio/forge_claude.mjs`, `studio/forge_codex.mjs`, `studio/forge_host.mjs` (`debateRole`) | Return the provider's own token usage beside the body | 1 |
| `studio/run_phase_roles.py` (`run_debate_role`) | Attempt ledger; launch gate under a lock before any provider call; design grounding | 1, 3, 7 |
| `studio/decision_points.py` | `held_decisions`, the release rule, duplicate merging; settled context lists owner answers only | 2 |
| `studio/run_phase.py` (`held-decisions` subcommand) | The gate without a launch, for steps that are not agents | 2, 3 |
| `studio/run_phase.py` (`build_instruction_doc`), `studio/scopes.py` (`generate_scope_prompt`) | Decision protocol text; Step 0 folded into the first advocate | 3 |
| `studio/run_phase.py` (`prepare_run`, `_resolve_scopes`, `build_parser`) | `debate_mode` per scope in `run.json`; `--depth lite\|full`; usage-log destination | 3, 5, 6 |
| `studio/run_phase.py` (`finalize_run`, `_validate_artifacts`) | Required `--handoff`; gate on every status but stopped; stopped-run iterations | 4 |
| `studio/design_mandate.py` | Grounding and novelty text for design deliverables | 7 |
| `.claude/commands/run-phase.md`, `run-studio-phase.md`, `spec.md` | Triggers, routing, lite default, parallel rounds, batching, gate before non-agent steps, grounding, hand-off | 8 (by hand) |
| `specs/enforcement-layer.md` | `decisions_pause_the_run` closed with a `Dropped:` line; amended in this spec's own PR | — |

### Data flow

1. **Route.** The two debate commands' descriptions trigger on "should we build this" and "what makes
   this fun". `/spec`'s Step 1 offers `/run-phase --phase design` for those questions, once; the
   owner may still insist on a spec.
2. **Prepare.** The commands pass `--depth lite` unless the owner passed `--depth` or `--no-scopes`.
   `run.json` records `depth`, and each entry of `scopes` gains its configured `debate_mode`. The
   usage line goes to the main checkout's log.
3. **Ground (design phase only).** The orchestrating session reads the relevant board region under
   `studio/docs/DESIGN_BOARD.md`'s rules, or the relevant game files, and writes `grounding.md`: the
   region name or file paths, and the excerpt. With no evidence available, it writes what is missing
   and why.
4. **Launch.** Every role starts with `debate-role`, which applies the launch gate (below) before
   the provider call. There is no separate pre-flight pass: the first advocate opens its file with
   the open questions, and the gate holds them before the next agent.
5. **Ask.** A refusal prints the held questions, merged, plus any open P2s as optional, as JSON. At
   1–8 held the orchestrator asks them, with the P2s, in one batch and records answers with
   `answered_by: user`. At 9 or more it first asks whether the objective is too broad. "Answer all"
   asks all of them; "narrow" writes the reason to `summary.md`'s `## Hand-off` and finalizes the run
   as stopped with hand-off `none`. A narrower objective starts under a new run id.
6. **Close.** After the last agent, the command runs `held-decisions` and handles a refusal exactly
   as in step 5, before the implementer (full `/run-phase`), the spec synthesis and pull request
   (`/spec` Steps 3–4) or `summary.md`. A lite single-discipline run has no implementer. A lite
   studio run goes from the alignment scope to the integrator pair, both reading the S1 files.
   `finalize --handoff` records the hand-off.

### The launch gate

One function, `launch_refusal(run_dir, artifact)`, used by `debate-role` (with the artifact being
launched) and by `held-decisions` and `finalize` (with none). It returns a refusal when either holds:

- **(i) An unanswered blocking question.** `held_decisions(run_dir)` is non-empty (see the release
  rule).
- **(ii) Another role is still running.** An artifact other than this one is **running** while its
  Markdown file is not published and either it has an **outstanding attempt** (a `started` entry in
  `.roles/attempts.jsonl` with no `ended` entry carrying the same `attempt` id) or one of its attempts
  ended with `outcome: ok`. Attempts are matched by id, never by order, so a failed attempt never
  hides another attempt still in flight: `started(A1), started(A2), ended(A1, failed)` leaves A2
  outstanding and the artifact running. Only an artifact whose every attempt ended `failed` is idle.
  Once its file is published it is not running, whatever is outstanding: publishing is
  first-write-wins, so a late attempt cannot change the file or add a question to it. The one
  exception is a **parallel peer**: both artifacts are scoped role files
  (`advocate--{role}--S{n}-{k}.md` or `contrarian--…`) of the same stance with the same `S{n}-{k}`,
  and scope n (the n-th entry of `run.json`'s `scopes`) has `debate_mode: "all_roles"`.

Why this does not deadlock:

- **Sequential depth** (`per_role`) and **flat** runs (`advocate--design--01.md`, no `S{n}`) have no
  peers, so they run one role at a time in their documented order. Product's contrarian never waits
  for Marketing's advocate, because nothing waits for a role that has not been launched.
- **Parallel alignment** launches every advocate of a round together. Its contrarians are refused
  until every advocate has published and its questions are answered, so the round's questions come
  out as one batch. The integrator and any next-iteration launch are refused while a delayed
  reviewer is still running, so a late P1 cannot appear after a dependent agent starts.
- **A peer that finishes early** and raises a P1 before a slow peer was even launched makes (i)
  refuse the slow one. The orchestrator waits for the running peers, asks one batch, and launches it.
  One extra round trip, no deadlock.
- **A role killed mid-call** leaves an attempt that never ends, so it stays running. Relaunching that
  same artifact is always allowed (it is not "another role") and starts a new attempt; the hold
  lifts when an attempt publishes the file, not when the relaunch fails. Stopping the run is the
  other exit.
- **A record saved but not yet published** stays running until `debate-role` for that artifact
  republishes it, which makes no provider call and is never gated.

The check and the `started` entry happen under an exclusive lock on `.roles/launch.lock`, using the
`fcntl`/`msvcrt` pattern already in `studio/editor_results.py`, so two launches cannot both see an
empty run. The gate does not apply to question-mode runs. `run.json` files written before this
change carry no `debate_mode` and are treated as `per_role`: their parallel launches are refused
and run one at a time instead.

This is complete when a two-role full run progresses in its documented order, a flat run progresses
one pair at a time, and a delayed S1 reviewer causes zero integrator or next-iteration provider calls
until its output is published and its P1 answered.

### The release rule

`decision_points.held_decisions(run_dir)` is the only source for the gate, `held-decisions` and
`finalize`. It collects P0 and P1 entries from:

- blocks outside code fences in every role file: `advocate*`, `contrarian*`,
  `integrator-advocate_*.md`, `integrator-contrarian_*.md`, `polish--consolidated--S3-01.md` (not the
  assembled `integrator.md`, so nothing is asked twice);
- rows in `decisions.json`, so a question recorded with an assumption, or saved unanswered, is held
  whether or not a role file still carries it.

An entry is **released** only by a row with the same question text, a non-blank answer and
`answered_by == "user"`. A missing, `assumption` or other attribution does not release. Entries with
identical question text merge into one, keeping every source and the highest priority. P2 blocks are
never held; open P2s are listed as optional beside each batch, per the owner's ruling.

`filter_unsettled` and `format_settled_decisions` use the same rule, so `decisions.md`'s
hard-constraints table lists owner-answered rows only. `record-decisions` keeps its default of
`user`; an ambiguous old row is corrected by recording it again.

This is complete when a pre-flight-style assumption row with no role file behind it, an
assumption-answered block and an unanswered block each refuse the next launch, and an owner row
releases each.

### Interfaces and contracts

**`held-decisions --run-dir <dir>`** (new; the existing `check-decisions --file` is unchanged):
exit 0 with `{"held": [], "optional": [...], "running": []}` when the gate is clear; exit 1 otherwise
with
```json
{"too_broad": false,
 "running": ["contrarian--art--S1-01.md"],
 "held": [{"priority": "P1", "question": "…", "unblocks": "…", "options": ["…"],
           "source_file": "advocate--design--S1-01.md",
           "source_files": ["advocate--design--S1-01.md", "advocate--art--S1-01.md"],
           "answer": "", "answered_by": "user"}],
 "optional": [{"priority": "P2", "question": "…", "answer": "", "answered_by": "user"}]}
```
`too_broad` is true when `len(held) >= 9`. `record-decisions` reads `priority`, `question`,
`unblocks`, `answer`, `answered_by` and `source_file` and ignores the rest, so the filled list
records as is. `extract-decisions` is unchanged.

**Gate refusal** (`debate-role`): exit 1, no provider call, no file written, no ledger entry,
`run.json` untouched. Message: `This run has N unanswered owner question(s) (P0/P1)` and/or
`Waiting on running role(s): …`, the record-decisions command, then the JSON above.

**`finalize`:**
- `--handoff spec|note|none` is required for every status; no default.
- `summary.md` must carry a non-blank `## Hand-off` section for every kind. For `none` it is the
  reason.
- When `launch_refusal(run_dir, None)` refuses, only `--status stopped --handoff none` is accepted;
  `completed`, `abandoned`, `PENDING` and any other free-form status exit 1. All refusals happen
  before `run.json`, the index, the run log or the notification change.
- On success: `spec` prints `Next: /spec "<first non-blank line of the section>"` and the absolute
  path of `summary.md`; `note` prints the section once; `none` prints that the reason is recorded.
- `/spec` finalizes with `--handoff note`; its section is the draft PR's URL and
  `Review this draft PR.`. A cancelled `/spec` run finalizes `--status stopped --verdict N/A
  --handoff none`.
- A stopped run records the iterations its artifacts show, so a mid-run stop is distinguishable from
  a cancellation before any agent (which records 0).

**`prepare`:** `--depth lite|full`, CLI default `full`, so direct callers and `/spec` (which needs
its depth scope) are unchanged. `--depth lite --no-scopes` exits 1 naming both flags. Text output
adds `- Depth: lite (alignment only; pass --depth full for depth and polish)`; `--json` adds
`"depth"`. Lite keeps only the first configured scope, with `min(its max_iterations,
--max-iterations)` iterations. `inject-context` refuses a scope that is not in `run.json`'s list.

**Attempt ledger** (`.roles/attempts.jsonl`, one JSON object per line, appended):
`{"artifact", "attempt", "event": "started"}` under the launch lock, then
`{"artifact", "attempt", "event": "ended", "outcome": "ok"|"failed", "usage": {...}|null}` when the
call returns, fails or raises (written in a `finally`). `attempt` is a fresh random id
(`uuid4().hex`) per `debate-role` call, the same on both entries. `usage` is
`{"input_tokens", "cached_input_tokens", "output_tokens"}` from the provider's own final report.
`input_tokens` is all input the provider processed, cached included: for Claude, the `result`
event's `input_tokens + cache_creation_input_tokens + cache_read_input_tokens`; for Codex, the
cumulative input total from the last `thread/tokenUsage/updated` notification. `cached_input_tokens`
is the cached subset, for information only, and is never added again. `null` when the provider
reported none; never zero-filled. Every attempt is logged, including failures and a second
concurrent attempt for the same artifact, whichever one publishes.

**Design grounding.** For phase `design` outside question mode, `debate-role` refuses a launch when
`grounding.md` is missing or blank, and appends it to the prompt under `Game evidence supplied by the
orchestrator`. The advocate text (`DESIGN_GROUNDING`): state what the game already has that bears on
the question, citing the supplied region or files; name a specific outside comparison; "nothing here
is worth building" is a valid conclusion with reasons; if the evidence says something is missing,
say so before judging novelty. The contrarian text (`DESIGN_NOVELTY`): a `Novelty:` assessment
against the supplied evidence, placed immediately before the final `VERDICT:` line; a reasoned
"nothing worth building" may be approved. Both are emitted outside the persona string, so a
repository's persona override cannot remove them. No code parses the novelty line.

### Worktree counting

`_main_checkout_usage_log(artifact_root)`, on the existing `_git` helper: resolve the top level and
the absolute common git directory. Return `None` when git fails, when the common directory is not
named `.git`, when its parent is the top level (already main), when `artifact_root` is outside the
top level, or when the matching directory is missing in the main checkout. Otherwise return
`<main>/<artifact_root relative to top>/.studio/usage.log`.

The write opens the main log first. If creating its directory or opening the file fails, it appends
to the local log instead. If the write to an opened file fails, it warns on stderr and does not
append a second copy elsewhere. The line keeps today's six fields plus `depth=lite|full` as a seventh,
which `_parse_usage_log` already ignores. The run directory stays in the worktree.

### Data model

| Record | Field | Shape |
|---|---|---|
| `run.json` | `depth` | `"lite"` \| `"full"`; absent on older runs, read as full |
| `run.json` | `scopes[].debate_mode` | `"all_roles"` \| `"per_role"`; absent read as per_role |
| `run.json` | `handoff` | `{"kind": "spec"\|"note"\|"none", "text": "<section body>"}` |
| `run.json` | `iterations_run` on a stopped run | counted from artifacts |
| `.roles/attempts.jsonl` | one line per started/ended event | above |
| `.roles/launch.lock` | empty lock file | — |
| run directory | `grounding.md` | design runs; written by the orchestrator |
| `decisions.json` | unchanged schema | release reads `answer` and `answered_by` |
| `.studio/usage.log` | 7th field | `depth=…` |

No migration. A run in flight on update day is gated like any other; finalizing it needs `--handoff`.

### Failure modes

| Where | Failure | Behaviour |
|---|---|---|
| Gate | An agent re-raises a settled question in new words | Held; one more round trip. The protocol text forbids raising what `decisions.md` or the repository already answers |
| Gate | Orchestrator records an assumption, or no attribution | Still held |
| Gate | Orchestrator types `user` for an answer never given | Not detectable; out of scope |
| Gate | A role is killed mid-call | Every other launch waits on it; relaunch it or stop the run |
| Gate | Peer finishes and raises a P1 before a slow peer launches | Slow peer refused until the batch is answered; one extra pause |
| Gate | Orchestrator skips `held-decisions` before synthesis or the implementer | Prompt-level; `finalize` still refuses, but a `/spec` PR may already exist (see Risks) |
| Gate | Nine or more held | One breadth question first; "narrow" stops the run with hand-off `none` |
| Hand-off | Run prepared before the upgrade | Refused at finalize until `--handoff` and a `## Hand-off` section are given |
| Hand-off | `note` | Studio posts nothing; posting is the person's step |
| Lite | Alignment contrarian rejects and iterations run out | Summary hands off `none` with the reason, or the owner re-prepares with `--depth full` |
| Lite studio | Seven roles plus the integrator pair | 16 calls on a first pass; the alignment config allows another iteration, so 16 is not a ceiling |
| Grounding | No board or game evidence | `grounding.md` says what is missing; the advocate says so before judging novelty |
| Usage | Main log unopenable | Line goes to the local log |
| Usage | Write fails after opening | Warning on stderr; no duplicate line |
| Tokens | A provider omits usage, or an attempt has `started` and no matching `ended` | That replay pair is inconclusive, never zero |

### Dependencies

- `finalize_derives_the_verdict` (merged): the hand-off and gate checks sit beside its verdict
  derivation, before any write.
- `enforced_rules_ratchet` (`studio/tests/test_enforced_rules.py`): unit 3 moves the two
  decision-pause rules into `ENFORCED` and lowers `NOT_YET_ENFORCED_COUNT` by two.
- `studio/docs/DESIGN_BOARD.md`: the orchestrator's read for `grounding.md` follows it.
- The lock pattern in `studio/editor_results.py`.
- Standard library only; Node for the existing host.

## Key Decisions

**The owner's rulings** (`decisions.md` in the run directory):

1. **No cap and no top-N.** No run continues on an unanswered or assumption-answered P0/P1. One
   batched pause per round, duplicates merged, nothing raised that `decisions.md` or the repository
   already answers, and above about 8 the run asks whether the question is too broad. Applied as a
   threshold of 9.
2. **`finalize` refuses until the run chooses `spec`, `note` or `none`.** No default, for any status.
3. **Offer debates narrowly**: only for "should we build this" and "what makes this fun".
4. **Evidence is four past design questions, each run on both sides of the build**, with live runs as
   extra evidence; public files never name the repositories they came from. The original runs left no
   role transcripts, so a fresh baseline arm stands in for them (owner, 2026-12-05). A scripted
   owner stand-in answers both arms' questions, so the replays run unattended (owner, 2026-12-09).
5. **The replay passes iff** median tokens and median distinct questions both fall and a reviewer can
   act on all four conclusions; a justified "none" counts.
6. **Lite shrinks scopes, not roles.** A lite studio run keeps its role pack.
7. **`/spec` finalizes with `note`**, carrying the PR URL and "Review this draft PR." The kinds stay
   three.
8. **P2s are shown with each batch, answerable at will, and never block.** P0 and P1 must be
   answered by the owner before the next agent starts.

**Choices the debate settled:**

- **One run-wide gate, not per-scope joins.** Two conditions (unanswered P0/P1, another role
  running) cover parallel rounds, sequential depth, flat runs, integrators and retries. The only
  grouping is derived from filenames and the configured `debate_mode`, so no caller declares it.
- **The gate lives in `debate-role`**, the only path all three commands use to start an agent.
  `inject-context` writes a file and spends nothing, so it is not gated. Steps that are not agents
  call `held-decisions`; `finalize` is the backstop.
- **No separate pre-flight pass.** The first advocate raises the open questions, and the gate holds
  them before the next agent, so a pre-flight question can no longer bypass the check.
- **Owner attribution releases, nothing else.**
- **The orchestrator supplies game evidence.** Roles run read-only with no board access
  (`forge_claude.mjs` grants Read, Grep, Glob only).
- **Tokens come from the providers' own reports, per attempt**, in a ledger that also drives the
  "running" check, so failed and concurrent attempts are counted.
- **The CLI default stays `full`**; the commands pass `lite`.
- **The superseded unit is closed with the ledger's own `Dropped:` line**, so
  `stats.reconcile_units` stops listing it and no placeholder criterion remains. This spec's PR
  therefore carries a second file, an exception to `/spec`'s "commit only the spec" step, made on
  the owner's instruction.

**Rejected:** a hard cap or top-N on questions; a token estimate at prepare (the depth line replaces
it); per-scope peer joins (deadlocked sequential depth); a caller-declared `--group` flag (lets a
caller exempt anything); copying or indexing worktree run directories; a parsed novelty number; a
reference or rejection quota.

## Non-Goals / Cut Scope

- Studio posting to a board or a thread. `note` prints text; a person posts it.
- Recording the hand-off kind in `session.json`.
- Token or agent-count estimates at prepare.
- Run-index entries or directory copies for worktree runs.
- Telling `/spec` prepares from explicit full tech debates in the usage log.
- Cause 5 (work moved to boards and conversation). `note` lets a debate feed a board proposal;
  nothing more.
- Gating `inject-context`; summing a run's tokens in code; changing `extract-decisions`.
- Matching reworded questions, decision ids, holding P2s, holding questions raised only in the
  assembled `integrator.md`, and detecting a forged `user` attribution.

## Risks & Open Questions

- **The pre-flight now lives in the first advocate** (owner ruling, 2026-12-05). `CLAUDE.md` and
  `CLAUDE_CODE_USAGE.md` point readers at Step 0; unit 3, which removes Step 0, updates them.

- **`/spec` publishes before `finalize`.** If the orchestrator skips `held-decisions` before Step 3,
  a draft PR can go up on an unanswered final-review P1; `finalize` then refuses, but after
  publication. The PR is a draft and the refusal names the question.
- **A killed role stalls the run** until it is relaunched or the run is stopped.
- **Gate strictness on `/spec`.** Its P1s now pause too: the owner's premise, but more stops in the
  command that is still in use.
- **The replay is four questions.** A pass shows the defaults are cheaper and actionable on those
  four; it does not show adoption returns.
- **Triggers and routing are prompt text.** No test fails if Claude stops offering a debate.

## Verification

Partly prompt-shaped: routing, triggers and creative quality have no test that fails when they break.

- **Pass criterion.** Across the four replays, median tokens and median distinct questions asked
  both fall versus the baseline arm, and a reviewer can act on all four treatment conclusions; a
  justified 'none' counts.
- **Baseline.** Each question re-run on this build's branch as it stands after unit 1, which adds the
  token ledger and changes no debate behavior. The original runs cannot serve: Claude Code kept no role
  transcripts that old, so their token use is unrecoverable. For each arm, an independent Claude
  reviewer, told neither which arm it reads nor what the build changes, examines its `summary.md` and
  records the hand-off it supports as `spec`, `note`, `none` or `unknown`.
- **Frozen inputs.** After unit 1 is built and before unit 2 starts, the owner freezes Q1–Q4 in
  `.private/debates-usable-replay/` (gitignored): the anonymized prompt, the game evidence the
  original had (each arm's `grounding.md`), the owner answers the original gave to blocking
  questions, the baseline and treatment Studio revisions, models and effort settings. Each arm runs
  headless: a fresh Claude Code orchestrator per question, in a copy of the game's repository as it
  stood just before the original run (no remote, no later history) with that arm's Studio installed,
  reaching the owner only through a scripted stand-in kept in the pack. A run whose transcript shows a
  read outside that copy is inconclusive. The stand-in
  gives the original's answer where an owner row there settles the question (rows the original only
  assumed do not count), gives a saved answer where an earlier ask in either arm settled it, looks a
  fact about the game up read-only in that copy, and otherwise answers once as the owner
  would from the prompt and those answers. It saves every answer it did not copy. Both arms
  therefore get the same answer to the same question. The baseline arms run before unit 2 starts, and
  they demonstrate one complete measurement on each provider route.
- **Measures.** Tokens: input (cached included, counted once) plus output, per provider attempt,
  orchestrator session excluded. In each arm, the sum over every `ended` entry in that run's
  `.roles/attempts.jsonl`, failed and concurrent attempts included. Distinct questions: distinct
  question texts the stand-in received in each arm, counted from its log.
- **Inconclusive.** A `started` entry with no matching `ended`, a `null` usage, or an unrecoverable
  question count in either arm makes that pair, and the replay, inconclusive. No question is replaced
  after results are seen.
- **Where the evidence goes.** `specs/debates-usable-eval-results.md`, created from the skeleton when
  this spec is approved. Public results carry only Q1–Q4, the measures, verdicts, observed hand-offs
  and the reviewer's judgments; private references stay in the pack.
- **Stop condition.** While that file still says `FILL_ME`, nobody may call this feature working and
  this spec stays `status: approved`.

This is complete when a second reader can recompute both medians from the eight private measurements,
trace each question count to an actual ask, and reach the same verdict from the four recorded
judgments, or name the missing evidence that makes it inconclusive.

## Build Plan

All units ship in one pull request: unit 4 makes `finalize` require `--handoff`, and the commands
that pass it are in unit 8. Units 1–7 are `/forge`-buildable in order (unit 3 reads unit 1's ledger;
unit 4 reads units 2 and 3); unit 8 touches only `.claude/commands/` and is built by hand, because
recorded `/forge` editor runs show denied writes to that directory. Docs (`README.md`,
`CLAUDE_CODE_USAGE.md`, `API.md`, the repository's `CLAUDE.md`, the bridge-doc template) ship with the
unit whose behaviour they describe.

This spec's own PR also amends `specs/enforcement-layer.md`. Unit 5 `decisions_pause_the_run` keeps
its heading; its body and criteria are replaced by one line:
`- **Dropped:** 2026-12-05 — superseded by `owner_answers_release_questions` and
`held_questions_gate_every_launch` in specs/debates-usable.md, which hold P0/P1 only and gate every
launch in debate-role.` The "Decisions pause the run" section, the "whatever its priority" key
decision (now ruling 8 above), the unscoped-run non-goal, `NOT_YET_ENFORCED` entries 2 and 3 (wording
"does not start its next agent", annotation "moved by `held_questions_gate_every_launch`") and the
"Prose that gets deleted" rows change to match this spec. This is complete when
`stats.reconcile_units` over the amended file, with no unit ids built, lists `decisions_pause_the_run`
under dropped and not under unbuilt, and the duplicate-id check passes.

### 1. `debate_role_records_token_usage` — every provider attempt for a debate role is logged with the tokens its provider reported

What gets built: usage capture in both adapters, `usage` in `debateRole`'s result, the
`.roles/attempts.jsonl` ledger written by `run_debate_role`, and replay tests over stubbed streams.

**Acceptance criteria:**
- [ ] A stubbed Claude stream whose `result` event carries `input_tokens`, `cache_creation_input_tokens` and `cache_read_input_tokens` yields an `ended` entry whose `input_tokens` is their sum, `cached_input_tokens` the cache-read value and `output_tokens` the stub's.
- [ ] A stubbed Codex stream with several `thread/tokenUsage/updated` notifications yields one `ended` entry holding the last cumulative input and output totals, with the cached subset reported and not added to the input.
- [ ] A provider failure writes a `started` and an `ended` entry with `outcome: failed` before the command exits non-zero, and a stream with no usage report yields `"usage": null` while the role still completes.
- [ ] Two concurrent `debate-role` calls for the same artifact with a stub provider leave two `started` and two `ended` entries, two distinct `attempt` ids each on exactly one `started` and one `ended`, and one published file.
- [ ] The existing `host_replay` tests pass unchanged, including session-persistence and ephemeral defaults.

**Out of scope:** summing a run's tokens in code; cost in dollars.

### 2. `owner_answers_release_questions` — only an owner's answer releases a P0 or P1, and the held list is merged and complete

What gets built: `held_decisions`, the release rule over role files and `decisions.json` rows,
duplicate merging, the `held-decisions` subcommand's output, and owner-only settled context.

**Acceptance criteria:**
- [ ] A P0 or P1 block is held unless a row has the same question text, a non-blank answer and `answered_by` `user`; rows with `assumption`, an unknown value or no `answered_by` leave it held.
- [ ] A P0 or P1 row in `decisions.json` with an assumption attribution and no role file behind it is held; P2 blocks and rows are never held and appear under `optional`.
- [ ] Blocks in `integrator-advocate_*.md`, `integrator-contrarian_*.md` and the polish file are held; a block in `integrator.md` or inside a code fence is not.
- [ ] `held-decisions` merges identical question texts into one entry listing every source and the highest priority, reports `too_broad` true exactly when 9 or more are held, and its `held` list, answers filled in, records through `record-decisions --decisions-file` and releases every entry.
- [ ] `decisions.md`'s hard-constraints table lists only owner-answered rows, and `filter_unsettled` uses the same rule.

**Out of scope:** reworded-question matching; decision ids; changing `extract-decisions`.

### 3. `held_questions_gate_every_launch` — no agent starts while an owner question is open or another role is still running

What gets built: `launch_refusal` and its lock in `run_debate_role`; `debate_mode` per scope in
`run.json`; the running condition in `held-decisions`; Step 0 folded into the first advocate's
prompt; the protocol text in `build_instruction_doc` and `scopes.py`; the ratchet rows; the docs,
including the Step 0 pointers in `CLAUDE.md` and `CLAUDE_CODE_USAGE.md`.

**Acceptance criteria:**
- [ ] With a stub provider, `debate-role` makes zero provider calls, writes no file and no ledger entry while one P1 is unanswered, while eight of nine are answered, or while the only answer is an assumption; recording owner answers lets the next launch proceed, in single-discipline, scoped studio and flat studio runs alike.
- [ ] In an `all_roles` scope, every advocate of one `S{n}-{k}` launches while its peers are running; that round's contrarians, the integrator and any next-iteration role are refused while any of those advocates or a delayed contrarian is still running, naming it.
- [ ] A two-role full run driven in its documented order (S1 in parallel, S2 one role at a time, Product before Marketing) and a flat run driven one advocate–contrarian pair at a time complete with no refusal other than held questions; a run whose `run.json` lacks `debate_mode` refuses a second parallel launch.
- [ ] An artifact with a `started` entry and no matching `ended` entry blocks every other launch until an attempt for that same artifact publishes its file; a relaunch of it that fails leaves the block in place; a record saved but not published is republished without a provider call or a gate check.
- [ ] With no file published for artifact A, a ledger of `started(A1)`, `started(A2)`, `ended(A1, failed)` makes a different role's `debate-role`, `held-decisions` and `finalize --status completed` refuse, naming A; once A2 ends and publishes a file raising a P1, the refusal moves to that held question.
- [ ] A question-mode run is never refused by the gate.
- [ ] The generated instructions and scope prompt contain no Step 0 pre-flight and no "Log P2s only", "do not pause", "State your assumption and continue", "state your assumption and proceed" or "MUST surface at least 1 decision point"; they tell the first advocate to open with its open questions and every role not to raise what `decisions.md` or the repository answers; `ENFORCED` carries both pause rules with those phrases as `retired_prose`, and `NOT_YET_ENFORCED_COUNT` drops by two.

**Out of scope:** gating `inject-context`; detecting a forged `user`; the orchestrator's batching (unit 8).

### 4. `finalize_records_the_handoff` — every finalized debate states its next step, and a held run can only stop

**Acceptance criteria:**
- [ ] `finalize` without `--handoff`, for any status, or with a missing or blank `## Hand-off` section in `summary.md`, exits non-zero and leaves `run.json`, the index and the run log unchanged.
- [ ] While a P0/P1 is held or a role is running, `--status stopped --handoff none` succeeds and `completed`, `abandoned`, `PENDING`, a free-form status, or `stopped` with `spec` or `note` each exit non-zero with nothing written.
- [ ] Success stores `{"kind", "text"}` under `handoff` in `run.json`, and a stopped run records the iterations its artifacts show (0 with no role file).
- [ ] A design-run fixture finalized with `spec` prints exactly one `/spec "<first line>"` invocation and the summary's absolute path; a `/spec` run fixture finalized with `note` whose section holds a PR URL and "Review this draft PR." prints them exactly once and no `/spec` invocation.
- [ ] The generated instructions' summary and finalize steps include `## Hand-off` and `--handoff`, `API.md` documents the flag and `held-decisions`, and the existing finalize tests pass with `--handoff` added.

**Out of scope:** posting notes; a hand-off field in `session.json`.

### 5. `lite_depth_at_prepare` — a debate can run its alignment scope only and end there

**Acceptance criteria:**
- [ ] `prepare --depth lite` records only the first configured scope with `min(its max_iterations, --max-iterations)` iterations and `depth: "lite"`; omitting `--depth` produces today's scopes and `depth: "full"`.
- [ ] `--depth lite --no-scopes` exits non-zero naming both flags, and `inject-context` refuses a scope not listed in `run.json`.
- [ ] A lite single-discipline run's `instructions.md` ends on the closing contrarian, `held-decisions` and `summary.md`, with no Implementer step or `implementation.md`; a full run still has both, with `held-decisions` before the Implementer.
- [ ] A lite studio run's instructions give both integrator roles the S1 files and name no `S2-brief.md` or polish file.
- [ ] The usage line carries `depth=` as a seventh field, `_parse_usage_log` still counts lines without it, and text and `--json` output report the depth.

**Out of scope:** shrinking the role pack.

### 6. `worktree_prepares_count_in_main` — a run prepared in a worktree is counted once, in the main checkout

**Acceptance criteria:**
- [ ] In a real `git worktree`, `prepare` adds exactly one line to the main checkout's usage log and none to the worktree's, in both the Studio source layout and an installed layout.
- [ ] `prepare` in the main checkout writes its local log as before.
- [ ] When git fails, the repository is bare, the matching directory is missing, or the main log cannot be created or opened, the line goes to the local log and `prepare` exits 0.
- [ ] When the write to an opened main log fails, `prepare` prints a warning on stderr and no line is added to the local log.

**Out of scope:** copying run directories or index entries.

### 7. `design_debates_start_from_evidence` — design debates argue from supplied game evidence and judge novelty before their verdict

**Acceptance criteria:**
- [ ] For phase `design` outside question mode, `debate-role` refuses before any provider call when `grounding.md` is missing or blank, and otherwise the provider prompt contains its text under the evidence heading.
- [ ] The design advocate's text allows "nothing here is worth building" with reasons and asks for a specific outside comparison, with no reference count.
- [ ] The design contrarian's text places the `Novelty:` assessment before the final `VERDICT:` line and says a reasoned "nothing worth building" may be approved; a fixture contrarian file ending that way yields its verdict from `extract_verdict`.
- [ ] Both texts are emitted with a repository persona override in place, are absent for other phases and question mode, and pass the vendor-neutrality test.

**Out of scope:** parsing novelty; Studio reading boards itself.

### 8. `debate_commands_route_and_hand_off` — built by hand: the commands offer a debate for the right questions, run lite, batch, gate their last step and hand off

**Acceptance criteria:**
- [ ] The `run-phase.md` and `run-studio-phase.md` descriptions name "should we build this" and "what makes this fun" as triggers and offer no other; `spec.md` Step 1 offers `/run-phase --phase design` for those questions once and lets the owner insist on a spec.
- [ ] Both debate commands pass `--depth lite` unless the owner passed `--depth` or `--no-scopes`, `run-phase.md` has no implementer step for a lite run, the studio lite flow ends in the integrator pair over S1, and no command has a separate pre-flight pass.
- [ ] All three commands launch an `all_roles` round's roles together, handle a refusal by waiting on running roles, asking every held question with the optional P2s in one batch, asking the breadth question first when `too_broad` is true, and recording answers as the owner's; none says a P1 proceeds on an assumption.
- [ ] All three commands run `held-decisions` after their last agent and handle it the same way before the implementer, the `/spec` synthesis and pull request, or `summary.md`.
- [ ] The design flow writes `grounding.md` from a board region read or game files before the first launch, and every finalize step passes `--handoff` with a `## Hand-off` section: `spec.md` passes `note` with the PR URL and "Review this draft PR." (or `stopped`/`none` when cancelled), and no step tells the agent to post a note.

**Out of scope:** any change outside `.claude/commands/`.
