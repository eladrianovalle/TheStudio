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
| `report` | The report format the command writes: `pytest-junit`, `node-junit` or `junit`. |
| `setup` | Commands run in the snapshot before the test command, each a list of words: `[["npm", "ci"]]`. |
| `link` | Folders copied into the snapshot from the checkout, as paths relative to `cwd`. |
| `timeout_seconds` | How long one snapshot may take for its copies, its setup and its run together, from 1 to 86400. The default is 600. |

`argv` and `args` together must contain both placeholders:

- `{file}` becomes the test file's path relative to `cwd`. `setup` commands may use it too.
- `{report}` becomes the path the report must be written to, outside the snapshot. A `setup` command
  may not use it. The path is chosen after setup ends, so only the test command can write the report.

To set an environment variable for the run, make `env` the first word of `argv`.

## Presets

A preset is a table Studio ships in `studio/replay_presets.toml`. Studio ships `pytest` and `node`.
Each supplies `args` and `report`, so the repository's table only needs `files`, `argv` and, when the
tests run from a subdirectory, `cwd`.

A table named `pytest` or `node` takes the preset of the same name. A table with any other name takes
one by setting `preset = "pytest"`. A field the repository sets replaces the preset's field whole: a
table that sets `args` must write the report flags and `{file}` itself.

The `node` preset writes a TAP report beside the JUnit one, at `{report}.tap`, and the `node-junit`
reader looks for it there. A table that replaces the preset's `args` has to keep that flag.

## Which table runs a file

Tables are tried in the order the config file lists them, and the first whose `files` matches a test
file runs it. A later table never sees that file, even when the first cannot be used.

A table that cannot be used starts no command. Each of its files is listed with
`no-runner: [gate.replay.<name>] is not usable: <why>`. That covers a field this page does not list, a
preset Studio does not ship, a missing `argv` or `report`, a missing placeholder, a `cwd` that is
absolute or holds `..`, a `setup` that is not a list of commands or uses `{report}`, a `link` that is
not a list of paths, and a `timeout_seconds` outside its range. A table with no `files` list matches
nothing.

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
- a folder that an allowed link leads to holds such a link;
- the copied folder holds anything that is not a regular file, a folder or a symbolic link, such as a
  FIFO.

A link to something inside the copied folder, and a relative link to a tracked folder of the
repository, are kept and resolve inside the snapshot. That covers the links npm and pnpm workspaces
create.

For a table with `link`, a manifest or lockfile that changed anywhere between the unit base and the
delivered tree gives `dependencies-changed`, before any snapshot is made, because the copied folder
reflects what the checkout has installed now.

## A run that takes too long

Copying, setup and the test command share one `timeout_seconds` budget per snapshot. Whatever is
still going when it runs out is killed with its process group, and the file reports
`report-unusable: timed out after <N> seconds`.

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
