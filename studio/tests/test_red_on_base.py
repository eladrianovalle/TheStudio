import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import gate_routes
from pinned_engine_support import copy_engine
import red_on_base
from impl_loop import STUDIO_ROOT

GATE_CONFIG = ".studio/implementation_loop.toml"
PYTEST_ARGV = [sys.executable, "-m", "pytest"]

FAKE_RUNNER = """import os
import signal
import subprocess
import sys
import time

mode = sys.argv[1]
arguments = sys.argv[2:]
report = next(argument.split("=", 1)[1] for argument in arguments if argument.startswith("--junitxml="))
if mode == "log":
    with open(os.environ["REPLAY_LOG"], "a") as log:
        log.write("ran\\n")
    sys.exit(subprocess.call([sys.executable, "-m", "pytest", *arguments]))
if mode == "garbage":
    with open(report, "w") as handle:
        handle.write("<testsuites><testcase")
if mode == "other-xml":
    with open(report, "w") as handle:
        handle.write("<unrelated />")
if mode == "sleep":
    time.sleep(20)
if mode == "kill":
    os.kill(os.getpid(), signal.SIGKILL)
"""

DOUBLE_CODE = "VALUE = 1\nCASES = [1, -1]\n\n\ndef double(number):\n    return number * 2\n"
DOUBLE_TEST = "import app\n\n\ndef test_double():\n    assert app.double(2) == 4\n"
VALUE_TEST = "import app\n\n\ndef test_value():\n    assert app.VALUE == 1\n"
OPEN_CODE = "export const value = 1;\nexport function open() {\n  return true;\n}\n"
OPEN_TEST = (
    'import test from "node:test";\nimport assert from "node:assert";\nimport * as app from "../app.mjs";\n'
    'test("opens", () => {\n  assert.equal(app.open?.(), true);\n});\n'
)
RED_AND_PASSING_TEXT = DOUBLE_TEST + "\n\ndef test_value():\n    assert app.VALUE == 1\n"
SUITE_CLEANUP_TEST = (
    'import { describe, it, after } from "node:test";\nimport assert from "node:assert";\n'
    'import * as app from "../app.mjs";\n'
    'describe("door", () => {\n  after(() => { app.cleanup(); });\n'
    '  it("opens", () => {\n    assert.equal(app.open?.(), true);\n  });\n});\n'
)


def git(directory: Path, *arguments: str) -> str:
    completed = subprocess.run(["git", *arguments], cwd=str(directory), check=True, capture_output=True, text=True)
    return completed.stdout.strip()


def registered_worktrees(repo: Path) -> list[str]:
    listing = git(repo, "worktree", "list", "--porcelain")
    return [line for line in listing.splitlines() if line.startswith("worktree ")]


def replay_config(pytest_argv: list[str] = PYTEST_ARGV, pytest_fields: str = "") -> str:
    return (
        '[gate]\ntest_command = "true"\n\n'
        "[gate.replay.pytest]\n"
        'files = ["tests/test_*.py"]\n'
        f"argv = {json.dumps(pytest_argv)}\n{pytest_fields}\n"
        "[gate.replay.node]\n"
        'files = ["tests/*.test.mjs"]\n'
        'argv = ["node"]\n'
    )


class Unit:
    def __init__(self, root: Path, pytest_argv: list[str] = PYTEST_ARGV, pytest_fields: str = ""):
        self.repo = root / "repo"
        self.scratch = root / "scratch"
        self.scratch.mkdir()
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "test@example.com")
        git(self.repo, "config", "user.name", "Test")
        self.write(".gitignore", "__pycache__/\n")
        self.write("conftest.py", "")
        self.write("app.py", "VALUE = 1\nCASES = [1, -1]\n")
        self.write("app.mjs", "export const value = 1;\n")
        self.write("requirements.txt", "pytest\n")
        self.write("tests/test_old.py", "def test_old():\n    assert True\n")
        self.write("tools/runner.py", FAKE_RUNNER)
        self.write(GATE_CONFIG, replay_config(pytest_argv, pytest_fields))
        self.commit("initial")
        git(self.repo, "checkout", "-q", "-B", "impl/demo")
        self.base_sha = git(self.repo, "rev-parse", "HEAD")
        self.config_digest = gate_routes.file_digest(self.repo / GATE_CONFIG)

    def write(self, path: str, text: str) -> None:
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def delete(self, path: str) -> None:
        (self.repo / path).unlink()

    def commit(self, subject: str) -> str:
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", subject)
        return git(self.repo, "rev-parse", "HEAD")

    def record(self, **overrides) -> dict:
        return {
            "unit_id": "demo",
            "base_sha": self.base_sha,
            "gate_config": GATE_CONFIG,
            "gate_config_sha256": self.config_digest,
            **overrides,
        }

    def state(self) -> dict:
        return {
            "branch": git(self.repo, "branch", "--show-current"),
            "head": git(self.repo, "rev-parse", "HEAD"),
            "status": git(self.repo, "status", "--porcelain", "--ignored", "--untracked-files=all"),
            "index": git(self.repo, "ls-files", "--stage"),
            "worktrees": git(self.repo, "worktree", "list", "--porcelain"),
            "scratch": sorted(path.name for path in self.scratch.iterdir()),
        }

    def replay(self, **overrides) -> dict:
        before = self.state()
        result = red_on_base.replay(self.repo, self.record(**overrides), scratch_root=self.scratch)
        assert self.state() == before
        return result


def short(sha: str) -> str:
    return sha[:7]


def only_file(result: dict) -> dict:
    assert len(result["files"]) == 1, result
    return result["files"][0]


def reason_name(entry: dict) -> str:
    return entry["reason"].split(":")[0]


@pytest.fixture
def unit(tmp_path):
    return Unit(tmp_path)


def test_a_new_pytest_case_passing_at_the_pin_and_failing_in_its_body_on_base_is_red(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    pin = unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "red"
    assert result["unit_base"] == short(unit.base_sha)
    assert result["pin"] == short(pin)
    assert only_file(result) == {
        "path": "tests/test_double.py",
        "kind": "added",
        "pattern": "tests/test_*.py",
        "matched_by": "gate.replay.pytest",
        "runner": "pytest",
        "pinned_blob": git(unit.repo, "rev-parse", f"{pin}:tests/test_double.py"),
        "red": ["tests.test_double::test_double"],
        "red_on_load": [],
        "passed_on_base": [],
        "load_failure": None,
        "cases": [{"classname": "tests.test_double", "name": "test_double", "outcome": "red"}],
        "reason": None,
    }
    assert result["mixed"] is False
    assert result["pinned_changed"] == []
    assert result["orphans"] == []


def test_a_new_node_case_passing_at_the_pin_and_failing_in_its_body_on_base_is_red(unit):
    unit.write("app.mjs", OPEN_CODE)
    unit.write("tests/door.test.mjs", OPEN_TEST)
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "red"
    entry = only_file(result)
    assert entry["runner"] == "node"
    assert entry["red"] == ["test::opens"]
    assert entry["reason"] is None


def test_a_new_case_that_passes_on_base_is_pass_on_base(unit):
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "pass-on-base"
    assert only_file(result)["passed_on_base"] == ["tests.test_value::test_value"]
    assert only_file(result)["red"] == []


def test_an_old_case_failing_on_base_beside_a_passing_new_one_gives_no_red(unit):
    old_cases = (
        "import pytest\n\nimport app\n\n\n@pytest.mark.parametrize('value', app.CASES)\n"
        "def test_positive(value):\n    assert value > 0\n"
    )
    unit.write("tests/test_old.py", old_cases)
    unit.base_sha = unit.commit("existing cases")
    unit.write("app.py", "VALUE = 1\nCASES = [1]\n")
    unit.write("tests/test_cases.py", old_cases + "\n\ndef test_new():\n    assert True\n")
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "pass-on-base"
    entry = only_file(result)
    assert entry["red"] == []
    assert entry["passed_on_base"] == ["tests.test_cases::test_new", "tests.test_cases::test_positive[1]"]


def test_a_red_file_beside_a_passing_file_is_red_and_mixed(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "red"
    assert result["mixed"] is True


def test_a_unit_with_no_test_file_is_no_test_changes(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "no-test-changes"
    assert result["files"] == []
    assert result["edited"] == []


def test_new_cases_in_an_edited_test_file_are_listed_apart_from_added_files_and_replayed(unit):
    unit.write("tests/test_old.py", "def test_old():\n    assert True\n\n\ndef test_more():\n    assert True\n")
    pin = unit.commit("writer: demo")

    result = unit.replay()

    assert result["files"] == []
    assert result["verdict"] == "pass-on-base"
    assert result["edited"] == [{
        "path": "tests/test_old.py",
        "kind": "edited",
        "pattern": "tests/test_*.py",
        "matched_by": "gate.replay.pytest",
        "runner": "pytest",
        "pinned_blob": git(unit.repo, "rev-parse", f"{pin}:tests/test_old.py"),
        "new_cases": ["tests.test_old::test_more"],
        "red": [],
        "red_on_load": [],
        "passed_on_base": ["tests.test_old::test_more"],
        "load_failure": None,
        "cases": [{"classname": "tests.test_old", "name": "test_more", "outcome": "passed_on_base"}],
        "reason": None,
    }]
    assert red_on_base.alarms_for(result) == [
        {"kind": red_on_base.REPLAY_ALARM, "path": "tests/test_old.py", "case": "tests.test_old::test_more"},
    ]


@pytest.mark.parametrize("path", ["tests/test_extra.py", "Assets/Tests/ExtraTests.cs"])
def test_a_test_file_only_the_editor_added_is_added_after_pin(unit, path):
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.commit("writer: demo")
    unit.write(path, VALUE_TEST)
    unit.commit("editor: demo")

    result = unit.replay()

    assert result["verdict"] == "not-assessed"
    by_path = {entry["path"]: entry for entry in result["files"]}
    assert by_path["tests/test_double.py"]["red"] == ["tests.test_double::test_double"]
    assert reason_name(by_path[path]) == "added-after-pin"
    assert {"path": path, "change": "changed"} in result["pinned_changed"]


def test_a_file_no_runner_covers_is_no_runner_and_keeps_the_unit_not_assessed_beside_a_red_file(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests {}\n")
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "not-assessed"
    by_path = {entry["path"]: entry for entry in result["files"]}
    assert by_path["tests/test_double.py"]["red"] == ["tests.test_double::test_double"]
    door = by_path["Assets/Tests/DoorTests.cs"]
    assert door["runner"] is None
    assert door["matched_by"] == "default"
    assert door["reason"] == "no-runner: matches *Tests.cs; needs a C# runner, which Studio ships no preset for: add a [gate.replay.<name>] table that runs it and writes a junit report"


def test_a_no_runner_file_whose_runner_studio_supports_says_how_to_cover_it(unit):
    unit.write("web/widget.test.mjs", OPEN_TEST)
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert entry["reason"] == (
        "no-runner: matches *.test.*; needs a node runner, which Studio supports: "
        "add a [gate.replay.node] table whose files cover it"
    )


def test_a_test_files_pattern_recognizes_a_file_no_default_name_matches(unit):
    unit.write(GATE_CONFIG, replay_config() + '\n[gate.replay]\ntest_files = ["Assets/Checks/*.cs"]\n')
    unit.commit("setup")
    unit.base_sha = git(unit.repo, "rev-parse", "HEAD")
    unit.config_digest = gate_routes.file_digest(unit.repo / GATE_CONFIG)
    unit.write("Assets/Checks/Door.cs", "class Door {}\n")
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert entry["matched_by"] == "gate.replay.test_files"
    assert entry["reason"].startswith("no-runner: matches Assets/Checks/*.cs; needs a C# runner")


@pytest.mark.parametrize("path", ["tests/test_value.py", "Assets/Tests/DoorTests.cs"])
def test_a_foreign_commit_in_the_chain_is_history_ambiguous(unit, path):
    unit.write(path, VALUE_TEST)
    unit.commit("writer: demo")
    unit.write("notes.txt", "hand edit\n")
    unit.commit("Fix a typo by hand")

    result = unit.replay()

    assert result["verdict"] == "not-assessed"
    assert result["pin"] is None
    assert reason_name(only_file(result)) == "history-ambiguous"


def test_a_merge_in_the_chain_is_history_ambiguous(unit):
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")
    git(unit.repo, "checkout", "-q", "-b", "side", unit.base_sha)
    unit.write("side.txt", "side\n")
    unit.commit("side work")
    git(unit.repo, "checkout", "-q", "impl/demo")
    git(unit.repo, "merge", "-q", "--no-ff", "-m", "editor: demo", "side")

    entry = only_file(unit.replay())

    assert reason_name(entry) == "history-ambiguous"
    assert "merge" in entry["reason"]


def test_a_similarly_prefixed_unit_id_in_the_chain_is_history_ambiguous(unit):
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")
    unit.write("notes.txt", "other unit\n")
    unit.commit("editor: demo_extra")

    assert reason_name(only_file(unit.replay())) == "history-ambiguous"


def test_a_similarly_prefixed_unit_before_the_base_is_not_walked_over(unit):
    unit.write("tests/test_other.py", VALUE_TEST)
    other = unit.commit("writer: demo_extra")
    unit.base_sha = other
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests {}\n")
    pin = unit.commit("writer: demo")

    result = unit.replay()

    assert result["unit_base"] == short(other)
    assert result["pin"] == short(pin)
    assert [entry["path"] for entry in result["files"]] == ["Assets/Tests/DoorTests.cs"]


def test_a_relaunch_and_a_stuck_retry_keep_the_first_writer_commit_as_the_pin(unit):
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests {}\n")
    first = unit.commit("writer: demo")
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests { int retried; }\n")
    unit.commit("writer(stuck): demo")
    relaunched_at = git(unit.repo, "rev-parse", "HEAD")
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests { int second; }\n")
    unit.commit("writer: demo")

    result = unit.replay(base_sha=relaunched_at)

    assert result["unit_base"] == short(unit.base_sha)
    assert result["pin"] == short(first)
    assert result["pinned_changed"] == [{"path": "Assets/Tests/DoorTests.cs", "change": "changed"}]


def test_a_stuck_commit_before_the_first_writer_commit_is_not_the_pin(unit):
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests {}\n")
    unit.commit("writer(stuck): demo")
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests { int accepted; }\n")
    writer = unit.commit("writer: demo")

    result = unit.replay()

    assert result["pin"] == short(writer)
    assert result["pinned_changed"] == []


def test_pinned_changed_names_an_edited_test_and_a_deleted_one_as_gone(unit):
    original = (unit.repo / "tests/test_old.py").read_text()
    unit.write("tests/test_old.py", "def test_old():\n    assert False\n")
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests {}\n")
    unit.write("Assets/Tests/LockTests.cs", "class LockTests {}\n")
    unit.write("Assets/Tests/KeyTests.cs", "class KeyTests {}\n")
    unit.commit("writer: demo")
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests { int weakened; }\n")
    unit.delete("Assets/Tests/LockTests.cs")
    unit.commit("editor: demo")
    unit.write("tests/test_old.py", original)

    result = unit.replay()

    assert result["pinned_changed"] == [
        {"path": "Assets/Tests/DoorTests.cs", "change": "changed"},
        {"path": "tests/test_old.py", "change": "changed"},
        {"path": "Assets/Tests/LockTests.cs", "change": "gone"},
    ]


def test_an_untouched_pinned_file_is_not_named(unit):
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests {}\n")
    unit.commit("writer: demo")
    unit.write("README.md", "docs\n")
    unit.commit("editor: demo")

    assert unit.replay()["pinned_changed"] == []


def test_a_replay_table_changed_since_the_unit_base_runs_no_command(tmp_path, monkeypatch):
    log = tmp_path / "runner.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    unit = Unit(tmp_path, [sys.executable, "tools/runner.py", "log"])
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.commit("writer: demo")
    unchanged = unit.replay()
    assert log.read_text() == "ran\nran\n"
    log.unlink()
    digest_mismatch = unit.replay(gate_config_sha256="0" * 64)
    assert reason_name(only_file(digest_mismatch)) == "config-changed"
    assert not log.exists()
    unit.write(GATE_CONFIG, (unit.repo / GATE_CONFIG).read_text() + "\n")
    unit.commit("editor: demo")

    changed = unit.replay()

    assert unchanged["verdict"] == "red"
    assert reason_name(only_file(changed)) == "config-changed"
    assert not log.exists()


def test_a_dependency_manifest_changed_between_unit_base_and_pin_is_dependencies_changed(unit):
    unit.write("requirements.txt", "pytest\nrequests\n")
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert entry["reason"] == "dependencies-changed: requirements.txt changed between the unit base and the pin"


@pytest.mark.parametrize("fixture_directory", ["fixtures", "__fixtures__", "testdata"])
def test_a_manifest_inside_a_test_fixture_directory_is_not_a_dependency_change(unit, fixture_directory):
    unit.write(f"tests/{fixture_directory}/fake_package/package.json", '{"name": "fake"}\n')
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.commit("writer: demo")

    replay = unit.replay()

    assert replay["verdict"] == "red"
    assert only_file(replay)["reason"] is None


def test_a_manifest_beside_a_fixture_directory_is_still_a_dependency_change(unit):
    unit.write("tests/fixtures/fake_package/package.json", '{"name": "fake"}\n')
    unit.write("fixtures_tool/package.json", '{"name": "tool"}\n')
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert entry["reason"] == "dependencies-changed: fixtures_tool/package.json changed between the unit base and the pin"


def test_a_case_failing_at_the_pin_is_control_not_green(unit):
    unit.write("tests/test_broken.py", "def test_broken():\n    assert False\n")
    unit.commit("writer: demo")

    assert reason_name(only_file(unit.replay())) == "control-not-green"


IMPORTING_DOUBLE_TEST = "from app import double\n\n\ndef test_double():\n    assert double(2) == 4\n"
NODE_TEST_HEAD = 'import test from "node:test";\nimport assert from "node:assert";\n'
NODE_IMPORTED_NAME_TEST = (
    NODE_TEST_HEAD + 'import { open } from "../app.mjs";\n'
    'test("opens", () => {\n  assert.equal(open(), true);\n});\n'
)
NODE_FILE_ENTRY = "test::tests/door.test.mjs"


def test_a_pytest_collection_failure_on_base_lists_its_proof_cases_as_red_on_load_with_the_phase(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write(
        "tests/test_double.py",
        IMPORTING_DOUBLE_TEST + "\n\ndef test_double_again():\n    assert double(3) == 6\n",
    )
    pin = unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "red"
    assert result["mixed"] is False
    assert entry["reason"] is None
    assert entry["red"] == []
    assert entry["passed_on_base"] == []
    assert entry["pinned_blob"] == git(unit.repo, "rev-parse", f"{pin}:tests/test_double.py")
    assert entry["red_on_load"] == [
        {"classname": "tests.test_double", "name": "test_double"},
        {"classname": "tests.test_double", "name": "test_double_again"},
    ]
    assert entry["load_failure"]["phase"] == "collection"
    assert "cannot import name 'double' from 'app'" in entry["load_failure"]["diagnostic"]


def test_a_pytest_setup_error_on_base_stays_base_error_naming_the_phase(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write(
        "tests/test_double.py",
        "import pytest\n\nimport app\n\n\n@pytest.fixture\ndef doubled():\n    return app.double(2)\n\n\n"
        "def test_doubled(doubled):\n    assert doubled == 4\n",
    )
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "not-assessed"
    assert entry["reason"].startswith("base-error: setup in ")
    assert entry["red"] == []
    assert entry["red_on_load"] == []
    assert entry["load_failure"] is None


def test_new_cases_in_an_edited_file_that_cannot_load_on_base_are_red_on_load(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write(
        "tests/test_old.py",
        "from app import double\n\n\ndef test_old():\n    assert True\n\n\ndef test_double():\n    assert double(2) == 4\n",
    )
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "red"
    edited = result["edited"][0]
    assert edited["new_cases"] == ["tests.test_old::test_double"]
    assert edited["red_on_load"] == [{"classname": "tests.test_old", "name": "test_double"}]
    assert edited["load_failure"]["phase"] == "collection"


def test_an_edited_file_that_could_not_load_before_the_unit_stays_base_error(unit):
    unit.write("tests/test_old.py", "import missing_module\n\n\ndef test_old():\n    assert True\n")
    unit.base_sha = unit.commit("a file that never loaded")
    unit.write("missing_module.py", "")
    unit.write(
        "tests/test_old.py",
        "import missing_module\n\n\ndef test_old():\n    assert True\n\n\ndef test_more():\n    assert True\n",
    )
    unit.commit("writer: demo")

    edited = unit.replay()["edited"][0]

    assert edited["reason"].startswith("base-error: before the unit, collection in ")
    assert edited["red_on_load"] == []


@pytest.mark.parametrize(
    ("test_text", "diagnostic"),
    [
        (
            NODE_TEST_HEAD + 'import { open } from "../door.mjs";\n'
            'test("opens", () => {\n  assert.equal(open(), true);\n});\n',
            "Error [ERR_MODULE_NOT_FOUND]: Cannot find module",
        ),
        (
            NODE_IMPORTED_NAME_TEST,
            "SyntaxError: The requested module '../app.mjs' does not provide an export named 'open'",
        ),
    ],
    ids=["a-module-the-unit-adds", "a-name-the-unit-adds"],
)
def test_a_node_file_that_cannot_import_what_the_unit_adds_is_red_on_load(unit, test_text, diagnostic):
    unit.write("app.mjs", OPEN_CODE)
    unit.write("door.mjs", OPEN_CODE)
    unit.write("tests/door.test.mjs", test_text)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "red"
    assert entry["reason"] is None
    assert entry["red"] == []
    assert entry["red_on_load"] == [{"classname": "test", "name": "opens"}]
    assert entry["load_failure"]["phase"] == "load"
    assert entry["load_failure"]["diagnostic"].startswith(diagnostic)


@pytest.mark.parametrize(
    "body",
    [
        'if (!app.open) process.exit(1);\ntest("opens", () => {});\n',
        'test("opens", () => {});\nif (!app.open) process.exit(1);\n',
        'if (!app.open) process.exit(3);\ntest("opens", () => {});\n',
        'if (!app.open) process.kill(process.pid, "SIGKILL");\ntest("opens", () => {});\n',
        'test("opens", () => {});\nif (!app.open) await import("../missing.mjs");\n',
        'if (!app.open) {\n  console.error("Error [ERR_MODULE_NOT_FOUND]: Cannot find module");\n'
        '  process.kill(process.pid, "SIGKILL");\n}\ntest("opens", () => {});\n',
    ],
    ids=[
        "exit-1-before-any-case", "a-case-then-exit-1", "exit-3", "sigkill", "a-real-case-beside-a-worker-error",
        "no-loading-error-from-node",
    ],
)
def test_a_node_file_whose_process_fails_on_base_without_a_loading_error_stays_base_error(unit, body):
    unit.write("app.mjs", OPEN_CODE)
    unit.write("tests/door.test.mjs", 'import test from "node:test";\nimport * as app from "../app.mjs";\n' + body)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "not-assessed"
    assert entry["reason"] == f"base-error: process-exit in {NODE_FILE_ENTRY}"
    assert entry["red"] == []
    assert entry["red_on_load"] == []
    assert entry["load_failure"] is None


def test_a_red_on_load_case_beside_a_case_passing_on_base_is_red_and_mixed(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", IMPORTING_DOUBLE_TEST)
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "red"
    assert result["mixed"] is True
    assert sorted((case["path"], case["name"], case["outcome"]) for case in red_on_base.assessed_cases(result)) == [
        ("tests/test_double.py", "test_double", "red_on_load"),
        ("tests/test_value.py", "test_value", "passed_on_base"),
    ]


def test_a_red_on_load_file_beside_a_refused_file_stays_not_assessed(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", IMPORTING_DOUBLE_TEST)
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests {}\n")
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "not-assessed"
    by_path = {entry["path"]: entry for entry in result["files"]}
    assert by_path["tests/test_double.py"]["red_on_load"] == [{"classname": "tests.test_double", "name": "test_double"}]


def test_a_unit_whose_only_test_file_is_refused_lists_no_case(unit):
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests {}\n")
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "not-assessed"
    assert list(red_on_base.assessed_cases(result)) == []


def test_assessed_cases_yields_every_case_once_with_its_file_and_separate_name_fields(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", RED_AND_PASSING_TEXT)
    unit.write("tests/test_loading.py", IMPORTING_DOUBLE_TEST)
    unit.write("tests/test_old.py", "def test_old():\n    assert True\n\n\ndef test_more():\n    assert True\n")
    pin = unit.commit("writer: demo")

    cases = list(red_on_base.assessed_cases(unit.replay()))

    def blob(path):
        return git(unit.repo, "rev-parse", f"{pin}:{path}")

    assert cases == [
        {"path": "tests/test_double.py", "kind": "added", "runner": "pytest", "pinned_blob": blob("tests/test_double.py"),
         "classname": "tests.test_double", "name": "test_double", "outcome": "red"},
        {"path": "tests/test_double.py", "kind": "added", "runner": "pytest", "pinned_blob": blob("tests/test_double.py"),
         "classname": "tests.test_double", "name": "test_value", "outcome": "passed_on_base"},
        {"path": "tests/test_loading.py", "kind": "added", "runner": "pytest", "pinned_blob": blob("tests/test_loading.py"),
         "classname": "tests.test_loading", "name": "test_double", "outcome": "red_on_load"},
        {"path": "tests/test_old.py", "kind": "edited", "runner": "pytest", "pinned_blob": blob("tests/test_old.py"),
         "classname": "tests.test_old", "name": "test_more", "outcome": "passed_on_base"},
    ]


def test_a_case_whose_name_holds_the_display_separator_keeps_its_two_fields(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write(
        "tests/test_double.py",
        "import pytest\n\nfrom app import double\n\n\n@pytest.mark.parametrize('label', ['a::b'])\n"
        "def test_double(label):\n    assert double(2) == 4\n",
    )
    unit.commit("writer: demo")

    result = unit.replay()

    assert only_file(result)["red_on_load"] == [{"classname": "tests.test_double", "name": "test_double[a::b]"}]
    assert red_on_base.load_only_cases(result)[0]["name"] == "test_double[a::b]"


def test_a_replay_recorded_before_cases_were_listed_yields_its_display_names_whole():
    recorded = {
        "files": [{
            "path": "tests/test_door.py", "kind": "added", "runner": "pytest",
            "red": ["tests.test_door::test_opens"], "passed_on_base": ["tests.test_door::test_value"], "reason": None,
        }],
        "edited": [{"path": "tests/test_old.py", "kind": "edited", "runner": None, "reason": "no-runner: none"}],
    }

    assert list(red_on_base.assessed_cases(recorded)) == [
        {"path": "tests/test_door.py", "kind": "added", "runner": "pytest", "pinned_blob": None,
         "classname": "", "name": "tests.test_door::test_opens", "outcome": "red"},
        {"path": "tests/test_door.py", "kind": "added", "runner": "pytest", "pinned_blob": None,
         "classname": "", "name": "tests.test_door::test_value", "outcome": "passed_on_base"},
    ]
    assert red_on_base.alarms_for(recorded) == [
        {"kind": red_on_base.REPLAY_ALARM, "path": "tests/test_door.py", "case": "tests.test_door::test_value"},
    ]


def test_the_candidates_carry_the_text_the_replay_ran_not_the_file_in_the_tree(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", IMPORTING_DOUBLE_TEST)
    pin = unit.commit("writer: demo")
    unit.write("tests/test_double.py", IMPORTING_DOUBLE_TEST + "\n\ndef test_later():\n    assert double(0) == 0\n")
    unit.commit("editor: demo")

    result = unit.replay()
    candidates = red_on_base.load_only_candidates(unit.repo, result)

    assert candidates == [{
        "file": "tests/test_double.py",
        "pinned_blob": git(unit.repo, "rev-parse", f"{pin}:tests/test_double.py"),
        "runner": "pytest",
        "classname": "tests.test_double",
        "name": "test_double",
        "phase": "collection",
        "diagnostic": only_file(result)["load_failure"]["diagnostic"],
        "pinned_text": IMPORTING_DOUBLE_TEST,
    }]
    assert [{name: candidate[name] for name in red_on_base.VOUCH_IDENTITY} for candidate in candidates] == (
        red_on_base.load_only_cases(result)
    )


def test_a_pytest_candidate_preserves_its_declared_source_encoding(unit):
    unit.write("app.py", DOUBLE_CODE)
    source = "# coding: latin-1\n" + IMPORTING_DOUBLE_TEST.replace("== 4", '== 4, "résultat"')
    (unit.repo / "tests/test_double.py").write_bytes(source.encode("latin-1"))
    unit.commit("writer: demo")

    result = unit.replay()
    candidate, = red_on_base.load_only_candidates(unit.repo, result)

    assert candidate["pinned_text"] == source


def test_a_node_load_failure_on_base_is_not_red_when_a_case_shares_the_files_name(unit):
    unit.write("app.mjs", OPEN_CODE)
    unit.write(
        "tests/door.test.mjs",
        'import test from "node:test";\nimport assert from "node:assert";\nimport { open } from "../app.mjs";\n'
        'test("tests/door.test.mjs", () => {\n  assert.equal(open(), true);\n});\n',
    )
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert entry["reason"] == "base-error: load in test::tests/door.test.mjs"
    assert entry["red"] == []
    assert result["verdict"] == "not-assessed"


def test_a_node_case_named_after_its_file_and_failing_in_its_body_on_base_is_red(unit):
    unit.write("app.mjs", OPEN_CODE)
    unit.write(
        "tests/door.test.mjs",
        'import test from "node:test";\nimport assert from "node:assert";\nimport * as app from "../app.mjs";\n'
        'test("tests/door.test.mjs", () => {\n  assert.equal(app.open?.(), true);\n});\n',
    )
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "red"
    assert only_file(result)["red"] == ["test::tests/door.test.mjs"]


def test_a_node_case_asking_the_source_loader_for_code_base_lacks_is_red_and_its_neighbour_still_runs(unit):
    unit.write("tests/load-from-source.mjs", (STUDIO_ROOT / "workflows/tests/load-from-source.mjs").read_text())
    unit.write("app.mjs", "export function greet(name) {\n  return 'hello ' + name\n}\n")
    unit.base_sha = unit.commit("add the source loader")
    unit.write(
        "app.mjs",
        "export function greet(name) {\n  return salutation() + ' ' + name\n}\n\n"
        "function salutation() {\n  return 'hello'\n}\n\n"
        "export function farewell(name) {\n  return 'bye ' + name\n}\n",
    )
    unit.write(
        "tests/greet.test.mjs",
        'import test from "node:test";\nimport assert from "node:assert";\n'
        'import { loadFunction } from "./load-from-source.mjs";\n'
        'const greet = loadFunction("../app.mjs", "greet", ["salutation"]);\n'
        'const farewell = loadFunction("../app.mjs", "farewell");\n'
        'test("greets", () => {\n  assert.equal(greet("ada"), "hello ada");\n});\n'
        'test("says farewell", () => {\n  assert.equal(farewell("ada"), "bye ada");\n});\n',
    )
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert entry["reason"] is None
    assert entry["red"] == ["test::says farewell"]
    assert entry["passed_on_base"] == ["test::greets"]
    assert result["verdict"] == "red"


def test_a_node_hook_failing_on_base_is_base_error(unit):
    unit.write("app.mjs", OPEN_CODE)
    unit.write(
        "tests/door.test.mjs",
        'import { describe, it, before } from "node:test";\nimport * as app from "../app.mjs";\n'
        'describe("door", () => {\n  before(() => { app.open(); });\n  it("opens", () => {});\n});\n',
    )
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert entry["reason"].startswith("base-error: hook in ")


def test_a_node_suite_after_hook_failing_on_base_is_base_error_not_red(unit):
    unit.write("app.mjs", OPEN_CODE + "export function cleanup() {}\n")
    unit.write("tests/door.test.mjs", SUITE_CLEANUP_TEST)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert entry["reason"] == "base-error: hook in door"
    assert entry["red"] == []
    assert result["verdict"] == "not-assessed"


def test_a_node_suite_after_hook_failing_at_the_pin_is_control_not_green(unit):
    unit.write("app.mjs", OPEN_CODE + 'export function cleanup() {\n  throw new Error("cleanup failed");\n}\n')
    unit.write("tests/door.test.mjs", SUITE_CLEANUP_TEST)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert entry["reason"] == "control-not-green: at the pin, hook in door failed"
    assert entry["red"] == []
    assert result["verdict"] == "not-assessed"


def test_a_proof_case_missing_from_the_base_report_is_absent_on_base(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write(
        "tests/test_double.py",
        "import app\n\nif hasattr(app, 'double'):\n    def test_double():\n        assert app.double(2) == 4\n\n\n"
        "def test_always():\n    assert True\n",
    )
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert entry["reason"] == "absent-on-base: tests.test_double::test_double"


def test_a_snapshot_that_cannot_be_made_is_snapshot_failed(unit):
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")
    not_a_directory = unit.scratch.parent / "plain-file"
    not_a_directory.write_text("")

    result = red_on_base.replay(unit.repo, unit.record(), scratch_root=not_a_directory)

    assert reason_name(only_file(result)) == "snapshot-failed"


def test_base_overlay_does_not_write_through_a_symbolic_link(unit):
    linked = unit.repo / "tests/linked"
    outside = unit.scratch.parent / "outside"
    outside.mkdir()
    linked.symlink_to(outside, target_is_directory=True)
    config = replay_config().replace('"tests/test_*.py"', '"tests/test_*.py", "tests/linked/test_*.py"')
    unit.write(GATE_CONFIG, config)
    unit.base_sha = unit.commit("prepare a linked directory")
    unit.config_digest = gate_routes.file_digest(unit.repo / GATE_CONFIG)
    linked.unlink()
    unit.write("tests/linked/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert reason_name(entry) == "snapshot-failed"
    assert list(outside.iterdir()) == []


def test_two_cases_with_one_identity_are_duplicate_identity(unit):
    unit.write(
        "tests/twice.test.mjs",
        'import test from "node:test";\ntest("same", () => {});\ntest("same", () => {});\n',
    )
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert entry["reason"] == "duplicate-identity: at the pin, test::same"


def test_a_file_whose_every_case_skips_at_the_pin_is_all_skipped(unit):
    unit.write(
        "tests/test_skipped.py",
        "import pytest\n\n\n@pytest.mark.skip(reason='later')\ndef test_later():\n    assert True\n",
    )
    unit.commit("writer: demo")

    assert reason_name(only_file(unit.replay())) == "all-skipped"


@pytest.mark.parametrize(
    ("mode", "detail"),
    [
        ("missing", "report-unusable: the runner wrote no report"),
        ("garbage", "report-unusable: the report is not readable XML"),
        ("other-xml", "report-unusable: the report is not JUnit XML"),
        ("sleep", "report-unusable: timed out after 1 seconds"),
        ("kill", f"report-unusable: killed by signal {int(signal.SIGKILL)}"),
    ],
)
def test_a_report_that_cannot_be_used_is_report_unusable(tmp_path, mode, detail):
    unit = Unit(tmp_path, [sys.executable, "tools/runner.py", mode], "timeout_seconds = 1\n")
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    entry = only_file(unit.replay())

    assert entry["reason"].startswith(detail)


def test_a_killed_replay_leaves_an_orphan_the_next_replay_lists_with_its_removal_command(tmp_path):
    unit = Unit(tmp_path, [sys.executable, "tools/runner.py", "sleep"])
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")
    script = (
        "import json, sys\nfrom pathlib import Path\n"
        f"sys.path.insert(0, {str(STUDIO_ROOT)!r})\n"
        "import red_on_base\n"
        f"red_on_base.replay(Path({str(unit.repo)!r}), json.loads({json.dumps(unit.record())!r}), "
        f"scratch_root=Path({str(unit.scratch)!r}))\n"
    )
    supervisor = subprocess.Popen([sys.executable, "-c", script])
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and not list(unit.scratch.glob("*/tree/.git")):
        time.sleep(0.1)
    os.kill(supervisor.pid, signal.SIGKILL)
    supervisor.wait()
    leftover = next(unit.scratch.iterdir())

    later_scratch = tmp_path / "later"
    later_scratch.mkdir()
    orphans = red_on_base.replay(unit.repo, unit.record(), scratch_root=later_scratch)["orphans"]

    assert [orphan["path"] for orphan in orphans] == [str(leftover.resolve())]
    subprocess.run(orphans[0]["command"], shell=True, check=True, capture_output=True)
    assert not leftover.exists()
    assert len(registered_worktrees(unit.repo)) == 1
    assert list(later_scratch.iterdir()) == []


def test_a_live_replay_of_another_process_is_not_an_orphan(unit):
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests {}\n")
    unit.commit("writer: demo")
    holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        live = unit.scratch.parent / f"studio-replay-{holder.pid}-demo-live"
        live.mkdir()
        git(unit.repo, "worktree", "add", "-q", "--detach", str(live / "tree"), "HEAD")
        orphans = red_on_base.replay(unit.repo, unit.record(), scratch_root=unit.scratch)["orphans"]
        git(unit.repo, "worktree", "remove", "--force", str(live / "tree"))
    finally:
        holder.kill()
        holder.wait()

    assert orphans == []


def test_a_git_failure_inside_the_replay_is_reported_not_raised(unit):
    result = unit.replay(base_sha="0" * 40)

    assert result["verdict"] == "not-assessed"
    assert result["reason"].startswith("the replay could not read git: ")


def test_a_replay_io_error_holds_the_unit_as_not_replayed_and_keeps_its_record(unit, monkeypatch, capfd):
    from impl_loop import check_loop

    def unavailable(*args):
        raise OSError("scratch storage is unavailable")

    entry = STUDIO_ROOT / "impl_loop.py"
    launched = run_impl_loop(entry, unit.repo, str(unit.repo / GATE_CONFIG), "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr
    unit.commit("writer: demo")
    with monkeypatch.context() as patch:
        patch.setattr(red_on_base.tempfile, "gettempdir", unavailable)
        assert check_loop(unit.repo) == 1
    report = json.loads(capfd.readouterr().out)
    assert report["clean"] is False
    assert [problem["name"] for problem in report["problems"]] == ["tests-not-replayed"]
    assert "the replay could not finish: scratch storage is unavailable" in report["problems"][0]["detail"]
    assert report["base_replay"] == {
        "verdict": "not-assessed", "reason": "the replay could not finish: scratch storage is unavailable",
    }
    assert record_file(unit.repo).exists()


def test_the_studio_gate_config_declares_both_runners():
    from config_loading import tomllib

    config = tomllib.loads((STUDIO_ROOT / ".studio" / "implementation_loop.toml").read_text(encoding="utf-8"))
    replay = config["gate"]["replay"]

    assert replay["pytest"] == {"files": ["studio/tests/test_*.py"], "cwd": "studio", "argv": ["python", "-m", "pytest"]}
    assert replay["node"] == {
        "files": ["studio/board/tests/*.test.mjs", "studio/tests/*.test.mjs", "studio/workflows/tests/*.test.mjs"],
        "argv": ["node"],
    }


def run_impl_loop(entry: Path, directory: Path, *arguments: str) -> subprocess.CompletedProcess:
    environment = {name: value for name, value in os.environ.items() if name != "STUDIO_ARTIFACT_ROOT"}
    return subprocess.run(
        [sys.executable, str(entry), *arguments], cwd=str(directory), capture_output=True, text=True, env=environment,
    )


def record_file(repo: Path) -> Path:
    return Path(git(repo, "rev-parse", "--absolute-git-dir")) / "studio-forge.json"


def launch_and_build_a_red_unit(entry: Path, unit: Unit) -> None:
    launched = run_impl_loop(entry, unit.repo, "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.write("app.mjs", OPEN_CODE)
    unit.write("tests/door.test.mjs", OPEN_TEST)
    unit.commit("writer: demo")


def test_check_prints_a_red_replay_while_clean_exit_code_and_record_handling_stay_as_before(unit):
    entry = STUDIO_ROOT / "impl_loop.py"
    launched = run_impl_loop(entry, unit.repo, str(unit.repo / GATE_CONFIG), "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.commit("writer: demo")

    completed = run_impl_loop(entry, unit.repo, "--check")

    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    assert report["clean"] is True
    assert report["problems"] == []
    assert report["base_replay"]["verdict"] == "red"
    assert not record_file(unit.repo).exists()


def test_check_keeps_the_record_on_a_failed_test_and_still_prints_the_replay(unit):
    entry = STUDIO_ROOT / "impl_loop.py"
    unit.write(GATE_CONFIG, (unit.repo / GATE_CONFIG).read_text().replace('test_command = "true"', 'test_command = "false"'))
    unit.commit("red default")
    launched = run_impl_loop(entry, unit.repo, str(unit.repo / GATE_CONFIG), "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    completed = run_impl_loop(entry, unit.repo, "--check")

    assert completed.returncode == 1
    report = json.loads(completed.stdout)
    assert [problem["name"] for problem in report["problems"]] == ["tests-failed", "tests-pass-on-base"]
    assert report["base_replay"]["verdict"] == "pass-on-base"
    assert record_file(unit.repo).exists()


def test_check_after_a_failed_git_check_prints_a_replay_that_did_not_run(unit):
    entry = STUDIO_ROOT / "impl_loop.py"
    launched = run_impl_loop(entry, unit.repo, str(unit.repo / GATE_CONFIG), "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("not a writer commit")

    completed = run_impl_loop(entry, unit.repo, "--check")

    assert completed.returncode == 1
    report = json.loads(completed.stdout)
    assert [problem["name"] for problem in report["problems"]] == ["no-writer-commit"]
    assert report["base_replay"] == {"verdict": "not-run", "reason": "a git check failed, so no test ran"}
    assert unit.state()["scratch"] == []


def test_a_pinned_repository_runs_the_replay_from_the_engine_copy_outside_it(tmp_path):
    installed = copy_engine(tmp_path / "engine")
    unit = Unit(tmp_path)
    unit.write(".studio/VERSION", "v1.0.0\n")
    unit.write(GATE_CONFIG, replay_config())
    unit.commit("pin studio")
    entry = installed / "impl_loop.py"

    launch_and_build_a_red_unit(entry, unit)
    completed = run_impl_loop(entry, unit.repo, "--check")
    imported = subprocess.run(
        [sys.executable, "-c", "import impl_loop; print(impl_loop.red_on_base.__file__)"],
        cwd=str(installed), capture_output=True, text=True,
    )

    assert completed.returncode == 0, completed.stderr
    replay = json.loads(completed.stdout)["base_replay"]
    assert replay["verdict"] == "red"
    assert {file["runner"]: file["red"] for file in replay["files"]} == {
        "node": ["test::opens"], "pytest": ["tests.test_double::test_double"],
    }
    assert Path(imported.stdout.strip()).resolve() == (installed / "red_on_base.py").resolve()


def test_the_orphan_command_quotes_paths_with_whitespace(tmp_path):
    spaced = tmp_path / "with space\nand newline"
    spaced.mkdir()
    unit = Unit(spaced)
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests {}\n")
    unit.commit("writer: demo")
    leftover = spaced / "studio-replay-999999999-demo-left"
    leftover.mkdir()
    git(unit.repo, "worktree", "add", "-q", "--detach", str(leftover / "tree"), "HEAD")

    orphans = unit.replay()["orphans"]

    assert orphans == [{
        "path": str(leftover.resolve()),
        "command": shlex.join(["git", "-C", str(unit.repo), "worktree", "remove", "--force", str((leftover / "tree").resolve())])
        + " && " + shlex.join(["rm", "-rf", str(leftover.resolve())]),
    }]
