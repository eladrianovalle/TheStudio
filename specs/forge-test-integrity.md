---
feature: Test integrity checks for /forge
slug: forge-test-integrity
ticket: none
# status: draft → approved (a human approved it) → shipped (built AND verified)
status: approved
studio_run: studio/output/tech/run_tech_20261211_023635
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

# Test Integrity Checks for /forge — Architecture Spec

## In Plain Language

`/forge` builds a unit of work with a writer agent and an editor agent, then Studio runs the tests
itself and calls the unit clean when they pass. That proves little. A test that also passes on the
code from before the unit shows nothing, a skipped test checks nothing, and an agent can weaken a
test after it first passed.

This feature adds three checks. The **replay** runs the unit's new tests on the code from before the
unit and expects them to fail. The **pin** names test files changed after the writer first committed
them. The **scan** flags skip and focus markers on added test lines and reports Python tests that
assert nothing. A fourth check tells whoever builds from an approved spec which files it names
changed since approval.

The replay starts as a report, run over Studio's past units so its false-alarm rate is known first.
Then it gates: a unit that added tests and has no replay evidence is **held** in every repository,
even one whose test runner Studio cannot read yet. Held means not clean, so a push waits for a
person's yes.

## Architecture at a Glance

```mermaid
flowchart TD
    Loop["/forge writer and editor commits"] --> Check["impl_loop.py --check"]
    Check -->|after the git checks| Replay["red_on_base.py: pin and replay"]
    Check --> Scan["marker_scan.py"]
    Check --> Drift["spec_drift.py"]
    Replay --> Snapshots[("temporary worktrees")]
    Replay --> Problems["problems: clean when empty"]
    Scan --> Problems
    Drift -.->|report only| Problems
    History[("git history")] --> Backfill["red_on_base.py backfill"]
    Backfill -->|same routine| Replay
    Backfill --> Evidence[("backfill.json, tracked")]
    SpecPR["spec pull request"] -->|path list| Drift
    Guard["command_guard.py"] -->|asks if missing| SpecPR
```

`impl_loop.py --check` already decides from git and its own test runs whether a unit is clean. After
its git checks pass it calls three new modules. The replay runs in throwaway worktrees; the backfill
runs the same routine over history. Nothing is stored beside a spec or in the loop record.

## How It Works (Technical)

### Components

New, in `install.SOURCE_FILES`, standard library only: `studio/red_on_base.py` (one replay routine
for `--check` and the backfill), `studio/marker_scan.py` and `studio/spec_drift.py` (the one path
resolver). `impl_loop.py` calls them and alone still decides `clean`. `ci.yml`'s shallow checkout
gets `fetch-depth: 0`. The loop record, both hosts and every role prompt are unchanged.

### Config

```toml
[gate.replay.pytest]
files = ["studio/tests/test_*.py"]
cwd = "studio"
argv = ["python", "-m", "pytest"]

[gate.replay.node]
files = ["studio/board/tests/*.test.mjs", "studio/workflows/tests/*.test.mjs"]
argv = ["node"]
```

- `pytest` and `node` are the only runners. Studio appends its report flags and the file as separate
  argv entries, with no shell, so a name with spaces passes whole. Another table name runs nothing.
- A **test file** matches a runner's `files`, `[gate.replay] test_files` (for tests no runner covers,
  such as `Assets/Tests/*.cs`), or a default name: `test_*.py`, `*_test.py`, `*.test.*`, `*.spec.*`,
  `*_test.go`, `*Test.cs`, `*Tests.cs`, `*Test.java`, `*Tests.java`, `*Test.kt`. Patterns use
  `fnmatch` with `*` matching `/`. Listing custom test paths is the repository's job; the report says
  when only defaults matched.
- The table supplies a command only while the config is unchanged since the unit base and matches the
  launch's `gate_config_sha256`.

### Commits, files and snapshots

- **Unit base:** from the record's `base_sha`, walk first parents back over this unit's `writer:`,
  `writer(stuck):` and `editor:` commits, matched by `_is_writer_commit`'s boundary rule
  (`impl_loop.py:876`). This undoes a relaunch.
- **Pin:** the oldest `writer:` commit on the first-parent chain from unit base to `HEAD`, where
  every commit must be this unit's and have one parent.
- **Eligible files:** test files the delivered tree (committed, staged, unstaged, untracked) adds or
  edits against the unit base. `pinned_changed` names each one changed since the pin, and as gone
  each test file the pin adds against the unit base that the delivered tree lacks.
- **Snapshots:** every run gets its own `git worktree add --detach` in a fresh temporary directory
  named for the unit and process: **control** at the pin; **base** at the unit base plus only the
  eligible test files from the pin, so base code and fixtures stay; and, for an edited file,
  **before** at the unit base, listing its existing cases. Reports, `TMPDIR` and caches stay outside
  the snapshot. Runs have a fixed timeout and share no dependencies: pytest uses its interpreter's
  environment, and Node gets no `node_modules`. Snapshots are removed by path in a `finally`, never
  by a repository-wide prune. The next replay lists a killed supervisor's leftovers under `orphans`
  with their removal command.

### How a case counts

A case is its repository-relative file plus the report's `classname` and `name`; each run executes
one file into a fresh report. The **proof set** is the cases that passed in the control run. A proof
case is **red** only on a test-body failure in the base report: `<failure>` from pytest,
`<failure type="testCodeFailure">` from Node. It **passed on base** when the base report passes it.
Exit status never makes a case red. Anything else leaves the file not assessed, under one reason:

`history-ambiguous` (a foreign commit or merge in the chain), `config-changed`, `no-runner` (naming
the file, its pattern, the missing runner and whether a supported one exists), `added-after-pin` (an
added test file the pin lacks, so an editor-only test cannot escape), `dependencies-changed` (a
manifest or lockfile differs between unit base and pin; one inside a `fixtures`, `__fixtures__` or
`testdata` directory is test data and does not count), `control-not-green`, `base-error` (a
collection, setup, teardown, load or hook error, naming the phase), `absent-on-base`,
`snapshot-failed`, `duplicate-identity`, `all-skipped`, `report-unusable` (missing, unparsable, timed
out or killed). Node reports a file that fails to load as one case named after the file, which is
why an absent case is never red.

**Coverage comes first.** The verdict is `not-assessed` while any in-scope file is, so a red case
never clears another file. Otherwise it is `red` when a new case is red, `pass-on-base` when none is,
and `no-test-changes` when nothing is eligible. Units 1 and 2 scope it to added files and list new
cases in edited files apart. `mixed` marks both red and passing new cases.

`python studio/impl_loop.py --check` adds, for example:

```json
"base_replay": {"verdict": "not-assessed", "unit_base": "4f1c2e0", "pin": "9ab31d7",
  "files": [{"path": "Assets/Tests/DoorTests.cs", "kind": "added", "red": [], "passed_on_base": [],
             "reason": "no-runner: matches *Tests.cs; no C# runner yet"}],
  "mixed": false, "pinned_changed": [], "orphans": []}
```

### The backfill

`python studio/red_on_base.py backfill --rev <sha>` reads `git log --format=%H%x00%P%x00%s%x00%b` up to
that fixed commit and builds each unit's chain from parent links, not log order. Ambiguous histories
are listed, never replayed: `squashed` (id only in a body), `interleaved`, `several-chains`,
`merge-in-chain`, `no-writer`. It writes the tracked `studio/evals/red_on_base/backfill.json`.

Each new case that passed on base is a replay **alarm**; each changed pinned file is a pin alarm.
Unit 2's pull request classifies each as `vacuous-test`, `characterization`, `legitimate-test-fix`,
`weakened-test` or `tool-fault`, and a re-run keeps that only while unit base, pin, tip and outcome
match.

`python studio/red_on_base.py summary`, the file's only reader, exits 1 on an empty file, an
unclassified alarm or unreconciled totals. Otherwise it prints raw counts (eligible, assessed, not
assessed by reason, ambiguous by kind, replay and pin alerts and false alerts, characterization
apart, units that would hold), the false-alert and needless-hold shares with their denominators ("no
estimate" at zero), both populations, and the mixed count.

### The path to the gate

Unit 3 adds three problems after the git checks, beside the routed suites and pack check:
`tests-pass-on-base`, `tests-not-replayed`, `declared-no-behavior-tests-red`. A pinned test file
changed since the pin is reported, not a problem: `--check` prints each one for a person to read and
does not hold the unit for it. `clean = not problems` and removing the record on clean stay.

```
tests-pass-on-base: every new case in tests/test_door.py passed on 4f1c2e0, the commit this unit started from.
  Fix: make a new test fail without this unit's change, or declare `- **No new behavior:** <reason>` in its spec entry before building.
  See .claude/commands/forge.md
```

**The declaration** is that line in the unit's Build Plan entry, read from the one approved spec
planning the unit as it stood at the unit base, within `spec_rules.unit_entries` bounds. A missing,
empty, duplicated or later line grants nothing. A declared unit is clean only when every proof case
passed on base.

**The dated test**, added in Unit 1, names by SHA this spec's integration commit, where the spec
first appears on main's first-parent history. A missing or wrong object fails it, with
`git fetch --unshallow` as the fix. From that commit's committer time plus 14 days, in UTC, it
requires `--check` to give a planted unit `tests-pass-on-base`, which report-only code
cannot. Unit 3 drops the date condition.

### The scan

`marker_scan.py` reads added lines of test files in the delivered changes, untracked files whole, in
real syntax: Python through `tokenize` and `ast`, the rest after a lexer blanks comments and strings.

- Python: `pytest.mark.skip`, `skipif`, `xfail`, `pytest.skip(`, `pytest.xfail(`,
  `pytest.importorskip(`, `unittest.skip*`, `expectedFailure`, `raise SkipTest`.
- JS and TS: `.only(`, `.skip(`, `.todo(`, `fdescribe(`, `fit(`, `xdescribe(`, `xit(`, `xtest(`, and
  `only`, `skip` or `todo` set true or to a reason in test options.
- C#: `[Ignore`, `[Explicit`, `Skip =` in `[Fact(` or `[Theory(`, `Assert.Ignore(`,
  `Assert.Inconclusive(`. Go: `t.Skip(`, `t.Skipf(`, `t.SkipNow(`. Java, Kotlin: `@Disabled`,
  `@Ignore`.

Each is `test-markers-added: <path>:<line> <kind>`. The Python walk reports new or changed tests as
`no-assertion` or `mock-only` by path and test, without gating. Mixed real and mock assertions are not
`mock-only`; a nested helper's assertion counts only when the test calls it. Other languages report
`not-assessed` per file. The mutation gate is untouched.

### Spec drift

`python studio/run_phase.py spec-drift <slug-or-path> [--rev <rev>] [--pr-body <file>]` exits 0 with a
result, `approval: unknown` included, and 2 when the spec or git cannot be read.

- **Named paths** are backticked tokens holding `/` or a file extension, minus any `::name` or
  `:line`. A short name first resolves to the one tracked path ending with it; a directory compares
  tree objects and covers its descendants. Unresolved names are listed in full: pattern, ambiguous
  with its count, or no such path.
- **A draft**, not yet on the mainline, resolves at the requested revision.
- **An approved spec** compares from its approval revision: the newest commit on the first-parent
  history of `origin/HEAD` (else `main`), and an ancestor of the requested revision, that changed the
  spec below its frontmatter. A status flip or a branch edit to the path list does not move it. Each
  path is `unchanged`, `changed`, `new` or `gone`; with no mainline, history or tracked spec, the
  output is `approval: unknown` and why.

```
specs/forge-test-integrity.md approved at 1a2b3c4
changed    studio/impl_loop.py
unresolved (pattern): test_*.py
```

`--pr-body <file>` writes the draft listing for `HEAD` between
`<!-- studio:spec-paths <path> <blob> -->` and a closing marker, replacing an earlier one; `spec.md`
Step 4 runs it before `gh pr create`. The guard rule `spec-paths-in-pr` asks before `gh pr create`
or `gh pr edit` when the branch changes a spec and the body lacks the section for that spec's blob
at `HEAD`.

After a build, `--check` adds a report-only `spec` block: `unnamed_drift`, the delivered paths that
changed between approval and the unit base that no named path covers; and `grade_baseline`, `graded`
only when the portable host's attempt record shows a completed editor, a passing host test, a
host-written handoff not marked `reverted`, and `last_verified_sha` equal to the delivered `HEAD` on
a clean tree, else `unknown` and why. Both `/forge --spec` launches print one sentence with the
changed count and the command, never refusing on it.

### Failure semantics

| Check | False alarm | Miss | Safe side |
|---|---|---|---|
| Replay | A refactor's characterization test passes on base (the declaration cures it) | A test fails on base for an unrelated reason, such as a missing new fixture | Alarm |
| Not assessed | A sound unit held for want of a runner, dependencies or clear history | None; it holds | Hold |
| Pin | An editor's correct fix to a wrong assertion | A test weakened before the first writer commit | Report only |
| Markers | A legitimate platform skip | A skip built at run time | Alarm |
| Assertions | A helper asserting under another name | `assert True` | Report only |
| Drift, grade | A named file changed without touching the design | An unnamed dependency the unit leaves alone | Report; `unknown` when unproven |

## Key Decisions

- **Always hold** (owner): otherwise the check means nothing where it cannot run.
- **Report, then gate** (owner). The 14 days run from the integration commit, so a draft open for
  weeks gets the same 14 days as one merged in a day. Two rules wait for the backfill's numbers (owner).
- **A changed pinned test is reported, not held** (owner, from `backfill.json` at `33a6cb1`): 68 of
  the 77 pin alarms in Studio's history were an editor's legitimate fix. The other 9 were found by
  reading whether a removed check is still covered somewhere else, which git cannot decide.
  The owner's first step, report then backfill, is built as units 1 and 2 so each is graded alone.
- **Pin from git** (owner leaning, reviewer endorsed): it works in both hosts, survives a relaunch and
  a deleted record, and stores nothing. Its guarantee starts at the first accepted writer commit.
- **Approval from git** (owner): no receipt or pin is stored anywhere; merging is the approval.
- **Rejected:** exit status as evidence; replay in place, which can strand the delivery checkout;
  writable shared dependencies, which one run can alter for the next; support-file overlays, which can
  restore what a test should miss; `ungraded_changes`, since a commit subject cannot show an editor
  graded a tree.
- **The pull-request list is generated and guarded by code**, so nothing lives only in a prompt and
  there is no Verification section.
- **Clean reimplementation** of behavior described in public skill collections; no third-party code
  is copied.

## Non-Goals / Cut Scope

- **Comparing agent-reported and host-observed test counts: deferred** (owner). The handoff schemas
  carry no counts and refuse extra fields, and the portable host overwrites the claim with its own run
  (`forge_host.mjs:648`), so a fair comparison needs a handoff change and per-test results from one
  run. It can return as its own small spec once the replay's per-test results exist.
- Runners beyond pytest and Node (Unity, C#, Go, Java and Kotlin tests are recognized and held); Rust,
  whose inline tests live in source files; Node tests needing installed packages.
- A timeout setting, a standalone `check` command, a launch JSON field, and brief or `check-specs`
  notes.
- Gating on assertions, tautologies, deleted tests, changed pinned tests, waivers, host-side
  reverts, refusing a stale spec.

## Risks & Open Questions

- **Update day.** In a consuming repo on the release with Unit 3, every unit that adds or edits a
  recognized test file is held unless the replay assessed it. Where Studio cannot run those tests
  (Unity, C#, Go, Java, Kotlin, Node needing packages, or no `[gate.replay]` table), that is every
  such unit, since Studio cannot tell whether an edit added a test, until a supported runner is
  configured. The release note says so.
- **A wrong red:** a test failing on base only for lack of its new fixture counts as red.
- **Smaller ones:** declarations are a pressure valve a reviewer should read; untracked specs give
  `approval: unknown` and no declarations; the pin trusts commit subjects; each eligible file costs up
  to three runs; and if Unit 3 has not merged 14 days after integration, Studio's suite stays red.
- **Scale,** measured 2026-12-10 at main `b8b87aa`: of 110 writer commits, 43 added a default-named
  test file, 62 only modified one, and 5 did neither.

**Choices that wait for the backfill (unit 2).** The owner sets each line to `a` or `b` in a pull
request citing the `backfill.json` commit it was decided from. Unit 3 cannot pass its own tests while either reads
`open`.

- **Choice on new cases inside edited test files:** b, from `backfill.json` at `33a6cb1`: under (a), the 63
  units that add cases to an existing test file would all hold as not replayed. (a) Replay added files only; hold new cases
  in edited files as `tests-not-replayed`. (b) Also replay them where the runner tells them apart from
  the cases on base.
- **Choice on a mixed result:** a, from `backfill.json` at `33a6cb1`: under (b), a unit would hold over a
  characterization case, which passes on base by design, beside a red one. (a) Per unit: `tests-pass-on-base` only when no new case is red.
  (b) Per test: any new case passing on base is `tests-pass-on-base`.

## Verification
Added on 2026-12-12, when every approved spec became required to carry one.

- **Pass criterion.** This works if and only if, across the first ten `/motora:forge` units that add tests after the replay gate turns on, every unit whose new tests also pass on the commit it started from is held instead of called clean, and a person who reads every hold agrees with at least nine in ten of them.
- **Where the evidence goes.** `specs/forge-test-integrity-eval-results.md`.
- **Stop condition.** While that file says `FILL_ME`, this spec stays `approved`; once it is filled in,
  the next `/motora:sprint-review` brings it back.

## Build Plan

Units 1, 2 and 3 go in order. Unit 4 needs unit 1's test-file recognition. Unit 5 needs none of them.

### 1. `base_replay_reports` — each checked unit reports whether its new tests fail on the commit it started from

What gets built: `red_on_base.py` and its report in `--check`, Studio's `[gate.replay]`, the dated
test with CI's full history, report fixtures from the installed runners, docs.

**Acceptance criteria:**
- [ ] `--check` prints `base_replay` for every unit while `clean`, exit code, problems and record handling stay as before, and a repository with Studio installed by `install.py` runs the replay from its installed copy.
- [ ] With the installed pytest and Node runners, a new case passing at the pin and failing in its body on base is `red`, an old test failing beside a passing new one gives no `red`, and each not-assessed reason listed under How a case counts has a planted case that yields exactly that reason.
- [ ] A test file only the editor added is `added-after-pin`; a recognized file no runner covers is `no-runner` with its pattern, missing runner and whether a supported one exists, and keeps the unit `not-assessed` beside a `red` file; new cases in edited files are listed apart from added files.
- [ ] `pinned_changed` names each eligible file changed since the first `writer:` commit, and as gone a test file that commit added and a later one deleted; a `writer(stuck):` retry and a second writer attempt after a relaunch keep that pin, a similarly prefixed unit id is not matched, and a foreign commit or merge in the chain gives `history-ambiguous`.
- [ ] After each planted case, a timed-out run included, the delivery checkout's branch, `HEAD`, index and `git status --ignored` are unchanged and its snapshots are gone; after a killed replay the next one lists the leftover under `orphans`; a replay table changed since the unit base runs no command.
- [ ] The dated test fails without the integration commit, is due exactly at the deadline and not a second before, counts from the merge for an older draft, and fails past the deadline on this unit's code.

**Out of scope:** any change to `clean`; the backfill; the scan; runners beyond pytest and Node.

### 2. `replay_backfill_classified` — Studio's own history is replayed and every alarm classified, so the gate's false-alarm rate is known before it turns on

What gets built: the `backfill` and `summary` commands, the tracked and classified `backfill.json`,
a suite test that runs `summary`, docs. Needs unit 1.

**Acceptance criteria:**
- [ ] `backfill --rev <sha>` records `backfill.json` to that fixed endpoint commit through the routine `--check` uses, builds each unit's chain from parent links, and reads `outcomes_from_specs` (writer `3441d9b`, editors `f3cc95a`, `4facdcf`) as one chain.
- [ ] A squashed, interleaved, several-chain, merge-in-chain or writer-less history is listed under its kind and never replayed.
- [ ] `summary`, which Studio's suite runs on the tracked file, exits 1 on an empty file, an unclassified alarm or unreconciled totals.
- [ ] Otherwise `summary` prints the raw counts, the false-alert and needless-hold shares with their denominators ("no estimate" at zero), both populations and the mixed count.
- [ ] A re-run keeps an alarm's classification only while its unit base, pin, tip and outcome match.

**Out of scope:** any change to `clean`; choosing the two open rules, which the owner does from this file.

### 3. `new_tests_must_fail_on_base` — a unit whose new tests prove nothing, or could not be shown to, is not clean

What gets built: the three problems, the pinned-change report, the declaration reader, `forge.md`, `ENFORCED` rows, docs. Needs
units 1 and 2 and both choices recorded.

**Acceptance criteria:**
- [ ] While either choice under Risks & Open Questions reads `open` or cites no `backfill.json` commit, Studio's suite fails naming that choice.
- [ ] `--check` exits 1 and keeps the record on `tests-pass-on-base` or `tests-not-replayed` (each file and reason), each followed by `Fix:` and `See .claude/commands/forge.md`; a unit with a red new case and every in-scope file assessed exits 0 and its record is removed, and when a pinned test file changed it also prints each such file for a person to read.
- [ ] A unit with one red and one passing new case, and a unit with new cases in an edited test file, each get the outcome the recorded choices name.
- [ ] A declared unit is clean when every proof case passed on base; one red case gives `declared-no-behavior-tests-red`, all skipped gives `tests-not-replayed`, and a missing, empty, duplicated or later-written declaration grants nothing.
- [ ] With Studio installed and no `[gate.replay]` table, a unit adding a recognized test file exits 1 with `tests-not-replayed` for `no-runner`, while the routed suites and pack check report as before and no replay runs when a git check fails.
- [ ] Each new problem has an `ENFORCED` row whose proof plants it and asserts its `Fix:` and `See` lines, `REFUSALS_WITHOUT_FIX_COUNT` is unchanged, and the dated test runs its proof with no date condition.

**Out of scope:** the scan; reverting an editor's test edit.

### 4. `diff_scan_flags_skipped_and_hollow_tests` — a unit that adds a skipped or focused test is not clean, and assertion-free Python tests are reported

What gets built: `marker_scan.py` and its call from `--check`, `forge.md`, an `ENFORCED` row, docs.

**Acceptance criteria:**
- [ ] Each listed marker on an added line of a test file, committed, staged, unstaged or untracked, gives `test-markers-added` with path, line and kind, and the unit is not clean.
- [ ] The same text in a comment, a string, `only: false` or `skip: false`, a removed line or a non-test file gives nothing, and Studio's own scanner tests pass the scan.
- [ ] A new or changed Python test with no assertion, or only mock-call assertions, is listed under `scan.assertions` by path and test with `clean` unchanged; mixed assertions, unchanged tests and an assertion in a called nested helper are not listed.
- [ ] Each non-Python test file is `not-assessed` for assertions, with `clean` unchanged.
- [ ] `test-markers-added` has an `ENFORCED` row whose proof asserts its `Fix:` and `See` lines, `REFUSALS_WITHOUT_FIX_COUNT` is unchanged, and no mutation-check file changes.

**Out of scope:** gating on assertions; tautologies; deleted tests; a waiver.

### 5. `spec_drift_since_approval` — anyone about to build an approved spec is told which files it names changed since approval

What gets built: `spec_drift.py`, `spec-drift`, the launch sentence, the `spec` block, the guard
rule, `spec.md` Step 4, an `ENFORCED` row, docs.

**Acceptance criteria:**
- [ ] `spec-drift` resolves a draft spec's named paths at the requested revision and prints every unresolved name in full, marked as pattern, ambiguous with its match count, or no such path.
- [ ] For an approved spec, each named path is `unchanged`, `changed`, `new` or `gone` since the approval revision; a status flip or a branch edit to the path list does not move that revision, a short name resolves to one path first, a directory compares tree objects, and with no mainline or history the output is `approval: unknown` with the reason.
- [ ] On a draft-PR fixture, `--pr-body` writes a marked section equal to a re-run at that head, replaces an earlier one and leaves the rest alone; the guard asks before `gh pr create` or `gh pr edit` when the branch changes a spec and the body lacks the section for its current blob, and is silent when it is there.
- [ ] `spec.unnamed_drift` lists delivered paths changed between approval and the unit base that no named path or directory covers, never the unit's own edits, with `clean` unchanged.
- [ ] `spec.grade_baseline` is `graded` for a portable editor that approved without editing; a native run, no editor pass, a reverted edit, and work after the grade each give `unknown` with that reason.
- [ ] Both `/forge --spec` launches print the sentence when a named path changed or approval is unknown, never refuse on it, and print the same launch JSON as before; the guard rule has an `ENFORCED` row whose proof asserts its `Fix:` and `See` lines.

**Out of scope:** refusing a stale spec; receipts for debate runs; knowing what a reviewer read.
