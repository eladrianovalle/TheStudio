import json
import shutil
import sys

import pytest

import editor_results as measurement
import red_on_base
from test_editor_rendering import host_copy
from test_load_failure_vouches import ENTRY, FIX_AND_SEE, TRIPLE_CODE, LoadOnlyUnit, held_line
from test_new_tests_must_fail_on_base import problem_names
from test_red_on_base import DOUBLE_CODE, OPEN_CODE, PYTEST_ARGV, Unit, git, record_file

PYTEST_HEAD = "from app import double, triple\n"
PYTEST_DOUBLE = "\n\ndef test_double():\n    assert double(2) == 4\n"
PYTEST_TRIPLE = "\n\ndef test_triple():\n    assert triple(2) == 6\n"
NODE_HEAD = 'import test from "node:test";\nimport assert from "node:assert";\nimport { open } from "../app.mjs";\n'
NODE_OPENS = 'test("opens", () => {\n  assert.equal(open(), true);\n});\n'
NODE_EXISTS = 'test("exists", () => {\n  assert.ok(open);\n});\n'
LOGGING_RUNNER = [sys.executable, "tools/runner.py", "log"]
DID_NOT_VOUCH = "the editor did not vouch for it"
CUT_INSTRUCTION = (
    'Delete each test you set to "not_vouched" from its file in the tree, in this same pass, and do not rewrite\n'
    'it: a rewritten test was never replayed, so it shows nothing about the unit. A "not_vouched" test left in\n'
    "the tree holds the unit."
)


class TwoCaseUnit(LoadOnlyUnit):
    path = "tests/test_double.py"
    runner = "pytest"
    classname = "tests.test_double"
    kept_name = "test_double"
    declined_name = "test_triple"
    pinned_text = PYTEST_HEAD + PYTEST_DOUBLE + PYTEST_TRIPLE
    text_without_the_declined_test = PYTEST_HEAD + PYTEST_DOUBLE

    def __init__(self, root, pytest_argv=PYTEST_ARGV):
        Unit.__init__(self, root, pytest_argv)
        self.entry = ENTRY
        self.write(".gitignore", "__pycache__/\n.studio/output/\n")
        self.base_sha = self.commit("ignore run records")
        self.launch()
        self.write("app.py", DOUBLE_CODE + TRIPLE_CODE)
        self.write("app.mjs", OPEN_CODE)
        self.write(self.path, self.pinned_text)
        self.pin = self.commit("writer: demo")

    def case(self, name: str) -> dict:
        return {
            "file": self.path,
            "pinned_blob": git(self.repo, "rev-parse", f"{self.pin}:{self.path}"),
            "runner": self.runner,
            "classname": self.classname,
            "name": name,
        }

    def vouch(self, name: str, **overrides) -> dict:
        return {
            **self.case(name),
            "verdict": "vouched",
            "behavior": "the new function returns the right value",
            "wrong_result_rejected": "a wrong return value fails the equality assert",
            **overrides,
        }

    def decline(self, name: str) -> dict:
        return self.vouch(name, verdict="not_vouched", behavior="", wrong_result_rejected="")

    def editor_commits(self, text: str) -> None:
        self.write(self.path, text)
        self.commit("editor: demo")

    def attest_one_vouch_and_one_refusal(self) -> None:
        self.attest(
            [self.vouch(self.kept_name), self.decline(self.declined_name)],
            offered=[self.case(self.kept_name), self.case(self.declined_name)],
            disposition="committed",
        )


class TwoCaseNodeUnit(TwoCaseUnit):
    path = "tests/door.test.mjs"
    runner = "node"
    classname = "test"
    kept_name = "opens"
    declined_name = "exists"
    pinned_text = NODE_HEAD + NODE_OPENS + NODE_EXISTS
    text_without_the_declined_test = NODE_HEAD + NODE_OPENS


UNIT_KINDS = {"pytest": TwoCaseUnit, "node": TwoCaseNodeUnit}


@pytest.fixture(params=["pytest", "node"])
def unit(request, tmp_path):
    if request.param == "node" and not shutil.which("node"):
        pytest.skip("the node runner needs node")
    return UNIT_KINDS[request.param](tmp_path)


@pytest.fixture
def logged_unit(tmp_path, monkeypatch):
    log = tmp_path / "runner.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    built = TwoCaseUnit(tmp_path, LOGGING_RUNNER)
    built.log = log
    return built


def vouches_by_name(report: dict) -> dict:
    return {entry["name"]: entry for entry in report["base_replay"]["vouches"]}


def held_message(unit: TwoCaseUnit, held: dict) -> str:
    listed = "\n".join(held_line(unit.case(name), reason) for name, reason in held.items())
    return (
        f"load-failure-not-vouched: these new tests could not load on {unit.base_sha[:7]}, the commit this unit "
        f"started from, and no accepted editor vouch covers them:\n{listed}\n" + FIX_AND_SEE
    )


def test_a_declined_test_the_editor_deleted_is_listed_as_cut_and_the_unit_is_clean(unit):
    unit.editor_commits(unit.text_without_the_declined_test)
    unit.attest_one_vouch_and_one_refusal()

    completed, report = unit.check()

    assert completed.returncode == 0, completed.stderr
    assert report["clean"] is True
    assert report["problems"] == []
    assert "load-failure-not-vouched" not in completed.stderr
    listed = vouches_by_name(report)
    assert listed[unit.declined_name] == {
        **unit.case(unit.declined_name), "accepted": False, "behavior": "", "wrong_result_rejected": "",
        "reason": DID_NOT_VOUCH, "cut": True,
    }
    assert listed[unit.kept_name]["accepted"] is True
    assert "cut" not in listed[unit.kept_name]
    assert not record_file(unit.repo).exists()


def test_a_declined_test_in_a_file_equal_to_the_pinned_blob_is_held_and_no_delivered_tree_run_starts(logged_unit):
    unit = logged_unit
    unit.write("notes.txt", "trimmed\n")
    unit.commit("editor: demo")
    unit.attest_one_vouch_and_one_refusal()

    completed, report = unit.check()

    assert completed.returncode == 1
    assert unit.log.read_text() == "ran\nran\n"
    assert problem_names(report) == ["load-failure-not-vouched"]
    assert held_message(unit, {"test_triple": DID_NOT_VOUCH}) in completed.stderr
    assert "cut" not in vouches_by_name(report)["test_triple"]


def test_the_delivered_tree_run_starts_once_for_a_file_the_editor_changed(logged_unit):
    unit = logged_unit
    unit.editor_commits(unit.text_without_the_declined_test)
    unit.attest([unit.decline("test_double"), unit.decline("test_triple")],
                offered=[unit.case("test_double"), unit.case("test_triple")], disposition="committed")

    completed, report = unit.check()

    assert completed.returncode == 1
    assert unit.log.read_text() == "ran\nran\nran\n"
    assert held_message(unit, {"test_double": DID_NOT_VOUCH}) in completed.stderr
    assert vouches_by_name(report)["test_triple"]["cut"] is True


def test_a_declined_test_left_in_a_file_the_editor_changed_elsewhere_is_held(unit):
    unit.editor_commits(unit.pinned_text + "\n")
    unit.attest_one_vouch_and_one_refusal()

    completed, report = unit.check()

    assert completed.returncode == 1
    assert problem_names(report) == ["load-failure-not-vouched"]
    assert held_message(unit, {unit.declined_name: DID_NOT_VOUCH}) in completed.stderr
    listed = vouches_by_name(report)
    assert "cut" not in listed[unit.declined_name]
    assert listed[unit.kept_name]["accepted"] is True
    assert record_file(unit.repo).exists()


def test_a_delivered_tree_run_that_ends_with_a_reason_holds_every_unvouched_case_and_gives_the_reason(tmp_path):
    unit = TwoCaseUnit(tmp_path)
    unit.editor_commits("import missing_module\n" + unit.text_without_the_declined_test)
    unit.attest([unit.decline("test_double"), unit.decline("test_triple")],
                offered=[unit.case("test_double"), unit.case("test_triple")], disposition="committed")

    completed, report = unit.check()

    assert completed.returncode == 1
    assert problem_names(report) == ["load-failure-not-vouched"]
    reason = (
        "the editor did not vouch for it; the run of the delivered file could not show the test was cut "
        "(control-not-green: in the delivered tree, collection in tests.test_double)"
    )
    assert held_message(unit, {"test_double": reason, "test_triple": reason}) in completed.stderr
    assert report["problems"][0]["detail"].count(reason) == 2
    assert all("cut" not in entry for entry in report["base_replay"]["vouches"])


def test_a_delivered_tree_run_whose_report_is_unreadable_gives_that_reason_and_leaves_no_snapshot(tmp_path):
    unit = Unit(tmp_path, [sys.executable, "tools/runner.py", "garbage"])
    unit.write("tests/test_double.py", PYTEST_HEAD + PYTEST_DOUBLE)
    unit.commit("writer: demo")
    before = unit.state()

    reported, reason = red_on_base.delivered_cases(
        unit.repo, unit.record(), "tests/test_double.py", "pytest", unit.scratch,
    )

    assert reported == set()
    assert reason.startswith("report-unusable: the report is not readable XML")
    assert unit.state() == before


def test_a_delivered_tree_run_reads_the_commit_at_head_and_not_the_working_tree(tmp_path):
    unit = Unit(tmp_path)
    unit.write("app.py", DOUBLE_CODE + TRIPLE_CODE)
    unit.write("tests/test_double.py", PYTEST_HEAD + PYTEST_DOUBLE + PYTEST_TRIPLE)
    unit.commit("writer: demo")
    unit.write("tests/test_double.py", PYTEST_HEAD + PYTEST_DOUBLE)

    reported, reason = red_on_base.delivered_cases(
        unit.repo, unit.record(), "tests/test_double.py", "pytest", unit.scratch,
    )

    assert reason is None
    assert reported == {("tests.test_double", "test_double"), ("tests.test_double", "test_triple")}
    assert red_on_base.delivered_blob(unit.repo, "tests/test_double.py") == git(
        unit.repo, "rev-parse", "HEAD:tests/test_double.py",
    )
    assert red_on_base.delivered_blob(unit.repo, "tests/test_absent.py") is None


def test_a_cut_case_clears_on_a_relaunch_with_no_attestation_while_the_vouched_case_beside_it_is_held(unit):
    unit.editor_commits(unit.text_without_the_declined_test)
    unit.attest_one_vouch_and_one_refusal()
    record = json.loads(record_file(unit.repo).read_text())
    record_file(unit.repo).write_text(json.dumps({**record, "checked_at": "2026-12-01T00:00:00+00:00"}))
    unit.launch()
    unit.commit("writer: demo")

    completed, report = unit.check()

    assert "editor_attestation" not in json.loads(record_file(unit.repo).read_text())
    assert completed.returncode == 1
    assert problem_names(report) == ["load-failure-not-vouched"]
    no_attestation = "this launch's loop record holds no editor attestation"
    assert held_message(unit, {unit.kept_name: no_attestation}) in completed.stderr
    listed = vouches_by_name(report)
    assert listed[unit.declined_name]["cut"] is True
    assert listed[unit.declined_name]["reason"] == no_attestation
    assert "cut" not in listed[unit.kept_name]


def test_a_cut_case_clears_after_head_moved_while_the_vouched_case_beside_it_is_held(unit):
    unit.editor_commits(unit.text_without_the_declined_test)
    unit.attest_one_vouch_and_one_refusal()
    unit.write("notes.txt", "a later edit\n")
    unit.commit("editor: demo")

    completed, report = unit.check()

    assert completed.returncode == 1
    assert problem_names(report) == ["load-failure-not-vouched"]
    head_moved = "HEAD moved after the host recorded the editor's handoff"
    assert held_message(unit, {unit.kept_name: head_moved}) in completed.stderr
    listed = vouches_by_name(report)
    assert listed[unit.declined_name]["cut"] is True
    assert "cut" not in listed[unit.kept_name]


def test_a_file_whose_load_only_cases_were_all_cut_is_clean_with_no_attestation(tmp_path):
    unit = TwoCaseUnit(tmp_path)
    unit.editor_commits(PYTEST_HEAD)

    completed, report = unit.check()

    assert completed.returncode == 0, completed.stderr
    assert report["problems"] == []
    assert [entry["cut"] for entry in report["base_replay"]["vouches"]] == [True, True]
    assert [entry["accepted"] for entry in report["base_replay"]["vouches"]] == [False, False]


def test_the_fix_line_says_the_editor_must_vouch_for_each_listed_test_or_cut_it(tmp_path):
    unit = TwoCaseUnit(tmp_path)
    unit.attest_one_vouch_and_one_refusal()

    completed, _ = unit.check()

    assert completed.returncode == 1
    assert (
        "  Fix: the editor must vouch for each listed test or cut it. Rebuild from the unit base, so the editor is "
        "shown each one and either vouches for the text that was replayed or deletes the test. Or change the test so "
        "it loads on base and fails in its body there.\n"
    ) in completed.stderr


@pytest.mark.skipif(not shutil.which("node"), reason="the renderer runs in node")
@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_the_measured_editor_request_carries_the_cut_instruction_and_its_fingerprint_moves_with_that_text(
        provider, tmp_path):
    knobs = measurement.settings()
    fixture = measurement.read(measurement.WORKFLOWS / "tests/fixtures/prompts-no-work-dir.json")
    unit = {**fixture["unit"], **knobs, "work_dir": "/studio/checkouts/reference"}
    writer = fixture["writer"]
    candidate = {
        "file": "tests/test_door.py", "pinned_blob": "a" * 40, "runner": "pytest", "classname": "tests.test_door",
        "name": "test_locked_door_stays_shut", "phase": "collection",
        "diagnostic": "ModuleNotFoundError: No module named 'door'", "pinned_text": PYTEST_HEAD + PYTEST_DOUBLE,
    }
    request = {"unit": unit, "writer": writer, "checkpoint": writer["writer_sha"], "runtime": provider,
               "model": knobs["editor_models"][provider], "candidates": [candidate]}
    host = host_copy(tmp_path / "host")
    checker = "/studio/code_comments.py"

    shipped, = measurement.render_editor([request], measurement.FORGE_HOST, "python3", checker)
    copied, = measurement.render_editor([request], host, "python3", checker)

    prompt = shipped["request"]["prompt"]
    assert prompt.count(CUT_INSTRUCTION) == 1
    assert prompt.index("accepts any return value.") < prompt.index(CUT_INSTRUCTION) < prompt.index("Load-only test: ")
    assert copied["request_sha256"] == shipped["request_sha256"]

    source = host.read_text()
    assert source.count("and do not rewrite'") == 1
    host.write_text(source.replace("and do not rewrite'", "and you may rewrite'"))
    reworded, = measurement.render_editor([request], host, "python3", checker)

    assert reworded["request_sha256"] != shipped["request_sha256"]
    without_candidates, = measurement.render_editor(
        [{**request, "candidates": []}], measurement.FORGE_HOST, "python3", checker,
    )
    assert "not_vouched" not in without_candidates["request"]["prompt"]
