import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from impl_loop import STUDIO_ROOT
from test_red_on_base import GATE_CONFIG, VALUE_TEST, Unit, run_impl_loop

INTEGRATION_COMMIT = "4af4108d81ffb350946bffe02e33a40dbe14f1d1"
DRAFT_COMMIT = "5556f73b95ba714bb4f0280f40376c9ac69d5a1e"
SPEC_PATH = "specs/forge-test-integrity.md"
GRACE = timedelta(days=14)
REPOSITORY = STUDIO_ROOT.parent


def git_succeeds(repository: Path, *arguments: str) -> bool:
    return subprocess.run(["git", *arguments], cwd=str(repository), capture_output=True).returncode == 0


def git_output(repository: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=str(repository), capture_output=True, text=True, check=True,
    ).stdout.strip()


def is_merge(repository: Path, commit: str) -> bool:
    return git_succeeds(repository, "rev-parse", "--verify", "--quiet", f"{commit}^2")


def integration_time(repository: Path, commit: str, spec_path: str) -> datetime:
    if not git_succeeds(repository, "cat-file", "-e", f"{commit}^{{commit}}"):
        pytest.fail(
            f"{commit} is not a commit in {repository}, so the replay's deadline cannot be read. "
            "Fix: run `git fetch --unshallow`, or check out with full history."
        )
    first_appearance = git_succeeds(repository, "cat-file", "-e", f"{commit}:{spec_path}") and not git_succeeds(
        repository, "cat-file", "-e", f"{commit}^1:{spec_path}",
    )
    on_first_parent_history = commit in git_output(repository, "rev-list", "--first-parent", "HEAD").split()
    merged_into_head = is_merge(repository, commit) and git_succeeds(
        repository, "merge-base", "--is-ancestor", commit, "HEAD",
    )
    if not (first_appearance and (on_first_parent_history or merged_into_head)):
        pytest.fail(
            f"{commit} is not where {spec_path} first appears on the first-parent history of HEAD, "
            "nor a merge that brought it into HEAD. "
            "Fix: run `git fetch --unshallow`, or name the commit that merged the spec."
        )
    return datetime.fromtimestamp(int(git_output(repository, "show", "-s", "--format=%ct", commit)), timezone.utc)


def gate_is_due(now: datetime, integrated_at: datetime) -> bool:
    return now >= integrated_at + GRACE


def require_the_gate_when_due(now: datetime, integrated_at: datetime, workspace: Path) -> None:
    if not gate_is_due(now, integrated_at):
        return
    unit = Unit(workspace)
    entry = STUDIO_ROOT / "impl_loop.py"
    launched = run_impl_loop(entry, unit.repo, str(unit.repo / GATE_CONFIG), "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr
    unit.write("tests/test_value.py", VALUE_TEST)
    unit.commit("writer: demo")
    checked = run_impl_loop(entry, unit.repo, "--check")
    problems = [problem["name"] for problem in json.loads(checked.stdout)["problems"]]
    assert "tests-pass-on-base" in problems, (
        f"{integrated_at + GRACE:%Y-%m-%d %H:%M:%S} UTC has passed and `--check` still only reports a unit whose "
        "new tests pass on base. Fix: ship the unit that gates on the replay (new_tests_must_fail_on_base)."
    )


def test_a_unit_whose_new_tests_pass_on_base_is_held_from_fourteen_days_after_the_spec_merged(tmp_path):
    integrated_at = integration_time(REPOSITORY, INTEGRATION_COMMIT, SPEC_PATH)

    require_the_gate_when_due(datetime.now(timezone.utc), integrated_at, tmp_path)


@pytest.fixture
def merged_draft(tmp_path):
    repository = tmp_path / "history"
    repository.mkdir()
    git_output(repository, "init", "-q", "-b", "main")
    git_output(repository, "config", "user.email", "test@example.com")
    git_output(repository, "config", "user.name", "Test")

    def commit_at(when: str, *arguments: str) -> str:
        environment = {**os.environ, "GIT_COMMITTER_DATE": when, "GIT_AUTHOR_DATE": when}
        subprocess.run(["git", *arguments], cwd=str(repository), env=environment, check=True, capture_output=True)
        return git_output(repository, "rev-parse", "HEAD")

    (repository / "README.md").write_text("start\n")
    git_output(repository, "add", "-A")
    commit_at("2026-01-01T00:00:00+00:00", "commit", "-q", "-m", "start")
    git_output(repository, "checkout", "-q", "-b", "spec")
    (repository / "specs").mkdir()
    (repository / SPEC_PATH).write_text("draft\n")
    git_output(repository, "add", "-A")
    draft = commit_at("2026-01-02T00:00:00+00:00", "commit", "-q", "-m", "Spec draft")
    git_output(repository, "checkout", "-q", "main")
    merge = commit_at("2026-03-01T12:00:00+00:00", "merge", "-q", "--no-ff", "-m", "Merge the spec", "spec")
    return {"repository": repository, "draft": draft, "merge": merge, "commit_at": commit_at}


def test_the_dated_test_fails_without_the_integration_commit(merged_draft):
    repository = merged_draft["repository"]
    blob = git_output(repository, "rev-parse", f"HEAD:{SPEC_PATH}")

    with pytest.raises(pytest.fail.Exception, match="git fetch --unshallow"):
        integration_time(repository, "f" * 40, SPEC_PATH)
    with pytest.raises(pytest.fail.Exception, match="git fetch --unshallow"):
        integration_time(repository, blob, SPEC_PATH)


def test_the_gate_is_due_exactly_at_the_deadline_and_not_a_second_before(tmp_path):
    integrated_at = datetime(2026, 3, 1, 12, 0, 0, tzinfo=timezone.utc)
    deadline = datetime(2026, 3, 15, 12, 0, 0, tzinfo=timezone.utc)

    assert gate_is_due(deadline, integrated_at) is True
    assert gate_is_due(deadline - timedelta(seconds=1), integrated_at) is False
    require_the_gate_when_due(deadline - timedelta(seconds=1), integrated_at, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_the_deadline_counts_from_the_merge_for_an_older_draft(merged_draft):
    repository = merged_draft["repository"]

    integrated_at = integration_time(repository, merged_draft["merge"], SPEC_PATH)

    assert integrated_at == datetime(2026, 3, 1, 12, 0, 0, tzinfo=timezone.utc)
    with pytest.raises(pytest.fail.Exception, match="first-parent history"):
        integration_time(repository, merged_draft["draft"], SPEC_PATH)


def test_a_branch_that_merged_main_in_still_counts_from_the_spec_merge(merged_draft):
    repository = merged_draft["repository"]
    commit_at = merged_draft["commit_at"]
    git_output(repository, "checkout", "-q", "-b", "feature", f"{merged_draft['merge']}^1")
    (repository / "feature.txt").write_text("feature\n")
    git_output(repository, "add", "-A")
    commit_at("2026-03-02T00:00:00+00:00", "commit", "-q", "-m", "Feature work")
    commit_at("2026-03-03T00:00:00+00:00", "merge", "-q", "--no-ff", "-m", "Merge main into feature", "main")

    integrated_at = integration_time(repository, merged_draft["merge"], SPEC_PATH)

    assert integrated_at == datetime(2026, 3, 1, 12, 0, 0, tzinfo=timezone.utc)
    with pytest.raises(pytest.fail.Exception, match="first-parent history"):
        integration_time(repository, merged_draft["draft"], SPEC_PATH)


def test_this_repository_names_the_merge_of_this_spec_and_not_its_draft():
    integrated_at = integration_time(REPOSITORY, INTEGRATION_COMMIT, SPEC_PATH)

    assert integrated_at == datetime.fromtimestamp(
        int(git_output(REPOSITORY, "show", "-s", "--format=%ct", INTEGRATION_COMMIT)), timezone.utc,
    )
    with pytest.raises(pytest.fail.Exception):
        integration_time(REPOSITORY, DRAFT_COMMIT, SPEC_PATH)


def test_the_dated_test_fails_past_the_deadline_on_report_only_code(tmp_path):
    integrated_at = integration_time(REPOSITORY, INTEGRATION_COMMIT, SPEC_PATH)

    with pytest.raises(AssertionError, match="tests-pass-on-base|new tests pass on base"):
        require_the_gate_when_due(integrated_at + GRACE + timedelta(seconds=1), integrated_at, tmp_path)
