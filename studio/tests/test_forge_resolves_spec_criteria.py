import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import spec_rules
from impl_loop import STUDIO_ROOT

IMPL_LOOP = STUDIO_ROOT / "impl_loop.py"

TWO_UNIT_SPEC = """---
status: approved
---

# A feature

## Build Plan

### 1. `first_unit` — The first thing

**Acceptance criteria:**
- [ ] The first criterion is one line.
- [ ] The second criterion wraps
  onto a second line
  and a third.
- [ ] The third criterion is last.

### 2. `second_unit` — The second thing

- [ ] It works.
"""


def git(directory: Path, *arguments: str) -> str:
    completed = subprocess.run(["git", *arguments], cwd=str(directory), check=True, capture_output=True, text=True)
    return completed.stdout.strip()


def run_impl_loop(directory: Path, *arguments: str) -> subprocess.CompletedProcess:
    environment = {name: value for name, value in os.environ.items() if name != "STUDIO_ARTIFACT_ROOT"}
    return subprocess.run(
        [sys.executable, str(IMPL_LOOP), *arguments], cwd=str(directory), capture_output=True, text=True,
        env=environment,
    )


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "specs").mkdir(parents=True)
    (repo / "specs" / "feature.md").write_text(TWO_UNIT_SPEC, encoding="utf-8")
    (repo / "loop.toml").write_text('[gate]\ntest_command = "true"\n', encoding="utf-8")
    return repo


def resolve(repo: Path, *arguments: str) -> subprocess.CompletedProcess:
    return run_impl_loop(repo, "loop.toml", *arguments)


def test_a_resolved_unit_prints_its_criteria_in_spec_order_with_the_knobs(repo):
    completed = resolve(repo, "--spec", "feature", "--unit", "first_unit")

    assert completed.returncode == 0, completed.stderr
    knobs = json.loads(completed.stdout)
    assert knobs["unit_id"] == "first_unit"
    assert knobs["acceptance_criteria"] == [
        "The first criterion is one line.",
        "The second criterion wraps onto a second line and a third.",
        "The third criterion is last.",
    ]
    assert knobs["spec_file"] == str(Path("specs") / "feature.md")
    assert knobs["spec_status"] == "approved"
    assert knobs["test_command"] == "true"
    assert knobs["editor_enabled"] is True


@pytest.mark.parametrize("spelling", ["feature", "feature.md", "specs/feature.md"])
def test_the_spec_is_found_by_slug_or_path(repo, spelling):
    completed = resolve(repo, "--spec", spelling, "--unit", "second_unit")

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["acceptance_criteria"] == ["It works."]


def test_a_spec_in_the_installed_layout_resolves(repo):
    (repo / ".studio").mkdir()
    (repo / "specs").rename(repo / ".studio" / "specs")

    completed = resolve(repo, "--spec", "feature", "--unit", "second_unit")

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["spec_file"] == str(Path(".studio") / "specs" / "feature.md")


def test_a_draft_spec_still_resolves_and_reports_its_status(repo):
    spec = repo / "specs" / "feature.md"
    spec.write_text(TWO_UNIT_SPEC.replace("status: approved", "status: draft"), encoding="utf-8")

    completed = resolve(repo, "--spec", "feature", "--unit", "second_unit")

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["spec_status"] == "draft"


REFUSALS = [
    ("missing-file", None, ["--spec", "nowhere", "--unit", "first_unit"]),
    ("no-build-plan", "---\nstatus: approved\n---\n## Plan\n- [ ] Nothing here.\n", ["--spec", "feature"]),
    ("unknown-unit", TWO_UNIT_SPEC, ["--spec", "feature", "--unit", "third_unit"]),
    ("ambiguous-unit", TWO_UNIT_SPEC, ["--spec", "feature"]),
    ("ambiguous-unit", TWO_UNIT_SPEC.replace("`second_unit`", "`first_unit`"), ["--spec", "feature", "--unit", "first_unit"]),
    ("no-criteria", TWO_UNIT_SPEC.replace("- [ ] It works.", "- It works."), ["--spec", "feature", "--unit", "second_unit"]),
]

REASONS = {"missing-file", "no-build-plan", "unknown-unit", "ambiguous-unit", "no-criteria", "no-grader"}


@pytest.mark.parametrize(("reason", "spec_text", "arguments"), REFUSALS, ids=[f"{row[0]}-{index}" for index, row in enumerate(REFUSALS)])
def test_each_refusal_exits_1_under_its_own_name_and_lists_the_unit_ids(repo, reason, spec_text, arguments):
    if spec_text is not None:
        (repo / "specs" / "feature.md").write_text(spec_text, encoding="utf-8")

    completed = resolve(repo, *arguments)

    assert completed.returncode == 1
    assert completed.stdout == ""
    assert [name for name in REASONS if name in completed.stderr] == [reason]
    assert "Traceback" not in completed.stderr
    assert "Fix:" in completed.stderr
    assert "See .claude/commands/forge.md" in completed.stderr
    if reason in {"missing-file", "no-build-plan"}:
        assert "Unit ids found" not in completed.stderr
    else:
        assert "Unit ids found: first_unit" in completed.stderr
        if reason != "ambiguous-unit" or "--unit" not in arguments:
            assert "second_unit" in completed.stderr


def test_missing_file_names_the_paths_it_tried(repo):
    completed = resolve(repo, "--spec", "nowhere")

    assert completed.returncode == 1
    assert str(Path("specs") / "nowhere.md") in completed.stderr
    assert str(Path(".studio") / "specs" / "nowhere.md") in completed.stderr


def test_no_build_plan_names_a_near_miss_heading(repo):
    (repo / "specs" / "feature.md").write_text(
        TWO_UNIT_SPEC.replace("## Build Plan", "## Build Plan (draft)"), encoding="utf-8",
    )

    completed = resolve(repo, "--spec", "feature", "--unit", "first_unit")

    assert completed.returncode == 1
    assert "no-build-plan" in completed.stderr
    assert "## Build Plan (draft)" in completed.stderr


def test_numbered_list_entries_and_ids_that_are_not_snake_case_resolve(repo):
    (repo / "specs" / "feature.md").write_text(
        "---\nstatus: approved\n---\n## Build Plan\n\n"
        "1. `Legacy-Unit` the old shape\n"
        "   - [ ] An old criterion\n"
        "     that wraps.\n"
        "2. `X` another\n"
        "   - [ ] Its own criterion.\n",
        encoding="utf-8",
    )

    legacy = resolve(repo, "--spec", "feature", "--unit", "Legacy-Unit")
    short = resolve(repo, "--spec", "feature", "--unit", "X")

    assert legacy.returncode == 0, legacy.stderr
    assert json.loads(legacy.stdout)["acceptance_criteria"] == ["An old criterion that wraps."]
    assert short.returncode == 0, short.stderr
    assert json.loads(short.stdout)["acceptance_criteria"] == ["Its own criterion."]


def test_a_spec_that_breaks_the_build_plan_shape_rules_still_resolves(repo):
    spec_text = "---\nstatus: approved\n---\n## Build Plan\n\n1. `Bad Id`\n- [ ] Still graded.\n"
    (repo / "specs" / "feature.md").write_text(spec_text, encoding="utf-8")
    assert spec_rules.build_plan_problems("specs/feature.md", spec_text)

    completed = resolve(repo, "--spec", "feature")

    assert completed.returncode == 0, completed.stderr
    knobs = json.loads(completed.stdout)
    assert knobs["unit_id"] == "Bad Id"
    assert knobs["acceptance_criteria"] == ["Still graded."]


def test_criteria_with_the_editor_off_exit_1_with_no_grader_naming_the_config(repo):
    (repo / "loop.toml").write_text('[gate]\ntest_command = "true"\n[editor]\nmandate = "off"\n', encoding="utf-8")

    completed = resolve(repo, "--spec", "feature", "--unit", "second_unit")

    assert completed.returncode == 1
    assert completed.stdout == ""
    assert "no-grader" in completed.stderr
    assert "loop.toml" in completed.stderr
    assert "Fix:" in completed.stderr
    assert "See .claude/commands/forge.md" in completed.stderr


def test_the_editor_off_without_a_spec_still_prints_the_knobs(repo):
    (repo / "loop.toml").write_text('[gate]\ntest_command = "true"\n[editor]\nmandate = "off"\n', encoding="utf-8")

    completed = resolve(repo, "--unit", "second_unit")

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["editor_enabled"] is False


def test_a_refused_spec_writes_no_loop_record(repo):
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "Test")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "initial")
    git(repo, "checkout", "-q", "-b", "impl/first_unit")

    completed = resolve(repo, "--branch", "impl/first_unit", "--spec", "feature")

    assert completed.returncode == 1
    assert "ambiguous-unit" in completed.stderr
    assert not (repo / ".git" / "studio-forge.json").exists()


def test_criteria_end_at_a_blank_line_a_nested_list_item_or_an_unindented_line():
    body = "\n".join([
        "- [ ] First",
        "  continues.",
        "  - a nested note",
        "- [x] Second is checked",
        "",
        "  after a blank line.",
        "- [ ] Third",
        "not indented.",
    ])

    assert spec_rules.criteria_in(body) == ["First continues.", "Second is checked", "Third"]
