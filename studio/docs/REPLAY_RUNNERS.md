# Replay Runners

After a `/motora:forge` run, the check re-runs the unit's new tests on the code from before the unit
(the base replay, described in `IMPLEMENTATION_LOOP_SPEC.md`). A **runner table** tells that replay
how to run one test file and which report format the run writes. This page is the reference for
writing one. The design is in `specs/replay-runners.md`.

## A table

Runner tables live in the gate config (`.studio/implementation_loop.toml`), one per
`[gate.replay.<name>]`:

```toml
[gate.replay.pytest]
files = ["tests/test_*.py"]
argv = ["python", "-m", "pytest"]

[gate.replay.engine]
files = ["checks/*.check"]
argv = ["tools/run-check", "{file}", "--junit", "{report}"]
report = "junit"
timeout_seconds = 120
```

| Field | Meaning |
|---|---|
| `files` | Patterns for the test files this runner covers, relative to the repository root. Required. |
| `argv` | The command, run without a shell. Required unless a preset supplies it. |
| `args` | Words appended to `argv`. Presets keep their report flags here. |
| `cwd` | The directory the command runs in, relative to the repository root, with no `..`. |
| `preset` | A shipped preset to start from. |
| `report` | The report format the command writes: `pytest-junit`, `node-junit`, `studio-phases` or `junit`. |
| `setup` | Commands run in the snapshot before the test command, each a list of words: `[["npm", "ci"]]`. |
| `link` | Folders copied into the snapshot from the checkout, as paths relative to `cwd`. |
| `timeout_seconds` | How long one snapshot may take for its copies, its setup and its run together, from 1 to 86400. The default is 600. |

`argv` and `args` together must contain both placeholders:

- `{file}` becomes the test file's path relative to `cwd`. `setup` commands may use it too.
- `{report}` becomes the path the report must be written to, outside the snapshot. A `setup` command
  may not use it. The path is chosen after setup ends.

A third placeholder is optional: `{studio}` becomes the directory Studio's own source is installed in,
in `argv` and `args`. A table uses it to pass the tool a reporter module that Studio ships.

To set an environment variable for the run, make `env` the first word of `argv`.

## Presets

A preset is a table Studio ships in `studio/replay_presets.toml`. Studio ships `pytest`, `node`,
`vitest` and `playwright`. `pytest` and `node` supply `args` and `report`, so the repository's table only
needs `files`, `argv` and, when the tests run from a subdirectory, `cwd`. `vitest` and `playwright` supply
`argv` too.

A table named `pytest` or `node` takes the preset of the same name. A table with any other name takes
one by setting `preset = "pytest"`. A field the repository sets replaces the preset's field whole: a
table that sets `args` must write the report flags and `{file}` itself.

The `node` preset writes a TAP report beside the JUnit one, at `{report}.tap`, and the `node-junit`
reader looks for it there. A table that replaces the preset's `args` has to keep that flag.

### vitest

```toml
[gate.replay.web]
files = ["web/src/**/*.test.ts"]
preset = "vitest"
cwd = "web"
setup = [["npm", "ci"]]
```

The preset runs the snapshot's own `node_modules/.bin/vitest` on one file, with a reporter Studio
ships in `studio/replay_reporters/vitest.mjs`. The reporter writes the `studio-phases` report described
below, because vitest's own reports cannot tell a failed hook from a failed test. What it writes:

| On the old code | Report | Result |
|---|---|---|
| an assertion or error in the test body | `failed`, phase `body` | `red` |
| the file imports a module or package that is not there | `load_error`, no case | `red_on_load` |
| a `beforeEach`, `afterEach`, `beforeAll` or `afterAll` fails or times out | `failed`, phase `hook`, for every test the hook covers | `base-error` |
| the test runs out of time | `failed`, phase `timeout` | `base-error` |
| a cleanup returned by `beforeEach`, an `aroundEach`, an `onTestFinished` callback or a fixture's teardown fails | `failed`, phase `unknown` | `base-error` |
| any test fails in a file that defines fixtures, its own or imported, with `extend`, `override` or `scoped` | `failed`, phase `unknown` | `base-error` |
| the test body fails and so does anything else, in the same attempt or another retry | `failed`, phase `unknown` | `base-error` |
| the file throws while loading, calls `process.exit`, registers no test, or its worker dies | one `failed` case named after the file, phase `unknown` | `base-error` |
| an error nothing caught, beside any outcome | a `failed` case named `unhandled error`, phase `unknown` | `base-error` |

A test that imports a name an existing module does not export yet loads fine under vitest and fails in
its body, so it is `red`, not `red_on_load`.

vitest tells a reporter when a hook starts and ends, and nothing about fixtures, cleanups, `aroundEach`
or `onTestFinished`. So a failure counts as `body` only on positive evidence. For the replay run the
reporter switches vitest to a runner Studio ships, `studio/replay_reporters/vitest_runner.mjs`, which
counts the errors vitest records from the function passed to `it` or `test`. A failed test is `body` only when
that count equals the number of errors the test recorded, over every retry. One error from anywhere
else makes it `unknown`.

vitest sets a fixture up inside that same call, so the runner cannot tell a fixture's setup from the
test body. It watches the one function every fixture definition passes through in vitest, whichever
of `extend`, `override` or `scoped` was called and on whichever variant of `test`. Once a fixture has
been defined in the worker it counts nothing, and every failing test of such a file is held. It also
counts nothing when it cannot find that function. A unit whose new tests use fixtures clears only
through a test that cannot load on the old code.

A repository's own `runner` setting is not used during replay.

This is checked against real vitest 4.1.12 and 5.1.2 in `studio/tests/test_replay_vitest_preset.py`.
Under any other major version the runner is not switched and every failure is written with phase
`unknown`, so the file is held until that version is checked and added to the reporter's list.

vitest treats the file as a filter, so `src/door.test.ts` also runs `nested/src/door.test.ts`. The
neighbour's cases are reported under its own path and dropped. Unhandled errors with a test path
follow that file. A worker error without a path follows files the workers did not finish, when
vitest identifies any. Other unhandled errors apply to the whole run. Workspaces with several
projects and browser mode are not supported.

### Playwright

```toml
[gate.replay.e2e]
files = ["web/e2e/**/*.spec.ts"]
preset = "playwright"
cwd = "web"
setup = [["npm", "ci"]]
```

The preset runs the snapshot's own `node_modules/.bin/playwright test` on one spec, with `CI=1`, no
retries, and a reporter Studio ships in `studio/replay_reporters/playwright.mjs`. Playwright's own
JUnit report writes the same failure for an assertion in the test and an error thrown by a
`beforeEach`, so the reporter reads each test's steps instead.

**What the repository must have:**

- **Browsers installed on the machine.** Studio installs none. Run `npx playwright install` once for
  the Playwright version the repository locks; every snapshot uses the machine's browser cache.
- **A free port.** Each snapshot starts its own server from the config's `webServer`, on the port
  the config names. Stop your dev server before a `/motora:forge` check. When something is already
  listening there, Playwright refuses to start and the file is held, with a reason that quotes
  Playwright's message: `run error (Error: http://localhost:5173 is already used, ...)`.
- **A `webServer` that does not reuse a running server under `CI`.** A reused server is the checkout's
  code, not the snapshot's, so the old code would never be tested:

  ```ts
  webServer: { command: 'npm run dev', url: 'http://localhost:5173', reuseExistingServer: !process.env.CI }
  ```

  A config with `reuseExistingServer: true` cannot be replayed.
- **`setup` commands for everything the server needs built.** A snapshot is a bare checkout: `npm ci`
  for the packages, then any build the `webServer` command expects to find, such as
  `["npm", "run", "build"]` for a server that serves `dist/`.

What the reporter writes:

| On the old code | Report | Result |
|---|---|---|
| an assertion fails in the test, or in a helper or step the test awaits | `failed`, phase `body` | `red` |
| an auto-retrying assertion runs out its `expect` timeout, as `await expect(page.getByTestId('new-element')).toBeVisible()` does when the element is not on the page | `failed`, phase `body` | `red` |
| an action such as `click` runs out its own timeout | `failed`, phase `timeout` | `base-error` |
| the test runs out its test timeout | `failed`, phase `timeout` | `base-error` |
| a `beforeEach`, `beforeAll`, `afterEach`, `afterAll` or a fixture fails, with or without a failure in the test | `failed`, phase `hook` | `base-error` |
| the test was interrupted, did not run, or passed when it was marked `test.fail()` | `failed`, phase `unknown` | `base-error` |
| the error was thrown outside the test's own lines, as when a `beforeEach` or a fixture starts work it does not wait for and that work fails while the test runs | `failed`, phase `unknown` | `base-error` |
| the function passed to `test` has a name, or the test's title is not written on the line that declares it | `failed`, phase `unknown` | `base-error` |
| the spec cannot load, the server cannot start, or a worker dies | a run error | `base-error` |

A spec that imports a module the unit adds is held, not `red_on_load`: Playwright reports a spec it
cannot load as an error of the whole run, which the reporter cannot tie to one file. Write the new
spec against the page, as above, so it loads on the old code and fails in its body.

A failed test is `body` only when Playwright's `Before Hooks` step is present, no hook or fixture
step holds an error, and every error came from inside the test. Playwright gives a reporter no step
for an error that setup code throws later, so the reporter reads where each error was thrown. The
outermost frame of its stack has to be an unnamed function in the test's file, at or after the line
that declares the test and before the next test, hook or fixture the file declares. The test's title
has to be written on the line Playwright reports for it, which shows the reported positions are
those of the source file: Playwright 1.57 reports other positions for a `.js` spec in a package with
`"type": "module"` under some Node versions, and those failures are held.

One case is left: an unnamed callback written between a test and the next declaration, started by
setup code and failing while that test runs, reads as the test's own failure. A test marked `test.fail()` is `passed` only when it failed in its body: with
a failure anywhere else it is written as `failed` with that phase, although Playwright itself counts
it as expected. The phases are checked against real Playwright 1.57.0, 1.62.0 and 1.66.1 in
`studio/tests/test_replay_playwright_preset.py`. Under any other minor version every failure is
written with phase `unknown`, so the file is held until that version is checked and added to the
reporter's list.

A case's name ends with its project, `opens [chromium]`, so a config with several browser projects
gives one case per browser. Playwright reads the file as a regular expression, so `e2e/door.spec.ts`
also runs `nested/e2e/door.spec.ts`. The neighbour's cases are reported under its own path and
dropped. Component testing and sharding are not supported.

## Which table runs a file

Tables are tried in the order the config file lists them, and the first whose `files` matches a test
file runs it. A later table never sees that file, even when the first cannot be used.

A table that cannot be used starts no command. Each of its files is listed with
`no-runner: [gate.replay.<name>] is not usable: <why>`. That covers a field this page does not list, a
preset Studio does not ship, a missing `argv` or `report`, a missing placeholder, a `cwd` that is
absolute or holds `..`, a `setup` that is not a list of commands or uses `{report}`, a `link` that is
not a list of paths, and a `timeout_seconds` outside its range. A table with no `files` list matches
nothing.

## A tool that must come from the snapshot

When the command of a table is a path under `node_modules/.bin/`, such as
`argv = ["node_modules/.bin/vitest"]` or the same after `env NAME=value` words, Studio looks for that
file in the snapshot, under `cwd`, after `setup` ends. When it is not there, no test command starts
and the file reports `no-runner: <tool> is not installed in the snapshot`. A copy of the tool
installed globally or kept in the `npx` cache is never used, because it can be another version. Write
the path this way instead of `npx <tool>`, and get the package into the snapshot with `setup` or
`link`.

## Packages in a snapshot

A snapshot is a bare checkout of one commit, so it has no installed packages. A table gets them in
one of two ways, or both.

**`setup` installs or builds them.** Each command runs in the snapshot's `cwd`, without a shell, in
the order listed, in every snapshot. Studio installs and caches nothing itself: `npm ci` uses the
machine's own cache and network. A command that exits non-zero or cannot start gives
`setup-failed`, with the command and the last lines it printed, and the test command does not run.

```toml
[gate.replay.engine]
files = ["checks/*.check"]
argv = ["tools/run-check", "{file}", "--junit", "{report}"]
report = "junit"
setup = [["npm", "ci"], ["npm", "run", "build:shared"]]
```

**`link` copies a folder from the checkout.** Despite the name it is a private copy, never a link,
so a test that writes into it cannot change the checkout. The copy is copy-on-write where the volume
allows it and a plain copy otherwise, which is slow for a large folder.

```toml
link = ["node_modules"]
```

Listing a folder under `link` is your statement that it holds only dependencies that do not change
with the revision, or links into the repository's own source. The copy comes from the checkout as it
is now, so anything in it built from the unit's code makes the replay wrong: a test can pass on the
old code because the build is new, or fail there for the wrong reason. A workspace package that pnpm
injects as copied files, generated first-party code and build caches belong in `setup`, which builds
them from each snapshot's own revision. Studio cannot check that the folder matches the lockfile.

A copy is refused with `link-refused`, and nothing runs, when:

- the path is absolute, holds `..`, or is not a folder in the checkout;
- the path has tracked content at the unit base, at the pin or in the delivered tree;
- its destination already exists in the snapshot, or sits behind a symbolic link there;
- the copied folder holds a symbolic link written as an absolute path, one that dangles or loops, or
  one that resolves outside the snapshot;
- a link leads through another unsafe link, or to a folder that holds one;
- the copied folder holds anything that is not a regular file, a folder or a symbolic link, such as a
  FIFO.

A link to something inside the copied folder, and a relative link to a tracked folder of the
repository, are kept and resolve inside the snapshot. That covers the links npm and pnpm workspaces
create.

For a table with `link`, a manifest or lockfile that changed anywhere between the unit base and the
delivered tree gives `dependencies-changed`, before any snapshot is made, because the copied folder
reflects what the checkout has installed now.

## A run that takes too long

Copying, checking each copy, setup and the test command share one `timeout_seconds` budget per
snapshot. A command still going when it runs out is killed with its process group, and the file
reports `report-unusable: timed out after <N> seconds`.

## Strict `junit`: the contract for a custom engine

A runner with no preset reports in the `junit` format. The reader accepts exactly this:

- The root element is `testsuites` or `testsuite`.
- Every `testcase` has a non-empty `classname` and `name`, and no two share both.
- A `testcase` with no outcome child passed. `<failure>` means the test's body failed. `<skipped>`
  means it was skipped. `<error>` means anything else went wrong.
- A `testcase` has at most one of those children.

A report that breaks a rule is `report-unusable`, and the reason names the element and the rule.

**Load failures.** A new test often cannot load on the old code, because what it imports does not
exist yet. To have that counted, the wrapper writes a report whose only `testcase` holds
`<error type="load">`, under a `classname` and `name` no real test uses. The error's `message`
attribute, or the last line of its text, is shown to the editor as the diagnostic. The new cases are
then `red_on_load`, and the `/motora:forge` editor has to vouch for each one. A load error beside any
other testcase is a `base-error`, and the file is held.

## `studio-phases`: a report that says where a failure happened

A stock JUnit report often cannot tell a failed assertion from a failed hook. The `studio-phases`
format is one JSON document that can:

```json
{"files": [{"path": "web/src/door.test.ts", "load_error": null,
            "cases": [{"classname": "door", "name": "opens",
                       "outcome": "failed", "phase": "body", "message": "..."}]}]}
```

- `path` is the test file a case was defined in, written the way `{file}` was. The reader keeps
  only the entry whose `path` equals the file being replayed, so a neighbouring file the tool also
  selected adds no case.
- `outcome` is `passed`, `failed` or `skipped`. `classname` may be empty; `name` may not.
- `phase` says where a failed case failed. Only `body` counts as the test failing. Any other phase,
  such as `hook`, `timeout` or `unknown`, and a failed case with no phase, is a `base-error` on the
  old code.
- `load_error` is text when the file could not be loaded, and `null` otherwise. An entry with a
  load error and no case makes the new cases `red_on_load`, with that text as the diagnostic. A load
  error beside a case is a `base-error`.

The document may also hold `errors`, a list of texts for failures of the whole run, such as a server
that could not start. Any entry holds the file: `control-not-green` at the pin and `base-error` on the
old code, with the first line of each text in the reason.

A document that does not have this shape is `report-unusable`.

## Trying a table

```bash
python studio/red_on_base.py try <table> <file>
```

Run it from inside the repository, with the file's path relative to the repository root. It checks
the table the way the replay does, runs the file once in a throwaway copy of the commit at `HEAD`,
prints each case the report holds with its outcome, and removes the copy. The file has to be
committed, because the copy holds `HEAD` and not the working tree.

When the table cannot run the file, it prints the reason instead and exits 1: the table is not usable,
an earlier table matches the file first, no pattern of the table matches it, a `link` path was
refused, a `setup` command failed, or the run gave no usable report. `--config <path>` names a gate config other than the repository's own.

Try a table before a unit depends on it. A unit whose test file ends in `no-runner`, `setup-failed`,
`link-refused` or `report-unusable` is held.
