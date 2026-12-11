import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import red_on_base
from impl_loop import STUDIO_ROOT

GATE_CONFIG_TEXT = (
    '[gate]\ntest_command = "true"\n\n'
    "[gate.replay.pytest]\n"
    'files = ["tests/test_*.py"]\n'
    f"argv = {json.dumps([sys.executable, '-m', 'pytest'])}\n"
)
DOOR_TEST = "import app\n\n\ndef test_door_opens():\n    assert app.open_door() is True\n"
VALUE_TEST = "import app\n\n\ndef test_value():\n    assert app.VALUE == 1\n"


def git(directory: Path, *arguments: str, environment: dict | None = None) -> str:
    completed = subprocess.run(
        ["git", *arguments], cwd=str(directory), check=True, capture_output=True, text=True,
        env={**os.environ, **(environment or {})},
    )
    return completed.stdout.strip()


class History:
    def __init__(self, root: Path):
        self.repo = root / "repo"
        self.scratch = root / "scratch"
        self.repo.mkdir()
        self.scratch.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "test@example.com")
        git(self.repo, "config", "user.name", "Test")
        self.write(".gitignore", "__pycache__/\n")
        self.write("conftest.py", "")
        self.write("app.py", "VALUE = 1\n")
        self.write("tests/test_old.py", "def test_old():\n    assert True\n")
        self.write(red_on_base.BACKFILL_GATE_CONFIG, GATE_CONFIG_TEXT)
        self.initial = self.commit("initial")

    def write(self, path: str, text: str) -> None:
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def commit(self, subject: str, body: str = "", date: str | None = None) -> str:
        git(self.repo, "add", "-A")
        arguments = ["commit", "-q", "--allow-empty", "-m", subject]
        if body:
            arguments += ["-m", body]
        environment = {"GIT_COMMITTER_DATE": date, "GIT_AUTHOR_DATE": date} if date else None
        git(self.repo, *arguments, environment=environment)
        return git(self.repo, "rev-parse", "HEAD")

    def build_red_unit(self) -> dict:
        self.write("app.py", "VALUE = 1\n\n\ndef open_door():\n    return True\n")
        self.write("tests/test_door.py", DOOR_TEST)
        writer = self.commit("writer: door")
        self.commit("editor: door")
        tip = self.commit("editor: door")
        return {"pin": writer, "tip": tip}

    def backfill(self, rev: str = "HEAD") -> dict:
        output = red_on_base.backfill(self.repo, rev, scratch_root=self.scratch)
        return json.loads(output.read_text())

    def units(self, rev: str = "HEAD") -> tuple[list[dict], list[dict]]:
        return red_on_base.find_units(red_on_base.read_history(self.repo, rev))


@pytest.fixture
def history(tmp_path):
    return History(tmp_path)


def unit_named(document: dict, unit_id: str) -> dict:
    matches = [unit for unit in document["units"] if unit["unit_id"] == unit_id]
    assert len(matches) == 1, document["units"]
    return matches[0]


def test_backfill_records_each_unit_to_the_fixed_endpoint_through_the_check_replay(history, monkeypatch):
    base = history.initial
    door = history.build_red_unit()
    endpoint = door["tip"]
    history.write("tests/test_later.py", "def test_later():\n    assert True\n")
    history.commit("writer: later")
    calls = []
    original_replay = red_on_base.replay

    def watched_replay(root, record, scratch_root=None, config=None):
        calls.append({"record": record, "config": config, "head": git(Path(root), "rev-parse", "HEAD")})
        return original_replay(root, record, scratch_root, config)

    monkeypatch.setattr(red_on_base, "replay", watched_replay)
    document = history.backfill(endpoint[:9])
    assert (history.repo / red_on_base.BACKFILL_PATH).is_file()
    assert document["rev"] == endpoint
    assert [unit["unit_id"] for unit in document["units"]] == ["door"]
    door_unit = unit_named(document, "door")
    assert (door_unit["unit_base"], door_unit["pin"], door_unit["tip"]) == (base, door["pin"], door["tip"])
    assert door_unit["outcome"]["verdict"] == red_on_base.RED
    assert door_unit["outcome"]["files"][0]["red"] == ["tests.test_door::test_door_opens"]
    assert [call["record"] for call in calls] == [{"unit_id": "door", "base_sha": endpoint}]
    assert calls[0]["head"] == endpoint
    assert calls[0]["config"]["runners"]["pytest"]["files"] == ["tests/test_*.py"]


def test_backfill_reads_the_replay_tables_at_the_endpoint_not_at_the_unit(history):
    history.write(red_on_base.BACKFILL_GATE_CONFIG, '[gate]\ntest_command = "true"\n')
    history.commit("drop the runners")
    door = history.build_red_unit()
    history.write(red_on_base.BACKFILL_GATE_CONFIG, GATE_CONFIG_TEXT)
    endpoint = history.commit("bring the runners back")
    history.write(red_on_base.BACKFILL_GATE_CONFIG, '[gate]\ntest_command = "true"\n')
    completed = subprocess.run(
        [sys.executable, str(STUDIO_ROOT / "red_on_base.py"), "backfill", "--rev", endpoint],
        cwd=history.repo, env={**os.environ, "TMPDIR": str(history.scratch)}, capture_output=True, text=True,
    )
    assert completed.returncode == 0, completed.stderr
    document = json.loads((history.repo / red_on_base.BACKFILL_PATH).read_text())
    assert document["rev"] == endpoint
    assert unit_named(document, "door")["tip"] == door["tip"]
    assert unit_named(document, "door")["outcome"]["verdict"] == red_on_base.RED


def test_a_chain_is_built_from_parent_links_not_log_order(history):
    writer = history.commit("writer: clock", date="2030-01-02T00:00:00")
    editor = history.commit("editor: clock", date="2020-01-01T00:00:00")
    history.commit("later work", date="2025-01-01T00:00:00")
    chains, ambiguous = history.units()
    assert ambiguous == []
    assert chains == [{"unit_id": "clock", "unit_base": history.initial, "pin": writer, "tip": editor}]


def test_outcomes_from_specs_reads_as_one_chain_from_its_writer_and_both_editors():
    repository = STUDIO_ROOT.parent
    chains, _ = red_on_base.find_units(red_on_base.read_history(repository, "4facdcf"))
    found = [chain for chain in chains if chain["unit_id"] == "outcomes_from_specs"]
    assert len(found) == 1
    full = {short: git(repository, "rev-parse", short) for short in ("3441d9b", "f3cc95a", "4facdcf")}
    assert found[0]["pin"] == full["3441d9b"]
    assert found[0]["tip"] == full["4facdcf"]
    assert found[0]["unit_base"] == git(repository, "rev-parse", "3441d9b^")
    assert git(repository, "rev-parse", "4facdcf^") == full["f3cc95a"]


def build_every_ambiguous_history(history: History) -> None:
    history.commit("Add a feature by hand", body="writer: squashy (built by hand, not through /forge)")
    history.commit("writer: weave")
    history.commit("an unrelated fix")
    history.commit("editor: weave")
    history.commit("writer: forked")
    git(history.repo, "checkout", "-q", "-b", "side", history.initial)
    history.commit("writer: forked")
    history.commit("side work")
    git(history.repo, "checkout", "-q", "main")
    git(history.repo, "merge", "-q", "--no-ff", "-m", "merge side", "side")
    fork_point = history.commit("writer: branched")
    history.commit("editor: branched")
    git(history.repo, "checkout", "-q", "-b", "branch-with-gap", fork_point)
    history.commit("an unrelated fix")
    history.commit("editor: branched")
    git(history.repo, "checkout", "-q", "main")
    git(history.repo, "merge", "-q", "--no-ff", "-m", "merge branch with gap", "branch-with-gap")
    history.commit("writer: bridged")
    git(history.repo, "checkout", "-q", "-b", "other", history.initial)
    history.commit("other work")
    git(history.repo, "checkout", "-q", "main")
    git(history.repo, "merge", "-q", "--no-ff", "-m", "merge other", "other")
    history.commit("editor: bridged")
    history.commit("writer: joined")
    git(history.repo, "checkout", "-q", "-b", "third", history.initial)
    history.commit("third work")
    git(history.repo, "checkout", "-q", "main")
    git(history.repo, "merge", "-q", "--no-ff", "-m", "editor: joined", "third")
    history.commit("editor: lonely")
    history.commit("writer(stuck): stuck_only")


EXPECTED_KINDS = {
    "squashy": red_on_base.SQUASHED,
    "weave": red_on_base.INTERLEAVED,
    "forked": red_on_base.SEVERAL_CHAINS,
    "branched": red_on_base.SEVERAL_CHAINS,
    "bridged": red_on_base.MERGE_IN_CHAIN,
    "joined": red_on_base.MERGE_IN_CHAIN,
    "lonely": red_on_base.NO_WRITER,
    "stuck_only": red_on_base.NO_WRITER,
}


def test_ambiguous_histories_are_never_replayed(history, monkeypatch):
    build_every_ambiguous_history(history)
    history.build_red_unit()
    replayed = []
    original_replay = red_on_base.replay

    def watched_replay(root, record, scratch_root=None, config=None):
        replayed.append(record["unit_id"])
        return original_replay(root, record, scratch_root, config)

    monkeypatch.setattr(red_on_base, "replay", watched_replay)
    document = history.backfill()
    assert replayed == ["door"]
    assert [unit["unit_id"] for unit in document["units"]] == ["door"]
    assert {entry["unit_id"]: entry["kind"] for entry in document["ambiguous"]} == EXPECTED_KINDS
    assert document["totals"]["ambiguous"] == {
        red_on_base.INTERLEAVED: 1, red_on_base.MERGE_IN_CHAIN: 2, red_on_base.NO_WRITER: 2,
        red_on_base.SEVERAL_CHAINS: 2, red_on_base.SQUASHED: 1,
    }


def test_a_unit_id_named_in_a_body_and_a_subject_is_not_squashed(history):
    history.commit("writer: both")
    history.commit("Merge the work", body="writer: both")
    chains, ambiguous = history.units()
    assert ambiguous == []
    assert [chain["unit_id"] for chain in chains] == ["both"]


def outcome(verdict: str = red_on_base.PASS_ON_BASE, passed: list | None = None, red: list | None = None,
            pinned: list | None = None, reason: str | None = None, edited: list | None = None) -> dict:
    return {
        "verdict": verdict,
        "files": [{
            "path": "tests/test_door.py", "kind": "added", "pattern": "tests/test_*.py",
            "matched_by": "gate.replay.pytest", "runner": "pytest",
            "red": red or [], "passed_on_base": passed or [], "reason": reason,
        }],
        "edited": edited or [],
        "mixed": bool(red) and bool(passed),
        "pinned_changed": pinned or [],
    }


def unit_record(unit_id: str, unit_outcome: dict, classifications: list | None = None) -> dict:
    alarms = [
        {**alarm, "classification": None, "note": ""} for alarm in red_on_base.alarms_for(unit_outcome)
    ]
    for alarm, classification in zip(alarms, classifications or []):
        alarm["classification"] = classification
    return {"unit_id": unit_id, "unit_base": "b" * 40, "pin": "p" * 40, "tip": "t" * 40,
            "outcome": unit_outcome, "alarms": alarms}


def document_of(units: list[dict], ambiguous: list | None = None) -> dict:
    ambiguous = ambiguous or []
    return {"rev": "e" * 40, "gate_config": red_on_base.BACKFILL_GATE_CONFIG, "units": units,
            "ambiguous": ambiguous, "totals": red_on_base.count_totals(units, ambiguous)}


def write_document(tmp_path: Path, document) -> Path:
    path = tmp_path / "backfill.json"
    path.write_text(json.dumps(document))
    return path


def classified_document() -> dict:
    return document_of([
        unit_record("vacuous", outcome(passed=["tests::test_a", "tests::test_b"]), ["vacuous-test", "characterization"]),
        unit_record("mixed", outcome(red_on_base.RED, passed=["tests::test_c"], red=["tests::test_d"]), ["tool-fault"]),
        unit_record("pinned", outcome(red_on_base.RED, red=["tests::test_e"],
                                      pinned=[{"path": "tests/test_door.py", "change": "changed"}]),
                    ["legitimate-test-fix"]),
        unit_record("held", outcome(red_on_base.NOT_ASSESSED, reason="no-runner: matches *Tests.cs; needs a C# runner")),
        unit_record("edits", outcome(red_on_base.RED, red=["tests::test_f"], edited=[
            {"path": "tests/test_old.py", "kind": "edited", "pattern": "tests/test_*.py",
             "matched_by": "gate.replay.pytest", "runner": "pytest", "new_cases": ["tests::test_g", "tests::test_h"],
             "reason": None},
        ])),
        unit_record("clean", outcome(red_on_base.RED, red=["tests::test_i"])),
    ], [{"unit_id": "squashy", "kind": red_on_base.SQUASHED, "commits": ["c" * 40]}])


def test_summary_prints_the_raw_counts_shares_populations_and_mixed_count(tmp_path):
    code, text = red_on_base.summarize(write_document(tmp_path, classified_document()))
    assert code == 0, text
    lines = text.splitlines()
    for expected in (
        "units replayed: 6",
        "histories not replayed: 1",
        "  squashed: 1",
        "eligible test files: 7",
        "assessed: 6",
        "not assessed: 1",
        "  no-runner: 1",
        "replay alerts: 3, of them false alerts: 1",
        "pin alerts: 1, of them false alerts: 1",
        "characterization, counted apart from false alerts: 1",
        "units that would hold, with choice (a) for both open rules: 4",
        "false-alert share: 2/4 alerts (50%)",
        "needless-hold share: 3/4 held units (75%)",
        "population, added test files: 6 units, 6 files",
        "population, new cases in edited test files: 1 units, 2 cases",
        "mixed units: 1",
    ):
        assert expected in lines, (expected, lines)


def test_summary_says_no_estimate_when_a_share_has_no_denominator(tmp_path):
    document = document_of([unit_record("clean", outcome(red_on_base.RED, red=["tests::test_i"]))])
    code, text = red_on_base.summarize(write_document(tmp_path, document))
    assert code == 0, text
    assert "false-alert share: no estimate (0 alerts)" in text.splitlines()
    assert "needless-hold share: no estimate (0 held units)" in text.splitlines()


@pytest.mark.parametrize("content", [None, "", "[]", json.dumps({"units": []})])
def test_summary_exits_1_on_an_empty_backfill(tmp_path, content):
    path = tmp_path / "backfill.json"
    if content is not None:
        path.write_text(content)
    code, text = red_on_base.summarize(path)
    assert code == 1
    assert "the backfill is empty" in text


@pytest.mark.parametrize("classification", [None, "", "looks-fine"])
def test_summary_exits_1_naming_an_unclassified_alarm(tmp_path, classification):
    document = classified_document()
    document["units"][0]["alarms"][1]["classification"] = classification
    code, text = red_on_base.summarize(write_document(tmp_path, document))
    assert code == 1
    assert "unclassified: vacuous replay alarm tests/test_door.py tests::test_b" in text


def test_summary_exits_1_when_the_recorded_totals_do_not_reconcile(tmp_path):
    document = classified_document()
    document["totals"]["replay_alarms"] += 1
    code, text = red_on_base.summarize(write_document(tmp_path, document))
    assert code == 1
    assert "unreconciled: the recorded totals" in text


def test_summary_exits_1_when_a_units_alarms_do_not_match_its_outcome(tmp_path):
    document = classified_document()
    document["units"][0]["alarms"].pop()
    code, text = red_on_base.summarize(write_document(tmp_path, document))
    assert code == 1
    assert "unreconciled: vacuous's alarms do not match its outcome" in text


def test_the_summary_command_exits_with_the_summary_code(tmp_path):
    path = write_document(tmp_path, document_of([]))
    completed = subprocess.run(
        [sys.executable, str(STUDIO_ROOT / "red_on_base.py"), "summary", str(path)], capture_output=True, text=True,
    )
    assert completed.returncode == 1
    assert "the backfill is empty" in completed.stderr


def test_the_tracked_backfill_is_classified_and_reconciled():
    completed = subprocess.run(
        [sys.executable, str(STUDIO_ROOT / "red_on_base.py"), "summary"], capture_output=True, text=True,
    )
    assert completed.returncode == 0, completed.stderr
    assert "false-alert share:" in completed.stdout


def classified_units() -> list[dict]:
    return [unit_record("vacuous", outcome(passed=["tests::test_a"]), ["vacuous-test"])]


def test_a_rerun_keeps_a_classification_while_base_pin_tip_and_outcome_match():
    rerun = [unit_record("vacuous", outcome(passed=["tests::test_a"]))]
    red_on_base.carry_classifications(classified_units(), rerun)
    assert rerun[0]["alarms"][0]["classification"] == "vacuous-test"


@pytest.mark.parametrize("change", ["unit_base", "pin", "tip", "outcome"])
def test_a_rerun_drops_a_classification_when_base_pin_tip_or_outcome_differs(change):
    rerun = [unit_record("vacuous", outcome(passed=["tests::test_a"]))]
    if change == "outcome":
        rerun[0]["outcome"]["files"][0]["red"] = ["tests::test_z"]
    else:
        rerun[0][change] = "f" * 40
    red_on_base.carry_classifications(classified_units(), rerun)
    assert rerun[0]["alarms"][0]["classification"] is None


def test_a_rerun_of_the_backfill_keeps_classifications_the_file_already_holds(history):
    history.write("tests/test_value.py", VALUE_TEST)
    history.commit("writer: value")
    history.build_red_unit()
    first = history.backfill()
    value_unit = unit_named(first, "value")
    assert [alarm["case"] for alarm in value_unit["alarms"]] == ["tests.test_value::test_value"]
    value_unit["alarms"][0].update(classification="vacuous-test", note="asserts an old constant")
    (history.repo / red_on_base.BACKFILL_PATH).write_text(json.dumps(first))
    second = history.backfill()
    assert unit_named(second, "value")["alarms"][0]["classification"] == "vacuous-test"
    assert unit_named(second, "value")["alarms"][0]["note"] == "asserts an old constant"
    code, text = red_on_base.summarize(history.repo / red_on_base.BACKFILL_PATH)
    assert code == 0, text
