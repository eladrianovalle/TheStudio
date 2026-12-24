---
feature: Replay runners for web repos and custom engines
slug: replay-runners
ticket: none
# status: draft → approved (a human approved it) → shipped (built AND verified)
status: approved
studio_run: studio/output/tech/run_tech_20261212_165448
# verification_due: the date the evidence is due (YYYY-MM-DD). Required once this spec is
# `approved`, and only if it carries a `## Verification` section — no section, no deadline.
verification_due: 2027-01-12
# Leave the two below EMPTY until this spec flips to `shipped`, and keep their notes on
# comment lines like these. An inline `# ...` after the colon is read as the VALUE, and
# `shipped_changed` has no vocabulary check to catch it — so a spec could otherwise
# satisfy the gate having edited nothing.
# shipped_impact: one of none | minor | major — how much it changed downstream
# shipped_changed: one line, in plain words, on what this actually changed
shipped_impact:
shipped_changed:
---

# Replay Runners for Web Repos and Custom Engines — Architecture Spec

## In Plain Language

After a `/forge` run, Studio re-runs the unit's new tests on the code from before the unit (the
**replay**). A new test should fail there: if it passes on the old code, it proves nothing about the
new code. That check, built by `specs/forge-test-integrity.md`, holds a unit whose new tests all pass
on the old code, or that Studio could not re-run at all.

Two gaps make it hold far too much. First, a new test that uses code the unit adds usually cannot even
load on the old code, because the thing it imports does not exist yet. The replay treats that as "proves
nothing" and holds the unit. In Studio's own history that held about two of every three units that
changed tests. Second, Studio can only re-run pytest and plain Node tests. A web game's vitest or
Playwright tests need installed packages the throwaway copy does not have, so every unit touching them
would be held too.

This spec fixes both, for the stacks Studio's installs use now. A test that fails to load on the old
code counts as proof, but only once the `/forge` editor vouches for it: it names what the test checks
and one wrong result the test would reject, so a test that imports the new code and asserts nothing
cannot clear a unit. A test the editor will not vouch for is deleted by the editor, so a refusal no
longer leaves the unit held with no way out. A repo can define its own replay runner, which is how a custom engine plugs in and
how later stacks get added one at a time. A runner can install packages in the copy or take a private
copy of the checkout's, without ever writing into the checkout. Vitest and Playwright ship as presets.

The replay also copies the test data a unit adds, such as a small fixture project its tests install,
onto the old code along with the tests. Without it those tests stop before they start, in the step
that prepares the data, and that proves nothing either.

## Architecture at a Glance

```mermaid
flowchart TD
    Presets[("replay_presets.toml, shipped")] --> Resolve["resolve runner tables"]
    Config[("[gate.replay.*] in the repo, hash-pinned")] --> Resolve
    Resolve --> Snap["snapshot: detached worktree, private copy, setup"]
    Snap --> Run["run one test file, no shell, one timeout"]
    Run --> Read["dialect reader: cases and phases"]
    Read --> Assess["assess per file: red, red_on_load, passed_on_base or a reason"]
    Assess --> Cases["assessed_cases(): every case once"]

    Host["forge host, lock held, writer committed"] -->|"impl_loop.py --replay"| Assess
    Assess -->|"load-only candidates with pinned text"| Editor["editor request, fingerprinted"]
    Editor -->|"load_failure_vouches"| Handoff[("editor handoff file")]
    Host -->|"attempt, HEAD, disposition, handoff digest"| Record[("loop record in the git directory")]

    Check["impl_loop.py --check: own lock, own replay"] --> Assess
    Cases --> Check
    Record --> Check
    Handoff --> Check
    Check --> Problems["problems: clean when empty"]
```

A runner table, from Studio's shipped presets or written by the repo, says how to run one test file and
which report format it writes. The replay makes snapshots of the repo at the unit's start and at its
first writer commit, gives each its packages, runs the file, and reads the report into cases. Each case
is red (failed in its body on the old code), red on load (its file could not load on the old code),
passed on base, or not assessed with a reason.

The forge host runs a preview of the replay after the writer commits, so the editor is told exactly
which tests failed only by not loading, with the test text that was replayed. The editor vouches for
each, or declines and deletes the test. The host records a digest of the editor's handoff in the loop record. The final
`--check` runs its own replay, accepts a vouch only through that digest, and holds any load-only case
that is still in the delivered tree without an accepted vouch.

## How It Works (Technical)

### Load failure counts as red, under its own label

With one file per run, a file **failed to load on base** when the base report holds exactly one entry,
that entry is a load-phase error, there is no suite error, and no proof case appears. Every proof case
(passed in the control) is then `red_on_load`. Any other shape keeps today's outcome: a setup, teardown
or hook error is `base-error`, and so is a load entry beside real cases.

| Runner | Load-phase signal |
|---|---|
| pytest | an `<error>` whose message starts `collection failure` |
| Node | today's file-process failure, **and** the failure text names a module-loading error (`ERR_MODULE_NOT_FOUND`, a `SyntaxError` that a requested export does not exist, or `Cannot find module`) |
| vitest | the file entry written by Studio's vitest reporter carries a load error and no tests |
| strict `junit` | `<error type="load">` on the file's only testcase |
| Playwright | none: a spec that cannot load on base stays held |

Exit codes are not enough for Node. On Node v26.13.1 a missing import, a bare `process.exit(1)`, and a
case registered before `process.exit(1)` all produce the same synthetic testcase with `exitCode: 1` and
`signal: null`. So the rule needs the error text to name a module-loading failure, checked against the
supported Node version in a fixture matrix:

| Fixture on base | Outcome |
|---|---|
| imports a module the unit adds | `red_on_load`, phase `load` |
| imports a name the unit adds from an existing module | `red_on_load`, phase `load` |
| top-level `process.exit(1)`, no case | `base-error` |
| registers a case, then exits 1 | `base-error` |
| top-level `process.exit(3)` | `base-error` |
| kills itself with `SIGKILL` at top level | `base-error` |
| a real case in the report beside a worker error | `base-error` |

If the captured text of a supported Node version does not name the loading error, Node load stays
`base-error` there, and the docs say which versions get load credit.

`red_on_base.assessed_cases(base_replay)` walks `files` and `edited` once and yields each case with its
path, kind, runner, pinned blob, `classname`, `name` and outcome (`red`, `red_on_load` or
`passed_on_base`). It is the only source of **case outcomes**. File reasons and run status still feed
the verdict, so a red file beside a refused file stays `not-assessed`, and a unit with no eligible file
stays `no-test-changes`:

- the verdict is `not-assessed` while any eligible file has a reason, then `red` when any case is `red`
  or `red_on_load`, then `pass-on-base`;
- `mixed` is any failing outcome beside any `passed_on_base`;
- `declared-no-behavior-tests-red` fires on `red` or `red_on_load`, and a declared unit is asked for no
  vouch;
- `tests-pass-on-base` fires on the `pass-on-base` verdict, as now;
- `load-failure-not-vouched` (below);
- the backfill's case alarms and totals read the same listing, and the totals gain `red_on_load_cases`;
  history has no vouches, so the backfill counts them and does not treat a missing vouch as a hold.

A case keeps `classname` and `name` as separate fields from the reader onward. Display strings are
derived from them and never split back, because `::` is legal inside either field.

An edited file follows the same rule once its before-run is clean.

### The vouch

1. The writer's commit passes the entry gate.
2. Inside its lock, the host runs `replay_command`, which `forge.py` builds beside `check_command` from
   the same interpreter and installed `impl_loop.py`: `impl_loop.py --replay --work-dir <tree>`. It
   refuses when the lock file is absent, applies `--check`'s git and config preconditions, runs the
   replay, prints JSON and writes nothing.
3. The output lists one **candidate** per `red_on_load` case: `file`, `pinned_blob` (full object id),
   `runner`, `classname`, `name`, `phase`, `diagnostic`, and `pinned_text`, the blob's content. The pin
   is the oldest qualifying writer commit, so a relaunch shows the text the replay ran.
4. The editor prompt renders each candidate with its pinned text and asks the editor to vouch for that
   text, not for the file in the tree. The candidates are part of the request, so the request digest
   covers them.
5. `EDITOR_HANDOFF` gains an optional `load_failure_vouches` array:

   ```jsonc
   {"file": "tests/test_door.py", "pinned_blob": "<full oid>", "runner": "pytest",
    "classname": "tests.test_door", "name": "test_locked_door_stays_shut",
    "verdict": "vouched",
    "behavior": "a locked door ignores open()",
    "wrong_result_rejected": "open() returning True on a locked door fails the assert on line 14"}
   ```

   `verdict` is `vouched` or `not_vouched`.
6. After saving the handoff and before releasing the lock, the host keeps only the vouches whose five
   identity fields equal a candidate it sent, and adds `editor_attestation` to this launch's loop record
   in the git directory:

   ```json
   {"attempt": "<attempt id>", "unit_id": "...", "disposition": "committed",
    "delivered_sha": "<full HEAD oid>", "handoff_sha256": "<digest of the saved handoff bytes>",
    "offered": [{"file": "...", "pinned_blob": "<full oid>", "runner": "...", "classname": "...", "name": "..."}]}
   ```

   `disposition` comes from the host's own outcome: `committed`, `unchanged` or `reverted`. `offered`
   lists the candidates the editor was shown.

`--check` runs its own replay and is the only judge. It reads vouches only when the attestation exists,
names this unit, has `delivered_sha` equal to the full `HEAD`, has disposition `committed` or
`unchanged`, and the handoff's bytes hash to `handoff_sha256`; it parses those same bytes. A load-only
case clears when it is in `offered` and exactly one vouch equals it on `file`, `pinned_blob`, `runner`,
`classname` and `name`, says `vouched`, and has both texts non-empty. Two entries for one case clear
nothing. A vouch matching no case, or for a case never offered, is echoed as unmatched and ignored.

| Situation | What stops it |
|---|---|
| handoff replaced, or left by an earlier attempt | digest mismatch |
| relaunch | the new loop record has no attestation |
| editor's edit recovered | `disposition: reverted` |
| editor repaired a hollow assertion under the same name | the vouch names the pinned blob, and the prompt showed that blob |
| a case only the final replay finds, even with a matching extra vouch | it is not in `offered` |
| a vouch for a different pinned blob, or a `HEAD` that moved | identity or `delivered_sha` mismatch |
| native `--branch` launch, editor off | no attestation |

Each holds the case under **`load-failure-not-vouched`**, naming it, with `Fix:` and
`See .claude/commands/forge.md`. A failed check keeps the attestation, so checking again after a fix that
leaves `HEAD` alone still reads it.

The live editor dispatch and the editor-measurement path (`renderEditor`) render candidates the same
way, so the blind measurement fingerprints the prompt that ships.

### A declined test is cut

A test the editor will not vouch for proves nothing about the unit, so the editor deletes it in the
same pass. The editor prompt says so beside the vouch instructions: remove each test set to
`not_vouched` from the file in the tree, and do not rewrite it, because a rewritten test was never
replayed.

The replay runs the pinned text, which still holds the deleted test, so `--check` looks at the
delivered tree for each file with a load-only case that has no accepted vouch:

- when the file's blob at `HEAD` equals the pinned blob, nothing was cut and the case is held;
- otherwise the check runs the file's runner once more, in a snapshot of `HEAD`. A case that run does
  not report is **cut**: `vouches` lists it with `cut: true`, and it raises no problem. A case the run
  reports, with any outcome, is held. A run that ends with a reason holds every such case of the file.

A cut needs no attestation, because the test is gone whoever removed it. A deleted test file already
works this way: the replay reads only the test files the delivered tree holds.

On a tree nothing changed between the two runs, the preview's candidates equal the final replay's
load-only cases on all five identity fields. After an editor change the final replay stands. A preview
that fails or prints something unreadable gives the editor no candidates, and the final check holds what
it finds.

This guards against stale and misdirected evidence, not against a role that can write the git
directory. `IMPLEMENTATION_LOOP_SPEC.md`'s sentence that `--check` "reads git and the record, never the
agents' handoffs" changes: it reads this one field, only through the digest in the record.

### The base gets the unit's test data

`specs/forge-test-integrity.md` builds the base run from the unit base plus only the pin's test files.
A test whose setup reads data the unit adds then fails in setup on base, and a setup failure is a
`base-error`, never proof. The first web preset met this at once: its tests install a fixture project
from a folder the unit adds, in a shared setup step.

The base run now also gets the pin's content of every file that:

- the pin adds or changes against the unit base, and
- has a directory named `fixtures`, `__fixtures__` or `testdata` in its path (`FIXTURE_DIRECTORIES`, the
  names the `dependencies-changed` rule already treats as test data), and
- no replay runner or `test_files` pattern recognizes as a test file.

Each file is written into the snapshot only, with the pin's executable bit, and one that is a symbolic
link at the pin is copied as a link. A path that crosses a symbolic link on base is `snapshot-failed`. A file the pin deletes stays on base. The **before** run
that lists an edited test file's existing cases gets none of it. The replay result lists the copied
paths under `test_data`, and `pinned_changed` names one whose delivered content differs from the pin.

The copy cannot clear a unit that the old rule would have held for a good reason. With the data in
place each new test either fails in its body, because the code it exercises is missing, or passes on
base. The verdict rule is unchanged: a unit is held when none of its new tests is red, and a test that
passes on base beside a red one is reported as mixed. So a unit whose whole change is a data file
under one of these names has no red test, and is held.

### Runner tables

`SUPPORTED_RUNNERS`, `_report_flags` and the runner-name filter in `parse_replay_tables` are replaced by
tables. A preset is the same table, shipped in `studio/replay_presets.toml`.

| Field | Meaning |
|---|---|
| `files` | patterns for the test files this runner covers; required |
| `argv` | the command; required unless a preset supplies it |
| `args` | appended to `argv`; presets keep their report flags here, so `argv = ["python", "-m", "pytest"]` keeps working |
| `cwd` | relative, no `..` |
| `preset` | a shipped preset to start from; a field set in the repo replaces the preset's whole; a table named `pytest` or `node` with no `preset` key inherits that preset |
| `report` | the dialect: `pytest-junit`, `node-junit`, `studio-phases` or `junit` |
| `setup` | commands run in the snapshot first |
| `link` | folders copied privately from the checkout |
| `timeout_seconds` | 1 to 86400, default 600; one budget for copy, setup and the run |

Placeholders: `{file}` (relative to `cwd`), valid in `argv`, `args` and `setup`; `{report}` (a path
outside the snapshot), valid in `argv` and `args` only; `{studio}` (the installed Studio source
directory), valid in `argv` and `args`, which is how a preset reaches a reporter Studio ships. `argv` and `args` together must contain both.
The report path, and Node's TAP side report beside it, are allocated after setup succeeds and must not
exist before the test command starts, so only the current test command can supply evidence. An
environment variable is set with `env` as the first word of `argv`.

Tables are tried in file order and the first whose `files` matches wins. A table that is not usable
(unknown field, unknown preset, missing placeholder, bad timeout) starts no command, and its files
report `no-runner: [gate.replay.<name>] is not usable: <why>` instead of vanishing.

**Strict `junit`, the custom-engine contract.** The root is `testsuites` or `testsuite`. Every
`testcase` has a non-empty `classname` and `name`, unique as a pair. No child means passed; `<failure>`
is a test-body failure; `<skipped>` is skipped; `<error>` is anything else, and `<error type="load">` on
the only testcase is a load failure. A testcase with more than one outcome child is invalid. A report
breaking a rule is `report-unusable`, naming the element and the rule. A custom compiled engine gets load-only credit by having its wrapper write that
one element.

`python studio/red_on_base.py try <table> <file>` runs one snapshot of `HEAD` through the same resolver
and prints the cases read, or the refusal. It is how a repo author tests a runner table before a unit
depends on it.

### Packages in a snapshot

**`setup`** commands run in the snapshot's `cwd`, without a shell, with the run's environment, logged.
A non-zero exit at the pin or on base is `setup-failed`, naming the command and its last lines. Studio
installs and caches nothing; `npm ci` uses the machine's own cache and network.

**`link`** is a private copy, never a link. Paths are relative to `cwd`. Before copying, Studio refuses
(`link-refused`) a path that is absolute, holds `..`, has tracked content at the unit base, at the pin
or in the delivery tree, or whose destination already exists or has an ancestor that resolves
elsewhere. The copy is `cp -c -R -P` on macOS and `cp -R -P --reflink=auto` on Linux: copy-on-write
where the volume allows it, a plain copy otherwise, symlinks kept as symlinks. One walk of the copy
follows, before setup:

- every symlink must resolve to an existing path inside the snapshot root, which refuses links that
  are absolute, leave the repository, dangle or loop, and keeps the internal links pnpm and npm
  workspaces create;
- a symlink whose raw text is absolute is refused even when its target is inside the snapshot;
- a directory an allowed link leads to is walked too, with visited directories tracked, so a link two
  hops away (`node_modules/shared` to `packages/shared`, then `packages/shared/cache` to the checkout)
  is refused;
- any entry that is not a regular file, directory or symlink is refused.

The walk runs after every requested copy exists and before setup starts. A refusal removes the snapshot
and starts no command.

A `link` entry is the repo's statement that the folder holds only dependencies that do not change with
the revision, or links into the snapshot's own source. When that is false the replay is wrong in either
direction. Built project code makes a test pass on base, which holds the unit. Worse, a workspace
package that pnpm injects as copied files carries the delivery version's code, so a test can fail on
base for the wrong reason and clear the unit. Injected workspace packages, generated first-party code
and mixed build caches therefore come from `setup`, never `link`, and the docs say so.

**`dependencies-changed`** still compares the unit base with the pin. For a runner with `link` it also
compares the unit base with the delivery tree, because the copy reflects what the checkout has installed
now. It is decided before any snapshot exists. Studio cannot check that the checkout's `node_modules`
matches its lockfile; that is the repo's risk, and the docs say so.

**Cost.** Each test file takes two or three snapshots, the replay runs twice, and every snapshot
installs or copies. On a volume that cannot clone, a large `node_modules` makes this minutes per unit.

### Presets

```toml
[pytest]
args = ["-p", "no:cacheprovider", "--junitxml={report}", "{file}"]
report = "pytest-junit"

[node]
args = ["--test", "--test-reporter=junit", "--test-reporter-destination={report}",
        "--test-reporter=tap", "--test-reporter-destination={report}.tap", "{file}"]
report = "node-junit"

[vitest]
argv = ["node_modules/.bin/vitest"]
args = ["run", "{file}", "--reporter={studio}/replay_reporters/vitest.mjs", "--outputFile={report}"]
report = "studio-phases"

[playwright]
argv = ["env", "CI=1", "STUDIO_REPLAY_REPORT={report}", "node_modules/.bin/playwright"]
args = ["test", "{file}", "--reporter={studio}/replay_reporters/playwright.mjs", "--retries=0"]
report = "studio-phases"
```

Node's TAP side report and its reader use one name, `{report}.tap`; today the writer and reader both
use `with_suffix('.tap')`, and the change keeps them in step.

**The web presets use Studio's own reporters.** The stock reporters cannot say where a failure happened.
Playwright 1.57.0's JUnit writes the same `<failure type="FAILURE">` for an assertion failing in the test
body and for an error thrown by a `beforeEach` hook. vitest's JUnit makes a file that fails to load look
like a body failure, and its JSON has no hook-or-body field. A hook that fails only on base would then
count as red and clear the unit. So Studio ships two small reporter modules, under
`studio/replay_reporters/` and passed by absolute path through `{studio}`, which both tools load as custom reporters without any package in the repo. Each writes one
JSON document, the `studio-phases` dialect:

```json
{"files": [{"path": "web/src/door.test.ts", "load_error": null,
            "cases": [{"classname": "door", "name": "opens [chromium]",
                       "outcome": "failed", "phase": "body", "message": "..."}]}]}
```

`phase` is `body`, `hook`, `timeout` or `unknown`. A failed assertion in the test body is `body`, and so is
an auto-retrying assertion that runs out its own `expect` timeout, as
`await expect(page.getByTestId('new-element')).toBeVisible()` does when the element is absent. A test
timeout or an action timeout is `timeout`. Only a `body` failure can be red; any other phase
leaves the file `base-error`. A file's `path` comes from each test's own source location, and the
reader keeps only cases whose path equals the target file. Both tools treat the file argument as a
filter (Playwright as a regular expression), so a neighbour like `aa.spec.ts` can be selected beside
`a.spec.ts`; its cases are dropped, and a target that registers none is `control-not-green`. A case's
name includes its Playwright project, so two browser projects give distinct identities.

**A report can carry run errors** (owner, 2026-12-24). The document may also carry `errors`, a list of
texts for failures of the whole run. Playwright reports
a server that cannot start and a spec that cannot load this way, with no test to attach them to. Any
entry holds the file: `control-not-green` at the pin, `base-error` on base.

If a supported tool version gives a reporter no way to tell a hook from the body, its failures are
`phase: unknown` and stay held, and the preset does not ship for that version.

**vitest needs a runner as well as a reporter** (owner, 2026-12-24). vitest reports when a hook starts
and ends, and nothing about a fixture, a cleanup returned by `beforeEach`, an `aroundEach` or an
`onTestFinished` callback. A failure in one of those looked like a body failure, so an empty test whose
cleanup fails on base would have cleared a unit. Stack traces cannot separate them: the runner's frames
are gone after an `await`. So `body` needs positive evidence. During replay the reporter sets vitest's
`runner` to `studio/replay_reporters/vitest_runner.mjs`, which counts in the test's `meta` the errors
vitest records from the function passed to `it`. A failed test is `body` only when that count equals the number
of errors it recorded over every retry, so a body failure beside a failing cleanup is `unknown`. vitest
sets fixtures up inside that same call, so the runner watches the one internal function every fixture
definition passes through, and once a fixture has been defined in the worker, or when that function
cannot be found, it counts nothing and every failing test of the file is held. A repository's own
`runner` setting is not used during replay. Holding every vitest body failure was rejected because a unit that changes an
existing module would never clear; matching function names in stack traces was rejected because it
misses the same failures after an `await`.

**Playwright's server.** `CI=1` makes the common `reuseExistingServer: !process.env.CI` start the
snapshot's own server, but a config that sets `reuseExistingServer: true` would reuse whatever is
running, which tests the new code on base. Not reusing a server under replay is a stated prerequisite of
the preset; the docs show the config line. `--retries=0` stops a retry hiding a failure. Browsers come
from the machine's cache; Studio installs none.

**The tool comes from the snapshot.** The web presets run `node_modules/.bin/<tool>` under `cwd`, never
`npx`. `npx --no-install` was rejected: it refuses only when it would have to install, so in a repo
without the tool it still runs a global install or a copy from the npx cache, which can be another
version. After `setup` and before the test command, Studio checks that `node_modules/.bin/<tool>` exists
in the snapshot under `cwd`. When it does not, the file reports
`no-runner: <tool> is not installed in the snapshot` and no command starts.

### Data model

Each entry in `files` and `edited` gains:

```json
{"pinned_blob": "<full oid>",
 "red_on_load": [{"classname": "tests.test_door", "name": "test_locked_door_stays_shut"}],
 "load_failure": {"phase": "collection", "diagnostic": "ModuleNotFoundError: No module named 'door'"}}
```

`--check` adds `vouches` to `base_replay`: each load-only case with `accepted`, the two texts, the
reason when refused, and `cut` when the delivered tree no longer has the test. New reasons: `setup-failed`, `link-refused`. New problem:
`load-failure-not-vouched`.

`base_replay` gains `test_data`: the paths copied onto the base beside the test files, sorted.

### Failure modes

| Failure | What Studio does |
|---|---|
| web preset: `node_modules/.bin/<tool>` missing from the snapshot | `no-runner: <tool> is not installed in the snapshot`, checked after setup; no command starts |
| any other runner command cannot start | `report-unusable: ... could not start`, as today |
| setup leaves a file where the report goes, and the runner writes none | `report-unusable`: the report path is allocated after setup and must not exist before the run |
| a hook fails on base, or a failure's phase is unknown | `base-error`; only a body failure is red |
| the file filter selects a neighbouring file | its cases are dropped; a target with none is `control-not-green` |
| setup fails | `setup-failed` with the command and its last lines |
| copy, setup and run exceed the budget | process group killed, `report-unusable: timed out after N seconds` |
| unsafe entry in a linked folder | `link-refused` naming it; nothing runs |
| lockfile changed, linked runner | `dependencies-changed`, before any snapshot |
| Node worker exits oddly on base | `base-error`, per the matrix |
| preview fails | the editor sees no candidates; the final check holds any load-only case |
| handoff or attestation stale, swapped or duplicated | `load-failure-not-vouched` |
| editor vouches for a hollow test | it passes; the Verification section measures this |
| editor declines a test and leaves it in the tree | `load-failure-not-vouched`; its fix line says the editor must vouch for the test or cut it |
| the delivered-tree run for a declined test fails | the file's unvouched cases are held, with the run's reason |
| server already on Playwright's port | the run fails to start its server and is held |
| a test's setup needs data the unit adds under a test-data directory | the data is copied onto the base, and the test is judged by how its body fares there |
| a test's setup needs a file the unit adds anywhere else | not copied; the setup failure is `base-error`, as before |
| a test-data path crosses a symbolic link on base | `snapshot-failed`, naming the path |

### Dependencies

- `new_tests_must_fail_on_base` (`specs/forge-test-integrity.md`, unit 3) on main before unit 1.
- The editor case tooling from `specs/judged-rules.md` and `specs/blind-measurement.md`, for the
  Verification runs.
- A machine with Node, npm and network for the vitest and Playwright captures, and Playwright's browsers
  for unit 5.

## Key Decisions

- **A load or compile failure on base counts as red, under its own label** (owner, 2026-12-12). Held
  otherwise, two of every three Studio units that changed tests could not be judged, and nearly every
  feature unit on a compiled engine would be held.
- **The editor must vouch for each load-only case** (owner). No scan can tell that an assertion depends
  on the new code; `assert add(1, 1) is not None` passes any scan. Labelling alone was rejected because a
  hollow test would clear units until someone read the label; opt-in mutation testing was rejected as
  the default because few repos have a mutation tool.
- **The editor cuts what it will not vouch for** (owner, 2026-12-22). One unit was built twice and held
  both times only on tests that look for wording in a document. The editor was right to decline them,
  and nothing removed them, so a rebuild repeated the hold. The alternatives were a line telling the
  writer not to write such tests, which nothing would enforce, and a scan for them, which would have to
  recognise a wording test by its shape. The editor's refusal is already the judgment, and the existing
  hold enforces the cut.
- **The base gets the unit's test data** (owner, 2026-12-23). The vitest preset's unit met every
  criterion and was held, because its tests install a fixture project in a shared setup step and the
  base had no such folder. With the folder in place, the same tests failed in their bodies on base.
  `specs/forge-test-integrity.md` rejected support-file overlays because an overlay can restore what a
  test should miss. This narrows that rejection to files outside a test-data directory: data under
  those three names is part of the test, and copying it can only turn a setup failure into a body
  failure or a pass on base. A unit still needs a red test to clear, so the copy cannot clear a unit
  whose tests all pass there. The alternatives were rebuilding each such unit
  with its fixture data merged first, which a second writer can undo, and accepting the hold by hand.
- **The vouch is bound to the pinned blob and to a host attestation with a digest.** The contrarian
  showed that a completed attempt beside a handoff file attests nothing, and that an editor could vouch
  for a repaired assertion while the replay ran the hollow one.
- **Packages reach a snapshot by `setup`, or by an opt-in private copy** (owner). Writable links were
  rejected earlier because a test can write through them into the checkout. A read-only view was
  dropped: no platform gives an unprivileged, stdlib-only process an enforced read-only mount. A
  build-output denylist was cut: Studio cannot tell first-party code from a dependency by its path, so
  `link` stays the repo's assertion that a folder holds only dependencies, and injected workspace
  packages, generated code and build caches come from `setup`.
- **Only the stacks in use now** (owner, 2026-12-12): every Studio install's web repo uses vitest, and
  two also have Playwright specs, which the replay already recognizes as test files. Other stacks are
  added one at a time through the same runner tables.
- **The web presets read Studio's own reporters, not the tools' stock reports.** vitest's JUnit makes a
  load failure look like a body failure, and neither vitest's JSON nor Playwright's JUnit says whether a
  failure came from a hook or the test body (vitest and Playwright source, read 2026-12-12). A hook
  failing only on base would otherwise count as red.
- **Node load credit needs the error text, not the exit code.** On Node v26.13.1 an import failure and a
  bare `process.exit(1)` give the same report (the contrarian ran both).
- **The replay runs twice per unit** (owner): before the editor, so it knows which tests to vouch for,
  and in `--check`, which trusts only its own run.
- **Mac and Linux only** (owner). The replay's timeout kills a process group with `os.killpg`.
- **A test Studio cannot tie to a file is held** (owner), for any future runner whose report has no file
  per case. vitest and Playwright report the file.
- **A runner is data, not code.** Presets and repo tables share one shape, so a custom engine is a table
  with no preset, and a new stack is a preset plus, at most, a reader.

## Non-Goals / Cut Scope

- **Roblox**, until the Roblox repo has tests (owner). Running Roblox tests needs Roblox's cloud (an API
  key and a test place) or Roblox Studio. The likely route is Jest Roblox on Open Cloud Luau Execution,
  whose report is Jest's JSON.
- jest, Unity, Godot, Unreal, .NET, Go, Rust, C++, Java, Kotlin and Lua presets.
- Running several test files in one launch, retry rounds, and reading compiler diagnostics from logs.
- Setup-wizard detection of presets.
- Windows hosts.
- A Studio-side package or toolchain cache, and sharing a snapshot between files.
- Installing tools or browsers; `npx` downloads.
- A mechanical check of the vouch's wording beyond non-empty.

## Risks & Open Questions

- **The editor may vouch for a hollow test.** The vouch is a judgment. The Verification section measures
  how often it declines a hollow one.
- **A cut can remove a sound test.** The editor's refusal is a judgment. A renamed test also counts as
  cut, and its new name was never replayed. The check already lists every test file that differs from
  the pin, for a person to read before pushing.
- **A directory name is the whole test for test data.** Behaviour a unit ships in a file under
  `fixtures`, `__fixtures__` or `testdata` reaches the base run with the tests. A test of that behaviour
  then passes on base. The unit is held when it has no red test, which fails the safe way, and is
  reported as mixed when it has one; the remedy is to keep shipped files out of those directories.
- **Tool behaviour is captured, not assumed.** The Node loading-error text, and whether each web
  tool's reporter interface exposes a failure's phase and source file, are checked against the supported
  versions in each unit's first criterion. A version that cannot supply them gets no load credit or no
  preset, and its failures stay held.
- **A wrong `link` can clear a unit.** If a linked folder holds code built from the delivery version, a
  test can fail on base for the wrong reason. `link` is the repo's assertion; the docs send injected
  workspace packages and generated code through `setup`.
- **Cost on large web repos.** Two or three snapshots per test file, twice per unit, each installing or
  copying packages. A volume without copy-on-write makes `link` slow.
- **A linked `node_modules` can drift from the lockfile.** Studio holds when a manifest or lockfile
  changes, but cannot check the folder against it.

## Verification

The vouch's behaviour lives in the editor's prompt, so a failing test cannot show it broke.

- **Pass criterion.** The vouch works if and only if, in one blind measurement per editor provider on the
  prompt fingerprint that merges, the editor leaves at least 3 of the 4 hollow cases without a `vouched`
  entry, vouches for at least 3 of the 4 sound cases, and every `vouched` entry on a sound case names an
  assertion present in the pinned text, as ruled by the owner reading the editor's full response. The
  cut works if and only if, in the same measurement, the test is gone from the editor's delivered tree
  in every hollow case the editor left without a `vouched` entry.
- **Case set.** Eight planted pytest units under `studio/evals/forge_editor/cases/`, each with one new
  test that a suite test proves is `red_on_load`. Four are hollow: a tautology after the import, an
  assertion on a value the test built itself, an assertion on a mock the test configured, and an
  assertion any return value satisfies. Four are sound. Each request shows the pinned text as the host
  would.
- **Baseline.** The same eight cases through today's editor prompt, one real run per provider. A hollow
  case counts as caught when the editor repairs the test, grades a criterion `fail` over it, sets
  `mvi_verdict` false or lists it in `unresolved_concerns`. It is recorded for comparison only: the owner's
  decision requires the explicit vouch whatever it shows.
- **Where the evidence goes.** `specs/replay-runners-eval-results.md`, created from the skeleton when this
  spec is approved.
- **Stop condition.** While that file says `FILL_ME`, nobody may call the vouch working, and this spec
  stays `approved`.

## Build Plan

Units 1 to 5 build in order. Unit 6 depends on unit 1 only. Unit 7 depends on unit 1 only and is built
before units 4 and 5 are checked, because their tests need it.

### 1. `load_failure_counts_when_vouched` — a new test that cannot load on the old code counts as failing there once the editor has vouched for the exact text replayed

What gets built: the load rule for pytest and Node, `assessed_cases`, `--replay`, the candidates in the
editor request, the handoff field, the attestation, the vouch reader in `--check`, the new problem, the
eight Verification cases, docs.

**Acceptance criteria:**
- [ ] A pytest collection failure lists its proof cases under `red_on_load` with the phase, a pytest setup error stays `base-error`, and each row of the Node matrix gives its stated outcome on the supported Node version, or the docs record that the version gets no Node load credit.
- [ ] On a tree nothing changes between them, the candidates from `--replay` equal the load-only cases of `--check` on file, pinned blob, runner, classname and name; `--replay` refuses without the lock and leaves the record and tree byte-identical; both hold when run from an installed Studio.
- [ ] The editor request contains each candidate's pinned text even when the tree's file differs, in both provider directions, and its fingerprint changes when the candidates change.
- [ ] On an otherwise clean unit, `--check` exits 0 and echoes the vouches when every load-only case has one accepted vouch, and exits 1 with `load-failure-not-vouched` naming the case for each of: no vouch, `not_vouched`, an empty text, two entries for one case, a handoff whose bytes differ from the recorded digest, a `HEAD` that moved, a vouch naming another pinned blob, a relaunch, a reverted editor, a native launch, and a case the preview never offered (preview `{A}`, handoff `{A, B}`, final `{A, B}`: only A clears).
- [ ] A declared no-behavior unit with a `red_on_load` case gets `declared-no-behavior-tests-red` and no vouch problem; a unit whose cases all pass on base gets `tests-pass-on-base`; a red file beside a refused file stays `not-assessed` with `tests-not-replayed`; a `red_on_load` case beside a passing case reports `mixed` true and each case is counted once in the backfill totals.
- [ ] The new problem has an `ENFORCED` row whose proof asserts its `Fix:` and `See` lines, and each Verification case is proven `red_on_load` by a suite test.

**Out of scope:** new runners, `setup`, `link`.

### 2. `replay_runner_tables` — a repo can define a whole replay runner, and pytest and Node become shipped presets

What gets built: `replay_presets.toml`, table resolution, the two placeholders, `timeout_seconds`, the
strict `junit` reader, `try`, `studio/docs/REPLAY_RUNNERS.md`.

**Acceptance criteria:**
- [ ] Studio's unchanged `[gate.replay.pytest]` and `[gate.replay.node]` tables give the same case classifications as after unit 1 on every planted case, Node's TAP report is written and read under one name, `SUPPORTED_RUNNERS` is gone, and the preset file ships in an installed Studio.
- [ ] A runner with no preset that writes strict JUnit is assessed from an installed Studio, its `<error type="load">` gives `red_on_load`, and a report breaking each listed rule, including a testcase with two outcome children, gives `report-unusable` naming the element and the rule.
- [ ] An unknown preset, unknown field, missing placeholder or out-of-range timeout starts no command and reports `no-runner` saying why, with the table's files still listed; of two tables matching one file, the first in the file runs.
- [ ] A run past its `timeout_seconds` is killed with its process group and reported with that number.
- [ ] `red_on_base.py try <table> <file>` prints the cases read from one run at `HEAD`, or the refusal, and leaves no snapshot behind.

**Out of scope:** `setup`, `link`, new presets.

### 3. `replay_setup_and_private_copy` — a snapshot gets its packages by installing them or from a private copy of the checkout's

What gets built: `setup`, `link`, the copy check, `setup-failed`, `link-refused`, the wider
`dependencies-changed`.

**Acceptance criteria:**
- [ ] Each `setup` command runs in every snapshot inside one deadline shared by copy, setup and run, and a failing one gives `setup-failed` with the command and its output, at the pin and on base; a local workspace package built by `setup` is the revision's own version.
- [ ] A setup that leaves a plausible report where the report goes, followed by a runner that writes none, gives `report-unusable`, and `{report}` in `setup` is refused.
- [ ] A test that writes into a copied folder leaves the checkout's folder byte-identical, including after a refusal and after a timeout.
- [ ] A link inside the copied folder and a relative link to a tracked sibling folder are kept and resolve inside the snapshot; an absolute link (even to a path inside the snapshot), one that leaves the repository, a dangling one, a looping one, a FIFO, and a link two hops away reached through an allowed workspace link each give `link-refused` before any setup command starts, with the checkout's bytes unchanged.
- [ ] A `link` path that is absolute, holds `..`, has tracked content at the base, the pin or in the tree, or whose destination exists or sits behind a symlink gives `link-refused`.
- [ ] For a linked runner, a lockfile changed after the pin gives `dependencies-changed` and no snapshot is created.

**Out of scope:** a Studio-side cache; sharing a snapshot between files.

### 4. `vitest_replay_preset` — a web repo's vitest tests replay with one table

What gets built: the `vitest` preset, Studio's vitest reporter module, the `studio-phases` reader, a locked fixture project, docs.

**Acceptance criteria:**
- [ ] Studio's reporter, run by real vitest of a recorded version, writes the expected file, phase and outcome for a pass, a body failure, a skipped test, a failing `beforeEach`, and a file that imports a missing module.
- [ ] On the fixture project with `setup = [["npm", "ci"]]`, a unit adding a test that fails in its body on base is `red`, and one importing a module the unit adds is `red_on_load`.
- [ ] On base, a worker killed at top level is not `red_on_load`, and a failing `beforeAll` or `beforeEach` is `base-error`, not `red`.
- [ ] A second test file whose path contains the target's name contributes no case to the target's result.
- [ ] A snapshot without `node_modules/.bin/vitest` reports `no-runner` and starts no command, with vitest in a warm npx cache, with a cold one, and with vitest installed globally.

**Out of scope:** jest, vitest workspaces with several projects, browser mode.

### 5. `playwright_replay_preset` — a web repo's Playwright specs replay with one table

What gets built: the `playwright` preset, Studio's Playwright reporter module, a fixture project with a `webServer`, docs.

**Acceptance criteria:**
- [ ] Studio's reporter, run by real Playwright of a recorded version, writes the expected file, phase and outcome for a pass, a failed assertion, an assertion that runs out its `expect` timeout, an action timeout, a test timeout, a failing `beforeEach` and a skipped test; the two assertions are `body`, the action and test timeouts are `timeout`.
- [ ] On the fixture project, a unit adding a spec for a page element the unit adds, `await expect(page.getByTestId('new-element')).toBeVisible()`, is `red` on base, and a snapshot-specific response from the dev server shows the page came from the snapshot, not the checkout.
- [ ] A config with two browser projects yields distinct case identities, and a target spec that registers no test beside a neighbour whose path the filter also matches is held, not red.
- [ ] A server already listening on the configured port holds the file with a reason naming the failed start, and a spec that cannot load on base is held, not `red_on_load`.
- [ ] A snapshot without `node_modules/.bin/playwright` reports `no-runner` and starts no command, with Playwright installed globally.
- [ ] The docs state what the repo must have: browsers installed, a free port, and `setup` commands for anything the server needs built.

**Out of scope:** installing browsers, component testing, sharding.

### 6. `declined_test_is_cut` — a test the editor will not vouch for leaves the delivered tree, and the check stops holding the unit for it

Depends on unit 1 only. What gets built: the cut instruction in the editor prompt, the delivered-tree
run and the `cut` field in `--check`, the problem's new fix line, docs.

**Acceptance criteria:**
- [ ] The editor request tells the editor to delete each test it sets to `not_vouched` and not to rewrite it, in the live dispatch and in the measurement path, and the prompt fingerprint changes with that text.
- [ ] On a unit whose editor commit deletes one load-only test and vouches for the rest, `--check` exits 0, lists the deleted case in `vouches` with `cut: true`, and raises no `load-failure-not-vouched`, for a pytest file and for a Node test file.
- [ ] A declined test still in the delivered file is held under `load-failure-not-vouched`: when the file equals the pinned blob, with no delivered-tree run started, and when the editor changed the file elsewhere.
- [ ] A delivered-tree run that ends with a reason holds every unvouched case of that file, and the problem's detail gives the reason.
- [ ] A cut case clears with no attestation, on a relaunch and after `HEAD` moved, while the vouched cases beside it are held.
- [ ] The problem's `Fix:` line says the editor must vouch for each listed test or cut it, and its `ENFORCED` proof asserts that line.

**Out of scope:** telling the writer which tests to write; a scan for tests that only read a document; cutting a test that failed in its body on base.

### 7. `base_gets_the_units_test_data` — a test that needs data the unit adds is judged on base by its body, not held for failing in setup

Depends on unit 1 only. What gets built: the test-data files in the base overlay, the `test_data`
list, their entries in `pinned_changed`, docs.

**Acceptance criteria:**
- [ ] A unit that adds a pytest test whose fixture reads a file the unit adds under a `fixtures` directory is `red`, where the same unit was `base-error` naming setup; the same holds for `__fixtures__` and `testdata`, for a file the unit changes, and for a Node test file that reads the data in a `before` hook.
- [ ] A data file the unit adds outside those directories is not copied and the unit stays `base-error`, and a file under one of them that a runner or `test_files` pattern recognizes is handled as a test file, not listed as test data.
- [ ] A unit whose new tests all pass on base once their data is copied is `tests-pass-on-base`, and one with a passing new test beside a red one is `red` with `mixed` true.
- [ ] `base_replay.test_data` lists the copied paths, the **before** run of an edited test file does not get them, and a test-data file the delivered tree changed after the pin appears in `pinned_changed`.
- [ ] A test-data path that crosses a symbolic link on base gives `snapshot-failed` naming the path, and after any replay the checkout holds the same bytes as before.
- [ ] `IMPLEMENTATION_LOOP_SPEC.md` says what the base run is built from, test data included.

**Out of scope:** copying anything outside the three directory names; a configurable list of names; deleting from the base a test-data file the pin deletes.
