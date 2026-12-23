import json
import re
import subprocess

import pytest

from impl_loop import STUDIO_ROOT
from pinned_engine_support import copy_engine
from test_red_on_base import (
    DOUBLE_CODE,
    DOUBLE_TEST,
    GATE_CONFIG,
    VALUE_TEST,
    Unit,
    git,
    record_file,
    run_impl_loop,
)

REPOSITORY = STUDIO_ROOT.parent
SPEC_PATH = REPOSITORY / "specs" / "forge-test-integrity.md"
BACKFILL_PATH = "studio/evals/red_on_base/backfill.json"
EDITED_FILES_CHOICE = "Choice on new cases inside edited test files"
MIXED_RESULT_CHOICE = "Choice on a mixed result"
BUILT_CHOICES = {EDITED_FILES_CHOICE: "b", MIXED_RESULT_CHOICE: "a"}
CHOICE_BULLET = re.compile(r"^- \*\*(Choice on [^:*]+):\*\*\s*(.*)$")
BACKFILL_CITATION = re.compile(r"from `backfill\.json` at `([0-9a-f]{7,40})`")
ENTRY = STUDIO_ROOT / "impl_loop.py"
DECLARATION = "- **No new behavior:** moves code without changing what it does\n"
RED_AND_PASSING_TEST = DOUBLE_TEST + "\n\ndef test_value():\n    assert app.VALUE == 1\n"
SKIPPED_TEST = "import pytest\n\n\n@pytest.mark.skip(reason='later')\ndef test_later():\n    assert True\n"


def risks_section(spec_text: str) -> str:
    _, _, after = spec_text.partition("\n## Risks & Open Questions\n")
    return after.split("\n## ", 1)[0]


def recorded_choices(spec_text: str) -> dict:
    choices = {}
    current = None
    for line in risks_section(spec_text).splitlines():
        bullet = CHOICE_BULLET.match(line)
        if bullet is not None:
            current = bullet.group(1)
            choices[current] = bullet.group(2)
        elif current is not None and line.startswith("  "):
            choices[current] += " " + line.strip()
        else:
            current = None
    return choices


def commit_holds_the_backfill(sha: str) -> bool:
    completed = subprocess.run(
        ["git", "cat-file", "-e", f"{sha}^{{commit}}:{BACKFILL_PATH}"], cwd=str(REPOSITORY), capture_output=True,
    )
    return completed.returncode == 0


def choice_problems(spec_text: str) -> list[str]:
    choices = recorded_choices(spec_text)
    problems = []
    for name in BUILT_CHOICES:
        text = choices.get(name)
        if text is None:
            problems.append(f"{name}: no such line under Risks & Open Questions.")
            continue
        if re.match(r"(a|b)\b", text) is None:
            problems.append(f"{name} reads `{text.split(',')[0]}`, not a or b.")
        citation = BACKFILL_CITATION.search(text)
        if citation is None:
            problems.append(f"{name} cites no `backfill.json` commit.")
        elif not commit_holds_the_backfill(citation.group(1)):
            problems.append(f"{name} cites {citation.group(1)}, which holds no {BACKFILL_PATH}.")
    return problems


def test_both_choices_are_recorded_from_a_backfill_commit_and_match_what_was_built():
    spec_text = SPEC_PATH.read_text(encoding="utf-8")

    assert choice_problems(spec_text) == []
    recorded = {name: text[0] for name, text in recorded_choices(spec_text).items()}
    assert recorded == BUILT_CHOICES


@pytest.mark.parametrize(
    ("edited_line", "expected"),
    [
        (
            f"- **{EDITED_FILES_CHOICE}:** open. (a) Replay added files only.",
            [
                f"{EDITED_FILES_CHOICE} reads `open. (a) Replay added files only.`, not a or b.",
                f"{EDITED_FILES_CHOICE} cites no `backfill.json` commit.",
            ],
        ),
        (
            f"- **{EDITED_FILES_CHOICE}:** b, because it seemed right.",
            [f"{EDITED_FILES_CHOICE} cites no `backfill.json` commit."],
        ),
        (
            f"- **{EDITED_FILES_CHOICE}:** b, from `backfill.json` at `{'0' * 40}`.",
            [f"{EDITED_FILES_CHOICE} cites {'0' * 40}, which holds no {BACKFILL_PATH}."],
        ),
    ],
    ids=["open", "no-citation", "not-a-backfill-commit"],
)
def test_an_open_or_uncited_choice_fails_naming_that_choice(edited_line, expected):
    spec_text = (
        "# Spec\n\n## Risks & Open Questions\n\n"
        f"{edited_line}\n"
        f"- **{MIXED_RESULT_CHOICE}:** a, from `backfill.json` at `33a6cb1`: per unit.\n\n"
        "## Build Plan\n"
    )

    assert choice_problems(spec_text) == expected


def test_a_tree_containing_the_backfill_is_not_a_commit_citation():
    tree = git(REPOSITORY, "rev-parse", "33a6cb1^{tree}")
    assert not commit_holds_the_backfill(tree)


def launch(unit: Unit) -> None:
    launched = run_impl_loop(ENTRY, unit.repo, str(unit.repo / GATE_CONFIG), "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr


def check(unit: Unit) -> tuple[subprocess.CompletedProcess, dict]:
    completed = run_impl_loop(ENTRY, unit.repo, "--check")
    return completed, json.loads(completed.stdout)


def problem_names(report: dict) -> list[str]:
    return [problem["name"] for problem in report["problems"]]


@pytest.fixture
def unit(tmp_path):
    return Unit(tmp_path)


def test_a_test_file_no_runner_covers_holds_the_unit_as_not_replayed_beside_a_red_file(unit):
    launch(unit)
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests {}\n")
    unit.write("door_test.go", "package door\n")
    unit.commit("writer: demo")

    completed, report = check(unit)

    assert completed.returncode == 1
    assert problem_names(report) == ["tests-not-replayed"]
    assert (
        "tests-not-replayed: Studio could not show that this unit's new tests fail without its change:\n"
        "  Assets/Tests/DoorTests.cs: no-runner: matches *Tests.cs; needs a C# runner, which Studio ships no preset for: add a [gate.replay.<name>] table that runs it and writes a junit report\n"
        "  door_test.go: no-runner: matches *_test.go; needs a Go runner, which Studio ships no preset for: add a [gate.replay.<name>] table that runs it and writes a junit report\n"
        "  Fix: fix the listed reasons and check again. If the fix changes the gate config or pinned tests, "
        "rebuild from the unit base with those fixes in place.\n"
        "  See studio/commands/forge.md (`motora prompt forge` prints it)"
    ) in completed.stderr
    assert record_file(unit.repo).exists()
    assert "tests-not-replayed" in json.loads(record_file(unit.repo).read_text())["problems"][0]


def test_a_red_unit_is_clean_and_lists_a_pinned_test_the_editor_changed(unit):
    launch(unit)
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.write("tests/test_old.py", DOUBLE_TEST)
    unit.commit("writer: demo")
    unit.write("tests/test_double.py", DOUBLE_TEST + "    assert app.double(3) == 6\n")
    unit.delete("tests/test_old.py")
    unit.commit("editor: demo")

    completed, report = check(unit)

    assert completed.returncode == 0, completed.stderr
    assert report["clean"] is True
    assert report["problems"] == []
    assert report["base_replay"]["verdict"] == "red"
    assert not record_file(unit.repo).exists()
    assert (
        "These test files changed after the unit's first writer commit. They do not hold the unit, "
        "but a person should read each change before the branch is pushed:\n"
        "  changed: tests/test_double.py\n"
        "  gone: tests/test_old.py"
    ) in completed.stderr


def test_a_red_unit_with_no_pinned_change_prints_no_pinned_list(unit):
    launch(unit)
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.commit("writer: demo")

    completed, _ = check(unit)

    assert completed.returncode == 0, completed.stderr
    assert "first writer commit" not in completed.stderr


def test_one_red_and_one_passing_new_case_is_clean_under_the_per_unit_choice(unit):
    launch(unit)
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", RED_AND_PASSING_TEST)
    unit.commit("writer: demo")

    completed, report = check(unit)

    assert completed.returncode == 0, completed.stderr
    assert report["base_replay"]["mixed"] is True
    entry = report["base_replay"]["files"][0]
    assert entry["red"] == ["tests.test_double::test_double"]
    assert entry["passed_on_base"] == ["tests.test_double::test_value"]


def test_a_red_new_case_in_an_edited_test_file_is_clean(unit):
    launch(unit)
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_old.py", (unit.repo / "tests/test_old.py").read_text() + "\n\n" + DOUBLE_TEST)
    unit.commit("writer: demo")

    completed, report = check(unit)

    assert completed.returncode == 0, completed.stderr
    assert report["base_replay"]["verdict"] == "red"
    edited = report["base_replay"]["edited"][0]
    assert edited["new_cases"] == ["tests.test_old::test_double"]
    assert edited["red"] == ["tests.test_old::test_double"]


def test_a_new_case_in_an_edited_test_file_passing_on_base_is_tests_pass_on_base(unit):
    launch(unit)
    unit.write("tests/test_old.py", (unit.repo / "tests/test_old.py").read_text() + "\n\n" + VALUE_TEST)
    unit.commit("writer: demo")

    completed, report = check(unit)

    assert completed.returncode == 1
    assert problem_names(report) == ["tests-pass-on-base"]
    assert "every new case in tests/test_old.py passed on" in report["problems"][0]["detail"]


def test_an_edit_that_adds_no_new_case_holds_nothing(unit):
    launch(unit)
    unit.write("tests/test_old.py", "def test_old():\n    assert 1 == 1\n")
    unit.commit("writer: demo")

    completed, report = check(unit)

    assert completed.returncode == 0, completed.stderr
    assert report["base_replay"]["edited"][0]["new_cases"] == []
    assert report["base_replay"]["verdict"] == "no-test-changes"


def spec_with(entry_lines: str, status: str = "approved", unit_id: str = "demo") -> str:
    return (
        f"---\nstatus: {status}\n---\n\n# Demo\n\n## Build Plan\n\n"
        f"### 1. `{unit_id}` — The demo unit\n\n{entry_lines}- [ ] It works.\n"
    )


def declare(unit: Unit, spec_text: str, path: str = "specs/demo.md") -> None:
    unit.write(path, spec_text)
    unit.commit("Plan the demo unit")


def test_a_declared_unit_whose_new_cases_all_pass_on_base_is_clean(unit):
    declare(unit, spec_with(DECLARATION))
    launch(unit)
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    completed, report = check(unit)

    assert completed.returncode == 0, completed.stderr
    assert report["base_replay"]["verdict"] == "pass-on-base"
    assert not record_file(unit.repo).exists()


def test_a_declared_unit_with_a_red_case_is_declared_no_behavior_tests_red(unit):
    declare(unit, spec_with(DECLARATION))
    launch(unit)
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", RED_AND_PASSING_TEST)
    unit.commit("writer: demo")

    completed, report = check(unit)

    assert completed.returncode == 1
    assert problem_names(report) == ["declared-no-behavior-tests-red"]
    assert (
        "declared-no-behavior-tests-red: the unit's spec entry declares no new behavior "
        "(moves code without changing what it does), yet tests.test_double::test_double fails on "
        f"{report['base_replay']['unit_base']}, the commit this unit started from."
    ) in completed.stderr
    assert (
        "  Fix: rebuild from the unit base. If the unit adds behavior, first remove the `No new behavior` line "
        "from its approved spec. Otherwise, make the test pass on base.\n"
        "  See studio/commands/forge.md (`motora prompt forge` prints it)"
    ) in completed.stderr
    assert record_file(unit.repo).exists()


def test_a_declared_unit_whose_new_cases_all_skip_is_tests_not_replayed(unit):
    declare(unit, spec_with(DECLARATION))
    launch(unit)
    unit.write("tests/test_skipped.py", SKIPPED_TEST)
    unit.commit("writer: demo")

    completed, report = check(unit)

    assert completed.returncode == 1
    assert problem_names(report) == ["tests-not-replayed", "test-markers-added"]
    assert "tests/test_skipped.py: all-skipped" in report["problems"][0]["detail"]


@pytest.mark.parametrize(
    "spec_text",
    [
        spec_with(""),
        spec_with("- **No new behavior:**   \n"),
        spec_with(DECLARATION + DECLARATION.replace("moves code", "renames code")),
        spec_with(DECLARATION, status="draft"),
    ],
    ids=["missing", "empty", "duplicated", "draft-spec"],
)
def test_a_declaration_that_grants_nothing_leaves_tests_pass_on_base(unit, spec_text):
    declare(unit, spec_text)
    launch(unit)
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    completed, report = check(unit)

    assert completed.returncode == 1
    assert problem_names(report) == ["tests-pass-on-base"]


def test_a_unit_planned_by_two_approved_specs_gets_no_declaration(unit):
    declare(unit, spec_with(DECLARATION), "specs/one.md")
    declare(unit, spec_with(DECLARATION), ".studio/specs/two.md")
    launch(unit)
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    _, report = check(unit)

    assert problem_names(report) == ["tests-pass-on-base"]


def test_a_declaration_written_after_the_unit_base_grants_nothing(unit):
    declare(unit, spec_with(""))
    launch(unit)
    unit.write("specs/demo.md", spec_with(DECLARATION))
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    completed, report = check(unit)

    assert completed.returncode == 1
    assert problem_names(report) == ["tests-pass-on-base"]


def test_a_declaration_for_another_unit_grants_nothing(unit):
    declare(unit, spec_with(DECLARATION, unit_id="demo_extra"))
    launch(unit)
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    _, report = check(unit)

    assert problem_names(report) == ["tests-pass-on-base"]


PINNED_CONFIG = (
    '[gate]\ntest_command = "true"\n\n'
    '[gate.suites.web]\ncommand = "true"\npaths = ["web/"]\n\n'
    '[packs.game.art]\nasset_command = "false"\nroutes = ["code-built"]\n'
)


@pytest.fixture
def pinned(tmp_path):
    engine = copy_engine(tmp_path / "engine")
    unit = Unit(tmp_path)
    unit.write("web/index.js", "index\n")
    unit.write(".studio/VERSION", "v1.0.0\n")
    unit.write(GATE_CONFIG, PINNED_CONFIG)
    unit.commit("pin studio")
    entry = engine / "impl_loop.py"
    launched = run_impl_loop(entry, unit.repo, "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr
    return unit, entry


def test_a_pinned_repository_with_no_replay_table_holds_a_new_test_file_as_no_runner(pinned):
    unit, entry = pinned
    unit.write("web/app.js", "app\n")
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    completed = run_impl_loop(entry, unit.repo, "--check")

    assert completed.returncode == 1
    report = json.loads(completed.stdout)
    assert sorted((run["suite"] or "", run["exit_code"]) for run in report["tests"]) == [("", 0), ("web", 0)]
    assert report["packs"]["command"].endswith(f'check-packs --config "{(unit.repo / GATE_CONFIG).resolve()}"')
    assert report["packs"]["exit_code"] != 0
    assert problem_names(report) == ["packs-failed", "tests-not-replayed"]
    assert (
        "tests/test_value.py: no-runner: matches test_*.py; needs a pytest runner, which Studio supports: "
        "add a [gate.replay.pytest] table whose files cover it"
    ) in report["problems"][1]["detail"]


def test_a_pinned_repository_runs_no_replay_when_a_git_check_fails(pinned):
    unit, entry = pinned
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("not a writer commit")

    completed = run_impl_loop(entry, unit.repo, "--check")

    assert completed.returncode == 1
    report = json.loads(completed.stdout)
    assert problem_names(report) == ["no-writer-commit"]
    assert report["tests"] == []
    assert report["base_replay"] == {"verdict": "not-run", "reason": "a git check failed, so no test ran"}
    assert len(git(unit.repo, "worktree", "list", "--porcelain").split("\n\n")) == 1
