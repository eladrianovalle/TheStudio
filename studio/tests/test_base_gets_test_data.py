import json
from pathlib import Path

import pytest

import gate_routes
import red_on_base
from impl_loop import STUDIO_ROOT
from test_red_on_base import (
    DOUBLE_CODE,
    DOUBLE_TEST,
    GATE_CONFIG,
    OPEN_CODE,
    Unit,
    git,
    only_file,
    replay_config,
    run_impl_loop,
)

ENTRY = STUDIO_ROOT / "impl_loop.py"
IMPLEMENTATION_LOOP_SPEC = STUDIO_ROOT / "docs" / "IMPLEMENTATION_LOOP_SPEC.md"
NUMBERS = '{"given": 2, "doubled": 4}\n'
VALUE_NUMBERS = '{"value": 1}\n'


def numbers_fixture(directory: str) -> str:
    return (
        "import json\nimport pathlib\n\nimport pytest\n\nimport app\n\n\n"
        "@pytest.fixture\ndef numbers():\n"
        f"    data_file = pathlib.Path(__file__).parent / '{directory}' / 'numbers.json'\n"
        "    return json.loads(data_file.read_text())\n"
    )


def double_test_reading(directory: str) -> str:
    return (
        numbers_fixture(directory)
        + "\n\ndef test_double(numbers):\n    assert app.double(numbers['given']) == numbers['doubled']\n"
    )


def value_test_reading(directory: str) -> str:
    return numbers_fixture(directory) + "\n\ndef test_value(numbers):\n    assert app.VALUE == numbers['value']\n"


NODE_TEST_READING_IN_A_BEFORE_HOOK = (
    'import { describe, it, before } from "node:test";\nimport assert from "node:assert";\n'
    'import { readFileSync } from "node:fs";\nimport * as app from "../app.mjs";\n'
    'describe("door", () => {\n  let expected;\n'
    '  before(() => {\n'
    '    const dataFile = new URL("./fixtures/door.json", import.meta.url);\n'
    '    expected = JSON.parse(readFileSync(dataFile, "utf8")).open;\n  });\n'
    '  it("opens", () => {\n    assert.equal(app.open?.(), expected);\n  });\n});\n'
)

OLD_TEST_WITH_A_CASE_ONLY_WHEN_THE_DATA_EXISTS = (
    "import pathlib\n\n\ndef test_old():\n    assert True\n\n\n"
    "if (pathlib.Path(__file__).parent / 'fixtures' / 'flag.json').exists():\n"
    "    def test_flagged():\n        assert True\n"
)

READS_THROUGH_A_LINK_TEST = (
    "import pathlib\n\n\ndef test_current():\n"
    "    assert (pathlib.Path(__file__).parent / 'fixtures' / 'current.txt').read_text() == 'ok\\n'\n"
)
GIVEN_SCRIPT = "#!/bin/sh\necho 2\n"
SCRIPT_CANNOT_RUN_TEST = (
    "import os\nimport pathlib\n\n\ndef test_given_cannot_run():\n"
    "    assert not os.access(pathlib.Path(__file__).parent / 'fixtures' / 'given.sh', os.X_OK)\n"
)
DOUBLE_TEST_RUNNING_A_SCRIPT = (
    "import pathlib\nimport subprocess\n\nimport pytest\n\nimport app\n\n\n"
    "@pytest.fixture\ndef given():\n"
    "    script = pathlib.Path(__file__).parent / 'fixtures' / 'given.sh'\n"
    "    return int(subprocess.run([str(script)], capture_output=True, text=True, check=True).stdout)\n"
    "\n\ndef test_double(given):\n    assert app.double(given) == 4\n"
)


def checkout_bytes(repo: Path) -> dict:
    contents = {}
    for path in sorted(repo.rglob("*")):
        relative = path.relative_to(repo)
        if relative.parts[0] == ".git":
            continue
        if path.is_symlink():
            contents[str(relative)] = ("link", str(path.readlink()))
        elif path.is_file():
            contents[str(relative)] = ("file", path.read_bytes())
    return contents


def replay_keeping_the_checkout(unit: Unit) -> dict:
    before = checkout_bytes(unit.repo)
    result = unit.replay()
    assert checkout_bytes(unit.repo) == before
    return result


def set_gate_config(unit: Unit, text: str) -> None:
    unit.write(GATE_CONFIG, text)
    unit.base_sha = unit.commit("setup")
    unit.config_digest = gate_routes.file_digest(unit.repo / GATE_CONFIG)


@pytest.fixture
def unit(tmp_path):
    return Unit(tmp_path)


@pytest.mark.parametrize("directory", ["fixtures", "__fixtures__", "testdata", "fixtures/project"])
def test_a_pytest_fixture_reading_data_the_unit_adds_under_a_test_data_directory_is_red(unit, directory):
    unit.write("app.py", DOUBLE_CODE)
    unit.write(f"tests/{directory}/numbers.json", NUMBERS)
    unit.write("tests/test_double.py", double_test_reading(directory))
    unit.commit("writer: demo")

    result = replay_keeping_the_checkout(unit)

    entry = only_file(result)
    assert entry["reason"] is None
    assert entry["red"] == ["tests.test_double::test_double"]
    assert result["verdict"] == "red"
    assert result["mixed"] is False
    assert result["test_data"] == [f"tests/{directory}/numbers.json"]


def test_data_the_unit_changes_under_a_test_data_directory_is_red(unit):
    unit.write("tests/fixtures/numbers.json", "not json\n")
    unit.base_sha = unit.commit("existing data")
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/fixtures/numbers.json", NUMBERS)
    unit.write("tests/test_double.py", double_test_reading("fixtures"))
    unit.commit("writer: demo")

    result = replay_keeping_the_checkout(unit)

    assert only_file(result)["red"] == ["tests.test_double::test_double"]
    assert result["verdict"] == "red"
    assert result["test_data"] == ["tests/fixtures/numbers.json"]


def test_a_node_test_reading_the_data_in_a_before_hook_is_red(unit):
    unit.write("app.mjs", OPEN_CODE)
    unit.write("tests/fixtures/door.json", '{"open": true}\n')
    unit.write("tests/door.test.mjs", NODE_TEST_READING_IN_A_BEFORE_HOOK)
    unit.commit("writer: demo")

    result = replay_keeping_the_checkout(unit)

    entry = only_file(result)
    assert entry["runner"] == "node"
    assert entry["reason"] is None
    assert len(entry["red"]) == 1
    assert entry["red"][0].endswith("opens")
    assert result["verdict"] == "red"
    assert result["test_data"] == ["tests/fixtures/door.json"]


def test_a_node_test_reading_data_outside_a_test_data_directory_stays_base_error(unit):
    unit.write("app.mjs", OPEN_CODE)
    unit.write("tests/data/door.json", '{"open": true}\n')
    unit.write("tests/door.test.mjs", NODE_TEST_READING_IN_A_BEFORE_HOOK.replace("./fixtures/", "./data/"))
    unit.commit("writer: demo")

    result = unit.replay()

    assert only_file(result)["reason"].startswith("base-error: hook in ")
    assert result["test_data"] == []


@pytest.mark.parametrize("directory", ["data", "fixtures_extra", "my_testdata"])
def test_data_the_unit_adds_outside_a_test_data_directory_is_not_copied_and_stays_base_error(unit, directory):
    unit.write("app.py", DOUBLE_CODE)
    unit.write(f"tests/{directory}/numbers.json", NUMBERS)
    unit.write("tests/test_double.py", double_test_reading(directory))
    unit.commit("writer: demo")

    result = replay_keeping_the_checkout(unit)

    entry = only_file(result)
    assert entry["reason"].startswith("base-error: setup in ")
    assert entry["red"] == []
    assert result["verdict"] == "not-assessed"
    assert result["test_data"] == []


def test_a_data_file_named_like_a_test_data_directory_is_not_test_data(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/fixtures", NUMBERS)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.commit("writer: demo")

    assert unit.replay()["test_data"] == []


def test_a_file_under_a_test_data_directory_that_a_runner_recognizes_is_a_test_file_not_test_data(unit):
    set_gate_config(unit, replay_config().replace('"tests/test_*.py"', '"tests/test_*.py", "tests/fixtures/check_*.py"'))
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/fixtures/check_double.py", DOUBLE_TEST.replace("import app", "import app\nimport pytest"))
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert entry["path"] == "tests/fixtures/check_double.py"
    assert entry["matched_by"] == "gate.replay.pytest"
    assert result["test_data"] == []


def test_a_file_under_a_test_data_directory_that_a_test_files_pattern_recognizes_is_not_test_data(unit):
    set_gate_config(unit, replay_config() + '\n[gate.replay]\ntest_files = ["tests/fixtures/*.case"]\n')
    unit.write("tests/fixtures/door.case", "opens\n")
    unit.write("tests/fixtures/door.json", "{}\n")
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert entry["path"] == "tests/fixtures/door.case"
    assert entry["matched_by"] == "gate.replay.test_files"
    assert result["test_data"] == ["tests/fixtures/door.json"]


def test_a_file_under_a_test_data_directory_with_a_default_test_name_is_not_test_data(unit):
    unit.write("tests/fixtures/door.spec.ts", "export {};\n")
    unit.commit("writer: demo")

    result = unit.replay()

    assert only_file(result)["matched_by"] == "default"
    assert result["test_data"] == []


def test_new_tests_that_all_pass_on_base_once_their_data_is_copied_are_pass_on_base(unit):
    unit.write("tests/fixtures/numbers.json", VALUE_NUMBERS)
    unit.write("tests/test_value.py", value_test_reading("fixtures"))
    unit.commit("writer: demo")

    result = replay_keeping_the_checkout(unit)

    entry = only_file(result)
    assert entry["reason"] is None
    assert entry["passed_on_base"] == ["tests.test_value::test_value"]
    assert entry["red"] == []
    assert result["verdict"] == "pass-on-base"


def test_check_holds_a_unit_whose_new_tests_pass_on_base_with_their_data_as_tests_pass_on_base(unit):
    launched = run_impl_loop(ENTRY, unit.repo, str(unit.repo / GATE_CONFIG), "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr
    unit.write("tests/fixtures/numbers.json", VALUE_NUMBERS)
    unit.write("tests/test_value.py", value_test_reading("fixtures"))
    unit.commit("writer: demo")

    completed = run_impl_loop(ENTRY, unit.repo, "--check")
    report = json.loads(completed.stdout)

    assert completed.returncode == 1
    assert [problem["name"] for problem in report["problems"]] == ["tests-pass-on-base"]
    assert report["base_replay"]["test_data"] == ["tests/fixtures/numbers.json"]


def test_a_passing_new_test_beside_a_red_one_both_reading_copied_data_is_red_and_mixed(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/fixtures/numbers.json", '{"given": 2, "doubled": 4, "value": 1}\n')
    unit.write(
        "tests/test_double.py",
        double_test_reading("fixtures") + "\n\ndef test_value(numbers):\n    assert app.VALUE == numbers['value']\n",
    )
    unit.commit("writer: demo")

    result = replay_keeping_the_checkout(unit)

    entry = only_file(result)
    assert entry["red"] == ["tests.test_double::test_double"]
    assert entry["passed_on_base"] == ["tests.test_double::test_value"]
    assert result["verdict"] == "red"
    assert result["mixed"] is True


def test_a_unit_whose_whole_change_is_a_data_file_has_no_red_test(unit):
    unit.write("tests/fixtures/numbers.json", NUMBERS)
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "no-test-changes"
    assert result["test_data"] == ["tests/fixtures/numbers.json"]


def test_test_data_lists_the_copied_paths_sorted_and_leaves_out_what_the_pin_deletes_or_lacks(unit):
    unit.write("tests/fixtures/retired.json", "{}\n")
    unit.write("tests/fixtures/untouched.json", "{}\n")
    unit.base_sha = unit.commit("existing data")
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/testdata/zebra.txt", "z\n")
    unit.write("tests/fixtures/numbers.json", NUMBERS)
    unit.write("lib/__fixtures__/deep/alpha.bin", "a\n")
    unit.write("tests/data/elsewhere.json", "{}\n")
    unit.delete("tests/fixtures/retired.json")
    unit.write("tests/test_double.py", double_test_reading("fixtures"))
    unit.commit("writer: demo")
    unit.write("tests/fixtures/late.json", "{}\n")
    unit.commit("editor: demo")

    result = replay_keeping_the_checkout(unit)

    assert result["verdict"] == "red"
    assert result["test_data"] == [
        "lib/__fixtures__/deep/alpha.bin",
        "tests/fixtures/numbers.json",
        "tests/testdata/zebra.txt",
    ]


def test_the_before_run_of_an_edited_test_file_does_not_get_the_test_data(unit):
    unit.write("tests/test_old.py", OLD_TEST_WITH_A_CASE_ONLY_WHEN_THE_DATA_EXISTS)
    unit.base_sha = unit.commit("existing cases")
    unit.write("tests/fixtures/flag.json", "{}\n")
    unit.write(
        "tests/test_old.py",
        OLD_TEST_WITH_A_CASE_ONLY_WHEN_THE_DATA_EXISTS + "\n\ndef test_more():\n    assert True\n",
    )
    unit.commit("writer: demo")

    result = replay_keeping_the_checkout(unit)

    assert result["test_data"] == ["tests/fixtures/flag.json"]
    assert len(result["edited"]) == 1
    edited = result["edited"][0]
    assert edited["reason"] is None
    assert edited["new_cases"] == ["tests.test_old::test_flagged", "tests.test_old::test_more"]
    assert edited["passed_on_base"] == ["tests.test_old::test_flagged", "tests.test_old::test_more"]


def test_check_uses_the_pinned_data_and_reports_delivered_changes(unit):
    launched = run_impl_loop(ENTRY, unit.repo, str(unit.repo / GATE_CONFIG), "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/fixtures/numbers.json", NUMBERS)
    unit.write("tests/fixtures/dropped.json", "{}\n")
    unit.write("tests/fixtures/steady.json", "{}\n")
    unit.write("tests/data/elsewhere.json", "{}\n")
    unit.write("tests/test_double.py", double_test_reading("fixtures"))
    unit.commit("writer: demo")
    unit.write("tests/fixtures/numbers.json", "not json\n")
    unit.write("tests/data/elsewhere.json", '{"changed": true}\n')
    unit.write("tests/fixtures/late.json", "{}\n")
    unit.delete("tests/fixtures/dropped.json")
    unit.commit("editor: demo")

    before = checkout_bytes(unit.repo)
    completed = run_impl_loop(ENTRY, unit.repo, "--check")
    assert checkout_bytes(unit.repo) == before

    assert completed.returncode == 0, completed.stderr
    report = json.loads(completed.stdout)
    assert report["problems"] == []
    result = report["base_replay"]
    assert result["verdict"] == "red"
    assert only_file(result)["red"] == ["tests.test_double::test_double"]
    assert result["test_data"] == [
        "tests/fixtures/dropped.json", "tests/fixtures/numbers.json", "tests/fixtures/steady.json",
    ]

    assert result["pinned_changed"] == [
        {"path": "tests/fixtures/numbers.json", "change": "changed"},
        {"path": "tests/fixtures/dropped.json", "change": "gone"},
    ]
    assert "These pinned files changed after the unit's first writer commit." in completed.stderr
    assert "  changed: tests/fixtures/numbers.json\n  gone: tests/fixtures/dropped.json" in completed.stderr


def test_test_data_untouched_since_the_pin_is_not_in_pinned_changed(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/fixtures/numbers.json", NUMBERS)
    unit.write("tests/test_double.py", double_test_reading("fixtures"))
    unit.commit("writer: demo")

    assert unit.replay()["pinned_changed"] == []


@pytest.mark.parametrize("cyclic", [False, True], ids=["outside", "cyclic"])
def test_a_test_data_path_crossing_a_symbolic_link_on_base_is_snapshot_failed_naming_the_path(unit, cyclic):
    linked = unit.repo / "tests/fixtures"
    outside = unit.scratch.parent / "outside"
    outside.mkdir()
    linked.symlink_to(linked.name if cyclic else outside, target_is_directory=True)
    unit.base_sha = unit.commit("prepare a linked directory")
    linked.unlink()
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/fixtures/numbers.json", NUMBERS)
    unit.write("tests/test_double.py", double_test_reading("fixtures"))
    unit.commit("writer: demo")

    result = replay_keeping_the_checkout(unit)

    entry = only_file(result)
    assert entry["reason"] == "snapshot-failed: tests/fixtures/numbers.json crosses a symbolic link on base"
    assert entry["red"] == []
    assert result["verdict"] == "not-assessed"
    assert list(outside.iterdir()) == []


def test_a_test_data_file_that_is_a_symbolic_link_on_base_is_snapshot_failed_and_its_target_is_untouched(unit):
    outside = unit.scratch.parent / "outside.json"
    outside.write_text("outside\n")
    linked = unit.repo / "tests/fixtures/numbers.json"
    linked.parent.mkdir(parents=True)
    linked.symlink_to(outside)
    unit.base_sha = unit.commit("prepare a linked file")
    linked.unlink()
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/fixtures/numbers.json", NUMBERS)
    unit.write("tests/test_double.py", double_test_reading("fixtures"))
    unit.commit("writer: demo")

    result = replay_keeping_the_checkout(unit)

    assert only_file(result)["reason"] == (
        "snapshot-failed: tests/fixtures/numbers.json crosses a symbolic link on base"
    )
    assert outside.read_text() == "outside\n"


def test_a_pinned_symbolic_link_in_test_data_is_copied_as_a_link(unit):
    unit.write("tests/fixtures/value.txt", "ok\n")
    (unit.repo / "tests/fixtures/current.txt").symlink_to("value.txt")
    unit.write("tests/test_current.py", READS_THROUGH_A_LINK_TEST)
    unit.commit("writer: demo")

    result = replay_keeping_the_checkout(unit)

    entry = only_file(result)
    assert entry["reason"] is None
    assert entry["red"] == []
    assert entry["passed_on_base"] == ["tests.test_current::test_current"]
    assert result["verdict"] == "pass-on-base"
    assert result["test_data"] == ["tests/fixtures/current.txt", "tests/fixtures/value.txt"]


def test_a_regular_file_the_pin_turns_into_a_symbolic_link_is_copied_as_a_link(unit):
    unit.write("tests/fixtures/current.txt", "stale\n")
    unit.base_sha = unit.commit("existing data")
    unit.write("tests/fixtures/value.txt", "ok\n")
    (unit.repo / "tests/fixtures/current.txt").unlink()
    (unit.repo / "tests/fixtures/current.txt").symlink_to("value.txt")
    unit.write("tests/test_current.py", READS_THROUGH_A_LINK_TEST)
    unit.commit("writer: demo")

    result = replay_keeping_the_checkout(unit)

    assert only_file(result)["passed_on_base"] == ["tests.test_current::test_current"]
    assert result["verdict"] == "pass-on-base"


def test_an_executable_script_the_unit_adds_as_test_data_runs_on_base(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/fixtures/given.sh", GIVEN_SCRIPT)
    (unit.repo / "tests/fixtures/given.sh").chmod(0o755)
    unit.write("tests/test_double.py", DOUBLE_TEST_RUNNING_A_SCRIPT)
    unit.commit("writer: demo")

    result = replay_keeping_the_checkout(unit)

    entry = only_file(result)
    assert entry["reason"] is None
    assert entry["red"] == ["tests.test_double::test_double"]
    assert result["verdict"] == "red"


def test_a_script_the_unit_only_makes_executable_runs_on_base(unit):
    unit.write("tests/fixtures/given.sh", GIVEN_SCRIPT)
    unit.base_sha = unit.commit("existing script that cannot run")
    unit.write("app.py", DOUBLE_CODE)
    (unit.repo / "tests/fixtures/given.sh").chmod(0o755)
    unit.write("tests/test_double.py", DOUBLE_TEST_RUNNING_A_SCRIPT)
    unit.commit("writer: demo")

    result = replay_keeping_the_checkout(unit)

    entry = only_file(result)
    assert entry["reason"] is None
    assert entry["red"] == ["tests.test_double::test_double"]
    assert result["test_data"] == ["tests/fixtures/given.sh"]


def test_a_script_the_unit_stops_from_running_cannot_run_on_base_either(unit):
    unit.write("tests/fixtures/given.sh", GIVEN_SCRIPT)
    (unit.repo / "tests/fixtures/given.sh").chmod(0o755)
    unit.base_sha = unit.commit("existing script that runs")
    (unit.repo / "tests/fixtures/given.sh").chmod(0o644)
    unit.write("tests/test_given.py", SCRIPT_CANNOT_RUN_TEST)
    unit.commit("writer: demo")

    result = replay_keeping_the_checkout(unit)

    assert only_file(result)["passed_on_base"] == ["tests.test_given::test_given_cannot_run"]
    assert result["verdict"] == "pass-on-base"


def test_a_submodule_under_a_test_data_directory_is_not_copied_and_the_replay_still_finishes(unit):
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    git(
        unit.repo, "update-index", "--add", "--cacheinfo",
        f"160000,{unit.base_sha},tests/fixtures/vendored",
    )
    git(unit.repo, "add", "app.py", "tests/test_double.py")
    git(unit.repo, "commit", "-q", "-m", "writer: demo")

    result = red_on_base.replay(unit.repo, unit.record(), scratch_root=unit.scratch)

    assert result["verdict"] == "red"
    assert result["test_data"] == []


def test_the_loop_spec_says_what_the_base_run_is_built_from_test_data_included():
    text = " ".join(IMPLEMENTATION_LOOP_SPEC.read_text(encoding="utf-8").split())

    assert "**What the base run is built from.**" in text
    section = text.split("**What the base run is built from.**", 1)[1].split("- **", 1)[0]
    for needed in ("unit base", "`fixtures`", "`__fixtures__`", "`testdata`", "`test_data`", "`snapshot-failed`"):
        assert needed in section, needed
