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
| `timeout_seconds` | How long one run may take, from 1 to 86400. The default is 600. |

`argv` and `args` together must contain both placeholders:

- `{file}` becomes the test file's path relative to `cwd`.
- `{report}` becomes the path the report must be written to, outside the snapshot.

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
absolute or holds `..`, and a `timeout_seconds` outside its range. A table with no `files` list
matches nothing.

## A run that takes too long

A run still going after `timeout_seconds` is killed together with every process it started, and the
file reports `report-unusable: timed out after <N> seconds`.

## Strict `junit`: the contract for a custom engine

A runner with no preset reports in the `junit` format. The reader accepts exactly this:

- The root element is `testsuites` or `testsuite`.
- Every `testcase` has a non-empty `classname` and `name`, and no two share both.
- A `testcase` with no outcome child passed. `<failure>` means the test's body failed. `<skipped>`
  means it was skipped. `<error>` means anything else went wrong.
- A `testcase` has at most one of those children.

A report that breaks a rule is `report-unusable`, and the reason names the testcase and the rule.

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
an earlier table matches the file first, no pattern of the table matches it, or the run gave no usable
report. `--config <path>` names a gate config other than the repository's own.

Try a table before a unit depends on it. A unit whose test file ends in `no-runner` or
`report-unusable` is held.
