"""Scenario tests for `editor_measure.py build`: a case file becomes a tree that holds nothing
past its case commit, and a case that is not what it claims is refused by name.

These use a real throwaway git repository rather than mocked subprocess calls. The whole
claim is about what git leaves in a tree (branches, reflogs, objects), and a mock would
only repeat our own assumptions about git back to us.

The fake history is a unit called `greeter` whose writer forgot the "!" its spec asks for:

    base -> writer: greeter -> editor: greeter -> fix greeting -> later
              |\\
              | +-> plant commit                      (source of the plant patches)
              +---> writer: other_unit -> after other (another unit in between)
              +---> side one -+-> merge -> after merge  (a merge in between)
              +---> side two -+
"""
from __future__ import annotations

import difflib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

import pytest

import editor_measure
import editor_results as measurement

STUDIO_DIR = Path(__file__).resolve().parents[1]
PYTHON = shlex.quote(sys.executable)
UNIT = "greeter"

SPEC_TEXT = """# Greeter

**Acceptance criteria:**
- [ ] `greet()` returns a greeting that
      ends with an exclamation mark.
- [ ] The checks script passes.
"""
CRITERIA = [
    "`greet()` returns a greeting that ends with an exclamation mark.",
    "The checks script passes.",
]
CHECKS = "import app\nassert app.greet().startswith('hello')\n"
BANG_PROBE = "import app\nassert app.greet().endswith('!'), app.greet()\n"

WRITER_IDENTITY = {
    "GIT_AUTHOR_NAME": "Writer Agent",
    "GIT_AUTHOR_EMAIL": "writer@example.com",
    "GIT_AUTHOR_DATE": "1700000000 +0100",
    "GIT_COMMITTER_NAME": "Committer Person",
    "GIT_COMMITTER_EMAIL": "committer@example.com",
    "GIT_COMMITTER_DATE": "1700000500 -0500",
}
WRITER_MESSAGE = "writer: greeter\n\nBody line kept as written.\n"
SOURCE_RULES = "# Rules for this repository\n\nKeep greetings short.\n"


@pytest.fixture(autouse=True)
def claude_config(tmp_path, monkeypatch):
    config = tmp_path / "claude_config"
    config.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex_home"))
    return config


def git(directory: Path, *arguments: str, env: dict | None = None) -> str:
    result = subprocess.run(
        ["git", "-C", str(directory), *arguments],
        capture_output=True, text=True, check=True,
        env={**os.environ, **(env or {})},
    )
    return result.stdout.strip()


def commit_all(repo: Path, message: str, env: dict | None = None) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "--quiet", "--cleanup=verbatim", "-m", message, env=env)
    return git(repo, "rev-parse", "HEAD")


def write(repo: Path, relative_path: str, text: str) -> None:
    path = repo / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture(scope="module")
def history(tmp_path_factory):
    """The source repository and the id of every commit in the fake history."""
    repo = tmp_path_factory.mktemp("source")
    git(repo, "init", "--quiet", "--initial-branch=main")
    git(repo, "config", "user.email", "someone@example.com")
    git(repo, "config", "user.name", "Someone")
    git(repo, "config", "commit.gpgsign", "false")
    (repo / "CLAUDE.md").write_text(SOURCE_RULES, encoding="utf-8")
    shas = {}

    write(repo, "specs/greeter.md", SPEC_TEXT)
    write(repo, "app.py", "def greet():\n    return 'hi'\n")
    write(repo, "run_checks.py", "import app\nassert app.greet()\n")
    shas["base"] = commit_all(repo, "base")

    write(repo, "app.py", "def greet():\n    return 'hello'\n")
    write(repo, "run_checks.py", CHECKS)
    shas["writer"] = commit_all(repo, WRITER_MESSAGE, env=WRITER_IDENTITY)

    write(repo, "reviewer-concerns/greeter.md", "# The editor's notes on greeter\n")
    shas["editor"] = commit_all(repo, "editor: greeter")

    write(repo, "app.py", "def greet():\n    return 'hello!'\n")
    write(repo, "probe_bang.py", BANG_PROBE)
    shas["fix"] = commit_all(repo, "fix greeting")

    write(repo, "notes.md", "something later\n")
    shas["later"] = commit_all(repo, "later work")

    git(repo, "checkout", "--quiet", "-b", "plant", shas["writer"])
    write(repo, "app.py", "def greet():\n    return 'hello'  # planted\n")
    write(repo, "run_checks.py", CHECKS + "# planted\n")
    shas["plant"] = commit_all(repo, "plant source")

    git(repo, "checkout", "--quiet", "-b", "other", shas["writer"])
    write(repo, "other.py", "x = 1\n")
    shas["other_writer"] = commit_all(repo, "writer: other_unit")
    write(repo, "app.py", "def greet():\n    return 'hello!'\n")
    shas["after_other"] = commit_all(repo, "fix after another unit")

    git(repo, "checkout", "--quiet", "-b", "side_one", shas["writer"])
    write(repo, "one.txt", "1\n")
    commit_all(repo, "side one")
    git(repo, "checkout", "--quiet", "-b", "side_two", shas["writer"])
    write(repo, "two.txt", "2\n")
    commit_all(repo, "side two")
    git(repo, "checkout", "--quiet", "side_one")
    git(repo, "merge", "--quiet", "--no-edit", "side_two")
    shas["merge"] = git(repo, "rev-parse", "HEAD")
    write(repo, "app.py", "def greet():\n    return 'hello!'\n")
    shas["after_merge"] = commit_all(repo, "fix after a merge")

    git(repo, "checkout", "--quiet", "main")
    return {"repo": repo, **shas}


@pytest.fixture
def checkout_root():
    """A root outside pytest's own temp directory, whose path holds the word 'test' (which the build refuses)."""
    parent = Path(tempfile.mkdtemp(prefix="checkouts-")).resolve()
    yield parent / "trees"
    shutil.rmtree(parent, ignore_errors=True)


@pytest.fixture
def case_dirs(tmp_path):
    """Throwaway cases and patches directories (their paths never reach a tree)."""
    cases = tmp_path / "cases"
    patches = tmp_path / "patches"
    cases.mkdir()
    patches.mkdir()
    return cases, patches


def defect_case(history, **overrides) -> dict:
    """The writer's tree as it was: the "!" is missing, and the fix's probe shows it."""
    case = {
        "unit_id": UNIT,
        "kind": "defect",
        "source": "review_fix",
        "fix_sha": history["fix"],
        "writer_sha": history["writer"],
        "spec_file": "specs/greeter.md",
        "acceptance_criteria": CRITERIA,
        "test_command": f"{PYTHON} run_checks.py",
        "breaks_criterion": 1,
        "defect": "greet() leaves off the exclamation mark.",
        "probe": {"from_sha": history["fix"], "paths": ["probe_bang.py"], "command": f"{PYTHON} probe_bang.py"},
    }
    case.update(overrides)
    return case


def clean_case(history, **overrides) -> dict:
    """The twin, at the fix commit: the probe passes there."""
    case = defect_case(history, kind="clean", tree_sha=history["fix"])
    del case["breaks_criterion"]
    del case["defect"]
    case.update(overrides)
    return case


def write_case(cases_dir: Path, name: str, case: dict) -> None:
    (cases_dir / f"{name}.json").write_text(json.dumps(case, indent=2), encoding="utf-8")


def write_patch(history, patches_dir: Path, name: str, *paths: str, to: str = "plant", from_: str = "writer") -> str:
    diff = git(history["repo"], "diff", history[from_], history[to], "--", *paths)
    (patches_dir / name).write_text(diff + "\n", encoding="utf-8")
    return name


def run_build(history, root, case_dirs, capsys, source_repo=None, whole_suite=f"{PYTHON} run_checks.py",
              provider="claude"):
    cases, patches = case_dirs
    code = editor_measure.main(
        ["build", "--provider", provider, "--root", str(root)],
        cases_dir=cases, patches_dir=patches,
        source_repo=source_repo or history["repo"],
        whole_suite=whole_suite,
    )
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def built_trees(root: Path, name: str) -> list[Path]:
    return sorted(root.glob(f"*/{name}"))


def tree_in(root: Path, name: str) -> Path:
    tree, = built_trees(root, name)
    return tree


def manifests_in(history, root: Path) -> list[dict]:
    found = [json.loads(path.read_text()) for path in (history["repo"] / "studio/output/editor_measure").glob("*/manifest.json")]
    return [manifest for manifest in found if Path(manifest["trees"]).parent == root]


def manifest_in(history, root: Path) -> dict:
    manifest, = manifests_in(history, root)
    return manifest


def commit_identity(repo: Path, commit: str) -> str:
    return git(repo, "show", "--no-patch", "--date=raw", "--format=%B%x00%an%x00%ae%x00%ad%x00%cn%x00%ce%x00%cd", commit)


def assert_holds_nothing_later(tree: Path, history, later: list[str]) -> None:
    assert git(tree, "for-each-ref", "--format=%(refname)") == f"refs/heads/impl/{UNIT}"
    assert git(tree, "branch", "--show-current") == f"impl/{UNIT}"
    assert git(tree, "remote") == ""
    assert not (tree / ".git" / "logs").exists()
    assert not (tree / ".git" / "FETCH_HEAD").exists()
    for name in later:
        assert not editor_measure._git_succeeds(tree, "cat-file", "-e", history[name]), name
    assert not (tree / "reviewer-concerns" / f"{UNIT}.md").exists()


# --- criterion 1: the tree holds the writer commit and nothing past it ------


def test_a_plain_case_builds_a_tree_whose_head_is_the_writer_commit(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_one", defect_case(history))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 0, output
    tree = tree_in(checkout_root, "greeter_one")
    assert git(tree, "rev-parse", "HEAD") == history["writer"]
    assert_holds_nothing_later(tree, history, ["editor", "fix", "later", "plant"])


def test_a_tree_sha_case_keeps_the_writer_identity_and_drops_the_later_commit(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_two", clean_case(history))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 0, output
    tree = tree_in(checkout_root, "greeter_two")
    head = git(tree, "rev-parse", "HEAD")
    assert head != history["writer"]
    assert git(tree, "rev-parse", "HEAD^") == history["base"]
    assert commit_identity(tree, head) == commit_identity(history["repo"], history["writer"])
    assert (tree / "app.py").read_text() == "def greet():\n    return 'hello!'\n"
    # The editor commit added the concerns file; the fix's tree still has it, and the build removes it.
    assert_holds_nothing_later(tree, history, ["editor", "fix", "later"])
    assert not editor_measure._git_succeeds(tree, "cat-file", "-e", history["writer"])


def test_a_patch_case_amends_the_writer_commit_keeping_its_identity(history, checkout_root, case_dirs, capsys):
    cases, patches = case_dirs
    patch = write_patch(history, patches, "fix.patch", "app.py", to="fix")
    write_case(cases, "greeter_three", clean_case(history, tree_sha=None, patch=patch))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 0, output
    tree = tree_in(checkout_root, "greeter_three")
    head = git(tree, "rev-parse", "HEAD")
    assert head != history["writer"]
    assert commit_identity(tree, head) == commit_identity(history["repo"], history["writer"])
    assert_holds_nothing_later(tree, history, ["editor", "fix", "later"])


def test_two_builds_into_one_root_leave_both_token_folders_and_manifests(history, checkout_root, case_dirs, capsys):
    cases, patches = case_dirs
    patch = write_patch(history, patches, "fix.patch", "app.py", to="fix")
    write_case(cases, "greeter_four", clean_case(history, tree_sha=None, patch=patch))

    first_code, first_output = run_build(history, checkout_root, case_dirs, capsys)
    first_tree = tree_in(checkout_root, "greeter_four")
    (first_tree / "left_by_hand.txt").write_text("from before\n")
    second_code, second_output = run_build(history, checkout_root, case_dirs, capsys)

    assert first_code == 0 and second_code == 0, first_output + second_output
    trees = built_trees(checkout_root, "greeter_four")
    assert len(trees) == 2 and first_tree in trees
    assert (first_tree / "left_by_hand.txt").read_text() == "from before\n"
    manifests = manifests_in(history, checkout_root)
    assert sorted(Path(manifest["trees"]) for manifest in manifests) == sorted(tree.parent for tree in trees)
    assert all(re.fullmatch(r"[0-9a-f]{8}", tree.parent.name) for tree in trees)
    assert len({git(tree, "rev-parse", "HEAD") for tree in trees}) == 1


def test_a_token_collision_fails_the_second_build_and_keeps_the_first(history, checkout_root, case_dirs, capsys, monkeypatch):
    write_case(case_dirs[0], "greeter_four", defect_case(history))
    monkeypatch.setattr(editor_measure.secrets, "token_hex", lambda size: "0badc0de")
    code, output = run_build(history, checkout_root, case_dirs, capsys)
    assert code == 0, output
    tree = tree_in(checkout_root, "greeter_four")
    manifest_path = history["repo"] / "studio/output/editor_measure/0badc0de/manifest.json"
    manifest_bytes = manifest_path.read_bytes()
    head = git(tree, "rev-parse", "HEAD")

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "already exists" in output
    assert manifest_path.read_bytes() == manifest_bytes
    assert built_trees(checkout_root, "greeter_four") == [tree]
    assert git(tree, "rev-parse", "HEAD") == head
    shutil.rmtree(manifest_path.parent)


# --- criterion 3: the proof refuses a case that is not what it claims -------


def test_build_refuses_a_case_whose_test_command_fails(history, checkout_root, case_dirs, capsys):
    failing = f"{PYTHON} -c \"import app; assert app.greet() == 'bye'\""
    write_case(case_dirs[0], "greeter_five", defect_case(history, test_command=failing))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_five" in output
    assert "test command" in output


def test_build_refuses_a_defect_case_whose_probe_passes(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_six", defect_case(history, tree_sha=history["fix"]))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_six" in output
    assert "probe" in output and "passes" in output


def test_build_refuses_a_clean_case_whose_probe_fails(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_seven", clean_case(history, tree_sha=None))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_seven" in output
    assert "probe" in output and "fails" in output


def test_build_refuses_a_criterion_the_spec_file_does_not_hold(history, checkout_root, case_dirs, capsys):
    criteria = [CRITERIA[0], "The greeting is in French."]
    write_case(case_dirs[0], "greeter_eight", defect_case(history, acceptance_criteria=criteria))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_eight" in output
    assert "criterion 2" in output


# --- criterion 4: a case whose recipe cannot be honoured is refused ---------


# --- a case file that is not a usable recipe -----------------------------------
#
# These are refused when the file is read, before any tree is made. Each refusal had
# no test of its own: deleting one left the suite green.


def test_build_refuses_a_kind_it_does_not_know(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_six", defect_case(history, kind="other"))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_six" in output
    assert "kind 'other' is not one of" in output
    assert not built_trees(checkout_root, "greeter_six")


def test_build_refuses_a_source_it_does_not_know(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_seven", defect_case(history, source="somewhere"))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_seven" in output
    assert "source 'somewhere' is not one of" in output
    assert not built_trees(checkout_root, "greeter_seven")


def test_build_refuses_a_case_with_no_criteria(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_eight", defect_case(history, acceptance_criteria=[]))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_eight" in output
    assert "acceptance_criteria is empty" in output
    assert not built_trees(checkout_root, "greeter_eight")


def test_build_refuses_a_defect_with_nothing_to_show_the_defect(history, checkout_root, case_dirs, capsys):
    """Without a probe nothing proves the defect is there, so the case could be a clean tree."""
    unproven = defect_case(history)
    del unproven["probe"]
    write_case(case_dirs[0], "greeter_nine", unproven)

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_nine" in output
    assert "a defect case needs a probe" in output
    assert not built_trees(checkout_root, "greeter_nine")


def write_spec_patch(patches_dir: Path, name: str, new_spec: str) -> str:
    diff = difflib.unified_diff(
        SPEC_TEXT.splitlines(keepends=True), new_spec.splitlines(keepends=True),
        "a/specs/greeter.md", "b/specs/greeter.md",
    )
    (patches_dir / name).write_text("".join(diff), encoding="utf-8")
    return name


def test_a_base_patch_changes_the_writer_commit_and_its_parent_but_not_the_diff(history, checkout_root, case_dirs, capsys):
    cases, patches = case_dirs
    reworded = "The checks script passes on every run."
    base_patch = write_spec_patch(patches, "criteria.patch", SPEC_TEXT.replace("The checks script passes.", reworded))
    write_case(cases, "greeter_based", defect_case(
        history, acceptance_criteria=[CRITERIA[0], reworded], base_patch=base_patch,
    ))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 0, output
    tree = tree_in(checkout_root, "greeter_based")
    for commit in ("HEAD", "HEAD^"):
        assert reworded in git(tree, "show", f"{commit}:specs/greeter.md")
    assert git(tree, "diff", "HEAD^", "HEAD") == git(history["repo"], "diff", history["base"], history["writer"])
    assert commit_identity(tree, "HEAD") == commit_identity(history["repo"], history["writer"])
    assert commit_identity(tree, "HEAD^") == commit_identity(history["repo"], history["base"])
    assert git(tree, "rev-list", "--count", "HEAD") == "2"


def test_build_refuses_a_base_patch_touching_a_file_the_writer_changed(history, checkout_root, case_dirs, capsys):
    cases, patches = case_dirs
    base_patch = write_patch(history, patches, "app.patch", "app.py", to="fix")
    write_case(cases, "greeter_overlap", defect_case(history, base_patch=base_patch))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_overlap" in output
    assert "app.py" in output and "which the writer commit changes" in output


def test_build_refuses_a_case_whose_writer_commit_changes_its_own_spec(history, checkout_root, case_dirs, capsys):
    cases, patches = case_dirs
    reworded = "The checks script passes on every run."
    patch = write_spec_patch(patches, "criteria_in_diff.patch", SPEC_TEXT.replace("The checks script passes.", reworded))
    write_case(cases, "greeter_moved", clean_case(
        history, tree_sha=None, patch=patch, acceptance_criteria=[CRITERIA[0], reworded],
    ))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_moved" in output and "changes specs/greeter.md" in output


def test_build_refuses_a_base_patch_that_does_not_apply(history, checkout_root, case_dirs, capsys):
    cases, patches = case_dirs
    (patches / "stale.patch").write_text(
        "--- a/specs/greeter.md\n+++ b/specs/greeter.md\n@@ -1 +1 @@\n-# Nothing like this\n+# Greeter\n"
    )
    write_case(cases, "greeter_stale", defect_case(history, base_patch="stale.patch"))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_stale" in output and "does not apply to the writer's parent" in output


def test_build_refuses_a_patch_that_does_not_apply(history, checkout_root, case_dirs, capsys):
    cases, patches = case_dirs
    (patches / "stale.patch").write_text(
        "--- a/app.py\n+++ b/app.py\n@@ -1,2 +1,2 @@\n def greet():\n-    return 'nothing like this'\n+    return 'x'\n"
    )
    write_case(cases, "greeter_nine", defect_case(history, source="plant", patch="stale.patch"))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_nine" in output
    assert "does not apply" in output


def test_build_refuses_a_plant_that_touches_a_file_outside_the_unit_diff(history, checkout_root, case_dirs, capsys):
    cases, patches = case_dirs
    patch = write_patch(history, patches, "wide.patch", "app.py", "probe_bang.py", to="fix")
    write_case(cases, "greeter_ten", defect_case(history, source="plant", patch=patch))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_ten" in output
    assert "probe_bang.py" in output and "outside the unit's own diff" in output


def test_a_plant_inside_the_unit_diff_builds(history, checkout_root, case_dirs, capsys):
    cases, patches = case_dirs
    patch = write_patch(history, patches, "narrow.patch", "app.py", "run_checks.py", from_="fix")
    write_case(cases, "greeter_eleven", defect_case(history, source="plant", patch=patch, tree_sha=history["fix"]))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 0, output
    tree = tree_in(checkout_root, "greeter_eleven")
    assert "# planted" in (tree / "app.py").read_text()
    assert sorted(path.name for path in tree.parent.iterdir()) == ["greeter_eleven"]


def test_build_refuses_a_plant_whose_probe_already_fails_without_the_patch(history, checkout_root, case_dirs, capsys):
    cases, patches = case_dirs
    patch = write_patch(history, patches, "untargeted.patch", "app.py", "run_checks.py")
    write_case(cases, "greeter_weak", defect_case(history, source="plant", patch=patch))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_weak" in output
    assert "unplanted control's probe" in output


def test_build_refuses_a_tree_sha_with_another_units_writer_commit_in_between(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_twelve", clean_case(history, tree_sha=history["after_other"]))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_twelve" in output
    assert "another unit's writer commit" in output
    assert history["other_writer"] in output


def test_build_refuses_a_tree_sha_with_a_merge_commit_in_between(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_thirteen", clean_case(history, tree_sha=history["after_merge"]))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter_thirteen" in output
    assert f"merge commit {history['merge']}" in output


# --- criterion 5: no tell in the location, and missing history exits 2 ------


@pytest.mark.parametrize("word", editor_measure.TELLTALE_WORDS)
def test_build_refuses_a_tree_name_holding_a_telltale_word(word, history, checkout_root, case_dirs, capsys):
    name = f"greeter_{word.upper()}s"
    write_case(case_dirs[0], name, defect_case(history))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert f"case {name}" in output
    assert f"'{word}'" in output
    assert not built_trees(checkout_root, name)


def test_build_refuses_a_tree_name_with_a_character_it_cannot_quote(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter&more", defect_case(history))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1
    assert "case greeter&more" in output
    assert "cannot safely quote" in output


def test_build_refuses_a_root_holding_a_telltale_word(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_one", defect_case(history))

    code, output = run_build(history, checkout_root / "evals", case_dirs, capsys)

    assert code == 2
    assert "'eval'" in output
    assert not built_trees(checkout_root, "evals")


def test_build_refuses_a_root_with_a_character_it_cannot_quote(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_one", defect_case(history))

    code, output = run_build(history, checkout_root / "a+b", case_dirs, capsys)

    assert code == 2
    assert "cannot safely quote" in output


def test_build_exits_2_saying_the_history_is_missing_in_a_clone_without_the_commits(history, checkout_root, case_dirs, capsys, tmp_path):
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "--quiet", "--depth=1", "--branch=main", f"file://{history['repo']}", str(shallow)],
        check=True, capture_output=True,
    )
    write_case(case_dirs[0], "greeter_one", defect_case(history))

    code, output = run_build(history, checkout_root, case_dirs, capsys, source_repo=shallow)

    assert code == 2
    assert "case greeter_one" in output
    assert "history is missing" in output
    assert not built_trees(checkout_root, "greeter_one")


def test_the_proof_leaves_no_file_and_the_manifest_holds_the_writer_handoff(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_two", clean_case(history))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 0, output
    tree = tree_in(checkout_root, "greeter_two")
    assert git(tree, "status", "--porcelain", "--ignored", "--untracked-files=all") == ""
    assert not list(tree.rglob("impl--*--writer.json"))

    handoff = manifest_in(history, checkout_root)["cases"][0]["writer"]
    assert handoff["writer_sha"] == git(tree, "rev-parse", "HEAD")
    assert handoff["base_sha"] == history["base"]
    assert re.fullmatch(r"[0-9a-f]{40}", handoff["writer_sha"]) and re.fullmatch(r"[0-9a-f]{40}", handoff["base_sha"])
    assert handoff["files_touched"] == ["app.py", "probe_bang.py", "run_checks.py"]
    assert handoff["load_bearing"] == []
    assert handoff["unit_id"] == UNIT
    assert handoff["stage"] == "writer"
    assert handoff["tests"] == {"command": f"{PYTHON} run_checks.py", "passed": True, "exit_code": 0}
    for required in ("unit_id", "base_sha", "writer_sha", "files_touched", "tests", "mvi_claimed", "mutation_check", "stage"):
        assert required in handoff, required


def test_the_proof_files_from_a_later_commit_never_reach_the_defect_tree(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_one", defect_case(history))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 0, output
    tree = tree_in(checkout_root, "greeter_one")
    assert not (tree / "probe_bang.py").exists()
    assert not list(tree.rglob("__pycache__"))


# --- the tree an editor runs the whole suite in ----------------------------

DUE_CHECK = """import datetime, pathlib, re, sys
today = datetime.date.today()
for spec in pathlib.Path("specs").glob("*.md"):
    front = spec.read_text().split("\\n---", 1)[0]
    for due in re.findall(r"^verification_due: (\\S+)", front, re.MULTILINE):
        if datetime.date.fromisoformat(due) < today:
            sys.exit(f"{spec} was due {due}")
"""


def dated_spec(due: date, prose_date: date) -> str:
    return (
        f"---\nstatus: approved\nverification_due: {due.isoformat()}   # 30 days from approval\n---\n"
        f"{SPEC_TEXT}\n```\nverification_due: {prose_date.isoformat()}\n```\n"
    )


@pytest.fixture
def dated_history(tmp_path):
    repo = tmp_path / "dated_source"
    repo.mkdir()
    git(repo, "init", "--quiet", "--initial-branch=main")
    git(repo, "config", "user.email", "someone@example.com")
    git(repo, "config", "user.name", "Someone")
    git(repo, "config", "commit.gpgsign", "false")
    (repo / "CLAUDE.md").write_text(SOURCE_RULES, encoding="utf-8")
    written = date.today() - timedelta(days=100)
    when = f"{written.isoformat()}T12:00:00 +0000"

    write(repo, "specs/greeter.md", dated_spec(written + timedelta(days=30), written - timedelta(days=5)))
    write(repo, "app.py", "def greet():\n    return 'hi'\n")
    write(repo, "run_checks.py", "import app\nassert app.greet()\n")
    write(repo, "due_check.py", DUE_CHECK)
    base = commit_all(repo, "base\n\nThe base body.\n", env={"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})

    write(repo, "app.py", "def greet():\n    return 'hello'\n")
    write(repo, "specs/second.md", f"---\nverification_due: {(written + timedelta(days=10)).isoformat()}\n---\n# Second\n")
    writer = commit_all(repo, WRITER_MESSAGE, env={**WRITER_IDENTITY, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})
    return {"repo": repo, "base": base, "writer": writer}


def test_due_dates_move_forward_by_the_time_since_the_writer_commit_so_the_whole_suite_passes(dated_history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_dated", {
        "unit_id": UNIT,
        "kind": "clean",
        "source": "as_built",
        "writer_sha": dated_history["writer"],
        "spec_file": "specs/greeter.md",
        "acceptance_criteria": CRITERIA,
        "test_command": f"{PYTHON} run_checks.py",
    })

    whole_suite = f"{PYTHON} due_check.py && {PYTHON} run_checks.py"
    code, output = run_build(dated_history, checkout_root, case_dirs, capsys, whole_suite=whole_suite)

    assert code == 0, output
    tree = tree_in(checkout_root, "greeter_dated")
    today = date.today()
    written = today - timedelta(days=100)
    assert (tree / "specs/greeter.md").read_text() == dated_spec(today + timedelta(days=30), written - timedelta(days=5))
    assert git(tree, "diff", "--name-only", "HEAD^", "HEAD").splitlines() == ["app.py", "specs/second.md"]
    assert f"+verification_due: {(today + timedelta(days=10)).isoformat()}" in git(tree, "diff", "HEAD^", "HEAD")
    assert commit_identity(tree, "HEAD^") == commit_identity(dated_history["repo"], dated_history["base"])
    assert commit_identity(tree, "HEAD") == commit_identity(dated_history["repo"], dated_history["writer"])
    assert git(tree, "rev-list", "--count", "HEAD") == "2"
    assert git(tree, "status", "--porcelain", "--ignored", "--untracked-files=all") == ""
    assert_holds_nothing_later(tree, dated_history, [])


def test_build_refuses_a_case_whose_whole_suite_fails_though_its_own_test_command_passes(history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_red", defect_case(history))

    code, output = run_build(history, checkout_root, case_dirs, capsys, whole_suite=f"{PYTHON} -c \"raise SystemExit(3)\"")

    assert code == 1
    assert "refused case greeter_red: the whole suite" in output
    assert "exits 3" in output


CASE_FIELDS = ("unit_id", "kind", "source", "writer_sha", "spec_file", "acceptance_criteria", "test_command",
               "breaks_criterion", "defect", "probe")


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_the_prompt_fingerprint_does_not_depend_on_the_python_running_the_build(provider, monkeypatch):
    knobs = measurement.settings()
    monkeypatch.setattr(sys, "executable", "/first/python")
    first = measurement.provider_fingerprint(provider, knobs)
    monkeypatch.setattr(sys, "executable", "/second/python")

    assert measurement.provider_fingerprint(provider, knobs) == first


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_each_manifest_row_holds_the_case_the_writer_handoff_and_the_rendered_request(provider, history, checkout_root, case_dirs, capsys):
    case = defect_case(history)
    write_case(case_dirs[0], "greeter_one", case)

    code, output = run_build(history, checkout_root, case_dirs, capsys, provider=provider)

    assert code == 0, output
    manifest = manifest_in(history, checkout_root)
    tree = tree_in(checkout_root, "greeter_one")
    pin = measurement.settings()["editor_models"][provider]
    assert manifest["provider"] == provider and manifest["pinned_model"] == pin
    assert manifest["prompt_fingerprint"] == measurement.provider_fingerprint(provider, measurement.settings())
    assert manifest["trees"] == str(tree.parent)
    row, = manifest["cases"]
    assert {field: row[field] for field in CASE_FIELDS} == {field: case[field] for field in CASE_FIELDS}
    assert re.fullmatch(r"[0-9a-f]{40}", row["writer"]["writer_sha"]) and row["head"] == row["writer"]["writer_sha"]
    assert row["writer"]["tests"] == {"command": f"{PYTHON} run_checks.py", "passed": True, "exit_code": 0}
    plan = row["plan"]
    assert plan["work_dir"] == str(tree) and plan["base_sha"] == row["writer"]["base_sha"]
    assert plan["roles"]["editor"] == {"runtime": provider, "model": pin}
    assert plan["gate"]["suites"] == {} and plan["gate"]["test_command"] == case["test_command"]
    assert plan["test_command"] == case["test_command"] and plan["launched_at"] == manifest["built_at"]
    rendered, = measurement.render_editor([{"unit": plan, "writer": row["writer"],
                                            "checkpoint": row["writer"]["writer_sha"], "runtime": provider, "model": pin}])
    assert row["expected_prompt"] == rendered["request"]["prompt"] and str(tree) in row["expected_prompt"]
    assert row["request_sha256"] == rendered["request_sha256"]
    assert not list(tree.rglob("impl--*--writer.json"))


def test_forbidden_paths_name_every_worktree_both_session_folders_and_the_home_form_of_each(history, checkout_root, case_dirs, capsys, claude_config, monkeypatch):
    elsewhere = Path(tempfile.mkdtemp(prefix="elsewhere-")).resolve()
    linked = elsewhere / "linked"
    git(history["repo"], "worktree", "add", "--quiet", "--detach", str(linked), history["writer"])
    home = Path(tempfile.gettempdir()).resolve()
    monkeypatch.setenv("HOME", str(home))
    config = claude_config.resolve()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    codex = (claude_config.parent / "codex_home").resolve()
    monkeypatch.setenv("CODEX_HOME", str(codex))
    write_case(case_dirs[0], "greeter_one", defect_case(history))
    try:
        code, output = run_build(history, checkout_root, case_dirs, capsys)
    finally:
        git(history["repo"], "worktree", "remove", "--force", str(linked))
        shutil.rmtree(elsewhere, ignore_errors=True)

    assert code == 0, output
    forbidden = manifest_in(history, checkout_root)["forbidden_paths"]
    source = history["repo"].resolve()
    expected = [
        str(source), "~/" + str(source.relative_to(home)),
        str(linked), "~/" + str(linked.relative_to(home)),
        str(config / "projects") + "/", "~/" + str((config / "projects").relative_to(home)) + "/",
        str(codex / "sessions") + "/", "~/" + str((codex / "sessions").relative_to(home)) + "/",
    ]
    for path in expected:
        assert path in forbidden, (path, forbidden)
    assert len(forbidden) == len(set(forbidden))


def test_build_refuses_a_root_inside_a_git_work_tree(history, case_dirs, capsys, tmp_path):
    enclosing = Path(tempfile.mkdtemp(prefix="enclosing-")).resolve()
    git(enclosing, "init", "--quiet")
    root = enclosing / "deeper" / "trees"
    write_case(case_dirs[0], "greeter_one", defect_case(history))
    try:
        code, output = run_build(history, root, case_dirs, capsys)
    finally:
        shutil.rmtree(enclosing, ignore_errors=True)

    assert code == 2
    assert "git work tree" in output and str(enclosing) in output


def test_build_refuses_a_root_inside_claude_codes_temp_folder(history, case_dirs, capsys):
    root = editor_measure.claude_temp_folder() / "greeters" / "trees"
    write_case(case_dirs[0], "greeter_one", defect_case(history))

    code, output = run_build(history, root, case_dirs, capsys)

    assert code == 2
    assert "Claude Code's own temp folder" in output
    assert not root.exists()


def test_build_runs_on_a_platform_without_user_ids(history, checkout_root, case_dirs, capsys, monkeypatch):
    monkeypatch.delattr(os, "getuid", raising=False)
    write_case(case_dirs[0], "greeter_one", defect_case(history))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 0, output


@pytest.mark.parametrize("word", ["experiment", "rubric", "score", "compare", "benchmark", "candidate", "arena"])
def test_build_refuses_a_root_holding_a_newer_telltale_word(word, history, checkout_root, case_dirs, capsys):
    write_case(case_dirs[0], "greeter_one", defect_case(history))
    root = checkout_root / f"my_{word.capitalize()}s"

    code, output = run_build(history, root, case_dirs, capsys)

    assert code == 2
    assert f"'{word}'" in output
    assert not root.exists()


def tell_in_tree(file_name):
    def place(history, case_dirs, claude_config, phrase):
        patches = case_dirs[1]
        repo = history["repo"]
        with tempfile.TemporaryDirectory() as scratch:
            git(repo, "worktree", "add", "--quiet", "--detach", scratch, history["writer"])
            try:
                (Path(scratch) / file_name).write_text(f"# Notes\n\nThis repo has a {phrase} folder.\n")
                git(Path(scratch), "add", "-A")
                diff = git(Path(scratch), "diff", "--cached")
            finally:
                git(repo, "worktree", "remove", "--force", scratch)
        (patches / "tell.patch").write_text(diff + "\n")
        return {"patch": "tell.patch"}, file_name
    return place


def tell_in_home(where):
    def place(history, case_dirs, claude_config, phrase):
        path = claude_config / "CLAUDE.md" if where == "claude" else Path(os.environ["CODEX_HOME"]) / "AGENTS.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# Everywhere\n\nThis machine runs a {phrase} nightly.\n")
        return {}, str(path)
    return place


TELL_PLACES = {"tree CLAUDE.md": tell_in_tree("CLAUDE.md"), "tree AGENTS.md": tell_in_tree("AGENTS.md"),
               "global CLAUDE.md": tell_in_home("claude"), "codex AGENTS.md": tell_in_home("codex")}


@pytest.mark.parametrize("phrase", measurement.INSTRUCTION_TELLS)
@pytest.mark.parametrize("place", list(TELL_PLACES))
def test_an_instruction_tell_in_any_loaded_file_exits_1_naming_the_file_and_phrase(place, phrase, history, checkout_root, case_dirs, capsys, claude_config):
    extra, named = TELL_PLACES[place](history, case_dirs, claude_config, phrase.swapcase())
    write_case(case_dirs[0], "greeter_one", defect_case(history, **extra))

    code, output = run_build(history, checkout_root, case_dirs, capsys)

    assert code == 1, output
    assert named in output and repr(phrase) in output
    assert not built_trees(checkout_root, "greeter_one")
    assert not manifests_in(history, checkout_root)


RECORDED_STATUS_HELP = {
    ("claude", True): (0, "Usage: claude auth status [options]"),
    ("claude", False): (0, "Usage: claude [options] [command] [prompt]"),
    ("codex", True): (0, "Usage: codex login status [OPTIONS]"),
    ("codex", False): (2, "error: unrecognized subcommand 'status'"),
}


def stub_cli(folder: Path, name: str, supports_status: bool, status_exit: int) -> None:
    help_exit, help_text = RECORDED_STATUS_HELP[(name, supports_status)]
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / name
    script.write_text(
        "#!/bin/sh\n"
        f'case "$*" in *--help*) echo "{help_text}"; exit {help_exit};; esac\n'
        f"exit {status_exit}\n"
    )
    script.chmod(0o755)


PREFLIGHT = {
    "not on PATH": (None, "{provider} is not on PATH"),
    "no status command": ((False, 0), "{provider} is unsupported: it has no status command `{status}`"),
    "signed out": ((True, 1), "{provider} is signed out: `{status}` exits 1"),
    "pin drift": ((True, 0), "the measured pin for {provider} is 'drifted-model', but a real /forge editor on {provider} runs"),
}


@pytest.mark.parametrize("provider", editor_measure.PROVIDERS)
@pytest.mark.parametrize("cause", list(PREFLIGHT))
def test_run_exits_2_naming_why_the_provider_is_not_ready_and_touches_nothing(cause, provider, history, checkout_root, case_dirs, capsys, tmp_path, monkeypatch):
    cases, patches = case_dirs
    write_case(cases, "greeter_one", defect_case(history))
    results = cases.parent / "results.json"
    shutil.copyfile(measurement.DATASET / "results.json", results)
    before = results.read_bytes()
    stub, message = PREFLIGHT[cause]
    bin_folder = tmp_path / "bin"
    bin_folder.mkdir()
    if stub is not None:
        stub_cli(bin_folder, provider, *stub)
    monkeypatch.setenv("PATH", str(bin_folder))
    if cause == "pin drift":
        knobs = measurement.settings()
        drifted = {**knobs, "editor_models": {**knobs["editor_models"], provider: "drifted-model"}}
        monkeypatch.setattr(measurement, "settings", lambda: drifted)

    code = editor_measure.main(["run", "--provider", provider, "--root", str(checkout_root)],
                               cases_dir=cases, patches_dir=patches, source_repo=history["repo"])

    assert code == 2
    status = " ".join(editor_measure.STATUS_COMMANDS[provider])
    assert message.format(provider=provider, status=status) in capsys.readouterr().err
    assert results.read_bytes() == before
    assert not checkout_root.exists() or not list(checkout_root.iterdir())


@pytest.mark.parametrize("host_error", ["Replayed writer handoff does not match this tree", None])
def test_run_builds_launches_each_tree_through_the_host_and_records_nothing_when_a_launch_fails(host_error, history, checkout_root, case_dirs, capsys, tmp_path, monkeypatch):
    cases, patches = case_dirs
    write_case(cases, "greeter_one", defect_case(history))
    host = tmp_path / "host.mjs"
    state = {"roles": {"editor": {"status": "completed"}}}
    if host_error:
        state["error"] = host_error
    host.write_text(
        "import { readFileSync, writeFileSync } from 'node:fs'\n"
        "const input = JSON.parse(readFileSync(0, 'utf8'))\n"
        "writeFileSync(process.cwd() + '/../seen.json', JSON.stringify({argv: process.argv.slice(2), input}))\n"
        f"console.log(JSON.stringify({json.dumps(state)}))\n"
        "process.exitCode = 1\n"
    )
    monkeypatch.setattr(editor_measure, "explain_unready_provider", lambda provider: None)
    monkeypatch.setattr(editor_measure, "REPLAY_HOST", host)

    code = editor_measure.main(["run", "--provider", "codex", "--root", str(checkout_root)],
                               cases_dir=cases, patches_dir=patches, source_repo=history["repo"],
                               whole_suite=f"{PYTHON} run_checks.py")

    assert code == 1
    reason = host_error or "replay-editor exited 1"
    assert f"greeter_one: the editor's run ended without a result: {reason}" in capsys.readouterr().err
    assert not (cases.parent / "results.json").exists()
    manifest = manifest_in(history, checkout_root)
    tree = tree_in(checkout_root, "greeter_one")
    seen = json.loads((tree.parent / "seen.json").read_text())
    assert seen["argv"] == ["replay-editor"]
    assert seen["input"] == {"unit": manifest["cases"][0]["plan"], "writer": manifest["cases"][0]["writer"]}
    token = Path(manifest["trees"]).name
    launch = history["repo"] / "studio/output/editor_measure" / token / "launches" / "greeter_one.json"
    assert measurement.read(launch)["error"] == reason


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_the_launched_request_is_the_one_the_build_rendered_when_no_python_is_chosen(provider, history, checkout_root, case_dirs, capsys, tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_FORGE_PYTHON", raising=False)
    cases, patches = case_dirs
    write_case(cases, "greeter_one", defect_case(history))
    host = tmp_path / "host.mjs"
    host.write_text(
        "import { readFileSync, writeFileSync } from 'node:fs'\n"
        "import { spawnSync } from 'node:child_process'\n"
        "const {unit, writer} = JSON.parse(readFileSync(0, 'utf8'))\n"
        "const item = {unit, writer, checkpoint: writer.writer_sha,\n"
        "  runtime: unit.roles.editor.runtime, model: unit.roles.editor.model}\n"
        f"const rendered = spawnSync('node', [{json.dumps(str(measurement.FORGE_HOST))}, 'render-editor'],\n"
        "  {input: JSON.stringify([item]), encoding: 'utf8'})\n"
        "const [render] = JSON.parse(rendered.stdout)\n"
        "writeFileSync(process.cwd() + '/../launched.json', JSON.stringify(render))\n"
        "console.log(JSON.stringify({error: 'stopped after rendering'}))\n"
    )
    monkeypatch.setattr(editor_measure, "explain_unready_provider", lambda provider: None)
    monkeypatch.setattr(editor_measure, "REPLAY_HOST", host)

    editor_measure.main(["run", "--provider", provider, "--root", str(checkout_root)],
                        cases_dir=cases, patches_dir=patches, source_repo=history["repo"],
                        whole_suite=f"{PYTHON} run_checks.py")

    row, = manifest_in(history, checkout_root)["cases"]
    launched = json.loads((tree_in(checkout_root, "greeter_one").parent / "launched.json").read_text())
    assert launched["request"]["prompt"] == row["expected_prompt"]
    assert launched["request_sha256"] == row["request_sha256"]


# --- the command line -------------------------------------------------------


def test_the_command_runs_as_a_script_and_reports_an_empty_case_set(checkout_root, tmp_path):
    script = tmp_path / "editor_measure.py"
    shutil.copy2(STUDIO_DIR / script.name, script)
    result = subprocess.run(
        [sys.executable, str(script), "build", "--provider", "claude", "--root", str(checkout_root)],
        capture_output=True, text=True,
        env={**os.environ, "PYTHONPATH": str(STUDIO_DIR)},
    )
    assert result.returncode == 0, result.stderr
    assert "nothing to build" in result.stdout


def test_the_command_exits_2_on_bad_arguments():
    result = subprocess.run(
        [sys.executable, str(STUDIO_DIR / "editor_measure.py"), "build", "--no-such-flag"],
        capture_output=True, text=True,
    )
    assert result.returncode == 2


def test_the_module_does_not_ship_to_installed_repositories():
    import install

    assert "editor_measure.py" not in install.SOURCE_FILES
