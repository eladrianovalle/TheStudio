import hashlib
import json
from pathlib import Path

import pytest

import red_on_base
from impl_loop import STUDIO_ROOT
from pinned_engine_support import copy_engine
from test_new_tests_must_fail_on_base import DECLARATION, declare, problem_names, spec_with
from test_red_on_base import DOUBLE_CODE, GATE_CONFIG, PYTEST_ARGV, VALUE_TEST, Unit, git, record_file, run_impl_loop

ENTRY = STUDIO_ROOT / "impl_loop.py"
DOUBLE_LOADING_TEST = "from app import double\n\n\ndef test_double():\n    assert double(2) == 4\n"
TRIPLE_LOADING_TEST = "from app import triple\n\n\ndef test_triple():\n    assert triple(2) == 6\n"
TRIPLE_CODE = "\n\ndef triple(number):\n    return number * 3\n"
IDENTITY = ("file", "pinned_blob", "runner", "classname", "name")
FIX_AND_SEE = (
    "  Fix: the editor must vouch for each listed test or cut it. Rebuild from the unit base, so the editor is "
    "shown each one and either vouches for the text that was replayed or deletes the test. Or change the test so "
    "it loads on base and fails in its body there.\n"
    "  See studio/commands/forge.md (`motora prompt forge` prints it)"
)


class LoadOnlyUnit(Unit):
    def __init__(self, root: Path, entry: Path = ENTRY, *, pytest_argv: list[str] = PYTEST_ARGV):
        super().__init__(root, pytest_argv)
        self.entry = entry
        self.write(".gitignore", "__pycache__/\n.studio/output/\n")
        self.base_sha = self.commit("ignore run records")
        self.launch()

    def launch(self) -> None:
        launched = run_impl_loop(
            self.entry, self.repo, str(self.repo / GATE_CONFIG), "--branch", "impl/demo", "--unit", "demo",
        )
        assert launched.returncode == 0, launched.stderr

    def build(self, with_triple: bool = False) -> None:
        self.write("app.py", DOUBLE_CODE + (TRIPLE_CODE if with_triple else ""))
        self.write("tests/test_double.py", DOUBLE_LOADING_TEST)
        if with_triple:
            self.write("tests/test_triple.py", TRIPLE_LOADING_TEST)
        self.pin = self.commit("writer: demo")

    def case(self, name: str = "double") -> dict:
        path = f"tests/test_{name}.py"
        return {
            "file": path,
            "pinned_blob": git(self.repo, "rev-parse", f"{self.pin}:{path}"),
            "runner": "pytest",
            "classname": f"tests.test_{name}",
            "name": f"test_{name}",
        }

    def vouch(self, name: str = "double", **overrides) -> dict:
        return {
            **self.case(name),
            "verdict": "vouched",
            "behavior": f"{name}() multiplies its argument",
            "wrong_result_rejected": f"{name}(2) returning 2 fails the equality assert",
            **overrides,
        }

    def handoff_file(self) -> Path:
        return self.repo / ".studio" / "output" / "impl_loop" / "demo" / "impl--demo--editor.json"

    def write_handoff(self, vouches: list[dict]) -> bytes:
        handoff = {"unit_id": "demo", "stage": "editor", "load_failure_vouches": vouches}
        target = self.handoff_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(handoff, indent=2) + "\n")
        return target.read_bytes()

    def attest(self, vouches: list[dict], offered: list[dict] | None = None, **overrides) -> None:
        handoff_bytes = self.write_handoff(vouches)
        record = json.loads(record_file(self.repo).read_text())
        record["editor_attestation"] = {
            "attempt": "0d0a7a5e-1111-4222-8333-444455556666",
            "unit_id": "demo",
            "disposition": "unchanged",
            "delivered_sha": git(self.repo, "rev-parse", "HEAD"),
            "handoff_sha256": hashlib.sha256(handoff_bytes).hexdigest(),
            "offered": [self.case()] if offered is None else offered,
            **overrides,
        }
        record_file(self.repo).write_text(json.dumps(record, indent=2))

    def check(self):
        completed = run_impl_loop(self.entry, self.repo, "--check")
        return completed, json.loads(completed.stdout)

    def preview(self):
        lock = record_file(self.repo).with_name("studio-forge.lock")
        lock.write_text("")
        try:
            return run_impl_loop(self.entry, self.repo, "--replay", "--work-dir", str(self.repo))
        finally:
            lock.unlink()


@pytest.fixture
def unit(tmp_path):
    return LoadOnlyUnit(tmp_path)


def identities(entries: list[dict]) -> list[dict]:
    return [{name: entry[name] for name in IDENTITY} for entry in entries]


def held_line(case: dict, reason: str) -> str:
    return f"  {case['file']}: {case['classname']}::{case['name']} ({reason})"


def assert_held(unit: LoadOnlyUnit, reason: str, held: str = "double") -> dict:
    completed, report = unit.check()
    assert completed.returncode == 1
    assert problem_names(report) == ["load-failure-not-vouched"]
    assert (
        f"load-failure-not-vouched: these new tests could not load on {unit.base_sha[:7]}, the commit this unit "
        f"started from, and no accepted editor vouch covers them:\n{held_line(unit.case(held), reason)}\n"
        + FIX_AND_SEE
    ) in completed.stderr
    assert record_file(unit.repo).exists()
    return report


def test_a_load_only_case_with_one_accepted_vouch_is_clean_and_the_check_echoes_the_vouch(unit):
    unit.build()
    unit.attest([unit.vouch()])

    completed, report = unit.check()

    assert completed.returncode == 0, completed.stderr
    assert report["clean"] is True
    assert report["problems"] == []
    assert report["base_replay"]["verdict"] == "red"
    assert report["base_replay"]["vouches"] == [{
        **unit.case(),
        "accepted": True,
        "behavior": "double() multiplies its argument",
        "wrong_result_rejected": "double(2) returning 2 fails the equality assert",
    }]
    assert report["base_replay"]["unmatched_vouches"] == []
    assert not record_file(unit.repo).exists()


def test_a_vouch_also_clears_when_the_editor_committed_an_edit_the_attestation_names(unit):
    unit.build()
    unit.write("notes.txt", "trimmed\n")
    unit.commit("editor: demo")
    unit.attest([unit.vouch()], disposition="committed")

    completed, _ = unit.check()

    assert completed.returncode == 0, completed.stderr


def test_a_load_only_case_the_handoff_holds_no_vouch_for_is_held_naming_the_case(unit):
    unit.build()
    unit.attest([])

    completed, report = unit.check()

    assert completed.returncode == 1
    assert problem_names(report) == ["load-failure-not-vouched"]
    assert (
        f"load-failure-not-vouched: these new tests could not load on {unit.base_sha[:7]}, the commit this unit "
        "started from, and no accepted editor vouch covers them:\n"
        "  tests/test_double.py: tests.test_double::test_double (the editor's handoff holds no vouch for it)\n"
        "  Fix: the editor must vouch for each listed test or cut it. Rebuild from the unit base, so the editor "
        "is shown each one and either vouches for the text that was replayed or deletes the test. Or change the "
        "test so it loads on base and fails in its body there.\n"
        "  See studio/commands/forge.md (`motora prompt forge` prints it)"
    ) in completed.stderr
    assert record_file(unit.repo).exists()
    assert report["base_replay"]["vouches"] == [{
        **unit.case(), "accepted": False, "behavior": "", "wrong_result_rejected": "",
        "reason": "the editor's handoff holds no vouch for it",
    }]


def test_a_not_vouched_verdict_is_held_and_its_texts_are_echoed(unit):
    unit.build()
    unit.attest([unit.vouch(verdict="not_vouched", wrong_result_rejected="none: the assert is a tautology")])

    report = assert_held(unit, "the editor did not vouch for it")

    assert report["base_replay"]["vouches"][0]["wrong_result_rejected"] == "none: the assert is a tautology"


@pytest.mark.parametrize(
    ("field", "value"),
    [("behavior", ""), ("behavior", "  \n"), ("wrong_result_rejected", ""), ("wrong_result_rejected", None)],
    ids=["empty-behavior", "blank-behavior", "empty-wrong-result", "missing-wrong-result"],
)
def test_a_vouch_with_an_empty_text_is_held(unit, field, value):
    unit.build()
    vouch = unit.vouch()
    if value is None:
        del vouch[field]
    else:
        vouch[field] = value
    unit.attest([vouch])

    assert_held(unit, f"the vouch leaves `{field}` empty")


def test_two_entries_for_one_case_clear_nothing(unit):
    unit.build()
    unit.attest([unit.vouch(), unit.vouch(behavior="said twice")])

    assert_held(unit, "the editor's handoff holds 2 entries for it")


def test_a_handoff_whose_bytes_differ_from_the_recorded_digest_is_held_until_the_bytes_are_back(unit):
    unit.build()
    unit.attest([unit.vouch()])
    recorded = unit.handoff_file().read_bytes()
    unit.handoff_file().write_bytes(recorded + b"\n")

    assert_held(unit, "the editor's handoff file is not the one the host recorded")
    assert "editor_attestation" in json.loads(record_file(unit.repo).read_text())

    unit.handoff_file().write_bytes(recorded)
    completed, _ = unit.check()
    assert completed.returncode == 0, completed.stderr


def test_a_missing_handoff_file_is_held(unit):
    unit.build()
    unit.attest([unit.vouch()])
    unit.handoff_file().unlink()

    assert_held(unit, "the editor's handoff file cannot be read")


def test_a_head_that_moved_after_the_attestation_is_held(unit):
    unit.build()
    unit.attest([unit.vouch()])
    unit.write("notes.txt", "a later edit\n")
    unit.commit("editor: demo")

    assert_held(unit, "HEAD moved after the host recorded the editor's handoff")


def test_a_vouch_naming_another_pinned_blob_is_held_and_echoed_as_unmatched(unit):
    unit.build()
    repaired = unit.vouch(pinned_blob=git(unit.repo, "hash-object", "app.py"))
    unit.attest([repaired])

    report = assert_held(unit, "the editor's handoff holds no vouch for it")

    assert report["base_replay"]["unmatched_vouches"] == [repaired]


def test_a_relaunch_leaves_the_earlier_attempts_vouch_behind(unit):
    unit.build()
    unit.attest([unit.vouch()])
    record = json.loads(record_file(unit.repo).read_text())
    record_file(unit.repo).write_text(json.dumps({**record, "checked_at": "2026-12-01T00:00:00+00:00"}))
    unit.launch()
    unit.commit("writer: demo")

    assert "editor_attestation" not in json.loads(record_file(unit.repo).read_text())
    assert_held(unit, "this launch's loop record holds no editor attestation")


def test_a_reverted_editor_pass_is_held(unit):
    unit.build()
    unit.attest([unit.vouch()], disposition="reverted")

    assert_held(unit, "the editor's pass ended `reverted`, so its handoff does not describe the delivered tree")


def test_a_native_launch_with_a_handoff_file_but_no_attestation_is_held(unit):
    unit.build()
    unit.write_handoff([unit.vouch()])

    assert_held(unit, "this launch's loop record holds no editor attestation")


def test_an_attestation_for_another_unit_is_held(unit):
    unit.build()
    unit.attest([unit.vouch()], unit_id="demo_extra")

    assert_held(unit, "the editor attestation names another unit")


def test_a_case_the_preview_never_offered_is_held_while_the_offered_one_clears(unit):
    unit.build(with_triple=True)
    extra = unit.vouch("triple")
    unit.attest([unit.vouch(), extra], offered=[unit.case()])

    report = assert_held(unit, "the editor was not shown this test", held="triple")

    by_name = {entry["name"]: entry for entry in report["base_replay"]["vouches"]}
    assert by_name["test_double"]["accepted"] is True
    assert by_name["test_triple"]["accepted"] is False
    assert report["base_replay"]["unmatched_vouches"] == [extra]


def test_a_declared_unit_with_a_red_on_load_case_is_declared_tests_red_and_asked_for_no_vouch(tmp_path):
    unit = LoadOnlyUnit(tmp_path)
    record_file(unit.repo).unlink()
    declare(unit, spec_with(DECLARATION))
    unit.launch()
    unit.build()

    previewed = unit.preview()
    completed, report = unit.check()

    assert json.loads(previewed.stdout)["candidates"] == []
    assert completed.returncode == 1
    assert problem_names(report) == ["declared-no-behavior-tests-red"]
    assert "tests.test_double::test_double fails on" in report["problems"][0]["detail"]
    assert report["base_replay"]["vouches"] == []


def test_a_unit_whose_cases_all_pass_on_base_is_tests_pass_on_base_with_no_vouch_problem(unit):
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")

    completed, report = unit.check()

    assert completed.returncode == 1
    assert problem_names(report) == ["tests-pass-on-base"]
    assert report["base_replay"]["vouches"] == []


def test_a_vouched_red_on_load_file_beside_a_refused_file_stays_not_assessed(unit):
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests {}\n")
    unit.build()
    unit.attest([unit.vouch()])

    completed, report = unit.check()

    assert completed.returncode == 1
    assert report["base_replay"]["verdict"] == "not-assessed"
    assert problem_names(report) == ["tests-not-replayed"]
    assert "Assets/Tests/DoorTests.cs: no-runner" in report["problems"][0]["detail"]


def test_a_red_on_load_case_beside_a_passing_case_is_mixed_and_each_is_counted_once_in_the_backfill_totals(unit):
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.build()
    unit.attest([unit.vouch()])

    completed, report = unit.check()

    assert completed.returncode == 0, completed.stderr
    replayed = report["base_replay"]
    assert replayed["mixed"] is True
    chain = {"unit_id": "demo", "unit_base": unit.base_sha, "pin": unit.pin, "tip": unit.pin}
    alarms = [{**alarm, "classification": "characterization", "note": ""} for alarm in red_on_base.alarms_for(replayed)]
    units = [{**chain, "outcome": replayed, "alarms": alarms}]
    totals = red_on_base.count_totals(units, [])
    assert totals["red_on_load_cases"] == 1
    assert totals["replay_alarms"] == 1
    assert totals["mixed_units"] == 1
    assert totals["units_that_would_hold"] == 0
    assert len(list(red_on_base.assessed_cases(replayed))) == 2
    assert "cases that only failed to load on base: 1" in red_on_base.summary_lines(
        {"rev": unit.pin, "units": units, "totals": totals},
    )


def tree_and_record(unit: LoadOnlyUnit) -> tuple:
    return unit.state(), record_file(unit.repo).read_bytes()


@pytest.fixture(params=["source", "installed"])
def placed_unit(request, tmp_path):
    if request.param == "source":
        return LoadOnlyUnit(tmp_path)
    installed = copy_engine(tmp_path / "engine")
    return LoadOnlyUnit(tmp_path, installed / "impl_loop.py")


def test_the_previews_candidates_equal_the_checks_load_only_cases_and_the_preview_writes_nothing(placed_unit):
    unit = placed_unit
    unit.build(with_triple=True)
    before = tree_and_record(unit)

    previewed = unit.preview()

    assert previewed.returncode == 0, previewed.stderr
    assert tree_and_record(unit) == before
    printed = json.loads(previewed.stdout)
    assert printed["unit_id"] == "demo"
    candidates = printed["candidates"]
    assert [candidate["pinned_text"] for candidate in candidates] == [DOUBLE_LOADING_TEST, TRIPLE_LOADING_TEST]
    assert [candidate["phase"] for candidate in candidates] == ["collection", "collection"]
    assert all("cannot import name" in candidate["diagnostic"] for candidate in candidates)
    assert identities(candidates) == [unit.case("double"), unit.case("triple")]

    _, report = unit.check()

    assert identities(report["base_replay"]["vouches"]) == identities(candidates)


def test_the_preview_refuses_without_the_lock_and_leaves_the_record_and_tree_as_they_were(placed_unit):
    unit = placed_unit
    unit.build()
    before = tree_and_record(unit)

    refused = run_impl_loop(unit.entry, unit.repo, "--replay", "--work-dir", str(unit.repo))

    assert refused.returncode == 2
    assert refused.stdout == ""
    lock = record_file(unit.repo).with_name("studio-forge.lock")
    assert refused.stderr.strip() == (
        f"Could not replay: no /motora:forge run holds {lock}, and --replay runs only inside a run's lock. "
        "No test was run."
    )
    assert tree_and_record(unit) == before


def test_the_preview_applies_the_checks_git_precondition(unit):
    unit.write("tests/test_double.py", DOUBLE_LOADING_TEST)
    unit.commit("not a writer commit")

    previewed = unit.preview()

    assert previewed.returncode == 2
    assert previewed.stdout == ""
    assert previewed.stderr.startswith("Could not replay: no-writer-commit: ")


def test_the_preview_without_a_loop_record_has_nothing_to_replay(unit):
    unit.build()
    record_file(unit.repo).unlink()

    previewed = unit.preview()

    assert previewed.returncode == 2
    assert previewed.stderr.startswith("Nothing to replay: there is no /motora:forge loop record at ")


@pytest.mark.parametrize("flag", ["--check", "--replay"])
def test_the_check_and_the_preview_take_only_a_work_dir(unit, flag):
    refused = run_impl_loop(unit.entry, unit.repo, flag, "--unit", "demo")

    assert refused.returncode == 2
    assert f"{flag} takes only --work-dir." in refused.stderr


def test_the_plan_carries_the_preview_command_beside_the_check_command(tmp_path):
    import impl_loop

    assert impl_loop.replay_command(tmp_path) == impl_loop.check_command(tmp_path).replace("--check", "--replay")
