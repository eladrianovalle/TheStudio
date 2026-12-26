import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import spec_drift
import test_portable_forge
from impl_loop import STUDIO_ROOT
from test_red_on_base import DOUBLE_CODE, DOUBLE_TEST, GATE_CONFIG, Unit, git, run_impl_loop

ENTRY = STUDIO_ROOT / "impl_loop.py"
RUN_PHASE = STUDIO_ROOT / "run_phase.py"
SPEC = "specs/demo.md"

project = test_portable_forge.project
mixed_clis = test_portable_forge.mixed_clis

SPEC_BODY = (
    "# Demo\n\n"
    "The door lives in `src/app.py` and leans on `helpers.py`.\n"
    "It retires `lib/tool.py:12` and adds `src/new.py::build`.\n"
    "Art is under `assets/`, the guide under `docs/`, and `python tools/run.py --fast` runs it.\n"
    "Tests match `test_*.py`. See `notes.md` and `missing/file.py`.\n"
    "Run `/forge` on `main`, never `plain`.\n\n"
    "```\n`fenced/ignored.py`\n```\n\n"
    "## Build Plan\n\n### 1. `demo` — Open the door\n- [ ] The door opens.\n"
)


def spec_text(status: str, body: str = SPEC_BODY) -> str:
    return f"---\nfeature: Demo\nstatus: {status}\n---\n\n{body}"


class Repo:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "user.email", "test@example.com")
        git(root, "config", "user.name", "Test")

    def write(self, path: str, text: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def commit(self, subject: str) -> str:
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "--allow-empty", "-m", subject)
        return git(self.root, "rev-parse", "HEAD")

    def drift(self, *arguments: str) -> subprocess.CompletedProcess:
        return run_studio(self.root, "spec-drift", *arguments)


def run_studio(directory: Path, *arguments: str, entry: Path = RUN_PHASE) -> subprocess.CompletedProcess:
    environment = {
        name: value for name, value in os.environ.items()
        if name not in ("STUDIO_ARTIFACT_ROOT", "CODEX_THREAD_ID", "CODEX_SESSION_ID", "CLAUDECODE")
    }
    return subprocess.run(
        [sys.executable, str(entry), *arguments], cwd=str(directory), capture_output=True, text=True, env=environment,
    )


def seed_files(repo: Repo) -> None:
    repo.write("src/app.py", "DOOR = 'shut'\n")
    repo.write("src/util/helpers.py", "def help():\n    return 1\n")
    repo.write("lib/tool.py", "TOOL = 1\n")
    repo.write("assets/sprite.txt", "sprite one\n")
    repo.write("assets/notes.md", "art notes\n")
    repo.write("docs/guide.md", "guide\n")
    repo.write("docs/notes.md", "doc notes\n")
    repo.write("tools/run.py", "RUN = 1\n")
    repo.write("README.md", "readme\n")


def change_the_named_files(repo: Repo) -> None:
    repo.write("src/app.py", "DOOR = 'open'\n")
    (repo.root / "lib/tool.py").unlink()
    repo.write("src/new.py", "def build():\n    return 1\n")
    repo.write("assets/sprite.txt", "sprite two\n")


@pytest.fixture
def repo(tmp_path):
    return Repo(tmp_path / "repo")


@pytest.fixture
def approved(repo):
    seed_files(repo)
    repo.commit("initial")
    repo.write(SPEC, spec_text("draft"))
    repo.approval = repo.commit("spec: demo")
    git(repo.root, "checkout", "-q", "-b", "build")
    repo.write(SPEC, spec_text("approved"))
    repo.commit("approve the demo spec")
    change_the_named_files(repo)
    repo.commit("build")
    return repo


APPROVED_LISTING = [
    "changed    src/app.py",
    "unchanged  src/util/helpers.py",
    "gone       lib/tool.py",
    "new        src/new.py",
    "changed    assets",
    "unchanged  docs",
    "unchanged  tools/run.py",
    "unresolved (pattern): test_*.py",
    "unresolved (ambiguous, 2 matches): notes.md",
    "unresolved (no such path): missing/file.py",
]


def test_a_draft_spec_resolves_its_names_at_the_requested_revision_and_lists_each_unresolved_name_in_full(repo):
    seed_files(repo)
    repo.commit("initial")
    git(repo.root, "checkout", "-q", "-b", "spec/demo")
    repo.write(SPEC, spec_text("draft"))
    first = repo.commit("spec: demo")
    change_the_named_files(repo)
    second = repo.commit("later work")
    repo.write("demo.md", spec_text("draft", "A local file names `README.md`.\n"))

    at_first = repo.drift("demo", "--rev", first)
    at_head = repo.drift(SPEC)

    assert (at_first.returncode, at_head.returncode) == (0, 0), at_first.stderr + at_head.stderr
    assert at_first.stdout.splitlines() == [
        f"{SPEC} draft at {first[:7]}",
        "named      src/app.py",
        "named      src/util/helpers.py",
        "named      lib/tool.py",
        "named      assets",
        "named      docs",
        "named      tools/run.py",
        "unresolved (no such path): src/new.py",
        "unresolved (pattern): test_*.py",
        "unresolved (ambiguous, 2 matches): notes.md",
        "unresolved (no such path): missing/file.py",
    ]
    assert at_head.stdout.splitlines() == [
        f"{SPEC} draft at {second[:7]}",
        "named      src/app.py",
        "named      src/util/helpers.py",
        "named      src/new.py",
        "named      assets",
        "named      docs",
        "named      tools/run.py",
        "unresolved (no such path): lib/tool.py",
        "unresolved (pattern): test_*.py",
        "unresolved (ambiguous, 2 matches): notes.md",
        "unresolved (no such path): missing/file.py",
    ]


def test_only_backticked_tokens_holding_a_slash_or_a_file_extension_are_named_without_their_suffixes():
    text = spec_text("draft", (
        "`a/b.py::test_one` `c.py:40` `dir/` `plain` `/motora:forge` `v2026.12.13` `spec.unnamed_drift`\n"
        "`cd pkg && python -m pytest tests/unit` and \"`quoted/x.md`,\" then `a/b.py` and `manifest.webmanifest`.\n"
        "```\n`fenced/x.py`\n```\n"
    ))
    assert spec_drift.named_tokens(text) == ["a/b.py", "c.py", "dir/", "tests/unit", "quoted/x.md", "manifest.webmanifest"]


def test_a_name_in_the_frontmatter_is_not_a_named_path():
    text = "---\nstatus: draft\nstudio_run: `output/run_one`\n---\nBody names `src/app.py`.\n"
    assert spec_drift.named_tokens(text) == ["src/app.py"]


def test_an_approved_spec_lists_each_named_path_as_unchanged_changed_new_or_gone_since_approval(approved):
    listed = approved.drift("demo")
    assert listed.returncode == 0, listed.stderr
    assert listed.stdout.splitlines() == [f"{SPEC} approved at {approved.approval[:7]}", *APPROVED_LISTING]


def test_a_branch_edit_to_the_path_list_does_not_move_the_approval_revision(approved):
    approved.write(SPEC, spec_text("approved", SPEC_BODY + "\nAlso `README.md` and `gone/away.py`.\n"))
    approved.commit("name two more paths")
    listed = approved.drift("demo").stdout.splitlines()
    assert listed == [
        f"{SPEC} approved at {approved.approval[:7]}",
        *APPROVED_LISTING[:7],
        "unchanged  README.md",
        *APPROVED_LISTING[7:],
        "unresolved (no such path): gone/away.py",
    ]


def test_a_status_flip_merged_to_the_mainline_does_not_move_the_approval_revision(repo):
    seed_files(repo)
    repo.commit("initial")
    repo.write(SPEC, spec_text("draft"))
    approval = repo.commit("spec: demo")
    repo.write(SPEC, spec_text("approved"))
    repo.commit("approve the demo spec")
    repo.write("src/app.py", "DOOR = 'open'\n")
    repo.commit("build")
    listed = repo.drift("demo").stdout.splitlines()
    assert listed[:2] == [f"{SPEC} approved at {approval[:7]}", "changed    src/app.py"]


def test_the_newest_mainline_change_below_the_frontmatter_is_the_approval_revision(repo):
    seed_files(repo)
    repo.commit("initial")
    repo.write(SPEC, spec_text("approved"))
    repo.commit("spec: demo")
    repo.write("src/app.py", "DOOR = 'ajar'\n")
    repo.commit("work between the two approvals")
    repo.write(SPEC, spec_text("approved", SPEC_BODY + "\nRevised.\n"))
    revised = repo.commit("spec: revise demo")
    repo.write("docs/guide.md", "a longer guide\n")
    repo.commit("work after the revision")
    listed = repo.drift("demo").stdout.splitlines()
    assert listed[0] == f"{SPEC} approved at {revised[:7]}"
    assert "unchanged  src/app.py" in listed
    assert "changed    docs" in listed


def test_a_mainline_revision_the_requested_revision_does_not_descend_from_is_not_its_approval(approved):
    git(approved.root, "checkout", "-q", "main")
    approved.write(SPEC, spec_text("approved", SPEC_BODY + "\nRevised on main.\n"))
    revised = approved.commit("spec: revise demo")
    on_branch = spec_drift.report(approved.root, SPEC, "build")
    on_main = spec_drift.report(approved.root, SPEC, "main")
    assert on_branch["approval"] == approved.approval[:7]
    assert on_main["approval"] == revised[:7]


def test_a_directory_is_compared_by_its_tree_and_changes_when_any_descendant_does(approved):
    approved.write(SPEC, spec_text("approved", SPEC_BODY + "\nSee `docs/guide.md`.\n"))
    approved.commit("name both the folder and its guide")
    result = spec_drift.report(approved.root, SPEC)
    statuses = {entry["path"]: entry["status"] for entry in result["paths"]}
    assert statuses["assets"] == spec_drift.CHANGED
    assert statuses["docs"] == spec_drift.UNCHANGED
    assert statuses["docs/guide.md"] == spec_drift.UNCHANGED
    approved.write("docs/deep/inner/page.md", "new page\n")
    approved.commit("a nested page")
    result = spec_drift.report(approved.root, SPEC)
    assert {entry["path"]: entry["status"] for entry in result["paths"]}["docs"] == spec_drift.CHANGED


def test_a_short_name_resolves_to_the_one_tracked_path_ending_with_it_and_an_exact_path_wins():
    tracked = {"README.md", "docs", "docs/README.md", "src", "src/util", "src/util/helpers.py", "a/notes.md",
               "b/notes.md", "a", "b"}
    assert spec_drift.resolve("helpers.py", tracked)["path"] == "src/util/helpers.py"
    assert spec_drift.resolve("util/helpers.py", tracked)["path"] == "src/util/helpers.py"
    assert spec_drift.resolve("util/", tracked)["path"] == "src/util"
    assert spec_drift.resolve("README.md", tracked)["path"] == "README.md"
    assert spec_drift.resolve("notes.md", tracked) == {
        "name": "notes.md", "path": None, "kind": spec_drift.AMBIGUOUS, "matches": 2,
    }
    assert spec_drift.resolve("elpers.py", tracked)["kind"] == spec_drift.NO_SUCH_PATH
    assert spec_drift.resolve("src/<name>.py", tracked)["kind"] == spec_drift.PATTERN


def test_a_repository_with_no_mainline_gives_approval_unknown_and_says_so(approved):
    git(approved.root, "branch", "-m", "main", "trunk")
    git(approved.root, "tag", "main", approved.approval)
    listed = approved.drift("demo")
    assert listed.returncode == 0
    assert listed.stdout.splitlines() == [
        f"{SPEC} approval: unknown (no mainline: this repository has neither origin/HEAD nor main)"
    ]


def test_an_approved_spec_the_mainline_never_changed_gives_approval_unknown_for_want_of_history(repo):
    seed_files(repo)
    repo.commit("initial")
    git(repo.root, "checkout", "-q", "-b", "build")
    repo.write(SPEC, spec_text("approved"))
    repo.commit("a spec approved only on its branch")
    listed = repo.drift("demo")
    assert listed.returncode == 0
    assert listed.stdout.splitlines() == [
        f"{SPEC} approval: unknown (no history: no commit on main that HEAD descends from changed {SPEC} "
        "below its frontmatter)"
    ]


def test_a_shallow_clone_gives_approval_unknown_for_want_of_history(approved, tmp_path):
    git(approved.root, "checkout", "-q", "main")
    git(approved.root, "merge", "-q", "--ff-only", "build")
    shallow = tmp_path / "shallow"
    git(tmp_path, "clone", "-q", "--depth", "1", f"file://{approved.root}", str(shallow))
    listed = run_studio(shallow, "spec-drift", "demo")
    assert listed.returncode == 0
    assert listed.stdout.startswith(f"{SPEC} approval: unknown (no history: this clone is shallow")


def test_an_untracked_spec_gives_approval_unknown(repo):
    seed_files(repo)
    repo.commit("initial")
    repo.write(SPEC, spec_text("approved"))
    listed = repo.drift("demo")
    assert listed.returncode == 0
    assert listed.stdout.splitlines() == [
        f"{SPEC} approval: unknown (no tracked spec: {SPEC} is not tracked at HEAD)"
    ]


def test_the_remote_default_branch_is_the_mainline_before_a_local_main(approved, tmp_path):
    git(approved.root, "checkout", "-q", "main")
    git(approved.root, "merge", "-q", "--ff-only", "build")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", f"file://{approved.root}", str(clone))
    first_commit = git(clone, "rev-list", "--max-parents=0", "HEAD")
    git(clone, "checkout", "-q", "-b", "work")
    git(clone, "branch", "-f", "main", first_commit)
    listed = run_studio(clone, "spec-drift", "demo").stdout.splitlines()
    assert listed[0] == f"{SPEC} approved at {approved.approval[:7]}"
    git(clone, "branch", "-D", "main")
    assert run_studio(clone, "spec-drift", "demo").stdout.splitlines() == listed


@pytest.mark.parametrize("arguments", [["absent"], ["demo", "--rev", "no-such-rev"]])
def test_a_spec_or_a_revision_that_cannot_be_read_exits_2(approved, arguments):
    refused = approved.drift(*arguments)
    assert refused.returncode == 2
    assert refused.stdout == ""
    assert refused.stderr.startswith("spec-drift: ")


def test_outside_a_git_repository_spec_drift_exits_2(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    refused = run_studio(outside, "spec-drift", "demo")
    assert refused.returncode == 2
    assert refused.stderr.startswith("spec-drift: ")


@pytest.fixture
def draft_pr(repo):
    seed_files(repo)
    repo.commit("initial")
    git(repo.root, "checkout", "-q", "-b", "spec/demo")
    repo.write(SPEC, spec_text("draft"))
    repo.commit("spec: demo")
    return repo


def marked_section(body: str) -> str:
    opening = body.index("<!-- studio:spec-paths ")
    closing = body.index(spec_drift.SECTION_CLOSING)
    return body[opening:closing + len(spec_drift.SECTION_CLOSING)]


def test_pr_body_writes_a_marked_section_equal_to_a_rerun_at_that_head(draft_pr, tmp_path):
    body_file = tmp_path / "body.md"
    body_file.write_text("## Why\n\nMerging is the approval.\n")
    written = draft_pr.drift("demo", "--pr-body", str(body_file))
    assert written.returncode == 0, written.stderr
    head = git(draft_pr.root, "rev-parse", "HEAD")
    blob = git(draft_pr.root, "rev-parse", f"HEAD:{SPEC}")
    rerun = draft_pr.drift("demo", "--rev", head).stdout
    assert rerun.splitlines()[0] == f"{SPEC} draft at {head[:7]}"
    assert body_file.read_text() == (
        "## Why\n\nMerging is the approval.\n\n"
        f"<!-- studio:spec-paths {SPEC} {blob} -->\n```\n{rerun}```\n<!-- /studio:spec-paths -->\n"
    )


def test_pr_body_replaces_an_earlier_section_and_leaves_the_rest_alone(draft_pr, tmp_path):
    body_file = tmp_path / "body.md"
    body_file.write_text("## Why\n\nMerging is the approval.\n")
    draft_pr.drift("demo", "--pr-body", str(body_file))
    first_section = marked_section(body_file.read_text())
    body_file.write_text(body_file.read_text() + "\n## What was cut\n\nA `$1` waiver.\n")

    draft_pr.write(SPEC, spec_text("draft", SPEC_BODY + "\nAlso `README.md`.\n"))
    change_the_named_files(draft_pr)
    head = draft_pr.commit("spec: name the readme")
    blob = git(draft_pr.root, "rev-parse", f"HEAD:{SPEC}")
    draft_pr.drift("demo", "--pr-body", str(body_file))

    body = body_file.read_text()
    rerun = draft_pr.drift("demo", "--rev", head).stdout
    second_section = f"<!-- studio:spec-paths {SPEC} {blob} -->\n```\n{rerun}```\n<!-- /studio:spec-paths -->"
    assert second_section != first_section
    assert "named      README.md" in second_section
    assert body == (
        "## Why\n\nMerging is the approval.\n\n"
        f"{second_section}\n"
        "\n## What was cut\n\nA `$1` waiver.\n"
    )


def test_pr_body_creates_the_file_and_lists_an_approved_spec_as_a_draft_listing(approved, tmp_path):
    body_file = tmp_path / "new-body.md"
    written = approved.drift("demo", "--pr-body", str(body_file))
    assert written.returncode == 0, written.stderr
    head = git(approved.root, "rev-parse", "--short", "HEAD")
    body = body_file.read_text().splitlines()
    assert body[0].startswith(f"<!-- studio:spec-paths {SPEC} ")
    assert body[1] == "```"
    assert body[2] == f"{SPEC} draft at {head}"
    assert "named      src/new.py" in body
    assert body[-2:] == ["```", "<!-- /studio:spec-paths -->"]


def test_the_spec_command_writes_the_path_list_into_the_pull_request_body_before_opening_it():
    step = (STUDIO_ROOT / "commands" / "spec.md").read_text().split("### Step 4:")[1]
    assert step.index("spec-drift <slug> --pr-body") < step.index("gh pr create --body-file")


UNIT_SPEC_BODY = (
    "# Demo\n\nThe unit changes `app.py` and everything under `pkg/`.\n\n"
    "## Build Plan\n\n### 1. `demo` — Double a number\n- [ ] Doubles.\n"
)


@pytest.fixture
def spec_unit(tmp_path):
    unit = Unit(tmp_path)
    git(unit.repo, "checkout", "-q", "main")
    for path in ("extra.py", "loose.py", "other.py", "quiet.py", "pkg/inner.py"):
        unit.write(path, "FIRST = 1\n")
    unit.write("specs/draft-twin.md", spec_text("draft", UNIT_SPEC_BODY))
    unit.commit("more files")
    unit.write(SPEC, spec_text("draft", UNIT_SPEC_BODY))
    unit.approval = unit.commit("spec: demo")
    for path in ("extra.py", "loose.py", "other.py", "pkg/inner.py"):
        unit.write(path, "SECOND = 2\n")
    unit.commit("work after the approval")
    git(unit.repo, "checkout", "-q", "-B", "impl/demo")
    unit.write(SPEC, spec_text("approved", UNIT_SPEC_BODY))
    unit.base_sha = unit.commit("approve the demo spec")
    return unit


def launch(unit: Unit) -> None:
    launched = run_impl_loop(ENTRY, unit.repo, str(unit.repo / GATE_CONFIG), "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr


def check(directory: Path) -> tuple[subprocess.CompletedProcess, dict]:
    completed = run_impl_loop(ENTRY, directory, "--check")
    return completed, json.loads(completed.stdout)


def build_the_unit(unit: Unit) -> None:
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    for path in ("extra.py", "quiet.py", "pkg/inner.py", "fresh.py"):
        unit.write(path, "THIRD = 3\n")
    unit.write(SPEC, spec_text("approved", UNIT_SPEC_BODY.replace("- [ ]", "- [x]")))
    unit.commit("writer: demo")


def test_unnamed_drift_lists_delivered_paths_changed_since_approval_that_no_named_path_covers(spec_unit):
    launch(spec_unit)
    build_the_unit(spec_unit)
    spec_unit.write("loose.py", "FOURTH = 4\n")

    completed, report = check(spec_unit.repo)

    assert completed.returncode == 0, completed.stderr
    assert report["clean"] is True
    assert report["problems"] == []
    assert report["spec"]["path"] == SPEC
    assert report["spec"]["approval"] == spec_unit.approval[:7]
    assert report["spec"]["reason"] is None
    assert report["spec"]["unnamed_drift"] == ["extra.py", "loose.py"]


def test_a_unit_whose_own_edits_are_its_only_changes_has_no_unnamed_drift(spec_unit):
    launch(spec_unit)
    spec_unit.write("app.py", DOUBLE_CODE)
    spec_unit.write("tests/test_double.py", DOUBLE_TEST)
    spec_unit.write("quiet.py", "THIRD = 3\n")
    spec_unit.write("fresh.py", "THIRD = 3\n")
    spec_unit.commit("writer: demo")
    completed, report = check(spec_unit.repo)
    assert completed.returncode == 0, completed.stderr
    assert report["spec"]["unnamed_drift"] == []
    assert report["spec"]["path"] == SPEC


def test_the_spec_block_never_changes_clean(spec_unit):
    launch(spec_unit)
    spec_unit.write("extra.py", "THIRD = 3\n")
    spec_unit.write("tests/test_value.py", "import app\n\n\ndef test_value():\n    assert app.VALUE == 1\n")
    spec_unit.commit("writer: demo")
    completed, report = check(spec_unit.repo)
    assert completed.returncode == 1
    assert [problem["name"] for problem in report["problems"]] == ["tests-pass-on-base"]
    assert report["spec"]["unnamed_drift"] == ["extra.py"]


def test_a_unit_no_approved_spec_plans_reports_why_and_stays_clean(tmp_path):
    unit = Unit(tmp_path)
    launch(unit)
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.commit("writer: demo")
    completed, report = check(unit.repo)
    assert completed.returncode == 0, completed.stderr
    assert report["clean"] is True
    assert report["spec"] == {
        "path": None, "approval": "unknown",
        "reason": f"no approved spec at {unit.base_sha[:7]} plans this unit", "unnamed_drift": [],
        "grade_baseline": "unknown",
        "grade_baseline_reason": "native-run: the portable host left no attempt record for this launch",
    }


def test_a_failed_git_check_leaves_the_spec_block_unread(spec_unit):
    launch(spec_unit)
    build_the_unit(spec_unit)
    git(spec_unit.repo, "checkout", "-q", "-b", "elsewhere")
    completed, report = check(spec_unit.repo)
    assert completed.returncode == 1
    assert report["spec"]["path"] is None
    assert report["spec"]["reason"] == "a git check failed, so the spec was not read"
    assert report["spec"]["grade_baseline"] == "unknown"


def final_check_report(run: subprocess.CompletedProcess) -> dict:
    printed = [line for line in run.stderr.splitlines() if line.startswith('{"clean"')]
    assert len(printed) == 1, run.stderr
    return json.loads(printed[0])


def test_a_portable_editor_that_approved_without_editing_is_graded(project, mixed_clis):
    run = test_portable_forge.cli(project, "--spec", "demo", "--runtime", "claude")
    assert run.returncode == 0, run.stdout + run.stderr
    report = final_check_report(run)
    assert report["clean"] is True
    assert report["spec"]["grade_baseline"] == "graded"
    assert report["spec"]["grade_baseline_reason"] is None


def test_a_native_run_is_not_graded(spec_unit):
    launch(spec_unit)
    build_the_unit(spec_unit)
    _, report = check(spec_unit.repo)
    assert report["spec"]["grade_baseline"] == "unknown"
    assert report["spec"]["grade_baseline_reason"] == (
        "native-run: the portable host left no attempt record for this launch"
    )


def test_a_portable_run_whose_editor_never_finished_is_not_graded(project, mixed_clis, monkeypatch, unsuspended_engine):
    monkeypatch.setenv("CLAUDE_FORGE_FIXTURE_MODE", "denied")
    run = test_portable_forge.cli(project, "--spec", "demo", "--runtime", "codex", "--editor-model", "editor-pin",
                                  entry=unsuspended_engine)
    assert run.returncode != 0
    _, report = check(project)
    assert report["spec"]["grade_baseline"] == "unknown"
    assert report["spec"]["grade_baseline_reason"] == (
        "no-editor-pass: the attempt record shows no completed editor"
    )


def test_a_reverted_editor_edit_is_not_graded(project, mixed_clis, monkeypatch, unsuspended_engine):
    (project / ".studio/implementation_loop.toml").write_text(
        '[gate]\ntest_command = "IFS= read -r line < hello.txt; [ \\"$line\\" = demo ]"\n'
        "require_mutation_check = false\n")
    test_portable_forge.command(project, "git", "commit", "-qam", "gate reads hello.txt", check=True)
    monkeypatch.setenv("CLAUDE_FORGE_FIXTURE_MODE", "breaks")
    run = test_portable_forge.cli(project, "--spec", "demo", "--runtime", "codex", entry=unsuspended_engine)
    assert json.loads(run.stdout)["result"]["editor"]["reverted"] is True
    report = final_check_report(run)
    assert report["spec"]["grade_baseline"] == "unknown"
    assert report["spec"]["grade_baseline_reason"] == (
        "reverted-edit: the host put the writer's commit back, so the editor's edit was not kept"
    )


def test_work_after_the_grade_is_not_graded(project, mixed_clis, monkeypatch):
    monkeypatch.delenv("STUDIO_FORGE_PYTHON", raising=False)
    (project / ".studio/implementation_loop.toml").write_text(
        '[gate]\ntest_command = "[ -n \\"$STUDIO_FORGE_PYTHON\\" ]"\n')
    test_portable_forge.command(project, "git", "commit", "-qam", "a gate only the host passes", check=True)
    run = test_portable_forge.cli(project, "--spec", "demo", "--runtime", "claude")
    assert run.returncode == 1, run.stdout + run.stderr
    graded = json.loads(run.stdout)["last_verified_sha"]
    assert final_check_report(run)["spec"]["grade_baseline"] == "graded"

    (project / "hello.txt").write_text("edited after the grade")
    _, report = check(project)
    assert report["spec"]["grade_baseline"] == "unknown"
    assert report["spec"]["grade_baseline_reason"] == (
        "work-after-grade: the tree holds uncommitted changes to hello.txt"
    )

    test_portable_forge.command(project, "git", "commit", "-qam", "more work", check=True)
    head = git(project, "rev-parse", "HEAD")
    _, report = check(project)
    assert report["spec"]["grade_baseline"] == "unknown"
    assert report["spec"]["grade_baseline_reason"] == (
        f"work-after-grade: HEAD is {head[:7]}, and the editor graded {graded[:7]}"
    )


LAUNCH_SPEC_BODY = (
    "# Demo\n\nThe unit reads `tracked.txt` and `steady.txt`.\n\n"
    "## Build Plan\n\n### 1. `demo_unit` — Show a demo\n- [ ] Prints **demo**.\n"
)


@pytest.fixture
def launch_repo(repo):
    repo.write(".studio/implementation_loop.toml", '[gate]\ntest_command = "true"\n')
    repo.write("tracked.txt", "one\n")
    repo.write("steady.txt", "one\n")
    repo.write(SPEC, spec_text("approved", LAUNCH_SPEC_BODY))
    repo.approval = repo.commit("spec: demo")
    git(repo.root, "checkout", "-q", "-b", "impl/work")
    repo.write("tracked.txt", "two\n")
    repo.write(SPEC, spec_text("approved", LAUNCH_SPEC_BODY + "\nRevised with the change.\n"))
    repo.commit("change a named file and revise the spec with it")
    return repo


def native_launch(repo: Repo) -> subprocess.CompletedProcess:
    config = str(repo.root / ".studio/implementation_loop.toml")
    return run_impl_loop(ENTRY, repo.root, config, "--spec", "demo", "--unit", "demo_unit")


def portable_launch(repo: Repo, entry: Path) -> subprocess.CompletedProcess:
    return run_studio(repo.root, "forge", "--spec", "demo", "--plan", "--editor-runtime", "claude", entry=entry)


def launch_json(launched: subprocess.CompletedProcess) -> dict:
    plan = json.loads(launched.stdout)
    plan.pop("launched_at", None)
    return plan


def changed_sentence(repo: Repo, entry: Path) -> str:
    command = f"{sys.executable} {entry} spec-drift {SPEC}"
    return (
        f"1 path that {SPEC} names differs from the commit that approved it, {repo.approval[:7]}; "
        f"read what changed before you build: {command}"
    )


@pytest.fixture(params=["native", "portable"])
def launcher(request, unsuspended_engine):
    if request.param == "native":
        return native_launch, RUN_PHASE
    return (lambda repo: portable_launch(repo, unsuspended_engine)), unsuspended_engine


def test_a_launch_says_how_many_named_paths_changed_and_prints_the_same_json(launch_repo, launcher):
    launch_it, entry = launcher
    drifted = launch_it(launch_repo)
    git(launch_repo.root, "branch", "-f", "main", "HEAD")
    settled = launch_it(launch_repo)

    assert (drifted.returncode, settled.returncode) == (0, 0), drifted.stderr + settled.stderr
    assert changed_sentence(launch_repo, entry) in drifted.stderr.splitlines()
    assert "spec-drift" not in settled.stderr
    assert "spec-drift" not in drifted.stdout
    assert launch_json(drifted) == launch_json(settled)
    assert launch_json(drifted)["acceptance_criteria"] == ["Prints **demo**."]


def test_a_launch_with_unknown_approval_says_so_and_is_not_refused(launch_repo, launcher):
    launch_it, entry = launcher
    git(launch_repo.root, "branch", "-f", "main", "HEAD")
    settled = launch_it(launch_repo)
    git(launch_repo.root, "branch", "-D", "main")
    unknown = launch_it(launch_repo)

    assert unknown.returncode == 0, unknown.stderr
    assert (
        f"Studio cannot tell what changed since {SPEC} was approved (no mainline: this repository has neither "
        f"origin/HEAD nor main); read its named files before you build, and see: "
        f"{sys.executable} {entry} spec-drift {SPEC}"
    ) in unknown.stderr.splitlines()
    assert launch_json(unknown) == launch_json(settled)


def test_two_changed_paths_are_counted_in_the_sentence(launch_repo):
    launch_repo.write("steady.txt", "two\n")
    launch_repo.commit("change the other named file")
    sentence = spec_drift.launch_sentence(launch_repo.root, launch_repo.root / SPEC)
    assert sentence.startswith(f"2 paths that {SPEC} names differ from the commit that approved it, ")


def test_a_draft_spec_gets_no_launch_sentence(draft_pr):
    change_the_named_files(draft_pr)
    draft_pr.commit("work")
    assert spec_drift.launch_sentence(draft_pr.root, draft_pr.root / SPEC) is None


def test_a_launch_from_another_worktree_reads_the_spec_at_the_tree_being_built(launch_repo, tmp_path):
    other = tmp_path / "other-tree"
    git(launch_repo.root, "worktree", "add", "-q", "-b", "impl/other", str(other), launch_repo.approval)
    assert spec_drift.launch_sentence(other, launch_repo.root / SPEC) is None
    assert spec_drift.launch_sentence(launch_repo.root, other / SPEC) is not None


def test_a_status_flip_that_also_changes_line_endings_does_not_move_the_approval_revision(repo):
    seed_files(repo)
    repo.commit("initial")
    repo.write(SPEC, spec_text("draft"))
    approval = repo.commit("spec: demo")
    (repo.root / SPEC).write_bytes(spec_text("approved").replace("\n", "\r\n").encode())
    repo.commit("approve the demo spec with other line endings")
    listed = repo.drift("demo").stdout.splitlines()
    assert listed[0] == f"{SPEC} approved at {approval[:7]}"


def test_pr_body_keeps_the_bytes_outside_its_section_and_another_specs_section(draft_pr, tmp_path):
    other_spec = f"{SPEC} extra.md"
    other_section = (
        f"<!-- studio:spec-paths {other_spec} 0123abc -->\r\n"
        f"{other_spec} draft at 0123abc\r\n<!-- /studio:spec-paths -->\r\n"
    )
    incomplete = f"<!-- studio:spec-paths {SPEC} 0123abc -->\r\n"
    before = "## Why\r\n\r\nMerging is the approval.\r\n\r\n" + incomplete + other_section + "\r\n"
    after = "\r\n## Cut\r\n\r\nNothing.\r\n\r\n\r\n"
    body_file = tmp_path / "body.md"
    body_file.write_bytes(before.encode())
    draft_pr.drift("demo", "--pr-body", str(body_file))
    first_section = body_file.read_bytes().decode()[len(before):]
    assert first_section.startswith(f"<!-- studio:spec-paths {SPEC} ")
    body_file.write_bytes((before + first_section + after).encode())

    draft_pr.write(SPEC, spec_text("draft", SPEC_BODY + "\nAlso `README.md`.\n"))
    head = draft_pr.commit("spec: name the readme")
    blob = git(draft_pr.root, "rev-parse", f"HEAD:{SPEC}")
    draft_pr.drift("demo", "--pr-body", str(body_file))

    rerun = draft_pr.drift("demo", "--rev", head).stdout
    second_section = f"<!-- studio:spec-paths {SPEC} {blob} -->\n```\n{rerun}```\n<!-- /studio:spec-paths -->\n"
    assert body_file.read_bytes().decode() == before + second_section + after


def test_a_native_launch_of_a_spec_outside_any_repository_still_launches(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "implementation_loop.toml").write_text('[gate]\ntest_command = "true"\n')
    (outside / "demo.md").write_text(spec_text("approved", LAUNCH_SPEC_BODY))
    launched = run_impl_loop(ENTRY, outside, "implementation_loop.toml", "--spec", "demo", "--unit", "demo_unit")
    assert launched.returncode == 0, launched.stderr
    assert json.loads(launched.stdout)["acceptance_criteria"] == ["Prints **demo**."]
    assert "Studio could not tell what changed since demo.md was approved" in launched.stderr


def test_a_native_run_after_a_portable_attempt_that_stopped_before_its_writer_is_a_native_run(
        project, tmp_path_factory, monkeypatch, unsuspended_engine):
    (project / ".gitignore").write_text(".studio/output/\n")
    test_portable_forge.command(project, "git", "add", ".gitignore", check=True)
    test_portable_forge.command(project, "git", "commit", "-qm", "ignore run records", check=True)
    binaries = tmp_path_factory.mktemp("bin")
    for name in ("git", "node"):
        (binaries / name).symlink_to(shutil.which(name))
    codex = binaries / "codex"
    codex.write_text("#!/bin/sh\nexit 1\n")
    codex.chmod(0o755)
    real_path = os.environ["PATH"]
    monkeypatch.setenv("PATH", str(binaries))
    stopped = test_portable_forge.cli(project, "--spec", "demo", "--writer-runtime", "codex", "--editor-runtime",
                                      "claude", entry=unsuspended_engine)
    monkeypatch.setenv("PATH", real_path)
    attempt = json.loads(stopped.stdout)
    assert stopped.returncode != 0 and attempt["failed_stage"] == "editor"
    assert Path(attempt["record"]).is_file()
    assert attempt["branch"] == git(project, "branch", "--show-current") == "impl/demo_unit"

    config = str(project / ".studio/implementation_loop.toml")
    launched = run_impl_loop(ENTRY, project, config, "--branch", "impl/demo_unit", "--unit", "demo_unit")
    assert launched.returncode == 0, launched.stderr
    assert json.loads(launched.stdout)["base_sha"] == attempt["base_sha"]
    (project / "hello.txt").write_text("demo")
    test_portable_forge.command(project, "git", "add", "hello.txt", check=True)
    test_portable_forge.command(project, "git", "commit", "-qm", "writer: demo_unit", check=True)
    completed, report = check(project)
    assert completed.returncode == 0, completed.stderr
    assert report["spec"]["grade_baseline_reason"] == (
        "native-run: the portable host left no attempt record for this launch"
    )


def test_a_handoff_rewritten_after_the_host_recorded_it_is_not_graded(project, mixed_clis, monkeypatch):
    monkeypatch.delenv("STUDIO_FORGE_PYTHON", raising=False)
    (project / ".studio/implementation_loop.toml").write_text(
        '[gate]\ntest_command = "[ -n \\"$STUDIO_FORGE_PYTHON\\" ]"\n')
    test_portable_forge.command(project, "git", "commit", "-qam", "a gate only the host passes", check=True)
    run = test_portable_forge.cli(project, "--spec", "demo", "--runtime", "claude")
    assert final_check_report(run)["spec"]["grade_baseline"] == "graded"
    handoff = project / ".studio/output/impl_loop/demo_unit/impl--demo_unit--editor.json"
    handoff.write_text(handoff.read_text() + "\n")
    _, report = check(project)
    assert report["spec"]["grade_baseline"] == "unknown"
    assert report["spec"]["grade_baseline_reason"] == (
        "no-editor-pass: the editor's handoff is not the one the host wrote"
    )


@pytest.mark.parametrize(("change", "reason"), [
    ({"status": "failed"}, "no-editor-pass: the attempt record shows no completed editor"),
    ({"host_test": {"command": "true", "passed": False, "exit_code": 1}},
     "host-test-failed: the host's own test run after the editor did not pass"),
])
def test_an_attempt_record_without_a_completed_editor_or_a_passing_host_test_is_not_graded(
        project, mixed_clis, monkeypatch, change, reason):
    monkeypatch.delenv("STUDIO_FORGE_PYTHON", raising=False)
    (project / ".studio/implementation_loop.toml").write_text(
        '[gate]\ntest_command = "[ -n \\"$STUDIO_FORGE_PYTHON\\" ]"\n')
    test_portable_forge.command(project, "git", "commit", "-qam", "a gate only the host passes", check=True)
    run = test_portable_forge.cli(project, "--spec", "demo", "--runtime", "claude")
    assert final_check_report(run)["spec"]["grade_baseline"] == "graded"
    attempt_file = Path(json.loads(run.stdout)["record"])
    attempt = json.loads(attempt_file.read_text())
    attempt["roles"]["editor"].update(change)
    attempt_file.write_text(json.dumps(attempt))
    _, report = check(project)
    assert report["spec"]["grade_baseline"] == "unknown"
    assert report["spec"]["grade_baseline_reason"] == reason


def test_a_unit_two_approved_specs_plan_reports_why_and_names_neither(spec_unit):
    spec_unit.write("specs/draft-twin.md", spec_text("approved", UNIT_SPEC_BODY))
    spec_unit.base_sha = spec_unit.commit("approve the twin as well")
    launch(spec_unit)
    build_the_unit(spec_unit)
    completed, report = check(spec_unit.repo)
    assert completed.returncode == 0, completed.stderr
    assert report["spec"]["path"] is None
    assert report["spec"]["unnamed_drift"] == []
    assert report["spec"]["reason"] == f"2 approved specs at {spec_unit.base_sha[:7]} plan this unit"
