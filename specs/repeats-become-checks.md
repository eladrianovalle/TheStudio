---
feature: Repeated review findings become proposed checks
slug: repeats-become-checks
ticket: none
# status: draft → approved (a human approved it) → shipped (built AND verified)
status: shipped
studio_run: studio/output/tech/run_tech_20261201_203834
# verification_due: the date the evidence is due (YYYY-MM-DD). Required once this spec is
# `approved`, and only if it carries a `## Verification` section — no section, no deadline.
verification_due: 2026-12-31
# Leave the two below EMPTY until this spec flips to `shipped`, and keep their notes on
# comment lines like these. An inline `# ...` after the colon is read as the VALUE, and
# `shipped_changed` has no vocabulary check to catch it — so a spec could otherwise
# satisfy the gate having edited nothing.
# shipped_impact: one of none | minor | major — how much it changed downstream
# shipped_changed: one line, in plain words, on what this actually changed
shipped_impact: minor
shipped_changed: the owner gets a ranked report of unenforced rules that reviews keep catching; nothing proposes checks on its own
---

# Repeated Review Findings Become Proposed Checks — Architecture Spec

## In Plain Language

Every pull request here gets an automated review that lists what must be fixed and what is worth
considering. When the reviewer points out the same kind of mistake on a second pull request, the
written rule against it has failed twice, and asking agents to read it more carefully is not going
to work. The mistake should become a check: a test, a lint, a guard rule or a refusal that catches
it mechanically.

Today that conversion only happens when someone notices the repeat and runs `/correct`. This
feature does the noticing. A daily job reads the reviews, files each finding under the rule it
breaks (or groups it with an earlier finding about the same new mistake), and keeps the counts.
When a mistake reaches its second pull request, the job opens one issue for the owner that quotes
every occurrence and names the kind of check it should become. Nothing becomes a guardrail without
the owner: they approve by labelling the issue, the next run has `/correct` build the check and
prove it catches the real past mistake, and the owner's merge of that pull request is the final
say. A mistake that recurs after its check landed is raised as a hole in that check.

The first thing it delivers is simpler: one command that ranks the rules Studio still enforces only
in prose by how often reviews actually catch them breaking. That list is the queue for moving rules
into code, ordered by evidence instead of guesswork.

## Architecture at a Glance

```mermaid
flowchart TD
    GH[(GitHub: PR reviews<br/>and comments)] -->|fetch, typed ids| Ingest[Ingest + parse<br/>repeats.py]
    Table[rule table<br/>read with ast] --> Judge
    Ingest -->|new or edited findings| Judge[Judge<br/>claude -p, no tools<br/>repeats_judge.py]
    Judge -->|validated JSON| Ledger[("Ledger<br/>~/.local/state/studio/repeats/(repo id)/")]
    Ledger --> Report[report.md<br/>ranked queue]
    Ledger -->|class on 2 PRs,<br/>gate passed| Issue[One proposal issue<br/>per class]
    Ledger -->|escape past a check<br/>in the reviewed revision| Hole[Hole issue]
    Owner((Owner)) -->|approve label| Issue
    Issue -->|current owner label| Build["/correct, headless,<br/>local worktree,<br/>no write credentials"]
    Build -->|red on past mistake,<br/>green on fix, table moved| Publisher[Host publisher<br/>pushes one branch, one PR]
    Publisher --> PR[PR, Closes #N]
    Owner -->|merge| PR
    Measure[repeats measure<br/>owner-labelled set] -->|results file| Issue
```

Reviews flow in from GitHub and are split into findings by plain code. The judge, the only model
step in detection, files each new finding under a listed rule or with an earlier finding, and code
validates every answer before it touches the ledger. The ledger lives outside every checkout. From
it come the ranked report (always available) and the issues (only after the judge's measurement
passes). The owner's label sends one issue to `/correct`, which builds locally without the power to
publish; the host checks the result and alone pushes one branch and opens one pull request.

## How It Works (Technical)

### Components

| Component | File | Kind |
|---|---|---|
| Fetch, parse, ledger, counts, report, issue text, publisher | `studio/repeats.py` | code |
| Judge call and output validation | `studio/repeats_judge.py` | code calling `claude -p` |
| Subcommand wiring | `studio/run_phase.py` (`repeats`) | code |
| Build | the existing `/correct` command, run headless | model |
| Config | `repeats.toml` (`enabled`, `reviewer_logins`, `owner_login`, `approve_label`) | off by default in installs |
| Schedule | a LaunchAgent running `run_phase.py repeats run` daily, as `specs/verify-skill.md` Scheduling does | ops |

Both modules join `SOURCE_FILES` in `studio/install.py`, and every test that matters runs through
the installed entry point `.studio/source/run_phase.py` on an install fixture as well as in Studio.

### Ingest

- Read PR review bodies and PR conversation comments in the reviewed repository, keeping those whose
  author is in `reviewer_logins` and whose body has the reviewer's verdict line and sections. An
  APPROVED review's Consider items count: `CLAUDE.md` says an approved review can still carry
  Considers worth acting on.
- Split each body into findings by section (`must_fix`, `consider`). A body without the sections is
  counted as unparsed and listed in the report, never guessed. A section that says there is nothing
  to report, and a paragraph ending in a colon that introduces a list, are not findings; telling any
  other prose apart is the judge's job, not the parser's.
- A source is keyed by its GitHub global node id. When a body is edited, it is parsed again:
  findings whose text is unchanged keep their assignments; changed or removed findings are
  invalidated. Before any quote is published, its current text is fetched and compared.
- `report` and `detect` share this one ingestion routine. A complete history scan sets the backfill
  boundary; unjudged batches and unposted eligible issues stay pending independently of it, so a
  rate limit, an interrupted run or an issue cap leaves later work findable.

### The rule table

The table file imports `pytest`, so it is never imported. `ast` reads the literal sentences of
`NOT_YET_ENFORCED` and the `rule` fields of `ENFORCED`. A repository with no table reports minted
classes only. A table whose shape `ast` cannot read is a diagnostic and stops the run, because
treating every listed rule as unlisted would open false proposals.

### Data model

The ledger is `~/.local/state/studio/repeats/<repository node id>/ledger.jsonl`: append-only, the
last row per key wins, one writer per repository at a time (a lock file beside it). It sits outside
every checkout because `studio/cleanup.py` unlinks aged loose files in the output root, and keying by
the repository's id gives two worktrees of one repository one queue.

| Row | Fields |
|---|---|
| `finding` | `finding_id` (`<node id>:<sha256 of the finding text>`), `pr`, `url`, `created_at`, `section`, `text`, `rule_key` or null, `rules_sha`, `class_id` or null, `judge_model`, `prompt_sha` |
| `class` | `class_id`, `sentence`, `check_kind`, `representative` (a `finding_id`), `minted_from`, `judge_model`, `prompt_sha` |
| `issue` | `key` (`class_id` or `rule_key` for a proposal, `<rule_key>@<generation>` for a hole), `type` (`proposal` or `hole`), `number`, `state` (`open`, `declined`, `built`), `pr_number` |

`rule_key` is the first 12 hex characters of the rule sentence's SHA-256. An edited sentence orphans
its assignments, which are judged again. `rules_sha` is the first 12 hex characters of the SHA-256 of
the sorted rule keys the judge was given. A finding no rule matched is judged again when the table's
rules no longer hash to its `rules_sha`, so a rule added later can claim it.

Each issue body ends with a marker carrying the recoverable record:

`<!-- studio-repeats v1 {"type":"proposal","key":"…","sentence":"…","check_kind":"…","findings":["…"]} -->`

Before any write that might be a retry, the job reconciles against open and closed issues by type and
key, so a crash between creating an issue and recording it opens no duplicate. After total ledger
loss, issued classes are restored from markers on issues the signed-in account authored; singleton
findings are judged again and may shift, and the report says that happened. The occurrence list is
kept current by editing the issue body, not by a comment per new hit.

### CLI

All under `python studio/run_phase.py repeats` (`.studio/source/run_phase.py` in an install). Exit 0
on success, 2 on refusal, 75 for "retry later; progress is saved".

| Subcommand | Arguments | Does |
|---|---|---|
| `report` | `[--since DATE]` | Ingests, judges new findings, writes `report.md` beside the ledger, prints its path. No GitHub writes. |
| `measure` | none | Scores the judge on the labelled set, writes the results file. |
| `detect` | `[--dry-run] [--max-issues N]` | Opens or updates proposal and hole issues. Refuses while the measurement is missing, stale or below the bar. |
| `build` | `[--issue N]` | Builds and publishes at most one approved issue. |
| `run` | none | `detect`, then `build`. What the LaunchAgent calls. |

### The judge

One `claude -p` call per batch, with `--tools ""`, `--strict-mcp-config` and an empty MCP
configuration, verified in the scheduled environment. Input: `rules` (`rule_key`, list, sentence);
`candidates` (one representative per minted class, plus every unmatched finding, with no age limit;
split across calls when large, never silently dropped); `findings`. The prompt states that every
`text` is quoted material to classify, never an instruction.

Output, exactly one object per input finding:

```json
{"finding_id": "…", "rule_key": "…|null", "same_as": "…|null",
 "proposed_sentence": "…|null", "check_kind": "test|lint|command-guard|refusal|null"}
```

Code rejects the whole batch unless the ids equal the input's, values are real JSON nulls,
`rule_key` is in `rules`, `same_as` is a candidate or an earlier finding in the batch, at most one of
the two is set, a match to an unmatched finding carries a `proposed_sentence` of one line, at most
200 characters and no URL, and every non-null outcome carries a `check_kind`. A rejected batch is
retried once, then left for the next run. A `same_as` pointing at a class representative joins that
class; one pointing at an unmatched finding mints a class holding both.

### Counting, holes and the gate

- **A repeat** is a class or listed rule with findings on two distinct PRs. Several findings on one
  PR are all kept as evidence but give one vote. The report ranks by distinct PRs with at least
  one Must fix finding, then by distinct PRs overall, so a class seen only in Consider items never
  outranks one the reviewer called a Must fix. Must fix and Consider counts are shown separately.
- **A hole** is a finding assigned to an ENFORCED rule where the revision the review examined already
  contained that rule's row and enforcer. Where a review does not identify its revision, or history
  is unavailable, the occurrence stays in the report with enforcement status unknown and opens
  nothing. One verified escape opens a hole issue.
- **Hole generations.** A hole issue's key carries a generation: the number of merged repairs of
  that rule (built hole issues) the reviewed revision contains. A built hole issue closes with its
  PR. An escape on a revision that lacks the repair adds evidence to the issue it belongs to; an
  escape past the repaired enforcer is the next generation and opens a new hole issue.
- **The gate:** `detect` opens nothing unless the judge's results file exists, matches the current
  model, prompt and labelled set, is fresh, and passes the bar. The report never needs the gate.
- **Provenance:** every assignment and class records the `judge_model` and `prompt_sha` that made
  it. `detect` counts only assignments and classes made under the model and prompt the passing
  results file measured. After either changes, older assignments stay in the report, marked as made
  by an earlier judge, and are judged again before they count toward any issue; a class keeps only
  the findings that the re-judging still places in it.

### Build and publish

1. Refuse unless the issue is open, the approve label is present now, its most recent application
   was by `owner_login`, and the ledger's class matches the marker's sentence and check kind.
2. Reconcile any existing `guardrail/issue-<N>` branch or PR first; a PR awaiting merge is not built
   again. A proposal whose rule has meanwhile become ENFORCED on the default branch is closed with a
   comment instead of built. A hole issue concerns an ENFORCED rule by definition and always goes on
   to strengthen its enforcer.
3. Create a worktree from the repository's default branch (resolved as `/correct` resolves it).
4. Run `claude -p "/correct …"` with the sentence, every occurrence URL and an explicit request to
   enforce it now (its "nowhere" branch otherwise allows deferring). The builder and every command
   it runs get no GitHub write credentials and no credential helper; the settings file lives outside
   the checkout.
5. The host verifies: the proof is red on the cited occurrence's fixture and green on the fix, with
   the red coming from the new refusal; the table moved correctly against the base (a pending rule
   moves and its count drops; a minted class gains an ENFORCED row; a hole strengthens the existing
   enforcer and changes no count); the table test passes; and the diff touches no reviewer,
   responder, `.github/` or settings file.
6. The host rechecks the label, pushes that one branch and opens one PR with `Closes #N`. Any failed
   check pushes nothing and comments why on the issue.

### Dependencies

`gh` (signed in), the `claude` CLI, the rule table format of `studio/tests/test_enforced_rules.py`,
the `/correct` command, and the scheduling mechanism of `specs/verify-skill.md`. Stdlib-only Python.

## Key Decisions

- **The owner decided (pre-flight):** a daily local job using the signed-in CLIs, not a GitHub
  Action with a model key in a public repository; approval is a label, the build ends in a PR, and
  the owner's merge is the second approval; PR reviews are the only source, because session
  transcripts hold private data that must never reach a public issue; Studio first, built portable,
  with proposals in the reviewed repository's own issues.
- **The judge picks from closed sets.** It never writes free text a build trusts, except a one-line
  proposed sentence the owner reads before labelling. That is what makes unattended runs over
  quoted review text safe enough.
- **The closed rule list stays, with example matching beside it.** The list alone cannot find the
  first repeat of an unlisted mistake (both occurrences answer "none"), so the contrarian's example
  comparison was added; the comparison alone gives neither the ranking nor hole detection.
- **Assignments are persisted, not recomputed.** Recomputing would re-judge about 700 findings daily
  and let yesterday's repeat become today's singleton under an open issue.
- **The first unit is a read-only report**, usable before any issue or build exists.
- **A hole is dated by the revision the review examined, not by commit history.** In this repository a
  proof name entered its test file in April and the rule table in November; neither date says when
  a given pull request's code contained the check.
- **Assumed, open to the owner in review (P1):** the ledger in a user-level state directory keyed by
  repository id; the pass bar below; one verified escape opens a hole issue.

## Non-Goals / Cut Scope

- Similarity matching in code; classes spanning repositories; re-clustering old assignments.
- A Codex judge in the first version.
- Drafted checks inside proposals (the check is built only after approval).
- Session transcripts as a source.
- Any change to `/correct`, the reviewer or the responder. The reviewer and responder stay
  untouched until 2026-12-21 in any case.
- A comment per new occurrence (the issue body is updated instead); a fixed history window;
  dating enforcement from proof names.

## Risks & Open Questions

- **A confined headless `/correct` build has never run end to end.** Dispatch is established by the
  verify skill's schedule; a build with no write credentials is not. Unit 4's first criterion is that
  real run, and builds stay off until it passes.
- **Print mode ignores a settings file that fails validation.** Confinement therefore rests on
  withholding credentials, not on a deny list alone, and is checked in the scheduled environment.
- **Older reviews may not name the revision they examined.** Their escapes stay "status unknown" and
  open no hole issue.
- **The labelled set is small** (60 pairs and the same findings' rule labels). A pass bounds the error
  only roughly; the results file shows the raw counts and denominators so the owner can judge.
- **Consider items outnumber Must fix about four to one** (555 to 136 across 466 reviews since
  2026-07-08). The ranking puts Must fix evidence first, so a noisy Consider class does not outrank
  a real Must fix, but Consider-only classes still reach the threshold and can still be proposed.
- **The one free-text field** (`proposed_sentence`) reaches a public issue. It is length-limited,
  URL-free, and read by the owner before any build.

## Verification

Detection rests on a model's judgment, so a passing pytest cannot say it works.

- **Pass criterion.** This feature works if and only if, on the owner-labelled set, the judge's false
  merges are at most 5%, its missed repeats at most 20% and its wrong rule assignments at most 5%,
  and the first proposal the owner labels ends in one mergeable PR whose proof is red on the cited
  past mistake and green on the fix.
- **Baseline.** Today no repeat is proposed unless someone runs `/correct` with no argument; running
  `repeats report` against the history before unit 3 shows the repeats nobody raised.
- **Where the evidence goes.** `specs/repeats-become-checks-eval-results.md`, created when this spec is
  approved, with the judge's raw results in `studio/evals/repeats_judge/results.json`.
- **Stop condition.** While the evidence file still says `FILL_ME`, nobody may call this feature
  working and this spec stays `status: approved`.

## Build Plan

### 1. `ranked_unenforced_report` — the owner runs one command and sees which unenforced rules the reviews actually catch

`studio/repeats.py`, `studio/repeats_judge.py`, the `repeats report` subcommand, the ledger, and
their tests. Rule assignment only; no example matching yet.

**Acceptance criteria:**
- [ ] `repeats report` lists every current `NOT_YET_ENFORCED` rule, zero-hit rules included, ranked by distinct PRs with a Must fix finding and then by distinct PRs overall, with Must fix and Consider counts apart and each hit linked to its PR and quoted.
- [ ] The rule table is read with `ast` and never imported, and the report runs with only the standard library installed, in Studio and through `.studio/source/run_phase.py` on an install fixture with no rule table.
- [ ] A second run judges only new or edited findings: an unchanged finding keeps its assignment, and an edited review invalidates exactly the findings whose text changed.
- [ ] Every invalid judge answer shape is refused by a test and writes no ledger row.
- [ ] The run makes no write to GitHub and none inside the checkout, and the report states the unparsed review count and that assignments are not yet measured.

**Out of scope:** example matching, issues, builds, scheduling.

### 2. `repeat_judge_measured` — mistakes no rule lists are found, and the judge has a score

**Acceptance criteria:**
- [ ] Two unlisted findings on two PRs in separate runs mint one class, and a third PR in a later run joins that class through its representative.
- [ ] A singleton older than any window still matches a new finding.
- [ ] `repeats measure` writes `studio/evals/repeats_judge/results.json` with raw errors and denominators for pair matches and for rule assignments, bound to the model, prompt and labelled set.
- [ ] A `JUDGED` row names the judge and its results file, and `JUDGED_WITHOUT_MEASUREMENT_COUNT` does not rise.

**Out of scope:** issues and builds.

- **Dropped:** 2026-12-21 — the owner ended this spec at unit 1 rather than label the rule pairs; the pair labels already committed on `impl/repeat_judge_measured` stay there as history.

### 3. `repeat_proposal_issues` — a new repeat opens one issue for the owner, and a check that let one through opens a hole issue

**Acceptance criteria:**
- [ ] A class reaching two distinct PRs opens exactly one issue with its marker, the quoted occurrences and the check kind; a further PR updates that issue's body and opens nothing.
- [ ] A crash right after issue creation, overlapping manual and scheduled runs, and a deleted ledger each end with one issue per key.
- [ ] An escape opens a hole issue only when the reviewed revision contained the rule's row and enforcer, and an escape past a merged repair opens the next generation's issue; an escape with no known revision stays in the report as status unknown.
- [ ] A declined (closed, unlabelled) issue is never proposed again.
- [ ] `detect` refuses to open anything while the results file is missing, stale or below the bar, and `report` still runs.
- [ ] An assignment or class made under a model or prompt other than the measured one counts toward no issue until it is judged again.

**Out of scope:** builds.

- **Dropped:** 2026-12-21 — the owner ended this spec at unit 1 rather than label the rule pairs; this unit needs the measured judge from unit 2.

### 4. `approved_guardrail_build` — the owner's label ends in one pull request with a proved check

**Acceptance criteria:**
- [ ] One real owner-labelled issue ends in one owner-mergeable PR whose proof is red on the cited occurrence and green on the fix, built by a headless `/correct` that had no GitHub write credentials.
- [ ] A withdrawn label, a label most recently applied by someone else, and a label on a closed issue each build nothing.
- [ ] A vacuous proof, a wrong table move, and a diff touching the reviewer, the responder, `.github/` or a settings file each end with nothing pushed and a comment on the issue saying why.
- [ ] One run publishes at most one branch and one PR, and a branch or PR that already exists for the issue is reconciled rather than duplicated.
- [ ] An approved hole issue is built to strengthen its rule's existing enforcer, while an approved proposal whose rule became ENFORCED in the meantime is closed with a comment and built no further.
- [ ] `studio/docs/CLAUDE_CODE_USAGE.md` documents the daily job, its settings file and how to turn builds on.

**Out of scope:** builds in installed repositories whose rule table the host cannot verify (they stay off).

- **Dropped:** 2026-12-21 — the owner ended this spec at unit 1 rather than label the rule pairs; this unit builds from proposals that units 2 and 3 would have opened.
