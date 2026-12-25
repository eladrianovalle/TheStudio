import json
import os
import sys
from pathlib import Path

import pytest

import red_on_base
from impl_loop import STUDIO_ROOT
from test_red_on_base import Unit, only_file
from test_replay_runner_tables import GATE_HEAD, unit_with_config

TARGET = "web/door.test.ts"
NEIGHBOUR = "web/trapdoor.test.ts"
DOOR_TEST = "import { open } from './door';\n\ntest('opens', () => expect(open()).toBe(true));\n"
NOT_INSTALLED = "no-runner: vitest is not installed in the snapshot"

FAKE_TOOL = '''import json
import os
import sys
from pathlib import Path

with open(os.environ["REPLAY_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
output = [word.split("=", 1)[1] for word in sys.argv if word.startswith("--outputFile=")][0]
Path(output).write_text(Path("phases.json").read_text())
'''
INSTALL_THE_TOOL = f'''import os
from pathlib import Path

tool = Path("node_modules/.bin/vitest")
tool.parent.mkdir(parents=True)
tool.write_text("#!{sys.executable}\\n" + Path("tools/fake_tool.py").read_text())
tool.chmod(0o755)
with open(os.environ["REPLAY_LOG"], "a") as log:
    log.write("setup\\n")
'''
INSTALL_NOTHING = '''import os

with open(os.environ["REPLAY_LOG"], "a") as log:
    log.write("setup\\n")
'''
LOG_A_START = f'''#!{sys.executable}
import os
import sys

with open(os.environ["REPLAY_LOG"], "a") as log:
    log.write("started " + sys.argv[0] + "\\n")
'''


def web_table(setup: list | None = None, argv: list | None = None) -> str:
    override = f"argv = {json.dumps(argv)}\n" if argv is not None else ""
    return (
        "[gate.replay.web]\n"
        'files = ["web/*.test.ts"]\n'
        'preset = "vitest"\n'
        f"{override}"
        f"setup = {json.dumps(setup or [])}\n"
    )


def case(outcome: str, phase: str | None = None, name: str = "opens", classname: str = "door") -> dict:
    entry = {"classname": classname, "name": name, "outcome": outcome, "message": ""}
    if phase is not None:
        entry["phase"] = phase
    return entry


def phases(*files: dict) -> str:
    return json.dumps({"files": list(files)})


def file_entry(path: str, cases: list | None = None, load_error: str | None = None) -> dict:
    return {"path": path, "load_error": load_error, "cases": cases or []}


def web_unit(root: Path, base_report: str, pin_report: str, monkeypatch, files: dict | None = None) -> Unit:
    monkeypatch.setenv("REPLAY_LOG", str(root / "replay.log"))
    unit = unit_with_config(
        root,
        GATE_HEAD + web_table([[sys.executable, "tools/install.py"]]),
        {
            "tools/install.py": INSTALL_THE_TOOL, "tools/fake_tool.py": FAKE_TOOL, "phases.json": base_report,
            **(files or {}),
        },
    )
    unit.write("phases.json", pin_report)
    unit.write(TARGET, DOOR_TEST)
    unit.commit("writer: demo")
    return unit


def passing_at_the_pin() -> str:
    return phases(file_entry(TARGET, [case("passed")]))


def test_a_case_failing_in_its_body_on_base_is_red_and_the_tool_ran_from_the_snapshot(tmp_path, monkeypatch):
    unit = web_unit(tmp_path, phases(file_entry(TARGET, [case("failed", "body")])), passing_at_the_pin(), monkeypatch)

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "red"
    assert entry["reason"] is None
    assert entry["red"] == ["door::opens"]
    assert entry["red_on_load"] == []
    log = (tmp_path / "replay.log").read_text().splitlines()
    assert log[0] == "setup"
    arguments = json.loads(log[1])
    assert arguments[:2] == ["run", TARGET]
    assert arguments[2] == f"--reporter={STUDIO_ROOT}/replay_reporters/vitest.mjs"
    assert len(log) == 4


def test_a_case_passing_on_base_is_passed_on_base(tmp_path, monkeypatch):
    unit = web_unit(tmp_path, passing_at_the_pin(), passing_at_the_pin(), monkeypatch)

    result = unit.replay()

    assert result["verdict"] == "pass-on-base"
    assert only_file(result)["passed_on_base"] == ["door::opens"]


def test_a_file_entry_with_a_load_error_and_no_case_on_base_is_red_on_load(tmp_path, monkeypatch):
    base = phases(file_entry(TARGET, load_error="Cannot find module './door'"))
    unit = web_unit(tmp_path, base, passing_at_the_pin(), monkeypatch)

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "red"
    assert entry["red_on_load"] == [{"classname": "door", "name": "opens"}]
    assert entry["load_failure"] == {"phase": "load", "diagnostic": "Cannot find module './door'"}
    assert entry["red"] == []


@pytest.mark.parametrize(
    ("failure", "phase"),
    [
        (case("failed", "hook"), "hook"),
        (case("failed", "timeout"), "timeout"),
        (case("failed", "unknown"), "unknown"),
        (case("failed", "load", name="setup"), "unknown"),
        (case("failed", "collection", name="setup"), "unknown"),
        (case("failed"), "unknown"),
        (case("failed", ""), "unknown"),
        ({**case("failed"), "phase": 3}, "unknown"),
    ],
)
def test_a_failure_outside_the_test_body_on_base_is_a_base_error_not_red(tmp_path, monkeypatch, failure, phase):
    unit = web_unit(tmp_path, phases(file_entry(TARGET, [failure])), passing_at_the_pin(), monkeypatch)

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "not-assessed"
    assert entry["reason"] == f"base-error: {phase} in door::{failure['name']}"
    assert entry["red"] == []
    assert entry["red_on_load"] == []


def test_a_load_error_beside_a_case_on_base_is_a_base_error(tmp_path, monkeypatch):
    base = phases(file_entry(TARGET, [case("failed", "body")], load_error="worker exited"))
    unit = web_unit(tmp_path, base, passing_at_the_pin(), monkeypatch)

    entry = only_file(unit.replay())

    assert entry["reason"] == f"base-error: load in {TARGET}::load"
    assert entry["red_on_load"] == []


def with_run_errors(document: str, *errors: str) -> str:
    return json.dumps({**json.loads(document), "errors": list(errors)})


def test_a_run_error_at_the_pin_is_control_not_green_and_names_its_first_line(tmp_path, monkeypatch):
    pin = with_run_errors(phases(), "Error: http://127.0.0.1:4173 is already used\n    at startServer")
    unit = web_unit(tmp_path, passing_at_the_pin(), pin, monkeypatch)

    result = unit.replay()

    assert result["verdict"] == "not-assessed"
    assert only_file(result)["reason"] == (
        "control-not-green: at the pin, run error (Error: http://127.0.0.1:4173 is already used) failed"
    )


@pytest.mark.parametrize(
    ("base", "reason"),
    [
        (
            with_run_errors(phases(file_entry(TARGET, [case("failed", "body")])), "Error: the worker died"),
            "base-error: run error (Error: the worker died)",
        ),
        (
            with_run_errors(phases(file_entry(TARGET, load_error="Cannot find module './door'")), "\n  \n"),
            f"base-error: load in {TARGET}::load; run error (no message)",
        ),
        (
            with_run_errors(phases(), "Error: Cannot find module './door'", "Error: No tests found"),
            "base-error: run error (Error: Cannot find module './door'); run error (Error: No tests found)",
        ),
    ],
    ids=["beside-a-body-failure", "beside-a-load-error", "no-file-entry"],
)
def test_a_run_error_on_base_is_a_base_error_whatever_the_cases_say(tmp_path, monkeypatch, base, reason):
    unit = web_unit(tmp_path, base, passing_at_the_pin(), monkeypatch)

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "not-assessed"
    assert entry["reason"] == reason
    assert entry["red"] == []
    assert entry["red_on_load"] == []
    assert entry["load_failure"] is None


def test_a_report_with_an_empty_errors_list_reads_like_one_without(tmp_path, monkeypatch):
    base = with_run_errors(phases(file_entry(TARGET, [case("failed", "body")])))
    unit = web_unit(tmp_path, base, with_run_errors(passing_at_the_pin()), monkeypatch)

    result = unit.replay()

    assert result["verdict"] == "red"
    assert only_file(result)["red"] == ["door::opens"]


def test_a_case_skipped_on_base_is_a_base_error(tmp_path, monkeypatch):
    unit = web_unit(tmp_path, phases(file_entry(TARGET, [case("skipped")])), passing_at_the_pin(), monkeypatch)

    entry = only_file(unit.replay())

    assert entry["reason"] == "base-error: skip in door::opens"


def test_a_neighbouring_file_the_filter_also_selected_contributes_no_case(tmp_path, monkeypatch):
    neighbour_fails = file_entry(NEIGHBOUR, [case("failed", "body", name="drops", classname="trapdoor")])
    neighbour_cannot_load = file_entry(NEIGHBOUR, load_error="Cannot find module './trapdoor'")
    base = phases(neighbour_fails, file_entry(TARGET, [case("passed")]), neighbour_cannot_load)
    pin = phases(file_entry(NEIGHBOUR, [case("passed", name="drops", classname="trapdoor")]), file_entry(TARGET, [case("passed")]))
    unit = web_unit(tmp_path, base, pin, monkeypatch, {NEIGHBOUR: "test('drops', () => {});\n"})

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "pass-on-base"
    assert entry["path"] == TARGET
    assert entry["cases"] == [{"classname": "door", "name": "opens", "outcome": "passed_on_base"}]


def test_a_target_that_registers_no_case_beside_a_neighbour_is_control_not_green(tmp_path, monkeypatch):
    only_the_neighbour = phases(file_entry(NEIGHBOUR, [case("passed", name="drops", classname="trapdoor")]))
    unit = web_unit(tmp_path, only_the_neighbour, only_the_neighbour, monkeypatch, {NEIGHBOUR: "test('drops', () => {});\n"})

    entry = only_file(unit.replay())

    assert entry["reason"] == "control-not-green: at the pin, no case ran"


def test_two_cases_with_one_identity_are_duplicate_identity(tmp_path, monkeypatch):
    twice = phases(file_entry(TARGET, [case("passed"), case("passed")]))
    unit = web_unit(tmp_path, twice, twice, monkeypatch)

    entry = only_file(unit.replay())

    assert entry["reason"] == "duplicate-identity: at the pin, door::opens"


def test_the_reader_keeps_classname_and_name_apart_and_allows_an_empty_classname(tmp_path):
    report_path = tmp_path / "report.xml"
    report_path.write_text(phases(file_entry(TARGET, [
        case("passed", classname="", name="top level"),
        case("skipped", classname="door > lock", name="a::b"),
        case("failed", "body", name="shuts"),
    ])))

    report = red_on_base.read_report(report_path, "studio-phases", TARGET).report

    assert report.outcomes == {
        ("", "top level"): "passed", ("door > lock", "a::b"): "skipped", ("door", "shuts"): "failed",
    }
    assert set(report.phases.values()) == {None}
    assert report.duplicates == []


@pytest.mark.parametrize(
    ("text", "detail"),
    [
        ("<testsuites />", "the report is not readable JSON"),
        ("[]", "the report has no files list"),
        ('{"files": {}}', "the report has no files list"),
        ('{"files": ["web/door.test.ts"]}', "file 1 of the report has no path"),
        ('{"files": [{"path": 1}]}', "file 1 of the report has no path"),
        ('{"files": [], "errors": "boom"}', "the report's errors is not a list of text"),
        ('{"files": [], "errors": ["boom", 3]}', "the report's errors is not a list of text"),
        (
            '{"files": [{"path": "web/other.test.ts", "cases": {}}]}',
            "web/other.test.ts breaks the rule that cases is a list and load_error is text or null",
        ),
        (
            phases({"path": TARGET, "load_error": {"message": "x"}, "cases": []}),
            f"{TARGET} breaks the rule that cases is a list and load_error is text or null",
        ),
        (phases(file_entry(TARGET, ["opens"])), f"case 1 of {TARGET} breaks the rule that a case has"),
        (phases(file_entry(TARGET, [case("passed"), case("passed", name="")])), f"case 2 of {TARGET} breaks the rule"),
        (phases(file_entry(TARGET, [{"name": "opens", "outcome": "passed"}])), f"case 1 of {TARGET} breaks the rule"),
        (phases(file_entry(TARGET, [case("todo")])), f"case 1 of {TARGET} breaks the rule"),
        (phases(file_entry(TARGET, [{"classname": "door", "name": "opens"}])), f"case 1 of {TARGET} breaks the rule"),
    ],
)
def test_a_phases_report_that_breaks_a_rule_is_report_unusable(tmp_path, text, detail):
    report_path = tmp_path / "report.xml"
    report_path.write_text(text)

    result = red_on_base.read_report(report_path, "studio-phases", TARGET)

    assert result.report is None
    assert result.reason.startswith(f"report-unusable: {detail}")


def test_a_malformed_case_in_a_neighbouring_file_is_not_read(tmp_path):
    report_path = tmp_path / "report.xml"
    report_path.write_text(phases(file_entry(NEIGHBOUR, [case("todo")]), file_entry(TARGET, [case("passed")])))

    result = red_on_base.read_report(report_path, "studio-phases", TARGET)

    assert result.report.outcomes == {("door", "opens"): "passed"}


def test_a_missing_phases_report_is_report_unusable(tmp_path):
    result = red_on_base.read_report(tmp_path / "report.xml", "studio-phases", TARGET)

    assert result.reason == "report-unusable: the runner wrote no report"


@pytest.mark.parametrize(
    ("argv", "tool"),
    [
        (["node_modules/.bin/vitest"], "node_modules/.bin/vitest"),
        (["env", "CI=1", "STUDIO_REPLAY_REPORT={report}", "node_modules/.bin/playwright"], "node_modules/.bin/playwright"),
        (["env", "node_modules/.bin/vitest"], "node_modules/.bin/vitest"),
        (["python", "-m", "pytest"], None),
        (["node", "node_modules/.bin/vitest"], None),
        (["env", "CI=1", "node", "node_modules/.bin/vitest"], None),
        (["env", "CI=1"], None),
        (["tools/node_modules/.bin/vitest"], None),
    ],
)
def test_the_snapshot_tool_is_the_command_word_under_node_modules_bin(argv, tool):
    assert red_on_base.snapshot_tool({"argv": argv}) == tool


def plant_a_warm_npx_cache(root: Path, monkeypatch) -> None:
    cached = root / "npm-cache" / "_npx" / "0123456789abcdef" / "node_modules"
    (cached / "vitest").mkdir(parents=True)
    (cached / "vitest" / "package.json").write_text('{"name": "vitest", "version": "0.0.1", "bin": "vitest.mjs"}')
    (cached / ".bin").mkdir()
    (cached / ".bin" / "vitest").write_text(LOG_A_START)
    (cached / ".bin" / "vitest").chmod(0o755)
    monkeypatch.setenv("npm_config_cache", str(root / "npm-cache"))


def plant_a_cold_npx_cache(root: Path, monkeypatch) -> None:
    (root / "npm-cache").mkdir()
    monkeypatch.setenv("npm_config_cache", str(root / "npm-cache"))


def plant_a_global_install(root: Path, monkeypatch) -> None:
    global_bin = root / "global" / "bin"
    global_bin.mkdir(parents=True)
    for name in ("vitest", "npx"):
        (global_bin / name).write_text(LOG_A_START)
        (global_bin / name).chmod(0o755)
    monkeypatch.setenv("npm_config_prefix", str(root / "global"))
    monkeypatch.setenv("PATH", f"{global_bin}{os.pathsep}{os.environ['PATH']}")


@pytest.mark.parametrize("plant", [plant_a_warm_npx_cache, plant_a_cold_npx_cache, plant_a_global_install])
def test_a_snapshot_without_the_tool_is_no_runner_and_starts_no_command(tmp_path, monkeypatch, plant):
    log = tmp_path / "replay.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    plant(tmp_path, monkeypatch)
    started = []
    run_until = red_on_base._run_until

    def recording_run_until(argv, *arguments):
        started.append(argv)
        return run_until(argv, *arguments)

    monkeypatch.setattr(red_on_base, "_run_until", recording_run_until)
    unit = unit_with_config(tmp_path, GATE_HEAD + web_table())
    unit.write(TARGET, DOOR_TEST)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "not-assessed"
    assert entry["reason"] == NOT_INSTALLED
    assert started == []
    assert not log.exists()


def test_the_tool_is_looked_for_after_setup_and_a_setup_that_installs_none_is_no_runner(tmp_path, monkeypatch):
    log = tmp_path / "replay.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    unit = unit_with_config(
        tmp_path, GATE_HEAD + web_table([[sys.executable, "tools/install.py"]]), {"tools/install.py": INSTALL_NOTHING},
    )
    unit.write(TARGET, DOOR_TEST)
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert entry["reason"] == NOT_INSTALLED
    assert log.read_text().splitlines() == ["setup"]


def test_the_tool_is_looked_for_under_the_runners_directory(tmp_path, monkeypatch):
    log = tmp_path / "replay.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    table = web_table().replace('files = ["web/*.test.ts"]\n', 'files = ["web/*.test.ts"]\ncwd = "web"\n')
    unit = unit_with_config(tmp_path, GATE_HEAD + table, {"node_modules/.bin/vitest": LOG_A_START})
    unit.write(TARGET, DOOR_TEST)
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert entry["reason"] == NOT_INSTALLED
    assert not log.exists()


def test_a_missing_command_outside_node_modules_bin_still_reports_that_it_could_not_start(tmp_path):
    unit = unit_with_config(tmp_path, GATE_HEAD + web_table(argv=["tools/no-such-tool"]))
    unit.write(TARGET, DOOR_TEST)
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert entry["reason"].startswith("report-unusable: `tools/no-such-tool run ")
    assert "could not start" in entry["reason"]
