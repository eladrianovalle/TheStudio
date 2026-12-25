import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

import gate_routes
import red_on_base
from config_loading import tomllib
from impl_loop import STUDIO_ROOT
from pinned_engine_support import copy_engine
from test_red_on_base import (
    DOUBLE_CODE,
    DOUBLE_TEST,
    GATE_CONFIG,
    PYTEST_ARGV,
    Unit,
    git,
    only_file,
    run_impl_loop,
)

GATE_HEAD = '[gate]\ntest_command = "true"\n\n'
LOGGING_PYTEST = [sys.executable, "tools/runner.py", "log"]

ENGINE = '''import sys
from pathlib import Path
from xml.sax.saxutils import quoteattr

check, report = Path(sys.argv[1]), Path(sys.argv[2])
values = dict(line.split("=") for line in Path("values.txt").read_text().split())
cases = []
for line in check.read_text().splitlines():
    words = line.split()
    if words[0] == "needs" and words[1] not in values:
        message = quoteattr("no value named " + words[1])
        cases.append(f'<testcase classname="engine" name="load"><error type="load" message={message} /></testcase>')
        break
    if words[0] == "expect":
        body = "" if values.get(words[2]) == words[3] else "<failure />"
        cases.append(f"<testcase classname={quoteattr(check.stem)} name={quoteattr(words[1])}>{body}</testcase>")
report.write_text("<testsuites><testsuite>" + "".join(cases) + "</testsuite></testsuites>")
'''
ENGINE_TABLE = (
    "[gate.replay.engine]\n"
    'files = ["checks/*.check"]\n'
    f"argv = {json.dumps([sys.executable, 'tools/engine.py', '{file}', '{report}'])}\n"
    'report = "junit"\n'
)
COPY_THE_FILE_AS_THE_REPORT = "import shutil, sys; shutil.copy(sys.argv[1], sys.argv[2])"
EMIT_TABLE = (
    "[gate.replay.emit]\n"
    'files = ["reports/*.xml"]\n'
    f"argv = {json.dumps([sys.executable, '-c', COPY_THE_FILE_AS_THE_REPORT, '{file}', '{report}'])}\n"
    'report = "junit"\n'
)

SLOW_PARENT = '''import os
import subprocess
import sys
import time

child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
with open(os.environ["REPLAY_LOG"], "w") as log:
    log.write(str(child.pid))
time.sleep(60)
'''


def pytest_table(name: str, argv: list[str], fields: str = "") -> str:
    return f'[gate.replay.{name}]\nfiles = ["tests/test_*.py"]\nargv = {json.dumps(argv)}\n{fields}'


def unit_with_config(root: Path, config_text: str, files: dict | None = None) -> Unit:
    unit = Unit(root)
    for path, text in (files or {}).items():
        unit.write(path, text)
    unit.write(GATE_CONFIG, config_text)
    unit.commit("setup")
    unit.base_sha = git(unit.repo, "rev-parse", "HEAD")
    unit.config_digest = gate_routes.file_digest(unit.repo / GATE_CONFIG)
    return unit


def engine_unit(root: Path) -> Unit:
    return unit_with_config(
        root, GATE_HEAD + ENGINE_TABLE, {"tools/engine.py": ENGINE, "values.txt": "door=shut\n"},
    )


def resolve(name: str, table: dict) -> dict:
    return red_on_base.resolve_runner(name, table, red_on_base.load_presets())


def process_is_gone(pid: int) -> bool:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    return False


def run_try(unit: Unit, *arguments: str, entry: Path = STUDIO_ROOT / "red_on_base.py") -> subprocess.CompletedProcess:
    environment = {**os.environ, "TMPDIR": str(unit.scratch)}
    return subprocess.run(
        [sys.executable, str(entry), "try", *arguments],
        cwd=str(unit.repo), capture_output=True, text=True, env=environment,
    )


def test_studios_own_tables_resolve_through_the_shipped_presets():
    with open(STUDIO_ROOT / ".studio" / "implementation_loop.toml", "rb") as handle:
        runners, _ = red_on_base.parse_replay_tables(tomllib.load(handle))

    assert list(runners) == ["pytest", "node"]
    assert runners["pytest"] == {
        "files": ["studio/tests/test_*.py"],
        "argv": ["python", "-m", "pytest"],
        "args": ["-p", "no:cacheprovider", "--junitxml={report}", "{file}"],
        "cwd": "studio",
        "report": "pytest-junit",
        "setup": [],
        "link": [],
        "timeout_seconds": 600,
        "unusable": None,
    }
    assert runners["node"]["argv"] == ["node"]
    assert runners["node"]["report"] == "node-junit"
    assert runners["node"]["unusable"] is None


def test_the_command_puts_the_file_and_the_report_where_the_placeholders_are():
    runner = resolve("pytest", {"files": ["tests/test_*.py"], "argv": ["python", "-m", "pytest"]})

    command = red_on_base.runner_command(runner, "tests/test_door.py", Path("/scratch/report.xml"))

    assert command == [
        "python", "-m", "pytest", "-p", "no:cacheprovider", "--junitxml=/scratch/report.xml", "tests/test_door.py",
    ]


def test_nodes_tap_report_is_written_where_the_reader_looks_for_it():
    runner = resolve("node", {"files": ["tests/*.test.mjs"], "argv": ["node"]})
    report = Path("/scratch/report.xml")

    command = red_on_base.runner_command(runner, "tests/door.test.mjs", report)

    assert red_on_base.tap_path(report) == Path("/scratch/report.xml.tap")
    assert f"--test-reporter-destination={red_on_base.tap_path(report)}" in command
    assert f"--test-reporter-destination={report}" in command


def test_the_fixed_runner_list_is_gone():
    assert not hasattr(red_on_base, "SUPPORTED_RUNNERS")
    assert not hasattr(red_on_base, "_report_flags")


def test_the_preset_file_ships_in_an_installed_studio(tmp_path):
    installed = copy_engine(tmp_path / "engine")

    printed = subprocess.run(
        [sys.executable, "-c", "import json, red_on_base; print(json.dumps(red_on_base.load_presets()))"],
        cwd=str(installed), capture_output=True, text=True, check=True,
    )

    assert (installed / "replay_presets.toml").is_file()
    presets = json.loads(printed.stdout)
    assert sorted(presets) == ["node", "playwright", "pytest", "vitest"]
    assert presets == red_on_base.load_presets()


def test_a_table_with_another_name_takes_a_preset_by_naming_it():
    runner = resolve("unit", {"files": ["tests/test_*.py"], "argv": ["python", "-m", "pytest"], "preset": "pytest"})

    assert runner["unusable"] is None
    assert runner["report"] == "pytest-junit"
    assert runner["args"] == ["-p", "no:cacheprovider", "--junitxml={report}", "{file}"]


def test_a_field_set_in_the_repo_replaces_the_presets_whole():
    runner = resolve("pytest", {
        "files": ["tests/test_*.py"], "argv": ["python", "-m", "pytest"], "args": ["--junitxml={report}", "-x", "{file}"],
    })

    assert runner["args"] == ["--junitxml={report}", "-x", "{file}"]
    assert runner["report"] == "pytest-junit"


@pytest.mark.parametrize("timeout_seconds", [1, 86400])
def test_a_timeout_at_either_end_of_the_range_is_usable(timeout_seconds):
    runner = resolve("pytest", {
        "files": ["tests/test_*.py"], "argv": ["python", "-m", "pytest"], "timeout_seconds": timeout_seconds,
    })

    assert runner["unusable"] is None
    assert runner["timeout_seconds"] == timeout_seconds


@pytest.mark.parametrize(
    ("name", "fields", "why"),
    [
        ("engine", {"argv": ["engine", "{file}", "{report}"]}, "report must be one of pytest-junit, node-junit, studio-phases, junit"),
        ("engine", {"report": "junit"}, "argv is required and must be a list of words"),
        ("pytest", {"argv": ["python"], "args": "{file} {report}"}, "args must be a list of words"),
        ("pytest", {"argv": ["python"], "cwd": "../elsewhere"}, "cwd must be a relative path with no .."),
        ("pytest", {"argv": ["python"], "cwd": "/elsewhere"}, "cwd must be a relative path with no .."),
    ],
)
def test_a_table_missing_what_a_run_needs_is_not_usable(name, fields, why):
    runner = resolve(name, {"files": ["checks/*"], **fields})

    assert runner == {"files": ["checks/*"], "unusable": why}


@pytest.mark.parametrize(
    ("fields", "why"),
    [
        ('preset = "jest"\n', "unknown preset jest; Studio ships node, playwright, pytest, vitest"),
        ('colour = "red"\nshape = "round"\n', "unknown field colour, shape"),
        ('args = ["--junitxml={report}"]\n', "argv and args together must contain {file}"),
        ('args = ["{file}"]\n', "argv and args together must contain {report}"),
        ('args = ["{file}", "{report}", "\\u0000"]\n', "argv and args cannot contain a null character"),
        ('cwd = "\\u0000"\n', "cwd cannot contain a null character"),
        ("timeout_seconds = 0\n", "timeout_seconds must be a whole number from 1 to 86400"),
        ("timeout_seconds = 86401\n", "timeout_seconds must be a whole number from 1 to 86400"),
        ("timeout_seconds = 1.5\n", "timeout_seconds must be a whole number from 1 to 86400"),
        ("timeout_seconds = true\n", "timeout_seconds must be a whole number from 1 to 86400"),
        ('timeout_seconds = "60"\n', "timeout_seconds must be a whole number from 1 to 86400"),
    ],
)
def test_a_table_that_is_not_usable_starts_no_command_and_its_file_says_why(tmp_path, monkeypatch, fields, why):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    unit = unit_with_config(tmp_path, GATE_HEAD + pytest_table("pytest", LOGGING_PYTEST, fields))
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "not-assessed"
    assert entry["path"] == "tests/test_double.py"
    assert entry["runner"] == "pytest"
    assert entry["matched_by"] == "gate.replay.pytest"
    assert entry["reason"] == f"no-runner: [gate.replay.pytest] is not usable: {why}"
    assert not log.exists()


def test_of_two_tables_matching_one_file_the_first_in_the_file_runs(tmp_path, monkeypatch):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    first = pytest_table("zeta", LOGGING_PYTEST, 'preset = "pytest"\n')
    second = pytest_table("alpha", [sys.executable, "tools/runner.py", "garbage"], 'preset = "pytest"\n')
    unit = unit_with_config(tmp_path, GATE_HEAD + first + "\n" + second)
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert entry["runner"] == "zeta"
    assert entry["matched_by"] == "gate.replay.zeta"
    assert entry["red"] == ["tests.test_double::test_double"]
    assert log.read_text() == "ran\nran\n"


def test_a_first_table_that_is_not_usable_keeps_its_file_from_the_next_table(tmp_path, monkeypatch):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    first = pytest_table("zeta", PYTEST_ARGV, 'preset = "jest"\n')
    second = pytest_table("alpha", LOGGING_PYTEST, 'preset = "pytest"\n')
    unit = unit_with_config(tmp_path, GATE_HEAD + first + "\n" + second)
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert entry["reason"].startswith("no-runner: [gate.replay.zeta] is not usable: unknown preset jest")
    assert not log.exists()


def test_a_runner_with_no_preset_that_writes_strict_junit_is_assessed(tmp_path):
    unit = engine_unit(tmp_path)
    unit.write("values.txt", "door=open\n")
    unit.write("checks/door.check", "expect door_is_open door open\nexpect door_is_known door open\n")
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "red"
    assert entry["runner"] == "engine"
    assert entry["reason"] is None
    assert entry["red"] == ["door::door_is_known", "door::door_is_open"]


def test_a_strict_junit_case_that_passes_on_base_is_passed_on_base(tmp_path):
    unit = engine_unit(tmp_path)
    unit.write("checks/door.check", "expect door_is_shut door shut\n")
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "pass-on-base"
    assert only_file(result)["passed_on_base"] == ["door::door_is_shut"]


def test_a_strict_junit_load_error_on_base_is_red_on_load(tmp_path):
    unit = engine_unit(tmp_path)
    unit.write("values.txt", "door=shut\nlock=on\n")
    unit.write("checks/lock.check", "needs lock\nexpect lock_is_on lock on\n")
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "red"
    assert entry["red_on_load"] == [{"classname": "lock", "name": "lock_is_on"}]
    assert entry["load_failure"] == {"phase": "load", "diagnostic": "no value named lock"}
    assert entry["red"] == []


def test_a_strict_junit_runner_is_assessed_from_an_installed_studio(tmp_path):
    installed = copy_engine(tmp_path / "engine")
    unit = engine_unit(tmp_path)
    unit.write(".studio/VERSION", "v1.0.0\n")
    unit.commit("pin studio")
    entry = installed / "impl_loop.py"
    launched = run_impl_loop(entry, unit.repo, "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr
    unit.write("values.txt", "door=open\nlock=on\n")
    unit.write("checks/door.check", "expect door_is_open door open\n")
    unit.write("checks/lock.check", "needs lock\nexpect lock_is_on lock on\n")
    unit.commit("writer: demo")

    completed = run_impl_loop(entry, unit.repo, "--check")

    replay = json.loads(completed.stdout)["base_replay"]
    by_path = {file["path"]: file for file in replay["files"]}
    assert replay["verdict"] == "red"
    assert by_path["checks/door.check"]["red"] == ["door::door_is_open"]
    assert by_path["checks/lock.check"]["red_on_load"] == [{"classname": "lock", "name": "lock_is_on"}]
    assert by_path["checks/lock.check"]["load_failure"]["phase"] == "load"


@pytest.mark.parametrize(
    ("report", "detail"),
    [
        (
            '<suite><testcase classname="door" name="opens" /></suite>',
            "the root element <suite> breaks the rule that the root is testsuites or testsuite",
        ),
        (
            '<testsuite><testcase classname="door" name="opens" /><testcase classname="door" name="" /></testsuite>',
            'testcase 2 (classname "door", name "") breaks the rule that every testcase has a non-empty '
            "classname and name",
        ),
        (
            '<testsuite><testcase name="opens" /></testsuite>',
            'testcase 1 (classname "", name "opens") breaks the rule that every testcase has a non-empty '
            "classname and name",
        ),
        (
            '<testsuites><testsuite><testcase classname="door" name="opens" /></testsuite>'
            '<testsuite><testcase classname="door" name="opens" /></testsuite></testsuites>',
            'testcase 2 (classname "door", name "opens") breaks the rule that classname and name are unique as a pair',
        ),
        (
            '<testsuite><testcase classname="door" name="opens"><failure /><error /></testcase></testsuite>',
            'testcase 1 (classname "door", name "opens") breaks the rule that a testcase has at most one '
            "outcome child (it has failure, error)",
        ),
        (
            '<testsuite><testcase classname="door" name="opens"><skipped /><skipped /></testcase></testsuite>',
            'testcase 1 (classname "door", name "opens") breaks the rule that a testcase has at most one '
            "outcome child (it has skipped, skipped)",
        ),
    ],
)
def test_a_strict_junit_report_breaking_a_rule_is_report_unusable_naming_the_element_and_the_rule(
    tmp_path, report, detail,
):
    unit = unit_with_config(tmp_path, GATE_HEAD + EMIT_TABLE)
    unit.write("reports/door.xml", report)
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "not-assessed"
    assert only_file(result)["reason"] == f"report-unusable: {detail}"


def test_the_strict_reader_gives_each_child_its_outcome_and_ignores_other_children(tmp_path):
    report_path = tmp_path / "report.xml"
    report_path.write_text(
        "<testsuites><testsuite>"
        '<testcase classname="door" name="opens"><system-out>creak</system-out></testcase>'
        '<testcase classname="door" name="locks"><failure message="still open" /></testcase>'
        '<testcase classname="door" name="paints"><skipped /></testcase>'
        '<testcase classname="door" name="hangs"><error type="crash" message="segfault" /></testcase>'
        '<testcase classname="door" name="builds"><error type="load">first line\nlast line\n</error></testcase>'
        "</testsuite></testsuites>"
    )

    report = red_on_base.read_report(report_path, "junit").report

    assert report.outcomes == {
        ("door", "opens"): "passed",
        ("door", "locks"): "failed",
        ("door", "paints"): "skipped",
        ("door", "hangs"): "error",
        ("door", "builds"): "error",
    }
    assert report.phases[("door", "hangs")] == "error"
    assert report.phases[("door", "builds")] == "load"
    assert report.diagnostics == {("door", "builds"): "last line"}


def test_a_strict_junit_load_error_beside_a_real_case_is_a_base_error(tmp_path):
    unit = engine_unit(tmp_path)
    unit.write("values.txt", "door=shut\nlock=on\n")
    unit.write("checks/lock.check", "expect door_is_shut door shut\nneeds lock\nexpect lock_is_on lock on\n")
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "not-assessed"
    assert entry["reason"] == "base-error: load in engine::load"
    assert entry["red_on_load"] == []


def test_a_run_past_its_timeout_is_killed_with_its_process_group_and_reported_with_that_number(tmp_path, monkeypatch):
    log = tmp_path / "child.pid"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    table = pytest_table("pytest", [sys.executable, "tools/slow.py"], "timeout_seconds = 2\n")
    unit = unit_with_config(tmp_path, GATE_HEAD + table, {"tools/slow.py": SLOW_PARENT})
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert entry["reason"] == "report-unusable: timed out after 2 seconds"
    assert process_is_gone(int(log.read_text()))


def test_try_prints_the_cases_read_from_one_run_at_head_and_leaves_no_snapshot(tmp_path):
    unit = engine_unit(tmp_path)
    path = "checks/{report}/door.check"
    unit.write(path, "expect door_is_shut door shut\nexpect door_is_open door open\n")
    head = unit.commit("add a check")
    unit.write(path, "expect only_in_the_working_tree door shut\n")
    before = unit.state()

    completed = run_try(unit, "engine", path)

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines() == [
        f"[gate.replay.engine] ran {path} at {head[:7]} and exited 0",
        "door::door_is_open: failed",
        "door::door_is_shut: passed",
    ]
    assert unit.state() == before
    assert unit.state()["scratch"] == []


def test_try_runs_from_an_installed_studio_with_a_named_config(tmp_path):
    installed = copy_engine(tmp_path / "engine")
    unit = engine_unit(tmp_path)
    unit.write("values.txt", "door=shut\n")
    unit.write("checks/lock.check", "needs lock\nexpect lock_is_on lock on\n")
    unit.commit("add a check")

    completed = run_try(
        unit, "engine", "checks/lock.check", "--config", str(unit.repo / GATE_CONFIG),
        entry=installed / "red_on_base.py",
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines()[1:] == ["engine::load: error (load)"]


@pytest.mark.parametrize(
    ("arguments", "refusal"),
    [
        (["emit", "reports/broken.xml"], "report-unusable: the report is not readable XML"),
        (["emit", "reports/unknown-encoding.xml"], "report-unusable: the report is not readable XML"),
        (["emit", "reports/unsupported-encoding.xml"], "report-unusable: the report is not readable XML"),
        (["broken", "checks/door.check"], "no-runner: [gate.replay.broken] is not usable: unknown field colour"),
        (["absent", "checks/door.check"], "no [gate.replay.absent] table with a files list"),
        (["emit", "checks/door.check"], "no-runner: [gate.replay.engine] comes first and matches checks/door.check"),
        (["emit", "notes/door.txt"], "no-runner: no files pattern of [gate.replay.emit] matches notes/door.txt"),
        (["engine", "checks/uncommitted.check"], "snapshot-failed: checks/uncommitted.check is not in the commit at HEAD"),
    ],
)
def test_try_prints_the_refusal_and_leaves_no_snapshot(tmp_path, arguments, refusal):
    broken_table = '[gate.replay.broken]\nfiles = ["broken/*"]\nargv = ["engine"]\ncolour = "red"\n'
    unit = unit_with_config(
        tmp_path, GATE_HEAD + ENGINE_TABLE + "\n" + EMIT_TABLE + "\n" + broken_table,
        {"tools/engine.py": ENGINE, "values.txt": "door=shut\n"},
    )
    unit.write("checks/door.check", "expect door_is_shut door shut\n")
    unit.write("reports/broken.xml", "<testsuites><testcase")
    unit.write("reports/unknown-encoding.xml", '<?xml version="1.0" encoding="unknown"?><testsuite/>')
    unit.write("reports/unsupported-encoding.xml", '<?xml version="1.0" encoding="utf-7"?><testsuite/>')
    unit.commit("add checks")
    unit.write("checks/uncommitted.check", "expect door_is_shut door shut\n")
    before = unit.state()

    completed = run_try(unit, *arguments)

    assert completed.returncode == 1
    assert completed.stdout == ""
    assert refusal in completed.stderr
    assert unit.state() == before
    assert unit.state()["scratch"] == []


def test_try_refuses_a_gate_config_that_is_not_utf8(tmp_path):
    unit = engine_unit(tmp_path)
    config = unit.repo / GATE_CONFIG
    config.write_bytes(b"\xff")

    completed = run_try(unit, "engine", "checks/door.check", "--config", str(config))

    assert completed.returncode == 1
    assert completed.stdout == ""
    assert completed.stderr.startswith(f"no-runner: {config} could not be read (")
    assert unit.state()["scratch"] == []
