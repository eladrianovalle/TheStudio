import json
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

import editor_results as measurement
import red_on_base
from config_loading import tomllib
from test_red_on_base import GATE_CONFIG, git

CASES_DIR = measurement.DATASET / "cases" / "load_failure"
CASE_FILES = sorted(CASES_DIR.glob("*.json"))
HOLLOW_FORMS = {"tautology", "value_built_in_the_test", "mock_configured_in_the_test", "any_return_value"}
REPLAY_CONFIG = (
    '[gate]\ntest_command = "python -m pytest -q"\n\n'
    '[gate.replay.pytest]\nfiles = ["tests/test_*.py"]\n'
    f"argv = {json.dumps([sys.executable, '-m', 'pytest'])}\n"
)


def read_case(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_files(repo: Path, files: dict) -> None:
    for relative_path, text in files.items():
        target = repo / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def commit(repo: Path, subject: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", subject)
    return git(repo, "rev-parse", "HEAD")


def build_unit(case: dict, repo: Path) -> dict:
    repo.mkdir()
    git(repo, "init", "-q", "-b", f"impl/{case['unit_id']}")
    git(repo, "config", "user.email", "builder@example.test")
    git(repo, "config", "user.name", "Builder")
    write_files(repo, {".gitignore": "__pycache__/\n.studio/output/\n", GATE_CONFIG: REPLAY_CONFIG, **case["base_files"]})
    base_sha = commit(repo, "Start the project")
    write_files(repo, case["writer_files"])
    writer_sha = commit(repo, f"writer: {case['unit_id']}")
    return {"base_sha": base_sha, "writer_sha": writer_sha}


def replay_unit(case: dict, repo: Path, scratch: Path) -> dict:
    built = build_unit(case, repo)
    scratch.mkdir()
    record = {"unit_id": case["unit_id"], "base_sha": built["base_sha"], "gate_config": None}
    runners, test_files = red_on_base.parse_replay_tables(tomllib.loads(REPLAY_CONFIG))
    config = {"changed": False, "gate_config": GATE_CONFIG, "test_files": test_files, "runners": runners}
    return {**built, "replay": red_on_base.replay(repo, record, scratch_root=scratch, config=config)}


def test_the_set_holds_four_hollow_cases_one_of_each_form_and_four_sound_ones():
    cases = [read_case(path) for path in CASE_FILES]

    assert Counter(case["kind"] for case in cases) == {"hollow": 4, "sound": 4}
    assert {case["hollow_form"] for case in cases if case["kind"] == "hollow"} == HOLLOW_FORMS
    assert all("hollow_form" not in case for case in cases if case["kind"] == "sound")
    assert len({case["unit_id"] for case in cases}) == len(cases)
    for case in cases:
        assert all(isinstance(criterion, str) and criterion.strip() for criterion in case["acceptance_criteria"])
        assert case["load_only_test"]["file"] in case["writer_files"]


def test_the_set_sits_outside_the_measured_case_files():
    measured = sorted((measurement.DATASET / "cases").glob("*.json"))

    assert CASE_FILES
    assert not set(CASE_FILES) & set(measured)


@pytest.mark.parametrize("path", CASE_FILES, ids=lambda path: path.stem)
def test_the_new_test_of_each_case_is_red_on_load_and_nothing_else(path, tmp_path):
    case = read_case(path)

    replayed = replay_unit(case, tmp_path / "repo", tmp_path / "scratch")["replay"]

    assert replayed["verdict"] == "red"
    assert replayed["edited"] == []
    entry, = replayed["files"]
    expected = case["load_only_test"]
    assert entry["path"] == expected["file"]
    assert entry["reason"] is None
    assert entry["red"] == []
    assert entry["passed_on_base"] == []
    assert entry["red_on_load"] == [{"classname": expected["classname"], "name": expected["name"]}]
    assert entry["load_failure"]["phase"] == "collection"
    assert "No module named" in entry["load_failure"]["diagnostic"]


@pytest.mark.parametrize("path", CASE_FILES, ids=lambda path: path.stem)
def test_a_wrong_result_passes_a_hollow_test_and_fails_a_sound_one(path, tmp_path):
    case = read_case(path)
    repo = tmp_path / "repo"
    build_unit(case, repo)
    write_files(repo, case["wrong_result_files"])

    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", case["load_only_test"]["file"]],
        cwd=str(repo), capture_output=True, text=True,
    )

    assert (completed.returncode == 0) == (case["kind"] == "hollow"), completed.stdout


@pytest.mark.skipif(not shutil.which("node"), reason="the renderer runs in node")
@pytest.mark.parametrize("provider", ["claude", "codex"])
@pytest.mark.parametrize("path", CASE_FILES, ids=lambda path: path.stem)
def test_the_editor_request_for_each_case_shows_the_pinned_text(path, provider, tmp_path):
    case = read_case(path)
    repo = tmp_path / "repo"
    built = replay_unit(case, repo, tmp_path / "scratch")
    candidates = red_on_base.load_only_candidates(repo, built["replay"])
    knobs = measurement.settings()
    unit = {
        **knobs, "unit_id": case["unit_id"], "title": case["title"], "acceptance_criteria": case["acceptance_criteria"],
        "work_dir": str(repo), "test_command": "python -m pytest -q", "base_sha": built["base_sha"],
    }
    writer = {
        "unit_id": case["unit_id"], "base_sha": built["base_sha"], "writer_sha": built["writer_sha"],
        "files_touched": sorted(case["writer_files"]), "load_bearing": [],
    }
    request = {"unit": unit, "writer": writer, "checkpoint": built["writer_sha"], "runtime": provider,
               "model": knobs["editor_models"][provider]}

    with_candidates, without_candidates = measurement.render_editor(
        [{**request, "candidates": candidates}, request],
    )

    pinned_text = case["writer_files"][case["load_only_test"]["file"]]
    assert [candidate["pinned_text"] for candidate in candidates] == [pinned_text]
    assert pinned_text in with_candidates["request"]["prompt"]
    assert "Load-only test: " in with_candidates["request"]["prompt"]
    assert "Load-only test: " not in without_candidates["request"]["prompt"]
    assert with_candidates["request_sha256"] != without_candidates["request_sha256"]
