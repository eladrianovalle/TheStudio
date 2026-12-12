import ast
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import pin
from pinned_engine_support import (
    LAUNCHER, MARKER, REPO, clean_env, copy_engine, git, init_repository, tree_digests,
)


def _load_launcher():
    loader = importlib.machinery.SourceFileLoader("studio_launcher", str(LAUNCHER))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("studio_launcher", loader))
    loader.exec_module(module)
    return module


launcher = _load_launcher()

ANNOTATED = "v1.0.0"
LIGHTWEIGHT = "v2.0.0"
BEFORE_ENGINE_API = "v0.9.0"
ABSENT = "v9.9.9"
NO_DISPATCHER = "v3.0.0"
SYSTEM_PATH = "/usr/bin:/bin"
NODE = shutil.which("node")
WHERE_FIELDS = {"schema", "source", "tag", "commit", "engine_dir", "python", "project_root", "output_root",
                "verified", "problems"}
HOOK_STUB = (
    "import json, os, sys\n"
    "names = ('STUDIO_PROJECT_ROOT', 'STUDIO_ENGINE_SOURCE', 'STUDIO_PIN_TAG', 'STUDIO_ENGINE_COMMIT',\n"
    "         'STUDIO_ROOT', 'PYTHONDONTWRITEBYTECODE')\n"
    "print(json.dumps({'arguments': sys.argv[1:], 'stdin': sys.stdin.read(),\n"
    "                  'environment': {name: os.environ.get(name) for name in names}}))\n"
    "sys.exit(7)\n"
)


def _commit_all(repository: Path, message: str) -> None:
    git(repository, "add", "-A")
    git(repository, "commit", "-qm", message)


@pytest.fixture(scope="module")
def release(tmp_path_factory):
    root = tmp_path_factory.mktemp("release").resolve()
    source = root / "studio-source"
    source.mkdir()
    copy_engine(source)
    init_repository(source)
    manifest = source / "studio" / "studio.manifest.json"
    with_engine_api = manifest.read_text(encoding="utf-8")
    without_engine_api = json.loads(with_engine_api)
    del without_engine_api["engine_api"]
    manifest.write_text(json.dumps(without_engine_api), encoding="utf-8")
    _commit_all(source, "before engine_api")
    git(source, "tag", BEFORE_ENGINE_API)
    manifest.write_text(with_engine_api, encoding="utf-8")
    _commit_all(source, "release one")
    git(source, "tag", "-a", ANNOTATED, "-m", "release one")
    (source / "studio" / "hook.py").write_text(HOOK_STUB, encoding="utf-8")
    _commit_all(source, "release two")
    git(source, "tag", LIGHTWEIGHT)
    git(source, "tag", launcher.RECOMMENDED_TAG)
    git(source, "switch", "-q", "-c", "no-dispatcher")
    (source / "studio" / "hook.py").unlink()
    _commit_all(source, "no hook dispatcher")
    git(source, "tag", NO_DISPATCHER)
    git(source, "switch", "-q", "main")
    remote = root / "remote.git"
    git(root, "clone", "-q", "--bare", str(source), str(remote))
    commits = {tag: git(source, "rev-parse", f"refs/tags/{tag}^{{commit}}")
               for tag in (BEFORE_ENGINE_API, ANNOTATED, LIGHTWEIGHT)}
    tag_objects = {tag: git(source, "rev-parse", f"refs/tags/{tag}") for tag in (ANNOTATED, LIGHTWEIGHT)}
    return SimpleNamespace(source=source, remote=remote, commits=commits, tag_objects=tag_objects)


class Machine:
    def __init__(self, cache: Path, remote: Path):
        self.cache = cache
        self.remote = remote

    def environment(self, **extra: str) -> dict:
        return clean_env(**{"STUDIO_CACHE": str(self.cache), "STUDIO_REMOTE": str(self.remote), **extra})

    def command(self, *arguments: str) -> list[str]:
        return [sys.executable, str(LAUNCHER), *arguments]

    def run(self, cwd: Path, *arguments: str, stdin: str = "", **extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(self.command(*arguments), cwd=cwd, env=self.environment(**extra), input=stdin,
                              capture_output=True, text=True, timeout=300)

    def engines(self) -> Path:
        key = hashlib.sha256(str(self.remote).encode("utf-8")).hexdigest()[:12]
        return self.cache / "engines" / key

    def entry(self, tag: str) -> Path:
        return self.engines() / tag


@pytest.fixture
def machine(release, tmp_path):
    return Machine((tmp_path / "cache").resolve(), release.remote)


def _pinned(root: Path, version: str) -> Path:
    (root / ".studio").mkdir(parents=True)
    (root / ".studio" / "VERSION").write_text(version, encoding="utf-8")
    (root / ".gitignore").write_text(".studio/output/\n", encoding="utf-8")
    (root / "src" / "deep").mkdir(parents=True)
    (root / "src" / "deep" / "keep.txt").write_text("keep\n", encoding="utf-8")
    init_repository(root)
    _commit_all(root, "pin")
    return root.resolve()


def _where(machine: Machine, cwd: Path, **extra: str) -> dict:
    result = machine.run(cwd, "where", **extra)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def _assert_launcher_error(result: subprocess.CompletedProcess, exit_code: int, reason: str) -> str:
    assert result.returncode == exit_code, result.stdout + result.stderr
    assert result.stdout == ""
    lines = result.stderr.splitlines()
    assert len(lines) == 1, result.stderr
    assert re.fullmatch(rf"motora: {reason}: \S.*", lines[0]), lines[0]
    return lines[0]


def _everything(root: Path) -> dict[str, str]:
    listing = {}
    for directory, subdirectories, files in os.walk(root):
        if ".git" in subdirectories:
            subdirectories.remove(".git")
        relative = Path(directory).relative_to(root)
        listing[str(relative)] = "directory"
        for name in files:
            if name != ".git":
                listing[str(relative / name)] = hashlib.sha256((Path(directory) / name).read_bytes()).hexdigest()
    return listing


def test_the_launcher_parses_on_python_3_8():
    ast.parse(LAUNCHER.read_text(encoding="utf-8"), feature_version=(3, 8))


def test_the_launcher_and_the_engine_agree_on_a_pin():
    assert launcher.PIN_PATTERN.pattern == pin.PIN_PATTERN.pattern
    assert launcher.PIN_PATTERN.fullmatch("v2026.12.10")
    assert launcher.PIN_PATTERN.fullmatch("a" * 100)
    assert not launcher.PIN_PATTERN.fullmatch("a" * 101)
    assert not launcher.PIN_PATTERN.fullmatch("-v1")
    assert not launcher.PIN_PATTERN.fullmatch("v1 beta")
    assert launcher.PIN_IGNORED_FIX == pin.PIN_IGNORED_FIX


def test_an_annotated_and_a_lightweight_tag_run_side_by_side(release, machine, tmp_path):
    first = _pinned(tmp_path / "first-game", ANNOTATED + "\n")
    second = _pinned(tmp_path / "second-game", LIGHTWEIGHT)

    reports = {ANNOTATED: _where(machine, first / "src" / "deep"), LIGHTWEIGHT: _where(machine, second)}
    again = _where(machine, first, GIT_DIR=str(second / ".git"), GIT_WORK_TREE=str(second),
                   GIT_INDEX_FILE=str(second / ".git" / "index"))

    assert release.tag_objects[ANNOTATED] != release.commits[ANNOTATED]
    assert release.tag_objects[LIGHTWEIGHT] == release.commits[LIGHTWEIGHT]
    for tag, project in ((ANNOTATED, first), (LIGHTWEIGHT, second)):
        report = reports[tag]
        assert set(report) == WHERE_FIELDS
        assert report == {
            "schema": 1, "source": "pin", "tag": tag, "commit": release.commits[tag],
            "engine_dir": str(machine.entry(tag) / "studio"), "python": sys.executable,
            "project_root": str(project), "output_root": str(project / ".studio" / "output"),
            "verified": True, "problems": [],
        }
        marker = json.loads((machine.entry(tag) / MARKER).read_text(encoding="utf-8"))
        assert marker == {"tag": tag, "commit": release.commits[tag], "remote": str(release.remote), "engine_api": 1}
        assert git(machine.entry(tag), "rev-parse", "HEAD") == release.commits[tag]
    assert again == reports[ANNOTATED]
    assert sorted(path.name for path in machine.engines().iterdir()) == [ANNOTATED, LIGHTWEIGHT]
    shipped_dispatcher = (REPO / "studio" / "hook.py").read_text(encoding="utf-8")
    assert (machine.entry(ANNOTATED) / "studio" / "hook.py").read_text(encoding="utf-8") == shipped_dispatcher
    assert (machine.entry(LIGHTWEIGHT) / "studio" / "hook.py").read_text(encoding="utf-8") == HOOK_STUB


def test_engine_dir_alone_is_printed_on_request(machine, tmp_path):
    project = _pinned(tmp_path / "game", ANNOTATED)
    result = machine.run(project, "where", "--engine-dir")
    assert result.returncode == 0, result.stderr
    assert result.stdout == str(machine.entry(ANNOTATED) / "studio") + "\n"


def test_engine_dir_starts_no_git(machine, tmp_path):
    project = _pinned(tmp_path / "game", ANNOTATED)
    _where(machine, project)
    git_log = tmp_path / "git-calls.log"
    _refusing_git(tmp_path / "no-git", git_log)

    result = machine.run(project, "where", "--engine-dir", PATH=str(tmp_path / "no-git") + os.pathsep + os.environ["PATH"])

    assert (result.returncode, result.stderr) == (0, "")
    assert result.stdout == str(machine.entry(ANNOTATED) / "studio") + "\n"
    assert not git_log.exists()


def test_a_filled_entry_has_a_fresh_index_even_when_read_only_lands_a_second_later(release, machine, monkeypatch):
    entry = machine.entry(ANNOTATED)
    make_files_read_only = launcher.make_files_read_only

    def a_second_later(root):
        time.sleep(1.1)
        make_files_read_only(root)

    monkeypatch.setattr(launcher, "make_files_read_only", a_second_later)

    launcher.fill(str(entry), ANNOTATED, str(release.remote))

    assert git(entry, "diff-files", "--name-only") == ""


def test_cached_files_are_read_only(machine, tmp_path):
    project = _pinned(tmp_path / "game", ANNOTATED)
    _where(machine, project)
    entry = machine.entry(ANNOTATED)
    for path in (entry / "studio" / "run_phase.py", entry / MARKER):
        assert not os.access(path, os.W_OK) or os.geteuid() == 0
        assert path.stat().st_mode & 0o222 == 0


def test_where_runs_with_only_system_directories_on_path_and_no_plugin(release, machine, tmp_path):
    project = _pinned(tmp_path / "game", LIGHTWEIGHT)
    environment = machine.environment(PATH=SYSTEM_PATH)
    environment.pop("CLAUDE_PLUGIN_ROOT", None)
    checkout_launcher = release.source / "studio" / "plugin" / "claude" / "bin" / "motora"

    result = subprocess.run([sys.executable, str(checkout_launcher), "where"], cwd=project, env=environment,
                            capture_output=True, text=True)

    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["tag"] == LIGHTWEIGHT
    assert report["commit"] == release.commits[LIGHTWEIGHT]
    assert report["verified"] is True


def test_an_older_system_python_hands_over_to_studio_python(machine, tmp_path):
    system_python = shutil.which("python3", path=SYSTEM_PATH)
    if system_python is None:
        pytest.skip("no python3 in the system directories")
    project = _pinned(tmp_path / "game", ANNOTATED)

    result = subprocess.run([system_python, str(LAUNCHER), "where"], cwd=project, capture_output=True, text=True,
                            env=machine.environment(PATH=SYSTEM_PATH, STUDIO_PYTHON=sys.executable))

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["python"] == sys.executable


def test_a_pinned_run_records_its_interpreter_for_the_hooks(machine, tmp_path):
    project = _pinned(tmp_path / "game", ANNOTATED)
    record = machine.cache / "hook-python"

    _where(machine, project)
    first = record.read_text(encoding="utf-8")
    record.write_text("/no/such/python\n", encoding="utf-8")
    _where(machine, project)

    assert first == sys.executable + "\n"
    assert record.read_text(encoding="utf-8") == sys.executable + "\n"
    assert sorted(path.name for path in machine.cache.iterdir()) == ["engines", "hook-python"]


def test_a_launcher_older_than_3_11_records_no_hook_interpreter(monkeypatch, tmp_path):
    monkeypatch.setenv("STUDIO_CACHE", str(tmp_path))
    monkeypatch.setattr(launcher, "sys", SimpleNamespace(version_info=(3, 9, 6), executable="/usr/bin/python3"))

    launcher.record_hook_interpreter()

    assert list(tmp_path.iterdir()) == []


def test_a_cached_tag_runs_from_a_cache_it_cannot_write(machine, tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root writes anywhere")
    project = _pinned(tmp_path / "game", ANNOTATED)
    first = _where(machine, project)
    (machine.cache / "hook-python").write_text("/no/such/python\n", encoding="utf-8")
    machine.cache.chmod(0o555)
    try:
        result = machine.run(project, "where")
    finally:
        machine.cache.chmod(0o755)

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == first
    assert result.stderr == ""
    assert (machine.cache / "hook-python").read_text(encoding="utf-8") == "/no/such/python\n"


def test_a_tag_the_remote_lacks_is_not_found(machine, tmp_path):
    project = _pinned(tmp_path / "game", ABSENT)
    line = _assert_launcher_error(machine.run(project, "where"), 72, "tag_not_found")
    assert ABSENT in line
    assert list(machine.engines().iterdir()) == []


SILENT_EVENTS = ("session-start", "stop", "post-tool-use")


def test_an_unwritable_cache_is_one_launcher_error_and_blocks_only_the_guard(machine, tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root writes anywhere")
    project = _pinned(tmp_path / "game", ANNOTATED)
    machine.cache.mkdir()
    machine.cache.chmod(0o555)
    try:
        where = machine.run(project, "where")
        silent = {event: machine.run(project, "hook", event, stdin="{}") for event in SILENT_EVENTS}
        guard = machine.run(project, "hook", "pre-tool-use", stdin="{}")
    finally:
        machine.cache.chmod(0o755)

    line = _assert_launcher_error(where, 72, "cache_unwritable")
    assert str(machine.cache) in line
    assert "set STUDIO_CACHE to a writable directory" in line
    assert "outside the sandbox" in line
    for event, result in silent.items():
        assert (result.returncode, result.stdout, result.stderr) == (0, "", ""), event
    assert (guard.returncode, guard.stdout) == (2, "")
    assert re.fullmatch(r"Studio guard \(unavailable\): cache_unwritable: .*\. Run motora where\.\n", guard.stderr)
    assert list(machine.cache.iterdir()) == []


def _own_remote(release, tmp_path) -> Path:
    remote = tmp_path / "own-remote.git"
    shutil.copytree(release.remote, remote)
    return remote


def _refusing_git(folder: Path, log: Path) -> None:
    folder.mkdir()
    script = folder / "git"
    script.write_text(f"#!/bin/sh\necho \"$@\" >> '{log}'\nexit 97\n", encoding="utf-8")
    script.chmod(0o755)


def test_a_cached_tag_runs_offline_without_git_and_an_uncached_tag_fails_to_fetch(release, tmp_path):
    machine = Machine((tmp_path / "cache").resolve(), _own_remote(release, tmp_path))
    cached = _pinned(tmp_path / "cached-game", ANNOTATED)
    uncached = _pinned(tmp_path / "uncached-game", LIGHTWEIGHT)
    first = _where(machine, cached)
    shutil.rmtree(machine.remote)
    git_log = tmp_path / "git-calls.log"
    _refusing_git(tmp_path / "no-git", git_log)
    without_git = str(tmp_path / "no-git") + os.pathsep + os.environ["PATH"]

    helped = machine.run(cached, "--help", PATH=without_git)
    offline = _where(machine, cached)
    failed = machine.run(uncached, "where")

    assert helped.returncode == 0, helped.stderr
    assert "prepare" in helped.stdout
    assert helped.stderr == ""
    assert not git_log.exists()
    assert offline == first
    line = _assert_launcher_error(failed, 72, "fetch_failed")
    assert "tag_not_found" not in line
    assert LIGHTWEIGHT in line
    assert str(machine.remote) in line
    assert "check the remote or the network, or set STUDIO_REMOTE" in line
    assert [path.name for path in machine.engines().iterdir()] == [ANNOTATED]


def test_two_concurrent_fills_of_one_tag_both_succeed_and_leave_one_entry(release, machine, tmp_path):
    projects = [_pinned(tmp_path / name, LIGHTWEIGHT) for name in ("first-game", "second-game", "third-game")]
    running = [subprocess.Popen(machine.command("where"), cwd=project, env=machine.environment(),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for project in projects]
    finished = [(process.communicate(timeout=300), process.returncode) for process in running]

    for (stdout, stderr), returncode in finished:
        assert returncode == 0, stderr
        report = json.loads(stdout)
        assert report["commit"] == release.commits[LIGHTWEIGHT]
        assert report["verified"] is True
    assert [path.name for path in machine.engines().iterdir()] == [LIGHTWEIGHT]


def test_a_fill_that_loses_the_rename_keeps_the_winner_and_discards_its_copy(release, machine, tmp_path):
    project = _pinned(tmp_path / "game", ANNOTATED)
    _where(machine, project)
    entry = machine.entry(ANNOTATED)
    winner = tree_digests(entry)

    launcher.fill(str(entry), ANNOTATED, str(release.remote))

    assert tree_digests(entry) == winner
    assert [path.name for path in machine.engines().iterdir()] == [ANNOTATED]


@pytest.mark.parametrize("damage", ["marker tag", "marker commit"])
def test_a_fill_that_loses_to_an_invalid_winner_is_cache_invalid(release, machine, tmp_path, damage):
    project = _pinned(tmp_path / "game", ANNOTATED)
    _where(machine, project)
    entry = machine.entry(ANNOTATED)
    marker_path = entry / MARKER
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker.update({"tag": LIGHTWEIGHT} if damage == "marker tag" else {"commit": release.commits[LIGHTWEIGHT]})
    marker_path.chmod(0o644)
    marker_path.write_text(json.dumps(marker), encoding="utf-8")

    with pytest.raises(launcher.LauncherError) as raised:
        launcher.fill(str(entry), ANNOTATED, str(release.remote))

    assert raised.value.exit_code == 74
    assert raised.value.reason == "cache_invalid"
    assert str(entry) in raised.value.fix
    assert [path.name for path in machine.engines().iterdir()] == [ANNOTATED]


def _temporary_fill(machine: Machine, pid: int) -> Path:
    temporary = machine.engines() / f".tmp-{pid}-deadbeef"
    (temporary / "studio").mkdir(parents=True)
    (temporary / "studio" / "run_phase.py").write_text("raise SystemExit(99)\n", encoding="utf-8")
    (temporary / "studio" / "run_phase.py").chmod(0o444)
    return temporary


def test_the_next_fill_removes_a_temporary_directory_whose_process_is_gone(release, machine, tmp_path):
    finished = subprocess.Popen(["true"])
    finished.wait()
    abandoned = _temporary_fill(machine, finished.pid)
    in_progress = _temporary_fill(machine, os.getpid())
    left_in_progress = tree_digests(in_progress)
    project = _pinned(tmp_path / "game", ANNOTATED)

    report = _where(machine, project)

    assert report["commit"] == release.commits[ANNOTATED]
    assert report["verified"] is True
    assert report["engine_dir"] == str(machine.entry(ANNOTATED) / "studio")
    assert not abandoned.exists()
    assert tree_digests(in_progress) == left_in_progress
    assert sorted(path.name for path in machine.engines().iterdir()) == [in_progress.name, ANNOTATED]


def test_a_modified_cached_file_makes_where_unverified(machine, tmp_path):
    project = _pinned(tmp_path / "game", ANNOTATED)
    _where(machine, project)
    edited = machine.entry(ANNOTATED) / "studio" / "LICENSE"
    edited.chmod(0o644)
    edited.write_text(edited.read_text(encoding="utf-8") + "edited by hand\n", encoding="utf-8")

    result = machine.run(project, "where")

    assert result.returncode == 4, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["verified"] is False
    assert len(report["problems"]) == 1
    assert str(machine.entry(ANNOTATED)) in report["problems"][0]


def test_a_cached_head_that_left_the_markers_commit_makes_where_unverified(release, machine, tmp_path):
    project = _pinned(tmp_path / "game", LIGHTWEIGHT)
    _where(machine, project)
    entry = machine.entry(LIGHTWEIGHT)
    marker_path = entry / MARKER
    marker = json.loads(marker_path.read_text(encoding="utf-8"))
    marker["commit"] = release.commits[ANNOTATED]
    marker_path.chmod(0o644)
    marker_path.write_text(json.dumps(marker), encoding="utf-8")

    result = machine.run(project, "where")

    assert result.returncode == 4, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["verified"] is False
    assert any("HEAD" in problem for problem in report["problems"])


def test_no_project_exits_70(machine, tmp_path):
    line = _assert_launcher_error(machine.run(tmp_path, "where"), 70, "no_project")
    assert "motora init" in line
    assert not machine.cache.exists()


def test_a_legacy_pin_exits_71_and_names_the_migration(machine, tmp_path):
    project = _pinned(tmp_path / "game", json.dumps({"version": "abc123", "installed_at": "2026-12-01"}))
    line = _assert_launcher_error(machine.run(project, "where"), 71, "legacy_pin")
    assert f"motora migrate --to {launcher.RECOMMENDED_TAG}" in line
    assert not machine.cache.exists()


def test_migrate_on_a_legacy_pin_runs_the_engine_of_the_requested_tag(machine, tmp_path):
    project = _pinned(tmp_path / "game", json.dumps({"version": "abc123"}))
    result = machine.run(project, "migrate", "--to", ANNOTATED)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert (report["status"], report["pin"]) == ("pending", ANNOTATED)
    assert report["waiting_for"] == ["plugin_guard_observation"]
    assert (project / ".studio" / "VERSION").read_text(encoding="utf-8") == ANNOTATED + "\n"
    assert result.stderr == f"motora: cached {ANNOTATED} at {machine.entry(ANNOTATED)}\n"


def _fake_python(folder: Path, version: str) -> Path:
    folder.mkdir()
    script = folder / "python-fake"
    script.write_text(f"#!/bin/sh\necho '{version}'\n", encoding="utf-8")
    script.chmod(0o755)
    return script


@pytest.mark.parametrize("fake", ["reports 3.10", "is missing"])
def test_a_studio_python_older_than_3_11_exits_73(machine, tmp_path, fake):
    project = _pinned(tmp_path / "game", ANNOTATED)
    _where(machine, project)
    python = _fake_python(tmp_path / "fake", "3 10") if fake == "reports 3.10" else tmp_path / "absent-python"

    line = _assert_launcher_error(machine.run(project, "where", STUDIO_PYTHON=str(python)), 73, "no_python")

    assert "STUDIO_PYTHON" in line


def _interpreters(folder: Path, *names: str, runs: bool = True) -> Path:
    folder.mkdir(exist_ok=True)
    for name in names:
        stub = folder / name
        minor = name.split(".")[1] if "." in name else "9"
        stub.write_text("#!/bin/sh\n" + (f"echo '3 {minor}'\n" if runs else "exit 127\n"), encoding="utf-8")
        stub.chmod(0o755)
    return folder


def _a_launcher_on_python_3_9(monkeypatch, *folders: Path) -> None:
    monkeypatch.setenv("PATH", os.pathsep.join(str(folder) for folder in folders))
    monkeypatch.delenv("STUDIO_PYTHON", raising=False)
    monkeypatch.setattr(launcher, "sys", SimpleNamespace(version_info=(3, 9, 6), executable=str(folders[0] / "python3")))


def _interpreters_on_path(monkeypatch, folder: Path, *names: str) -> Path:
    _a_launcher_on_python_3_9(monkeypatch, _interpreters(folder, *names))
    return folder


def test_a_launcher_on_an_older_python_finds_the_newest_engine_python_on_path(monkeypatch, tmp_path):
    folder = _interpreters_on_path(monkeypatch, tmp_path / "bin", "python3", "python3.11", "python3.13",
                                   "python3.14", "python3.14-config", "python3.15t")

    assert launcher.engine_python() == str(folder / "python3.14")


def test_a_launcher_on_an_older_python_passes_over_engine_pythons_that_do_not_run(monkeypatch, tmp_path):
    shims = _interpreters(tmp_path / "shims", "python3.14", "python3.13", runs=False)
    installed = _interpreters(tmp_path / "bin", "python3", "python3.12", "python3.13")
    _a_launcher_on_python_3_9(monkeypatch, shims, installed)

    assert launcher.engine_python() == str(installed / "python3.13")


def test_a_launcher_on_an_older_python_with_only_broken_engine_pythons_exits_73(monkeypatch, tmp_path):
    _interpreters_on_path(monkeypatch, tmp_path / "bin", "python3")
    _interpreters(tmp_path / "bin", "python3.12", runs=False)

    with pytest.raises(launcher.LauncherError) as raised:
        launcher.engine_python()

    assert (raised.value.exit_code, raised.value.reason) == (73, "no_python")


def test_a_launcher_on_an_older_python_with_no_engine_python_on_path_exits_73(monkeypatch, tmp_path):
    _interpreters_on_path(monkeypatch, tmp_path / "bin", "python3", "python3.10")

    with pytest.raises(launcher.LauncherError) as raised:
        launcher.engine_python()

    assert (raised.value.exit_code, raised.value.reason) == (73, "no_python")
    assert "STUDIO_PYTHON" in raised.value.fix


def test_a_studio_python_that_is_the_running_interpreter_is_not_probed(monkeypatch):
    monkeypatch.setenv("STUDIO_PYTHON", sys.executable)
    monkeypatch.setattr(launcher, "python_version", lambda python: pytest.fail(f"probed {python}"))

    assert launcher.engine_python() == shutil.which(sys.executable)


def test_a_studio_python_that_reports_3_11_is_used(machine, tmp_path):
    project = _pinned(tmp_path / "game", ANNOTATED)
    python = _fake_python(tmp_path / "fake", "3 11")

    result = machine.run(project, "where", STUDIO_PYTHON=str(python))

    assert result.returncode == 0, result.stderr
    assert result.stdout == "3 11\n"


@pytest.mark.parametrize("damage", ["not json", "another tag", "unsupported engine_api", "no commit"])
def test_a_cache_entry_that_fails_the_fast_check_exits_74(release, machine, tmp_path, damage):
    project = _pinned(tmp_path / "game", ANNOTATED)
    _where(machine, project)
    entry = machine.entry(ANNOTATED)
    marker = {"tag": ANNOTATED, "commit": release.commits[ANNOTATED], "remote": str(release.remote), "engine_api": 1}
    if damage == "another tag":
        marker["tag"] = LIGHTWEIGHT
    elif damage == "unsupported engine_api":
        marker["engine_api"] = 2
    elif damage == "no commit":
        del marker["commit"]
    (entry / MARKER).chmod(0o644)
    (entry / MARKER).write_text("{" if damage == "not json" else json.dumps(marker), encoding="utf-8")

    line = _assert_launcher_error(machine.run(project, "where"), 74, "cache_invalid")

    assert line.endswith(f"delete {entry}")


@pytest.mark.parametrize("content", ["two words\n", "v1.0.0\nv2.0.0\n", "", "-v1\n", "a" * 101 + "\n", " v1.0.0\n"])
def test_a_malformed_pin_exits_75(machine, tmp_path, content):
    project = _pinned(tmp_path / "game", content)
    _assert_launcher_error(machine.run(project, "where"), 75, "bad_pin")
    assert not machine.cache.exists()


def test_a_tag_without_engine_api_exits_75_and_leaves_no_entry(machine, tmp_path):
    project = _pinned(tmp_path / "game", BEFORE_ENGINE_API)
    line = _assert_launcher_error(machine.run(project, "where"), 75, "bad_pin")
    assert "engine_api" in line
    assert list(machine.engines().iterdir()) == []


def test_a_malformed_tag_in_to_exits_75(machine, tmp_path):
    project = tmp_path / "fresh"
    project.mkdir()
    init_repository(project)
    _assert_launcher_error(machine.run(project, "init", "--to", "not a tag"), 75, "bad_pin")
    assert not (project / ".studio").exists()


@pytest.mark.parametrize("malformed", [["--to="], ["--to", "--loud"]])
def test_a_malformed_tag_for_prompt_without_a_pin_is_a_launcher_error(machine, tmp_path, malformed):
    project = tmp_path / "fresh"
    project.mkdir()
    init_repository(project)
    _assert_launcher_error(machine.run(project, "prompt", "forge", *malformed), 75, "bad_pin")


def test_an_inherited_studio_root_does_not_change_engine_dir_under_a_pin(release, machine, tmp_path):
    project = _pinned(tmp_path / "game", ANNOTATED)
    report = _where(machine, project, STUDIO_ROOT=str(release.source / "studio"))
    assert report["engine_dir"] == str(machine.entry(ANNOTATED) / "studio")
    assert report["source"] == "pin"


def test_a_filled_cache_announces_itself_once_on_stderr(machine, tmp_path):
    project = _pinned(tmp_path / "game", ANNOTATED)
    first = machine.run(project, "where")
    second = machine.run(project, "where")
    assert first.stderr == f"motora: cached {ANNOTATED} at {machine.entry(ANNOTATED)}\n"
    assert second.stderr == ""


def _fresh_repository(root: Path) -> Path:
    (root / "src" / "deep").mkdir(parents=True)
    (root / "src" / "deep" / "keep.txt").write_text("keep\n", encoding="utf-8")
    init_repository(root)
    _commit_all(root, "start")
    return root.resolve()


def test_init_from_a_nested_directory_writes_the_pin_at_the_git_top_level(machine, tmp_path):
    project = _fresh_repository(tmp_path / "game")

    result = machine.run(project / "src" / "deep", "init", "--to", ANNOTATED)

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"schema": 1, "status": "pinned", "pin": ANNOTATED,
                                         "project_root": str(project)}
    assert (project / ".studio" / "VERSION").read_text(encoding="utf-8") == ANNOTATED + "\n"
    assert (project / ".studio" / "output").is_dir()
    assert not (project / "src" / "deep" / ".studio").exists()
    report = _where(machine, project / "src")
    assert report["tag"] == ANNOTATED
    assert report["project_root"] == str(project)


def test_init_without_a_tag_pins_the_recommended_tag(release, machine, tmp_path):
    project = _fresh_repository(tmp_path / "game")

    result = machine.run(project, "init")

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["pin"] == launcher.RECOMMENDED_TAG
    assert (project / ".studio" / "VERSION").read_text(encoding="utf-8") == launcher.RECOMMENDED_TAG + "\n"
    assert _where(machine, project)["commit"] == release.commits[LIGHTWEIGHT]


def _assert_refused(result: subprocess.CompletedProcess, reason: str) -> None:
    assert result.returncode == 2, result.stdout + result.stderr
    assert json.loads(result.stdout) == {"schema": 1, "status": "refused", "refused_because": reason}


def test_init_refuses_when_already_pinned(machine, tmp_path):
    project = _pinned(tmp_path / "game", ANNOTATED)
    before = _everything(project)

    result = machine.run(project / "src" / "deep", "init", "--to", LIGHTWEIGHT)

    _assert_refused(result, "already_pinned")
    assert _everything(project) == before
    assert not machine.cache.exists()


def test_init_refuses_outside_git(machine, tmp_path):
    outside = tmp_path / "not-a-repository"
    outside.mkdir()

    result = machine.run(outside, "init", "--to", ANNOTATED)

    _assert_refused(result, "not_a_git_repository")
    assert _everything(outside) == {".": "directory"}
    assert not machine.cache.exists()


def test_init_refuses_in_the_source_checkout(release, machine, tmp_path):
    checkout = tmp_path / "studio-clone"
    git(tmp_path, "clone", "-q", str(release.source), str(checkout))
    before = _everything(checkout)

    result = machine.run(checkout / "studio", "init", "--to", ANNOTATED)

    _assert_refused(result, "source_checkout")
    assert _everything(checkout) == before
    assert not machine.cache.exists()


def test_init_refuses_when_git_would_ignore_the_pin(machine, tmp_path):
    project = tmp_path / "game"
    project.mkdir()
    (project / ".gitignore").write_text(".studio/\n", encoding="utf-8")
    project = _fresh_repository(project)
    before = _everything(project)

    result = machine.run(project, "init", "--to", ANNOTATED)

    _assert_refused(result, "pin_ignored")
    assert result.stderr == f"motora init: pin_ignored: {launcher.PIN_IGNORED_FIX}\n"
    for advice in ("Ignore `.studio/*` instead of `.studio/`", "add `!.studio/VERSION` after it",
                   ".gitignore or .git/info/exclude", "`git check-ignore -v .studio/VERSION`"):
        assert advice in launcher.PIN_IGNORED_FIX
    assert _everything(project) == before
    assert not machine.cache.exists()


def test_a_tracked_pin_is_eligible_even_when_an_ignore_rule_matches_it(tmp_path):
    project = _pinned(tmp_path / "game", ANNOTATED)
    (project / ".gitignore").write_text(".studio/\n", encoding="utf-8")
    assert pin.pin_eligibility(project) is None
    git(project, "rm", "-q", "--cached", ".studio/VERSION")
    assert pin.pin_eligibility(project) == "pin_ignored"


def test_the_source_checkout_reports_itself_and_creates_no_cache_entry(release, machine, tmp_path):
    checkout = (tmp_path / "studio-clone").resolve()
    git(tmp_path, "clone", "-q", str(release.source), str(checkout))

    result = machine.run(checkout / "studio" / "docs", "where", STUDIO_PIN_TAG="stale", STUDIO_ENGINE_COMMIT="stale")

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "schema": 1, "source": "source-checkout", "tag": None, "commit": git(checkout, "rev-parse", "HEAD"),
        "engine_dir": str(checkout / "studio"), "python": sys.executable, "project_root": str(checkout),
        "output_root": str(checkout / "studio" / "output"), "verified": None, "problems": [],
    }
    assert not machine.cache.exists()


def test_a_command_run_inside_a_cache_entry_finds_no_project(machine, tmp_path):
    project = _pinned(tmp_path / "game", ANNOTATED)
    _where(machine, project)
    before = tree_digests(machine.entry(ANNOTATED))

    result = machine.run(machine.entry(ANNOTATED) / "studio", "where")

    _assert_launcher_error(result, 70, "no_project")
    assert tree_digests(machine.entry(ANNOTATED)) == before


def test_a_hook_reaches_the_engines_dispatcher_with_stdin_unread(release, machine, tmp_path):
    project = _pinned(tmp_path / "game", LIGHTWEIGHT)
    _where(machine, project)

    result = machine.run(project / "src", "hook", "stop", stdin='{"payload": true}',
                         STUDIO_ROOT=str(release.source / "studio"))

    assert result.returncode == 7, result.stderr
    assert json.loads(result.stdout) == {
        "arguments": ["stop"], "stdin": '{"payload": true}',
        "environment": {"STUDIO_PROJECT_ROOT": str(project), "STUDIO_ENGINE_SOURCE": "pin",
                        "STUDIO_PIN_TAG": LIGHTWEIGHT, "STUDIO_ENGINE_COMMIT": release.commits[LIGHTWEIGHT],
                        "STUDIO_ROOT": None, "PYTHONDONTWRITEBYTECODE": "1"},
    }


@pytest.mark.parametrize("event", ["pre-tool-use", "stop"])
@pytest.mark.parametrize("place", ["no project", "legacy pin"])
def test_a_hook_outside_a_pinned_project_exits_0_in_silence(machine, tmp_path, event, place):
    cwd = tmp_path if place == "no project" else _pinned(tmp_path / "game", json.dumps({"version": "abc123"}))
    result = machine.run(cwd, "hook", event, stdin="{}")
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


def test_a_hook_whose_engine_cannot_run_blocks_only_the_guard(machine, tmp_path):
    project = _pinned(tmp_path / "game", ABSENT)

    guard = machine.run(project, "hook", "pre-tool-use", stdin="{}")
    stop = machine.run(project, "hook", "stop", stdin="{}")
    role = machine.run(project, "hook", "pre-tool-use", stdin="{}", STUDIO_FORGE_ROLE="1")

    assert guard.returncode == 2
    assert guard.stdout == ""
    assert re.fullmatch(r"Studio guard \(unavailable\): tag_not_found: .*\. Run motora where\.\n", guard.stderr)

    assert (stop.returncode, stop.stdout, stop.stderr) == (0, "", "")
    assert (role.returncode, role.stdout, role.stderr) == (0, "", "")


def test_an_engine_without_a_hook_dispatcher_blocks_only_the_guard(machine, tmp_path):
    project = _pinned(tmp_path / "game", NO_DISPATCHER)

    silent = {event: machine.run(project, "hook", event, stdin="{}") for event in SILENT_EVENTS}
    guard = machine.run(project, "hook", "pre-tool-use", stdin="{}")

    for event, result in silent.items():
        assert (result.returncode, result.stdout, result.stderr) == (0, "", ""), event
    assert (guard.returncode, guard.stdout) == (2, "")
    assert guard.stderr == "Studio guard (unavailable): bad_pin: this engine has no hook dispatcher. Run motora where.\n"


def _gate_toml(command: str) -> str:
    return f'[gate]\ntest_command = "{command}"\nstatic_checks = []\nrequire_mutation_check = false\n'


def _worktree(main: Path, path: Path, branch: str, version: str, sentinel: str) -> Path:
    git(main, "worktree", "add", "-q", "-b", branch, str(path))
    (path / ".studio" / "VERSION").write_text(version + "\n", encoding="utf-8")
    (path / ".studio" / "implementation_loop.toml").write_text(_gate_toml(f"echo gate-{sentinel}"), encoding="utf-8")
    (path / ".studio" / "personas.toml").write_text(f'[tech]\nnotes = "persona-{sentinel}"\n', encoding="utf-8")
    _commit_all(path, f"{branch} overrides")
    return path.resolve()


ROLE_STUB = """#!{python}
import json, os, re, subprocess, sys
turns = [json.loads(line) for line in sys.stdin.read().splitlines() if line.strip()]
prompt = next(turn["message"]["content"] for turn in turns if turn.get("type") == "user")
interpreter, entry_point = re.search(r'To run Studio itself, run "([^"]+)" "([^"]+)"', prompt).groups()
plan = subprocess.run([interpreter, entry_point, "forge", "role probe", "--plan"], capture_output=True, text=True)
prepared = subprocess.run(
    [interpreter, entry_point, "prepare", "--phase", "tech", "--text", "role probe", "--skip-cleanup", "--json"],
    cwd={elsewhere!r}, capture_output=True, text=True)
with open({record!r}, "a", encoding="utf-8") as handle:
    handle.write(json.dumps({{
        "project_root": os.environ.get("STUDIO_PROJECT_ROOT"),
        "artifact_root": os.environ.get("STUDIO_ARTIFACT_ROOT"),
        "cwd": os.getcwd(), "entry_point": entry_point,
        "plan": plan.stdout, "plan_error": plan.stderr,
        "prepared": prepared.stdout, "prepare_error": prepared.stderr,
    }}) + "\\n")
sys.exit(1)
"""

NODE_STUB = """#!{python}
import json, os, sys
with open({record!r}, "a", encoding="utf-8") as handle:
    handle.write(json.dumps({{name: os.environ.get(name) for name in
                             ("STUDIO_PROJECT_ROOT", "STUDIO_ARTIFACT_ROOT", "STUDIO_ROOT")}}) + "\\n")
os.execv({node!r}, [{node!r}, *sys.argv[1:]])
"""


def _stubs(folder: Path, elsewhere: Path) -> SimpleNamespace:
    folder.mkdir()
    records = SimpleNamespace(role=folder / "role-calls.jsonl", node=folder / "node-calls.jsonl")
    role = ROLE_STUB.format(python=sys.executable, elsewhere=str(elsewhere), record=str(records.role))
    node = NODE_STUB.format(python=sys.executable, record=str(records.node), node=NODE)
    for name, body in (("claude", role), ("codex", role), ("node", node)):
        (folder / name).write_text(body, encoding="utf-8")
        (folder / name).chmod(0o755)
    records.path = str(folder) + os.pathsep + os.environ.get("PATH", "")
    return records


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _outside_git(root: Path) -> dict[str, str]:
    return {name: digest for name, digest in tree_digests(root).items() if Path(name).parts[0] != ".git"}


@pytest.mark.skipif(NODE is None, reason="the /forge host requires Node")
@pytest.mark.parametrize("plan_only", [True, False])
def test_forge_at_a_worktree_pinned_to_another_tag_is_a_pin_mismatch_and_launches_nothing(
        machine, tmp_path, plan_only):
    main = _pinned(tmp_path / "game", ANNOTATED)
    here = _worktree(main, tmp_path / "game-a", "a", ANNOTATED, "a")
    there = _worktree(main, tmp_path / "game-b", "b", LIGHTWEIGHT, "b")
    stubs = _stubs(tmp_path / "stubs", here)
    before = _outside_git(there)
    arguments = ["forge", "Write hello", "--work-dir", str(there), "--writer-runtime", "claude"]

    result = machine.run(here, *arguments, *(["--plan"] if plan_only else []), PATH=stubs.path)

    assert result.returncode == 2, result.stdout + result.stderr
    assert result.stdout == ""
    assert (f"motora: pin_mismatch: running {ANNOTATED}, target pins {LIGHTWEIGHT}; "
            f"run /motora:forge from {there}\n") in result.stderr
    assert not stubs.role.exists()
    assert not stubs.node.exists()
    assert _outside_git(there) == before


@pytest.mark.skipif(NODE is None, reason="the /forge host requires Node")
def test_forge_binds_the_host_and_the_role_to_the_work_dir(machine, tmp_path):
    main = _pinned(tmp_path / "game", ANNOTATED)
    here = _worktree(main, tmp_path / "game-a", "a", ANNOTATED, "a")
    there = _worktree(main, tmp_path / "game-b", "b", ANNOTATED, "b")
    stubs = _stubs(tmp_path / "stubs", here / "src" / "deep")
    here_before, there_before = _outside_git(here), _outside_git(there)

    machine.run(here, "forge", "Write hello", "--work-dir", str(there), "--writer-runtime", "claude",
                PATH=stubs.path, STUDIO_ARTIFACT_ROOT=str(here), STUDIO_ROOT=str(here))

    host = _lines(stubs.node)[0]
    assert host == {"STUDIO_PROJECT_ROOT": str(there), "STUDIO_ARTIFACT_ROOT": None, "STUDIO_ROOT": None}
    role = _lines(stubs.role)[0]
    assert role["project_root"] == str(there)
    assert role["artifact_root"] is None
    assert role["cwd"] == str(there)
    assert role["entry_point"] == str(machine.entry(ANNOTATED) / "studio" / "run_phase.py")
    assert json.loads(role["plan"])["gate"]["test_command"] == "echo gate-b", role["plan_error"]
    run_dir = Path(json.loads(role["prepared"].splitlines()[-1])["run_dir"]).resolve()
    assert run_dir.is_relative_to(there / ".studio" / "output"), role["prepare_error"]
    instructions = "".join(path.read_text(encoding="utf-8") for path in run_dir.rglob("*") if path.is_file())
    assert "persona-b" in instructions
    assert "persona-a" not in instructions
    assert _outside_git(here) == here_before
    there_after = _outside_git(there)
    changed = {name for name in there_before.keys() | there_after.keys()
               if there_before.get(name) != there_after.get(name)}
    assert any(name.startswith(".studio/output/impl_loop/") for name in changed)
    assert {name for name in changed if not name.startswith(".studio/output/")} <= {"docs/studio-bridge.md"}


def test_the_suite_drops_a_project_root_inherited_from_a_forge_gate(tmp_path):
    bound = tmp_path / "bound-project"
    bound.mkdir()
    discovery_test = "tests/test_run_phase.py::test_cross_repo_prepare_creates_artifacts_in_caller_repo"

    result = subprocess.run([sys.executable, "-m", "pytest", discovery_test, "-q", "-p", "no:cacheprovider"],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True,
                            env=dict(os.environ, STUDIO_PROJECT_ROOT=str(bound)))

    assert result.returncode == 0, result.stdout + result.stderr
    assert list(bound.iterdir()) == []


def test_a_guard_fetch_that_outlasts_its_limit_is_not_cached_and_leaves_no_partial_fill(
        release, tmp_path, monkeypatch):
    real_git = shutil.which("git")
    slow = tmp_path / "slow-bin"
    slow.mkdir()
    (slow / "git").write_text(
        "#!/bin/sh\n"
        'for argument in "$@"; do [ "$argument" = fetch ] && exec sleep 30; done\n'
        f'exec "{real_git}" "$@"\n', encoding="utf-8")
    (slow / "git").chmod(0o755)
    project = _pinned(tmp_path / "game", ANNOTATED)
    cache = tmp_path / "cache"
    monkeypatch.setenv("PATH", f"{slow}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STUDIO_CACHE", str(cache))
    monkeypatch.setenv("STUDIO_REMOTE", str(release.remote))
    monkeypatch.setenv("STUDIO_PYTHON", sys.executable)
    monkeypatch.setattr(launcher, "GUARD_FETCH_SECONDS", 1)
    monkeypatch.chdir(project)

    started = time.monotonic()
    with pytest.raises(launcher.LauncherError) as refused:
        launcher.prepare_engine("hook", ["hook", "pre-tool-use"], None)
    waited = time.monotonic() - started

    assert refused.value.reason == "not_cached"
    assert "took longer than 1 seconds" in refused.value.fix
    assert waited < 10
    assert not Path(launcher.engine_entry(ANNOTATED)[1]).exists()
    assert list(cache.rglob(".tmp-*")) == []

