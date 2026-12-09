from __future__ import annotations

import builtins
import subprocess
import sys
from pathlib import Path

import pytest

import run_phase
from tests.conftest import _seed_studio_root

GIT_IDENTITY = ["-c", "user.name=Studio Test", "-c", "user.email=studio@example.invalid", "-c", "commit.gpgsign=false"]


def _git(directory: Path, *arguments: str) -> None:
    subprocess.run(["git", *GIT_IDENTITY, "-C", str(directory), *arguments], check=True, capture_output=True)


def _make_main_with_worktree(tmp_path: Path, tracked_directory: str) -> tuple[Path, Path]:
    main_checkout = tmp_path / "main"
    main_checkout.mkdir()
    _git(main_checkout, "init", "-q", "-b", "main")
    placeholder = main_checkout / tracked_directory / "placeholder.txt"
    placeholder.parent.mkdir(parents=True, exist_ok=True)
    placeholder.write_text("tracked\n")
    _git(main_checkout, "add", "-A")
    _git(main_checkout, "commit", "-q", "-m", "initial")
    worktree = tmp_path / "worktree"
    _git(main_checkout, "worktree", "add", "-q", "-b", "feature", str(worktree))
    return main_checkout.resolve(), worktree.resolve()


def _use_roots(monkeypatch, studio_root: Path, artifact_root: Path) -> None:
    for variable in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        monkeypatch.delenv(variable, raising=False)
    _seed_studio_root(studio_root)
    monkeypatch.setenv("STUDIO_ROOT", str(studio_root))
    monkeypatch.setenv("STUDIO_ARTIFACT_ROOT", str(artifact_root))
    monkeypatch.chdir(artifact_root)


def _run_prepare(monkeypatch) -> int:
    monkeypatch.setattr(sys, "argv", [
        "run_phase.py", "prepare", "--phase", "market", "--text", "An idea", "--no-scopes", "--skip-cleanup",
    ])
    try:
        run_phase.main()
    except SystemExit as exit_signal:
        return exit_signal.code or 0
    return 0


def _log_lines(log_path: Path) -> list[str]:
    if not log_path.exists():
        return []
    return log_path.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def source_layout(tmp_path, monkeypatch):
    main_checkout, worktree = _make_main_with_worktree(tmp_path, "studio")
    _use_roots(monkeypatch, worktree / "studio", worktree / "studio")
    return main_checkout / "studio", worktree / "studio"


@pytest.fixture
def installed_layout(tmp_path, monkeypatch):
    main_checkout, worktree = _make_main_with_worktree(tmp_path, ".studio/source")
    _use_roots(monkeypatch, worktree / ".studio" / "source", worktree)
    return main_checkout, worktree


def test_source_layout_worktree_prepare_counts_once_in_main(source_layout, monkeypatch):
    main_root, worktree_root = source_layout
    assert _run_prepare(monkeypatch) == 0
    main_lines = _log_lines(main_root / ".studio" / "usage.log")
    assert len(main_lines) == 1
    assert "| prepare | market |" in main_lines[0]
    assert _log_lines(worktree_root / ".studio" / "usage.log") == []
    assert list((worktree_root / "output" / "market").glob("run_*"))


def test_installed_layout_worktree_prepare_counts_once_in_main(installed_layout, monkeypatch):
    main_checkout, worktree = installed_layout
    assert _run_prepare(monkeypatch) == 0
    assert len(_log_lines(main_checkout / ".studio" / "usage.log")) == 1
    assert _log_lines(worktree / ".studio" / "usage.log") == []


def test_main_checkout_prepare_writes_its_local_log(tmp_path, monkeypatch):
    main_checkout, _ = _make_main_with_worktree(tmp_path, "studio")
    _use_roots(monkeypatch, main_checkout / "studio", main_checkout / "studio")
    assert _run_prepare(monkeypatch) == 0
    assert len(_log_lines(main_checkout / "studio" / ".studio" / "usage.log")) == 1


def test_prepare_outside_git_writes_its_local_log(studio_root, monkeypatch):
    for variable in ("GIT_DIR", "GIT_WORK_TREE"):
        monkeypatch.delenv(variable, raising=False)
    assert _run_prepare(monkeypatch) == 0
    assert len(_log_lines(studio_root / ".studio" / "usage.log")) == 1


@pytest.mark.parametrize("failure", [OSError("no git"), subprocess.TimeoutExpired("git", 5)])
def test_git_raising_falls_back_to_the_local_log(source_layout, monkeypatch, failure):
    main_root, worktree_root = source_layout

    def failing_git(*arguments):
        raise failure

    monkeypatch.setattr(run_phase, "_git", failing_git)
    assert _run_prepare(monkeypatch) == 0
    assert len(_log_lines(worktree_root / ".studio" / "usage.log")) == 1
    assert _log_lines(main_root / ".studio" / "usage.log") == []


def test_git_failing_falls_back_to_the_local_log(source_layout, monkeypatch):
    main_root, worktree_root = source_layout
    monkeypatch.setattr(run_phase, "_git", lambda *arguments: None)
    assert _run_prepare(monkeypatch) == 0
    assert len(_log_lines(worktree_root / ".studio" / "usage.log")) == 1
    assert _log_lines(main_root / ".studio" / "usage.log") == []


def test_worktree_of_a_bare_repository_falls_back_to_the_local_log(tmp_path, monkeypatch):
    main_checkout, _ = _make_main_with_worktree(tmp_path, "studio")
    bare_repository = tmp_path / "bare.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(main_checkout), str(bare_repository)], check=True, capture_output=True)
    bare_worktree = tmp_path / "bare-worktree"
    _git(bare_repository, "worktree", "add", "-q", str(bare_worktree), "main")
    artifact_root = bare_worktree.resolve() / "studio"
    _use_roots(monkeypatch, artifact_root, artifact_root)
    assert _run_prepare(monkeypatch) == 0
    assert len(_log_lines(artifact_root / ".studio" / "usage.log")) == 1
    assert not (bare_repository / "studio").exists()


def test_missing_matching_directory_falls_back_to_the_local_log(tmp_path, monkeypatch):
    main_checkout, worktree = _make_main_with_worktree(tmp_path, "studio")
    artifact_root = worktree / "untracked-root"
    artifact_root.mkdir()
    _use_roots(monkeypatch, artifact_root, artifact_root)
    assert _run_prepare(monkeypatch) == 0
    assert len(_log_lines(artifact_root / ".studio" / "usage.log")) == 1
    assert not (main_checkout / "untracked-root").exists()


def test_uncreatable_main_log_directory_falls_back_to_the_local_log(source_layout, monkeypatch):
    main_root, worktree_root = source_layout
    (main_root / ".studio").write_text("a file where the directory should be\n")
    assert _run_prepare(monkeypatch) == 0
    assert len(_log_lines(worktree_root / ".studio" / "usage.log")) == 1


def test_unopenable_main_log_falls_back_to_the_local_log(source_layout, monkeypatch):
    main_root, worktree_root = source_layout
    (main_root / ".studio" / "usage.log").mkdir(parents=True)
    assert _run_prepare(monkeypatch) == 0
    assert len(_log_lines(worktree_root / ".studio" / "usage.log")) == 1


class _FailingWriter:
    def __init__(self, real_file):
        self.real_file = real_file

    def __enter__(self):
        return self

    def __exit__(self, *exception_info):
        self.real_file.close()
        return False

    def write(self, text):
        raise OSError("disk full")


def test_failed_write_to_opened_main_log_warns_and_skips_the_local_log(source_layout, monkeypatch, capsys):
    main_root, worktree_root = source_layout
    main_log = main_root / ".studio" / "usage.log"
    real_open = builtins.open

    def open_with_failing_main_log(path, *arguments, **keyword_arguments):
        opened = real_open(path, *arguments, **keyword_arguments)
        if Path(path) == main_log:
            return _FailingWriter(opened)
        return opened

    monkeypatch.setattr(run_phase, "open", open_with_failing_main_log, raising=False)
    assert _run_prepare(monkeypatch) == 0
    error_output = capsys.readouterr().err
    assert "Warning: could not write the usage log" in error_output
    assert str(main_log) in error_output
    assert _log_lines(worktree_root / ".studio" / "usage.log") == []
    assert _log_lines(main_log) == []
