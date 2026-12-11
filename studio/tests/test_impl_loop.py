#!/usr/bin/env python3
import dataclasses
import json
import os
import string
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from config_loading import tomllib
from impl_loop import (
    BRANCH_DIRTY_TREE,
    BRANCH_PROTECTED,
    BRANCH_WRONG,
    BranchError,
    LoopConfig,
    LoopConfigError,
    PROFILES,
    STACK_MARKERS,
    STUDIO_ROOT,
    VALID_MANDATES,
    VALID_READ_SCOPES,
    WORK_DIR_DIFFERENT_REPO,
    WORK_DIR_MISSING,
    WORK_DIR_NOT_A_WORKTREE,
    WorkDirError,
    WORK_DIR_UNQUOTABLE,
    _ALLOWED,
    _ALLOWED_SUMMARY,
    _KNOWN_BAD,
    _cli,
    _detected_line,
    _git_common_dir,
    _no_test_command_message,
    detect_stacks,
    explain_unquotable_path,
    load_knobs,
    load_loop_config,
    resolve_profile,
    runtime_knobs,
    validate_branch,
    validate_work_dir,
)


@pytest.fixture(autouse=True)
def _ignore_ambient_artifact_root(monkeypatch, tmp_path_factory):
    monkeypatch.delenv("STUDIO_ARTIFACT_ROOT", raising=False)
    monkeypatch.delenv("STUDIO_PROJECT_ROOT", raising=False)
    monkeypatch.chdir(tmp_path_factory.mktemp("neutral-cwd"))


_GATE = '[gate]\ntest_command = "make test"\n\n'


def _write_toml(text: str) -> Path:
    with tempfile.NamedTemporaryFile(mode="w", suffix=".toml", delete=False) as f:
        f.write(text)
        return Path(f.name)


def _python_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text('[project]\nname = "fixture"\n')
    return root


def _node_repo(root: Path, package: dict) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "package.json").write_text(json.dumps(package))
    return root


def test_a_bare_loop_config_is_refused_rather_than_gating_on_a_literal():
    with pytest.raises(TypeError, match="test_command"):
        LoopConfig()  # type: ignore[call-arg]

    assert LoopConfig(test_command="").test_command == ""


def test_loop_config_gate_defaults_are_empty():
    config = LoopConfig(test_command="make test")
    assert config.static_checks == []
    assert config.require_mutation_check is False
    assert config.mutation_command == ""
    assert config.observe_command == ""


def test_loop_config_defaults_match_spec():
    config = LoopConfig(test_command="make test")
    assert config.deliver_on_gate_fail is True
    assert config.mandate == "contrarian"
    assert config.read_scope == "touched+importers"
    assert config.output_budget == 400
    assert config.editor_enabled is True


def test_loop_config_off_mandate_disables_editor():
    config = LoopConfig(test_command="make test", mandate="off")
    assert config.editor_enabled is False


def test_loop_config_invalid_mandate():
    with pytest.raises(ValueError, match="mandate"):
        LoopConfig(test_command="make test", mandate="bogus")
    assert "contrarian" in VALID_MANDATES
    assert "off" in VALID_MANDATES


def test_loop_config_invalid_output_budget_type():
    with pytest.raises(ValueError, match="output_budget"):
        LoopConfig(test_command="make test", output_budget="lots")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="output_budget"):
        LoopConfig(test_command="make test", output_budget=True)  # type: ignore[arg-type]


def test_loop_config_invalid_static_checks_type():
    with pytest.raises(ValueError, match="static_checks"):
        LoopConfig(test_command="make test", static_checks="ruff")  # type: ignore[arg-type]


def test_loop_config_invalid_mutation_command_type():
    with pytest.raises(ValueError, match="mutation_command"):
        LoopConfig(test_command="make test", mutation_command=["mutmut"])  # type: ignore[arg-type]


def test_loop_config_invalid_read_scope():
    with pytest.raises(ValueError, match="read_scope"):
        LoopConfig(test_command="make test", read_scope="everything")
    assert "touched+importers" in VALID_READ_SCOPES


def test_loop_config_invalid_bool_fields():
    with pytest.raises(ValueError, match="deliver_on_gate_fail"):
        LoopConfig(test_command="make test", deliver_on_gate_fail="yes")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="require_mutation_check"):
        LoopConfig(test_command="make test", require_mutation_check="no")  # type: ignore[arg-type]


def test_load_loop_config_valid():
    config_path = _write_toml("""
[loop]
deliver_on_gate_fail = false

[gate]
test_command = "python -m pytest tests/ -q"
static_checks = ["ruff check {paths}", "mypy {paths}"]
require_mutation_check = false

[editor]
mandate = "off"
read_scope = "touched"
output_budget = 250
""")
    try:
        config = load_loop_config(config_path)
        assert config.deliver_on_gate_fail is False
        assert config.test_command == "python -m pytest tests/ -q"
        assert config.static_checks == ["ruff check {paths}", "mypy {paths}"]
        assert config.require_mutation_check is False
        assert config.mandate == "off"
        assert config.read_scope == "touched"
        assert config.output_budget == 250
    finally:
        config_path.unlink()


def test_load_loop_config_partial_inherits_defaults():
    config_path = _write_toml("""
[gate]
test_command = "make test"

[editor]
output_budget = 999
""")
    try:
        config = load_loop_config(config_path)
        assert config.output_budget == 999
        assert config.mandate == "contrarian"
        assert config.deliver_on_gate_fail is True
        assert config.static_checks == []
        assert config.require_mutation_check is False
        assert config.mutation_command == ""
        assert config.observe_command == ""
    finally:
        config_path.unlink()


def test_load_loop_config_reads_observe_command():
    config_path = _write_toml("""
[gate]
test_command = "make test"
observe_command = "scripts/capture.sh"
""")
    try:
        config = load_loop_config(config_path)
        assert config.observe_command == "scripts/capture.sh"
    finally:
        config_path.unlink()


def test_load_loop_config_empty_observe_command_is_not_refused():
    config_path = _write_toml("""
[gate]
test_command = "make test"
observe_command = ""
""")
    try:
        config = load_loop_config(config_path)
        assert config.observe_command == ""
    finally:
        config_path.unlink()


def test_load_loop_config_rejects_non_string_observe_command():
    config_path = _write_toml("""
[gate]
test_command = "make test"
observe_command = 42
""")
    try:
        with pytest.raises(ValueError, match="gate.observe_command"):
            load_loop_config(config_path)
    finally:
        config_path.unlink()


def test_load_loop_config_explicit_missing_path_raises():
    with pytest.raises(FileNotFoundError):
        load_loop_config(Path("/nonexistent/implementation_loop.toml"))


def test_load_loop_config_with_no_file_anywhere_refuses():
    with tempfile.TemporaryDirectory() as tmp:
        with pytest.raises(LoopConfigError) as excinfo:
            load_loop_config(studio_root=Path(tmp))

        message = str(excinfo.value)
        assert str(Path(tmp) / ".studio" / "implementation_loop.toml") in message
        assert "there is no file at that path." in message
        assert "skip" not in message.lower()


def test_load_loop_config_invalid_toml():
    config_path = _write_toml("invalid toml [[[")
    try:
        with pytest.raises(ValueError, match="Invalid TOML"):
            load_loop_config(config_path)
    finally:
        config_path.unlink()


@pytest.mark.parametrize("table", ["loop", "gate", "editor"])
def test_load_loop_config_non_table_value_names_the_table(table):
    config_path = _write_toml(f'{table} = "not a table"\n')
    try:
        with pytest.raises(ValueError, match=f"'{table}' must be a table/dict"):
            load_loop_config(config_path)
    finally:
        config_path.unlink()


def test_load_loop_config_plain_source_dir_is_not_an_installed_snapshot(tmp_path):
    source = _python_repo(tmp_path / "checkout" / "source")
    (source / ".studio").mkdir(parents=True)
    (source / ".studio" / "implementation_loop.toml").write_text(
        _GATE + "[editor]\noutput_budget = 111\n"
    )
    (tmp_path / ".studio").mkdir()
    (tmp_path / ".studio" / "implementation_loop.toml").write_text(
        _GATE + "[editor]\noutput_budget = 222\n"
    )

    assert load_loop_config(studio_root=source).output_budget == 111


def test_load_loop_config_studio_override_beats_shipped_default():
    with tempfile.TemporaryDirectory() as tmp:
        root = _python_repo(Path(tmp))
        (root / ".studio").mkdir()
        (root / "config").mkdir()
        (root / "config" / "implementation_loop.toml").write_text(
            _GATE + "[editor]\noutput_budget = 400\n"
        )
        (root / ".studio" / "implementation_loop.toml").write_text(
            _GATE + "[editor]\noutput_budget = 123\n"
        )
        config = load_loop_config(studio_root=root)
        assert config.output_budget == 123


def test_load_loop_config_pinned_override_resolves_at_repo_root(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_ARTIFACT_ROOT", raising=False)
    repo = _python_repo(tmp_path / "repo")
    engine = tmp_path / "cache" / "studio"
    (engine / "config").mkdir(parents=True)
    (engine / "config" / "implementation_loop.toml").write_text(
        _GATE + "[editor]\noutput_budget = 400\n"
    )
    (repo / ".studio").mkdir()
    (repo / ".studio" / "VERSION").write_text("v1.0.0\n")
    (repo / ".studio" / "implementation_loop.toml").write_text(
        _GATE + "[editor]\noutput_budget = 42\n"
    )
    monkeypatch.chdir(repo)
    config = load_loop_config(studio_root=engine)
    assert config.output_budget == 42


def test_load_loop_config_artifact_root_env_override(tmp_path, monkeypatch):
    repo = _python_repo(tmp_path / "elsewhere")
    (repo / ".studio").mkdir(parents=True)
    (repo / ".studio" / "implementation_loop.toml").write_text(_GATE + '[editor]\nmandate = "off"\n')
    snapshot = tmp_path / "src" / ".studio" / "source"
    snapshot.mkdir(parents=True)
    monkeypatch.setenv("STUDIO_ARTIFACT_ROOT", str(repo))
    config = load_loop_config(studio_root=snapshot)
    assert config.mandate == "off"


def test_load_loop_config_falls_back_to_shipped_default():
    with tempfile.TemporaryDirectory() as tmp:
        root = _python_repo(Path(tmp))
        (root / "config").mkdir()
        (root / "config" / "implementation_loop.toml").write_text(
            _GATE + '[editor]\nmandate = "off"\n'
        )
        config = load_loop_config(studio_root=root)
        assert config.mandate == "off"


def test_explicit_path_beats_resolution_chain():
    with tempfile.TemporaryDirectory() as tmp:
        root = _python_repo(Path(tmp))
        (root / ".studio").mkdir()
        (root / ".studio" / "implementation_loop.toml").write_text(
            _GATE + "[editor]\noutput_budget = 50\n"
        )
        explicit = _write_toml(_GATE + "[editor]\noutput_budget = 777\n")
        try:
            config = load_loop_config(explicit, studio_root=root)
            assert config.output_budget == 777
        finally:
            explicit.unlink()


def test_runtime_knobs_default_config():
    knobs = runtime_knobs(LoopConfig(test_command="make test"))
    assert knobs == {
        "editor_enabled": True,
        "refusals": "allow",
        "test_command": "make test",
        "static_checks": [],
        "require_mutation_check": False,
        "mutation_command": "",
        "observe_command": "",
        "read_scope": "touched+importers",
        "output_budget": 400,
        "editor_models": {"claude": "opus", "codex": "gpt-6.2-sol"},
    }


def test_runtime_knobs_reflects_loaded_override():
    with tempfile.TemporaryDirectory() as tmp:
        root = _python_repo(Path(tmp))
        (root / ".studio").mkdir()
        (root / ".studio" / "implementation_loop.toml").write_text(
            "[gate]\n"
            'test_command = "python -m pytest tests/ -q"\n'
            'static_checks = ["ruff check {paths}", "mypy {paths}"]\n'
            "require_mutation_check = false\n"
            'observe_command = "scripts/capture.sh"\n'
            "[editor]\n"
            'mandate = "off"\n'
            'read_scope = "touched"\n'
            "output_budget = 250\n"
        )
        config = load_loop_config(studio_root=root)
        knobs = runtime_knobs(config)
        assert knobs == {
            "refusals": "allow",
            "editor_enabled": False,
            "test_command": "python -m pytest tests/ -q",
            "static_checks": ["ruff check {paths}", "mypy {paths}"],
            "require_mutation_check": False,
            "mutation_command": "",
            "observe_command": "scripts/capture.sh",
            "read_scope": "touched",
            "output_budget": 250,
            "editor_models": {"claude": "opus", "codex": "gpt-6.2-sol"},
        }


SHIPPED_CONFIG = Path(__file__).resolve().parents[1] / "config" / "implementation_loop.toml"


def test_the_shipped_default_is_not_a_gate_on_its_own():
    if not SHIPPED_CONFIG.exists():
        pytest.skip("Default implementation_loop.toml not found")

    with pytest.raises(LoopConfigError) as excinfo:
        load_loop_config(SHIPPED_CONFIG)

    assert str(SHIPPED_CONFIG) in str(excinfo.value)


def test_studios_own_gate_config_is_committed_and_loads():
    own_config = STUDIO_ROOT / ".studio" / "implementation_loop.toml"
    assert own_config.is_file(), f"{own_config} is missing"
    in_git = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"], cwd=STUDIO_ROOT, capture_output=True
    )
    if in_git.returncode == 0:
        tracked = subprocess.run(
            ["git", "ls-files", "--error-unmatch", str(own_config)],
            cwd=STUDIO_ROOT,
            capture_output=True,
        )
        assert tracked.returncode == 0, f"{own_config} is on disk but not tracked by git"

    config = load_loop_config(own_config)
    assert "pytest" in config.test_command
    assert config.static_checks == ["ruff check studio"]
    assert config.require_mutation_check is True
    assert "mutmut" in config.mutation_command


def test_shipped_config_ships_no_gate_table():
    with open(SHIPPED_CONFIG, "rb") as f:
        data = tomllib.load(f)
    assert "gate" not in data


def test_shipped_config_matches_dataclass_defaults():
    with open(SHIPPED_CONFIG, "rb") as f:
        data = tomllib.load(f)
    defaults = LoopConfig(test_command="make test")
    assert data["loop"]["deliver_on_gate_fail"] == defaults.deliver_on_gate_fail
    assert data["editor"]["mandate"] == defaults.mandate
    assert data["editor"]["read_scope"] == defaults.read_scope
    assert data["editor"]["output_budget"] == defaults.output_budget
    assert data["editor"]["claude_model"] == defaults.claude_model == "opus"
    assert data["editor"]["codex_model"] == defaults.codex_model == "gpt-6.2-sol"


@pytest.mark.parametrize(("table", "expected"), [
    ('claude_model = "sonnet"\n', {"claude": "sonnet", "codex": "gpt-6.2-sol"}),
    ('codex_model = "gpt-other"\n', {"claude": "opus", "codex": "gpt-other"}),
])
def test_a_project_file_setting_one_editor_model_keeps_the_other_default(tmp_path, table, expected):
    config_path = tmp_path / "implementation_loop.toml"
    config_path.write_text(_GATE + "[editor]\n" + table)
    assert runtime_knobs(load_loop_config(config_path))["editor_models"] == expected


@pytest.mark.parametrize("value", ["", "  ", 5])
def test_an_editor_model_must_be_a_non_empty_string(value):
    with pytest.raises(ValueError, match="editor.codex_model"):
        LoopConfig(test_command="make test", codex_model=value)


def test_cli_no_arg_emits_default_knobs():
    knobs = json.loads(_cli(["impl_loop.py"]))
    assert knobs["editor_enabled"] is True
    assert knobs["read_scope"] == "touched+importers"
    assert knobs["output_budget"] == 400


def test_cli_explicit_path_reflects_override():
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Path(tmp) / "implementation_loop.toml"
        cfg.write_text(_GATE + '[editor]\nmandate = "off"\noutput_budget = 99\n')
        knobs = json.loads(_cli(["impl_loop.py", str(cfg)]))
        assert knobs["editor_enabled"] is False
        assert knobs["output_budget"] == 99


def test_cli_explicit_missing_path_raises():
    with pytest.raises(FileNotFoundError):
        _cli(["impl_loop.py", "/nonexistent/implementation_loop.toml"])


def _git(directory: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(directory), check=True, capture_output=True)


def _make_repo(root: Path) -> Path:
    root.mkdir(parents=True)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    _git(root, "commit", "-q", "--allow-empty", "-m", "init")
    return root


def _add_worktree(repo: Path, path: Path, branch: str) -> Path:
    _git(repo, "worktree", "add", "-q", "-b", branch, str(path))
    return path


def test_validate_work_dir_accepts_a_worktree_of_this_repo(tmp_path):
    repo = _make_repo(tmp_path / "repo")
    worktree = _add_worktree(repo, tmp_path / "wt", "feature")
    assert validate_work_dir(worktree, main_repo=repo) == worktree.resolve()


def test_validate_work_dir_rejects_a_path_that_would_break_the_quoting(tmp_path):
    hostile = tmp_path / 'wt"; echo pwned; #'
    hostile.mkdir()

    with pytest.raises(WorkDirError) as excinfo:
        validate_work_dir(hostile)

    message = str(excinfo.value)
    assert WORK_DIR_UNQUOTABLE in message
    reason = _KNOWN_BAD['"']
    assert "'\"' " + reason in message
    assert message.splitlines()[-2:] == [
        "  Fix: rename the directory so its path holds only the accepted characters, and pass the new path.",
        "  See studio/commands/forge.md (`motora prompt forge` prints it)",
    ]


def test_validate_work_dir_rejects_a_trailing_backslash(tmp_path):
    hostile = tmp_path / "wt\\"
    hostile.mkdir()

    with pytest.raises(WorkDirError) as excinfo:
        validate_work_dir(hostile)

    message = str(excinfo.value)
    assert WORK_DIR_UNQUOTABLE in message
    assert "'\\' " in message
    assert "'\\\\'" not in message


def test_validate_work_dir_rejects_a_character_no_one_wrote_down(tmp_path):
    hostile = tmp_path / "wt;echo pwned"
    hostile.mkdir()

    with pytest.raises(WorkDirError) as excinfo:
        validate_work_dir(hostile)

    assert WORK_DIR_UNQUOTABLE in str(excinfo.value)
    assert ";" not in _KNOWN_BAD


def test_explain_unquotable_path_accepts_an_ordinary_path():
    assert explain_unquotable_path("/Users/me/Repos/my project-1/.wt~") is None


def test_explain_unquotable_path_points_a_caret_at_each_offender():
    lines = explain_unquotable_path("/a/b+c&d").splitlines()
    path_line = lines.index("    /a/b+c&d")

    assert lines[path_line + 1] == "        ^ ^"


def test_explain_unquotable_path_states_the_accepted_set_and_the_fix():
    message = explain_unquotable_path("/a/b&c")

    assert _ALLOWED_SUMMARY in message
    assert "Rename the directory" in message


def test_known_bad_characters_are_already_refused_by_the_allowlist():
    assert not (set(_KNOWN_BAD) & _ALLOWED)


def test_the_accepted_set_prose_matches_the_allowlist():
    punctuation = _ALLOWED - set(string.ascii_letters + string.digits)
    assert punctuation == set("/._- ~")
    for character in punctuation - {" "}:
        assert character in _ALLOWED_SUMMARY
    assert "a space" in _ALLOWED_SUMMARY
    assert set(string.ascii_letters + string.digits) <= _ALLOWED


def test_validate_work_dir_rejects_a_path_that_does_not_exist(tmp_path):
    absent = tmp_path / "not-here"
    with pytest.raises(WorkDirError) as refused:
        validate_work_dir(absent, main_repo=tmp_path)
    assert WORK_DIR_MISSING in str(refused.value)
    assert str(absent.resolve()) in str(refused.value)
    assert str(refused.value).splitlines()[-2:] == [
        "  Fix: pass --work-dir the path of an existing worktree of this repository; `git worktree list` shows them.",
        "  See studio/commands/forge.md (`motora prompt forge` prints it)",
    ]


def test_validate_work_dir_rejects_a_directory_that_is_not_a_worktree(tmp_path):
    repo = _make_repo(tmp_path / "repo")
    plain = tmp_path / "just-a-folder"
    plain.mkdir()
    with pytest.raises(WorkDirError) as refused:
        validate_work_dir(plain, main_repo=repo)
    assert WORK_DIR_NOT_A_WORKTREE in str(refused.value)
    assert str(plain.resolve()) in str(refused.value)
    assert str(refused.value).splitlines()[-2:] == [
        "  Fix: make one with `git worktree add <path> <branch>` and pass that path, or drop --work-dir.",
        "  See studio/commands/forge.md (`motora prompt forge` prints it)",
    ]


def test_validate_work_dir_rejects_a_worktree_of_another_repository(tmp_path):
    ours = _make_repo(tmp_path / "ours")
    theirs = _make_repo(tmp_path / "theirs")
    stranger = _add_worktree(theirs, tmp_path / "their-wt", "feature")
    with pytest.raises(WorkDirError) as refused:
        validate_work_dir(stranger, main_repo=ours)
    assert WORK_DIR_DIFFERENT_REPO in str(refused.value)
    assert str(stranger.resolve()) in str(refused.value)
    assert str(refused.value).splitlines()[-2:] == [
        "  Fix: pass a worktree of this repository, or run /motora:forge from the repository that path belongs to.",
        "  See studio/commands/forge.md (`motora prompt forge` prints it)",
    ]


def test_git_common_dir_uses_the_absolute_path_format(tmp_path):
    repo = _make_repo(tmp_path / "repo")
    worktree = _add_worktree(repo, tmp_path / "wt", "feature")
    shared_git_dir = str((repo / ".git").resolve())

    from_main = _git_common_dir(repo)
    from_worktree = _git_common_dir(worktree)

    assert from_main == shared_git_dir
    assert from_worktree == shared_git_dir


def test_git_common_dir_is_none_outside_a_repository(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert _git_common_dir(plain) is None


def test_cli_work_dir_flag_reports_the_resolved_path():
    knobs = json.loads(_cli(["impl_loop.py", "--work-dir", str(STUDIO_ROOT)]))
    assert knobs["work_dir"] == str(STUDIO_ROOT)
    assert knobs["editor_enabled"] is True


def test_cli_bad_work_dir_raises_before_any_knobs_are_emitted(tmp_path):
    absent = tmp_path / "not-here"
    with pytest.raises(WorkDirError, match=WORK_DIR_MISSING):
        _cli(["impl_loop.py", "--work-dir", str(absent)])


def _repo_on_branch(root: Path, branch: str) -> Path:
    repo = _make_repo(root)
    (repo / "kept.txt").write_text("committed\n")
    _git(repo, "add", "kept.txt")
    _git(repo, "commit", "-q", "-m", "add kept.txt")
    _git(repo, "checkout", "-q", "-B", branch)
    return repo


def test_validate_branch_accepts_a_clean_tree_on_the_expected_branch(tmp_path):
    repo = _repo_on_branch(tmp_path / "repo", "impl/some_unit")
    assert validate_branch(repo, "impl/some_unit") == "impl/some_unit"


def test_validate_branch_rejects_a_tree_that_moved_to_another_branch(tmp_path):
    repo = _repo_on_branch(tmp_path / "repo", "impl/some_unit")
    _git(repo, "checkout", "-q", "-b", "someone-elses-work")

    with pytest.raises(BranchError) as refused:
        validate_branch(repo, "impl/some_unit")

    message = str(refused.value)
    assert BRANCH_WRONG in message
    assert "impl/some_unit" in message
    assert "someone-elses-work" in message
    assert message.splitlines()[-2:] == [
        "  Fix: check out the planned branch again, or give the run its own worktree with --work-dir.",
        "  See studio/commands/forge.md (`motora prompt forge` prints it)",
    ]


def test_validate_branch_rejects_a_detached_head(tmp_path):
    repo = _repo_on_branch(tmp_path / "repo", "impl/some_unit")
    _git(repo, "checkout", "-q", "--detach")

    with pytest.raises(BranchError, match=BRANCH_WRONG):
        validate_branch(repo, "impl/some_unit")


def test_validate_branch_rejects_a_directory_that_is_not_a_repository(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()

    with pytest.raises(BranchError, match=BRANCH_WRONG):
        validate_branch(plain, "impl/some_unit")


@pytest.mark.parametrize("protected", ["main", "master"])
def test_validate_branch_rejects_the_main_branch_even_when_the_tree_is_on_it(tmp_path, protected):
    repo = _repo_on_branch(tmp_path / "repo", protected)

    with pytest.raises(BranchError) as refused:
        validate_branch(repo, protected)

    message = str(refused.value)
    assert BRANCH_PROTECTED in message
    assert message.splitlines()[-2:] == [
        "  Fix: create a feature branch such as impl/<unit_id>, switch the tree to it, and run /motora:forge again.",
        "  See studio/commands/forge.md (`motora prompt forge` prints it)",
    ]


def test_validate_branch_rejects_an_uncommitted_edit_and_names_the_file(tmp_path):
    repo = _repo_on_branch(tmp_path / "repo", "impl/some_unit")
    (repo / "kept.txt").write_text("edited and not committed\n")

    with pytest.raises(BranchError) as refused:
        validate_branch(repo, "impl/some_unit")

    message = str(refused.value)
    assert BRANCH_DIRTY_TREE in message
    assert "kept.txt" in message
    assert message.splitlines()[-2:] == [
        "  Fix: commit or stash those paths, then run /motora:forge again.",
        "  See studio/commands/forge.md (`motora prompt forge` prints it)",
    ]


def test_validate_branch_rejects_an_untracked_file(tmp_path):
    repo = _repo_on_branch(tmp_path / "repo", "impl/some_unit")
    (repo / "stray-notes.txt").write_text("not part of the unit\n")

    with pytest.raises(BranchError) as refused:
        validate_branch(repo, "impl/some_unit")

    assert BRANCH_DIRTY_TREE in str(refused.value)
    assert "stray-notes.txt" in str(refused.value)


def test_validate_branch_accepts_a_tree_whose_only_extra_file_is_ignored(tmp_path):
    repo = _repo_on_branch(tmp_path / "repo", "impl/some_unit")
    (repo / ".gitignore").write_text("build-output/\n")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-q", "-m", "ignore build output")
    (repo / "build-output").mkdir()
    (repo / "build-output" / "artifact.bin").write_text("generated\n")

    assert validate_branch(repo, "impl/some_unit") == "impl/some_unit"


def test_validate_branch_refuses_a_tree_whose_status_git_cannot_read(tmp_path):
    repo = _repo_on_branch(tmp_path / "repo", "impl/some_unit")
    (repo / ".git" / "index").write_text("not an index\n")

    with pytest.raises(BranchError) as refused:
        validate_branch(repo, "impl/some_unit")

    assert BRANCH_DIRTY_TREE in str(refused.value)
    assert "git status" in str(refused.value)


def test_validate_branch_lists_only_the_first_few_of_many_uncommitted_files(tmp_path):
    repo = _repo_on_branch(tmp_path / "repo", "impl/some_unit")
    for number in range(25):
        (repo / f"stray-{number:02d}.txt").write_text("stray\n")

    with pytest.raises(BranchError) as refused:
        validate_branch(repo, "impl/some_unit")

    message = str(refused.value)
    assert "stray-00.txt" in message
    assert "stray-24.txt" not in message
    assert "25 uncommitted" in message


def test_cli_branch_flag_checks_the_directory_it_was_run_from(tmp_path, monkeypatch):
    repo = _repo_on_branch(tmp_path / "repo", "impl/some_unit")
    config = tmp_path / "implementation_loop.toml"
    config.write_text(_GATE)
    monkeypatch.chdir(repo)

    knobs = json.loads(_cli(["impl_loop.py", str(config), "--branch", "impl/some_unit", "--unit", "some_unit"]))

    assert knobs["branch"] == "impl/some_unit"


def test_cli_branch_flag_prints_the_routed_gate_runner_for_its_config_and_base(tmp_path, monkeypatch):
    repo = _repo_on_branch(tmp_path / "repo", "impl/some_unit")
    config = tmp_path / "implementation_loop.toml"
    config.write_text('[gate]\ntest_command = "echo default-ran"\n')
    monkeypatch.chdir(repo)

    knobs = json.loads(_cli(["impl_loop.py", str(config), "--branch", "impl/some_unit", "--unit", "some_unit"]))

    runner = STUDIO_ROOT / "gate_routes.py"
    assert knobs["gate_command"] == (
        f'"{sys.executable}" "{runner}" --config "{config.resolve()}" --base {knobs["base_sha"]}'
    )
    ran = subprocess.run(knobs["gate_command"], shell=True, cwd=repo, capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout)["runs"] == [{"suite": None, "command": "echo default-ran", "exit_code": 0}]


def test_without_the_branch_flag_there_is_no_base_and_no_gate_runner(tmp_path):
    config = tmp_path / "implementation_loop.toml"
    config.write_text(_GATE)

    assert "gate_command" not in json.loads(_cli(["impl_loop.py", str(config)]))


def test_cli_branch_flag_refuses_a_config_path_its_gate_runner_cannot_quote(tmp_path, monkeypatch):
    repo = _repo_on_branch(tmp_path / "repo", "impl/some_unit")
    folder = tmp_path / "cost$5"
    folder.mkdir()
    config = folder / "implementation_loop.toml"
    config.write_text(_GATE)
    monkeypatch.chdir(repo)

    with pytest.raises(LoopConfigError) as refused:
        _cli(["impl_loop.py", str(config), "--branch", "impl/some_unit", "--unit", "some_unit"])

    assert "cannot be quoted into the agents' test command" in str(refused.value)
    assert "expands as a variable" in str(refused.value)
    assert not (repo / ".git" / "studio-forge.json").exists()


def test_cli_branch_flag_refuses_before_any_knobs_are_emitted(tmp_path, monkeypatch):
    repo = _repo_on_branch(tmp_path / "repo", "impl/some_unit")
    (repo / "kept.txt").write_text("edited and not committed\n")
    config = tmp_path / "implementation_loop.toml"
    config.write_text(_GATE)
    monkeypatch.chdir(repo)

    with pytest.raises(BranchError, match=BRANCH_DIRTY_TREE):
        _cli(["impl_loop.py", str(config), "--branch", "impl/some_unit", "--unit", "some_unit"])


def test_cli_branch_flag_checks_the_work_dir_when_one_is_given(monkeypatch, tmp_path):
    elsewhere = _repo_on_branch(tmp_path / "elsewhere", "no-such-branch-in-studio")
    monkeypatch.chdir(elsewhere)

    with pytest.raises(BranchError, match=BRANCH_WRONG):
        _cli(["impl_loop.py", "--work-dir", str(STUDIO_ROOT), "--branch", "no-such-branch-in-studio", "--unit", "some_unit"])


def test_without_the_branch_flag_the_cli_checks_no_branch(tmp_path, monkeypatch):
    repo = _repo_on_branch(tmp_path / "repo", "main")
    (repo / "kept.txt").write_text("edited and not committed\n")
    config = tmp_path / "implementation_loop.toml"
    config.write_text(_GATE)
    monkeypatch.chdir(repo)

    knobs = json.loads(_cli(["impl_loop.py", str(config)]))

    assert "branch" not in knobs


def test_forge_invokes_the_host_that_checks_the_branch():
    command = (STUDIO_ROOT / "commands" / "forge.md").read_text()
    assert "`motora forge <the user's arguments> --plan`" in command
    assert "`motora forge <the user's arguments>`" in command
    assert "Workflow({" not in command


def _unity_repo(root: Path) -> Path:
    (root / "ProjectSettings").mkdir(parents=True)
    (root / "ProjectSettings" / "ProjectVersion.txt").write_text("m_EditorVersion: 6000.0.0f1\n")
    return root


def _override(root: Path, text: str) -> Path:
    (root / ".studio").mkdir(parents=True, exist_ok=True)
    (root / ".studio" / "implementation_loop.toml").write_text(text)
    return root


def test_node_repo_with_a_test_script_is_offered_npm_test(tmp_path):
    root = _node_repo(tmp_path, {"scripts": {"test": "vitest run", "lint": "eslint ."}})

    profile = resolve_profile(root)

    assert profile.test_command == "npm test"
    assert profile.require_mutation_check is False


@pytest.mark.parametrize("package, expected_checks", [
    ({"scripts": {"test": "node --test"}}, []),
    ({"scripts": {"test": "vitest run", "lint": "eslint ."}}, ["npm run lint"]),
    ({"scripts": {"test": "vitest run"}, "devDependencies": {"eslint": "^9.0.0"}}, ["npx eslint {paths}"]),
    (
        {
            "scripts": {"test": "vitest run", "lint": "biome check ."},
            "devDependencies": {"eslint": "^9.0.0"},
        },
        ["npm run lint"],
    ),
])
def test_node_static_check_follows_the_signs_of_a_linter(tmp_path, package, expected_checks):
    root = _node_repo(tmp_path, package)

    assert list(resolve_profile(root).static_checks) == expected_checks


@pytest.mark.parametrize("lint_script", ["", "   ", "\t\n"])
def test_a_blank_lint_script_is_no_lint_script(tmp_path, lint_script):
    package = {
        "scripts": {"test": "vitest run", "lint": lint_script},
        "devDependencies": {"eslint": "^9.0.0"},
    }

    assert resolve_profile(_node_repo(tmp_path, package)).static_checks == (
        "npx eslint {paths}",
    )

    bare = {"scripts": {"test": "vitest run", "lint": lint_script}}
    assert resolve_profile(_node_repo(tmp_path / "bare", bare)).static_checks == ()


def test_python_repo_is_offered_pytest_and_ruff(tmp_path):
    profile = resolve_profile(_python_repo(tmp_path / "py"))

    assert profile.test_command == "pytest -q"
    assert profile.static_checks == ("ruff check {paths}",)
    assert profile.mutation_command == "mutmut run"


@pytest.mark.parametrize("marker, contents", [
    ("pyproject.toml", '[project]\nname = "fixture"\n'),
    ("setup.py", "from setuptools import setup\n\nsetup()\n"),
    ("requirements.txt", "pytest\n"),
    ("conftest.py", "# fixtures live here\n"),
])
def test_any_one_python_marker_is_enough_on_its_own(tmp_path, marker, contents):
    (tmp_path / marker).write_text(contents)

    assert resolve_profile(tmp_path).test_command == "pytest -q"


def test_a_subdirectory_project_with_a_hand_written_override_still_resolves(tmp_path):
    root = tmp_path / "unity-in-a-subdirectory"
    root.mkdir()
    (root / "unity").mkdir()
    _override(root, (
        "# This repo's overrides for the implementation writer/editor loop.\n"
        "\n"
        "[gate]\n"
        'test_command = "./scripts/run-editmode-tests.sh"\n'
        "static_checks = []\n"
        "require_mutation_check = false\n"
    ))

    config = load_loop_config(studio_root=root)

    assert config.test_command == "./scripts/run-editmode-tests.sh"
    assert config.static_checks == []
    assert config.require_mutation_check is False


def test_a_file_setting_all_four_keys_loads_to_every_value_it_writes(tmp_path):
    root = tmp_path / "sets-all-four-keys"
    root.mkdir()
    _override(root, (
        "# /motora:forge gate commands for this repo, written by hand.\n"
        "\n"
        "[gate]\n"
        'test_command = "make test"       # scripts/run_tests.py — the stdlib suite\n'
        'static_checks = ["make lint"]    # scripts/lint.py — the Vault lint\n'
        "require_mutation_check = false   # no mutation tooling in this repo\n"
        'mutation_command = ""\n'
    ))

    config = load_loop_config(studio_root=root)

    assert config.test_command == "make test"
    assert config.static_checks == ["make lint"]
    assert config.require_mutation_check is False
    assert config.mutation_command == ""


def test_the_loader_never_calls_resolve_profile(tmp_path, monkeypatch):
    import impl_loop

    def _explode(root):
        raise AssertionError(f"load_loop_config must not detect stacks (asked about {root})")

    monkeypatch.setattr(impl_loop, "resolve_profile", _explode)

    root = tmp_path / "mystery"
    root.mkdir()
    _override(root, (
        "[gate]\n"
        'test_command = "make test"\n'
        'static_checks = ["make lint"]\n'
        "require_mutation_check = true\n"
        'mutation_command = "cosmic-ray exec"\n'
    ))

    config = load_loop_config(studio_root=root)

    assert config.test_command == "make test"
    assert config.static_checks == ["make lint"]
    assert config.mutation_command == "cosmic-ray exec"


@pytest.mark.parametrize("name, replacement", [
    ("ruff", "ruff check {paths}"),
    ("eslint", "npx eslint {paths}"),
    ("mypy", "mypy {paths}"),
])
def test_a_leftover_tool_name_is_refused_and_the_message_says_what_to_write(tmp_path, name, replacement):
    root = _python_repo(tmp_path / "py")
    _override(root, f'[gate]\ntest_command = "pytest -q"\nstatic_checks = ["{name}"]\n')

    with pytest.raises(LoopConfigError) as excinfo:
        load_loop_config(studio_root=root)

    message = str(excinfo.value)
    assert str(root / ".studio" / "implementation_loop.toml") in message
    assert f'"{name}"' in message
    assert f'static_checks = ["{replacement}"]' in message
    config_file = root / ".studio" / "implementation_loop.toml"
    assert message.splitlines()[-2:] == [
        f'  Fix: replace "{name}" with "{replacement}" in {config_file}.',
        "  See studio/commands/forge.md (`motora prompt forge` prints it)",
    ]


def test_a_one_word_command_studio_never_shipped_is_taken_as_written(tmp_path):
    root = _python_repo(tmp_path / "py")
    _override(root, '[gate]\ntest_command = "pytest -q"\nstatic_checks = ["pylint"]\n')

    assert load_loop_config(studio_root=root).static_checks == ["pylint"]


def test_resolve_profile_hands_out_commands_not_tool_names(tmp_path):
    assert resolve_profile(_python_repo(tmp_path / "py")).static_checks == ("ruff check {paths}",)

    lint_script = _node_repo(tmp_path / "node-script", {"scripts": {"lint": "eslint ."}})
    assert resolve_profile(lint_script).static_checks == ("npm run lint",)

    dependency_only = _node_repo(tmp_path / "node-dep", {"devDependencies": {"eslint": "^9"}})
    assert resolve_profile(dependency_only).static_checks == ("npx eslint {paths}",)

    assert resolve_profile(_node_repo(tmp_path / "node-none", {})).static_checks == ()


def test_the_detected_line_names_unity_and_why_no_command_ships_for_it(tmp_path):
    root = _unity_repo(tmp_path)

    line = _detected_line(resolve_profile(root), root)

    assert line.startswith("unity (ProjectSettings/ProjectVersion.txt)")
    assert "reports success even when it discovered no tests at all" in line


def test_refusal_on_two_stacks_names_both_markers(tmp_path):
    root = _node_repo(tmp_path, {"scripts": {"test": "npm run ci"}})
    (root / "Cargo.toml").write_text('[package]\nname = "game"\n')

    line = _detected_line(resolve_profile(root), root)

    assert "rust (Cargo.toml) and node (package.json) both match" in line
    assert "npm test" not in line


def test_a_recognised_but_unserved_stack_says_so(tmp_path):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "game"\n')

    line = _detected_line(resolve_profile(tmp_path), tmp_path)

    assert line == "rust (Cargo.toml). Studio ships no test command for Rust."


def test_refusal_when_package_json_declares_no_test_script(tmp_path):
    root = _node_repo(tmp_path, {"scripts": {"build": "vite build"}})

    line = _detected_line(resolve_profile(root), root)

    assert 'package.json declares no "test" script' in line
    assert "missing script: test" in line


def test_the_detected_line_does_not_enumerate_the_known_stacks(tmp_path):
    line = _detected_line(resolve_profile(tmp_path), tmp_path)

    for stack, _ in STACK_MARKERS:
        assert stack not in line.lower()


def test_refusal_when_the_mutation_check_is_on_with_no_command(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _override(root, '[gate]\ntest_command = "vitest run"\nrequire_mutation_check = true\n')

    with pytest.raises(LoopConfigError, match="mutation_command"):
        load_loop_config(studio_root=root)


def test_an_override_can_supply_a_command_for_an_unrecognised_repo(tmp_path):
    root = tmp_path / "mystery"
    root.mkdir()
    _override(root, '[gate]\ntest_command = "make test"\n')

    config = load_loop_config(studio_root=root)

    assert config.test_command == "make test"
    assert config.static_checks == []


def test_detect_stacks_returns_every_match_in_marker_order(tmp_path):
    (tmp_path / "Cargo.toml").write_text("")
    (tmp_path / "package.json").write_text("{}")
    (tmp_path / "pyproject.toml").write_text("")

    assert detect_stacks(tmp_path) == ["rust", "python", "node"]


def test_detect_stacks_finds_unity_by_a_csproj_glob(tmp_path):
    (tmp_path / "Assembly-CSharp.csproj").write_text("<Project />")

    assert detect_stacks(tmp_path) == ["unity"]


def test_detection_ignores_markers_in_subdirectories(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "package.json").write_text('{"scripts": {"test": "x"}}')

    assert detect_stacks(tmp_path) == []


def test_every_marked_stack_resolves_to_a_profile():
    computed_per_repo = {"node", "python"}
    for stack, _ in STACK_MARKERS:
        assert stack in computed_per_repo or stack in PROFILES, f"{stack} has no profile"


def test_a_profiles_static_checks_cannot_be_mutated_by_a_caller(tmp_path):
    for stack, profile in PROFILES.items():
        assert isinstance(profile.static_checks, tuple), f"{stack} hands out a mutable list"
        with pytest.raises(dataclasses.FrozenInstanceError):
            profile.test_command = "npm test"

    computed = resolve_profile(_python_repo(tmp_path / "py2"))
    assert computed.static_checks == ("ruff check {paths}",)
    with pytest.raises(dataclasses.FrozenInstanceError):
        computed.test_command = "npm test"


def test_cli_exits_with_the_refusal_and_no_traceback(tmp_path):
    result = subprocess.run(
        [sys.executable, str(STUDIO_ROOT / "impl_loop.py")],
        capture_output=True,
        text=True,
        env={**os.environ, "STUDIO_ARTIFACT_ROOT": str(tmp_path)},
    )

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.startswith("gate.test_command is not set")
    assert "Traceback" not in result.stderr
    fix_line, see_line = result.stderr.splitlines()[-2:]
    assert fix_line.startswith("  Fix: write ")
    assert fix_line.endswith(" with a [gate] test_command, or run /motora:studio-setup, which writes it.")
    assert see_line == "  See studio/commands/forge.md (`motora prompt forge` prints it)"


def test_refusal_on_three_stacks_lists_all_of_them(tmp_path):
    root = _node_repo(tmp_path, {"scripts": {"test": "vitest run"}})
    (root / "Cargo.toml").write_text('[package]\nname = "helper"\n')
    (root / "pyproject.toml").write_text('[project]\nname = "tooling"\n')

    assert (
        "rust (Cargo.toml), python (pyproject.toml) and node (package.json) all match"
        in _detected_line(resolve_profile(root), root)
    )


ONLY_TEST_COMMAND = (
    "cd pr-gate && python3 -m unittest discover -p 'test_*.py'"
    " && cd ../api-reviewer && python3 -m unittest discover -p 'test_*.py'"
    " && cd ../bare-reviewer && python3 -m unittest discover -p 'test_*.py'"
)


def test_a_lone_test_command_leaves_every_other_gate_key_empty(tmp_path):
    root = _python_repo(tmp_path / "only-test-command")
    _override(root, (
        "# Loop config for this repo.\n"
        "\n"
        "[gate]\n"
        f'test_command = "{ONLY_TEST_COMMAND}"\n'
    ))

    config = load_loop_config(studio_root=root)

    assert config.test_command == ONLY_TEST_COMMAND
    assert config.static_checks == []
    assert config.require_mutation_check is False
    assert config.mutation_command == ""


def test_the_refusal_says_that_having_no_tests_is_an_answer(tmp_path):
    absent = tmp_path / ".studio" / "implementation_loop.toml"
    blank = tmp_path / "written.toml"
    blank.write_text('[gate]\ntest_command = ""\n', encoding="utf-8")

    for message in (_no_test_command_message(absent), _no_test_command_message(blank)):
        assert "no tests at all" in message
        assert "/motora:spec" in message


def test_the_refusal_wording_turns_on_whether_the_file_is_there(tmp_path):
    blank = tmp_path / "written.toml"
    blank.write_text('[gate]\ntest_command = ""\n', encoding="utf-8")

    there = _no_test_command_message(blank)
    assert "gate.test_command in it is blank or missing" in there
    assert str(blank) in there
    assert "no file at that path" not in there
    assert "/motora:studio-setup" not in there
    assert there.splitlines()[-2] == (
        f"  Fix: fill in gate.test_command in {blank} with the command that runs this repo's tests."
    )

    missing_file = tmp_path / ".studio" / "implementation_loop.toml"
    missing = _no_test_command_message(missing_file)
    assert "there is no file at that path." in missing
    assert "/motora:studio-setup" in missing
    assert missing.splitlines()[-2:] == [
        f"  Fix: write {missing_file} with a [gate] test_command, or run /motora:studio-setup, which writes it.",
        "  See studio/commands/forge.md (`motora prompt forge` prints it)",
    ]


def test_neither_refusal_wording_mentions_what_was_detected(tmp_path):
    blank = tmp_path / "written.toml"
    blank.write_text('[gate]\ntest_command = ""\n', encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")

    for message in (_no_test_command_message(blank),
                    _no_test_command_message(tmp_path / "absent.toml")):
        assert "Detected" not in message
        for stack, _ in STACK_MARKERS:
            assert stack not in message.lower()


def test_an_explicit_path_with_a_blank_key_is_not_reported_as_missing(tmp_path):
    explicit = tmp_path / "implementation_loop.toml"
    explicit.write_text('[gate]\ntest_command = ""\n', encoding="utf-8")

    with pytest.raises(LoopConfigError) as excinfo:
        load_loop_config(explicit, studio_root=tmp_path / "somewhere-else")

    message = str(excinfo.value)
    assert str(explicit) in message
    assert "gate.test_command in it is blank or missing" in message
    assert "no file at that path" not in message


def test_a_hand_edited_package_json_offers_no_command_rather_than_crashing(tmp_path):
    broken_json = tmp_path / "broken"
    broken_json.mkdir()
    (broken_json / "package.json").write_text("{ not json at all")

    scripts_not_a_table = _node_repo(tmp_path / "odd", {"scripts": "vitest run"})

    for root in (broken_json, scripts_not_a_table):
        assert resolve_profile(root).test_command is None


_PACK_GATE = '[gate]\ntest_command = "make test"\nstatic_checks = ["ruff check {paths}", "npm run lint"]\n'
_GAME_ART = '\n[packs.game.art]\nasset_command = "node tools/measure.mjs"\nroutes = ["code-built"]\n'


def _pack_check_command(config: Path) -> str:
    run_phase = STUDIO_ROOT / "run_phase.py"
    return f'"{sys.executable}" "{run_phase}" check-packs --config "{config.resolve()}"'


def test_load_knobs_leaves_static_checks_as_written_without_packs(tmp_path):
    config = tmp_path / "implementation_loop.toml"
    config.write_text(_PACK_GATE)

    assert load_knobs(config)["static_checks"] == ["ruff check {paths}", "npm run lint"]
    assert json.loads(_cli(["impl_loop.py", str(config)]))["static_checks"] == [
        "ruff check {paths}",
        "npm run lint",
    ]


def test_load_knobs_appends_exactly_one_quoted_pack_check_when_a_pack_is_declared(tmp_path):
    config = tmp_path / "implementation_loop.toml"
    config.write_text(_PACK_GATE + _GAME_ART)

    expected = ["ruff check {paths}", "npm run lint", _pack_check_command(config)]
    assert load_knobs(config)["static_checks"] == expected
    assert json.loads(_cli(["impl_loop.py", str(config)]))["static_checks"] == expected


def test_load_knobs_does_not_change_the_loaded_config_list(tmp_path):
    config = tmp_path / "implementation_loop.toml"
    config.write_text(_PACK_GATE + _GAME_ART)

    load_knobs(config)

    assert load_loop_config(config).static_checks == ["ruff check {paths}", "npm run lint"]


def test_declaring_a_pack_adds_no_loop_config_field():
    assert [field.name for field in dataclasses.fields(LoopConfig)] == [
        "test_command",
        "static_checks",
        "require_mutation_check",
        "mutation_command",
        "observe_command",
        "deliver_on_gate_fail",
        "mandate",
        "read_scope",
        "output_budget",
        "claude_model",
        "codex_model",
        "refusals",
    ]


def test_a_config_path_that_cannot_be_quoted_is_refused_when_a_pack_is_declared(tmp_path):
    folder = tmp_path / "cost$5"
    folder.mkdir()
    config = folder / "implementation_loop.toml"
    config.write_text(_PACK_GATE + _GAME_ART)

    with pytest.raises(LoopConfigError) as excinfo:
        load_knobs(config)

    assert "cannot be quoted into static_checks" in str(excinfo.value)
    assert "expands as a variable" in str(excinfo.value)


_BAD_PACK_TABLES = {
    "unknown pack": '\n[packs.board.art]\nasset_command = "x"\nroutes = ["code-built"]\n',
    "route outside the pack": '\n[packs.game.art]\nasset_command = "x"\nroutes = ["painted"]\n',
    "missing asset_command": '\n[packs.game.art]\nroutes = ["code-built"]\n',
}


@pytest.mark.parametrize("branch_arguments", [[], ["--branch", "impl/demo", "--unit", "demo"]], ids=["no-branch", "branch"])
@pytest.mark.parametrize("table", list(_BAD_PACK_TABLES.values()), ids=list(_BAD_PACK_TABLES))
def test_impl_loop_exits_1_naming_the_config_and_the_shipped_packs(tmp_path, table, branch_arguments):
    config = tmp_path / "implementation_loop.toml"
    config.write_text(_PACK_GATE + table)
    _make_repo(tmp_path / "repo")

    completed = subprocess.run(
        [sys.executable, str(STUDIO_ROOT / "impl_loop.py"), str(config), *branch_arguments],
        cwd=tmp_path / "repo",
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 1
    assert completed.stdout == ""
    assert str(config.resolve()) in completed.stderr
    assert "Shipped packs: game." in completed.stderr
    assert "Traceback" not in completed.stderr
