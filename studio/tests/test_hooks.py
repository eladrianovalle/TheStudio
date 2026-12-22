import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

import finish_check
import migrate
import run_phase
from pinned_engine_support import REPO, copy_engine, git, init_repository
from test_check_specs import _spec
from test_launcher import Machine, _commit_all, _pinned, launcher
from test_packs import OWED_RESULTS, OWED_SPEC, declare_game_art
from test_portable_forge import CLAUDE_FORGE_FIXTURE, CODEX_FORGE_FIXTURE, cli, command

STUDIO = REPO / "studio"
PLUGIN = STUDIO / "plugin" / "claude"
SPEC = REPO / "specs" / "pinned-engine.md"
HOOKS = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
ONE = "v1.0.0"
TWO = "v2.0.0"
ABSENT = "v9.9.9"
UNMARKED = "v8.8.8"
LEGACY_PIN = json.dumps({"version": "abc123", "commit": "abc123"})
NODE = shutil.which("node")
OBSERVATION = "studio-guard-observed"
LAUNCHER_MISSING = "Studio guard (unavailable): the plugin launcher is missing; reinstall the motora plugin.\n"
PYTHON_MISSING = "Studio guard (unavailable): python3 not found.\n"
DIRECTORY_UNRESOLVED = "Studio guard (unavailable): the working directory cannot be resolved.\n"
BAD_PIN = r"Studio guard \(unavailable\): bad_pin: .*%s.*\. Run motora where\.\n"
GUARD_FAILED = "Studio guard (failed): see the error above.\n"
OLD_HANDLER = 'python3 "$CLAUDE_PROJECT_DIR/.studio/source/finish_check.py"'
BOARD_TOOL = "mcp__miro__canvas_search"
BOARD = "https://example.invalid/board/lantern"
SHELL_TOOLS = ("sh", "git", "mv", "rm")


def _handlers(event: str, matcher: str | None) -> list[dict]:
    groups = [group for group in HOOKS[event] if group.get("matcher") == matcher]
    assert len(groups) == 1, f"{event} has {len(groups)} groups with matcher {matcher}"
    return groups[0]["hooks"]


REGISTERED = {
    "session-start": _handlers("SessionStart", None)[0]["command"],
    "stop": _handlers("Stop", None)[0]["command"],
    "post-tool-use": _handlers("PostToolUse", "mcp__.*")[0]["command"],
    "pre-tool-use": _handlers("PreToolUse", "Bash")[0]["command"],
}
EVENTS = tuple(REGISTERED)


class HookMachine(Machine):
    def environment(self, **extra: str) -> dict:
        return super().environment(**{"STUDIO_PYTHON": sys.executable, **extra})

    def registered(self, event: str, cwd: Path, stdin: str = "", plugin: Path = PLUGIN,
                   **extra: str) -> subprocess.CompletedProcess:
        return subprocess.run(["/bin/sh", "-c", REGISTERED[event]], cwd=cwd, input=stdin,
                              env=self.environment(CLAUDE_PLUGIN_ROOT=str(plugin), **extra),
                              capture_output=True, text=True, timeout=300)


@pytest.fixture(scope="module")
def release(tmp_path_factory):
    root = tmp_path_factory.mktemp("hooks-release").resolve()
    source = root / "studio-source"
    source.mkdir()
    copy_engine(source)
    init_repository(source)
    _commit_all(source, "release one")
    git(source, "tag", "-a", ONE, "-m", "release one")
    git(source, "commit", "-q", "--allow-empty", "-m", "release two")
    git(source, "tag", TWO)
    remote = root / "remote.git"
    git(root, "clone", "-q", "--bare", str(source), str(remote))
    return SimpleNamespace(source=source, remote=remote, root=root)


def _cached(machine: HookMachine, *tags: str) -> HookMachine:
    for tag in tags:
        project_root = _pinned(machine.cache.parent / "fills" / tag, tag)
        filled = machine.run(project_root, "where")
        assert filled.returncode == 0, filled.stderr
    return machine


@pytest.fixture(scope="module")
def machine(release):
    return _cached(HookMachine(release.root / "cache", release.remote), ONE, TWO)


@pytest.fixture
def source_checkout(release, tmp_path):
    checkout = tmp_path / "studio-checkout"
    git(tmp_path, "clone", "-q", str(release.source), str(checkout))
    init_repository_identity(checkout)
    return checkout.resolve()


def init_repository_identity(repository: Path) -> None:
    git(repository, "config", "user.name", "Fixture")
    git(repository, "config", "user.email", "fixture@example.test")


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _stop_payload() -> str:
    return json.dumps({"session_id": uuid.uuid4().hex, "last_assistant_message": "x" * 700})


def _bash_payload(command_text: str, cwd: Path, permission_mode: str | None = "default") -> str:
    payload = {"tool_name": "Bash", "tool_input": {"command": command_text}, "cwd": str(cwd)}
    if permission_mode is not None:
        payload["permission_mode"] = permission_mode
    return json.dumps(payload)


def _board_payload() -> str:
    return json.dumps({
        "session_id": "session", "tool_name": BOARD_TOOL, "tool_use_id": "call-one",
        "tool_input": {"miro_url": BOARD, "result_mode": "overview"},
        "tool_response": {"content": [{"type": "text", "text": "overview"}]},
    })


def _board_config(project_root: Path) -> None:
    _write(project_root / ".studio" / "board.json", json.dumps(
        {"adapter": "miro", "board": BOARD, "marker_tag": "build-ready", "comment_prefix": "Build:"}))


def _captures(project_root: Path) -> list[Path]:
    return sorted((project_root / ".studio" / "board-reads").rglob("*.json"))


def _context(result: subprocess.CompletedProcess, event_name: str) -> str:
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == event_name
    return output["additionalContext"]


def _stop_reason(result: subprocess.CompletedProcess) -> str:
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert output["decision"] == "block"
    return output["reason"]


def _decision(result: subprocess.CompletedProcess) -> dict | None:
    assert result.returncode == 0, result.stderr
    if not result.stdout.strip():
        return None
    return json.loads(result.stdout)["hookSpecificOutput"]


def _silent(result: subprocess.CompletedProcess) -> bool:
    return (result.returncode, result.stdout, result.stderr) == (0, "", "")


def _register_old_handler(project_root: Path) -> None:
    _write(project_root / ".claude" / "settings.local.json", json.dumps(
        {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": OLD_HANDLER}]}]}}))


def _git_directory(tree: Path) -> Path:
    return Path(git(tree, "rev-parse", "--absolute-git-dir"))


def _observation(tree: Path) -> Path:
    return _git_directory(tree) / OBSERVATION


def _linked_worktree(main: Path, path: Path, branch: str) -> Path:
    git(main, "worktree", "add", "-q", "-b", branch, str(path))
    return path.resolve()


def _plugin_without_launcher(folder: Path) -> Path:
    shutil.copytree(PLUGIN / "hooks", folder / "hooks")
    return folder


def _path_without_python(folder: Path) -> str:
    folder.mkdir()
    for name in SHELL_TOOLS:
        (folder / name).symlink_to(shutil.which(name))
    return str(folder)


def _spec_section(start: str, end: str) -> str:
    text = SPEC.read_text(encoding="utf-8")
    begins = text.index(start) + len(start)
    return text[begins:text.index(end, begins)]


def test_the_dispatcher_imports_no_studio_module():
    tree = ast.parse((STUDIO / "hook.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or ".").split(".")[0])
    assert imported <= set(sys.stdlib_module_names)
    assert imported


def test_the_registration_matches_the_spec():
    silent = _spec_section("one of `session-start` and `stop`:\n\n```sh\n", "\n```")
    for event in ("session-start", "stop"):
        assert REGISTERED[event] == silent.replace("<event>", event)
    assert REGISTERED["post-tool-use"] == _spec_section("no `.studio/board.json`:\n\n```sh\n", "\n```")
    guard_line = _spec_section("to the wrapper:\n\n```sh\n", "\n```")
    guard_handlers = _handlers("PreToolUse", "Bash")
    assert [handler["if"] for handler in guard_handlers] == ["Bash(git *)", "Bash(gh *)"]
    for handler in guard_handlers:
        assert handler["command"] == guard_line
        assert handler["timeout"] == 10
        assert handler["onFailure"] == "block"
    project_test = guard_line.split("until ", 1)[1].split("; do ", 1)[0]
    for event in ("session-start", "stop", "post-tool-use"):
        assert f'until {project_test}; do [ "$d" = / ] && exit 0; d=${{d%/*}}; d=${{d:-/}}; done; ' in REGISTERED[event]
    assert set(HOOKS) == {"SessionStart", "Stop", "PreToolUse", "PostToolUse"}
    assert [group.get("matcher") for group in HOOKS["PreToolUse"]] == ["Bash"]


def _engine_entries(machine) -> set[str]:
    if not machine.engines().is_dir():
        return set()
    return {path.name for path in machine.engines().iterdir() if not path.name.startswith(".tmp-")}


def test_stop_uses_each_repositorys_own_message_and_off_switch(machine, tmp_path):
    entries_before = _engine_entries(machine)
    first = _pinned(tmp_path / "first", ONE)
    second = _pinned(tmp_path / "second", ONE)
    third = _pinned(tmp_path / "third", ONE)
    _write(first / ".studio" / "finish-check.txt", "message from the first repository")
    _write(second / ".studio" / "finish-check.txt", "message from the second repository")
    _write(second / ".studio" / "finish-check.off", "")

    with_message = machine.run(first / "src", "hook", "stop", stdin=_stop_payload())
    switched_off = machine.run(second, "hook", "stop", stdin=_stop_payload())
    with_default = machine.run(third, "hook", "stop", stdin=_stop_payload())

    assert _stop_reason(with_message) == "message from the first repository"
    assert _silent(switched_off)
    assert _stop_reason(with_default) == finish_check.DEFAULT_REASON
    assert _engine_entries(machine) == entries_before | {ONE}


def test_stop_in_a_source_checkout_keeps_its_message_at_the_checkout_root(machine, source_checkout):
    _write(source_checkout / "finish-check.txt", "message at the checkout root")
    _write(source_checkout / ".studio" / "finish-check.txt", "message a pinned project would use")

    result = machine.run(source_checkout / "studio", "hook", "stop", stdin=_stop_payload())

    assert _stop_reason(result) == "message at the checkout root"


def _project_with_a_session_brief(root: Path) -> Path:
    project_root = _pinned(root, ONE)
    _write(project_root / ".studio" / "specs" / "a-feature.md", OWED_SPEC)
    _write(project_root / ".studio" / "specs" / "a-feature-eval-results.md", OWED_RESULTS)
    _write(project_root / ".studio" / "specs" / "bad.md", _spec(status="Shipped", unit_id="bad_unit"))
    declare_game_art(project_root, "true")
    return project_root


def test_session_start_keeps_its_context_and_names_migrate_only_beside_an_old_handler(machine, tmp_path):
    project_root = _project_with_a_session_brief(tmp_path / "game")

    without_handler = _context(machine.run(project_root / "src", "hook", "session-start"), "SessionStart")
    _register_old_handler(project_root)
    with_handler = _context(machine.run(project_root / "src", "hook", "session-start"), "SessionStart")

    unfinished, spec_check, pack = without_handler.split("\n\n")
    assert unfinished.startswith("Unfinished work:")
    assert "`still_owed`" in unfinished
    assert spec_check.startswith("The spec check found 1 problem in 1 spec, the first in .studio/specs/bad.md")
    assert pack.startswith("This repository uses Studio's game pack. Read ")
    assert "update is available" not in with_handler
    assert "/studio-update" not in with_handler
    old_handler = migrate.UNRECOGNIZED_HANDLER_CONTEXT.format(locators="hooks.Stop[0].hooks[0]")
    assert with_handler.split("\n\n") == [unfinished, spec_check, pack, old_handler]
    assert "`motora migrate`" in old_handler


def test_session_start_is_silent_behind_the_projects_off_switch(machine, tmp_path):
    project_root = _project_with_a_session_brief(tmp_path / "game")
    _write(project_root / ".studio" / "update-check.off", "")

    assert _silent(machine.run(project_root, "hook", "session-start"))


def test_the_migrate_line_is_for_pinned_projects_only(tmp_path, capsys):
    legacy = _pinned(tmp_path / "legacy", LEGACY_PIN)
    _register_old_handler(legacy)

    run_phase._do_check_updates(SimpleNamespace(target=str(legacy)))

    assert capsys.readouterr().out == ""


@pytest.mark.skipif(NODE is None, reason="board capture runs in Node")
def test_board_capture_runs_only_when_the_project_has_a_board(machine, tmp_path):
    with_board = _pinned(tmp_path / "with-board", ONE)
    without_board = _pinned(tmp_path / "without-board", ONE)
    _board_config(with_board)
    spy_folder = tmp_path / "spy"
    spy_folder.mkdir()
    started = tmp_path / "node-started"
    _write(spy_folder / "node", f"#!/bin/sh\necho started >> {shlex.quote(str(started))}\n").chmod(0o755)
    spied_path = str(spy_folder) + os.pathsep + os.environ["PATH"]

    captured = machine.run(with_board / "src", "hook", "post-tool-use", stdin=_board_payload())
    skipped = machine.run(without_board, "hook", "post-tool-use", stdin=_board_payload(), PATH=spied_path)
    spied = machine.run(with_board, "hook", "post-tool-use", stdin=_board_payload(), PATH=spied_path)

    assert _silent(captured)
    saved, = _captures(with_board)
    assert json.loads(saved.read_text(encoding="utf-8"))["tool_use_id"] == "call-one"
    assert _silent(skipped)
    assert _captures(without_board) == []
    assert _silent(spied)
    assert started.read_text(encoding="utf-8") == "started\n"


@pytest.mark.skipif(NODE is None, reason="board capture runs in Node")
def test_registered_board_capture_finds_the_pinned_project_below_a_stray_manifest(machine, tmp_path):
    project_root = _pinned(tmp_path / "game", ONE)
    _board_config(project_root)
    cwd = _stray_manifest(project_root / "src" / "deep")

    result = machine.registered("post-tool-use", cwd, _board_payload())

    assert _silent(result)
    saved, = _captures(project_root)
    assert json.loads(saved.read_text(encoding="utf-8"))["tool_use_id"] == "call-one"


@pytest.mark.parametrize("event", EVENTS)
@pytest.mark.parametrize("place", ["no project", "legacy fixture"])
def test_every_event_is_silent_outside_a_pinned_project(machine, tmp_path, event, place):
    cwd = tmp_path
    if place == "legacy fixture":
        cwd = _pinned(tmp_path / "legacy", LEGACY_PIN)
        _write(cwd / ".studio" / "finish-check.txt", "a legacy message")
        _board_config(cwd)
    stdin = {"stop": _stop_payload(), "post-tool-use": _board_payload(),
             "pre-tool-use": _bash_payload("gh pr create --base other", cwd)}.get(event, "")

    through_the_launcher = machine.run(cwd, "hook", event, stdin=stdin)
    through_the_registration = machine.registered(event, cwd, stdin)

    assert _silent(through_the_launcher)
    assert _silent(through_the_registration)
    assert not (cwd / ".studio" / "board-reads").exists()
    if place == "legacy fixture":
        assert not _observation(cwd).exists()


def test_an_event_this_engine_does_not_know_exits_0(machine, tmp_path):
    project_root = _pinned(tmp_path / "game", ONE)

    assert _silent(machine.run(project_root, "hook", "an-event-from-a-newer-plugin", stdin="{}"))


def _policy_project(root: Path, tag: str, base: str = "main") -> Path:
    project_root = _pinned(root, tag)
    _write(project_root / ".studio" / "guard.toml", f'ask_before_merge = true\npr_base = "{base}"\n')
    _commit_all(project_root, "policy")
    return project_root


def test_a_pr_base_policy_denies_from_a_linked_worktree_and_from_a_subdirectory(machine, tmp_path):
    project_root = _policy_project(tmp_path / "game", ONE)
    worktree = _linked_worktree(project_root, tmp_path / "game-feature", "feature")
    engine = machine.entry(ONE) / "studio"

    for cwd in (worktree, worktree / "src" / "deep", project_root / "src" / "deep"):
        result = machine.run(cwd, "hook", "pre-tool-use", stdin=_bash_payload("gh pr create --base other", cwd))
        decision = _decision(result)
        assert decision["permissionDecision"] == "deny", cwd
        assert decision["permissionDecisionReason"].startswith("Studio guard (pr-base): ")
        allowed = machine.run(cwd, "hook", "pre-tool-use", stdin=_bash_payload("gh pr create --base main", cwd))
        assert _silent(allowed)
    assert engine.is_dir()
    assert not engine.is_relative_to(project_root)
    assert not (project_root / ".studio" / "source").exists()


def test_a_linked_worktree_without_its_own_control_files_uses_the_main_checkouts(machine, tmp_path):
    main = _pinned(tmp_path / "game", ONE)
    _write(main / ".gitignore", ".studio/*\n!.studio/VERSION\n")
    _commit_all(main, "ignore everything under .studio but the pin")
    _write(main / ".studio" / "finish-check.txt", "message of the main checkout")
    _write(main / ".studio" / "guard.toml", 'pr_base = "main"\n')
    worktree = _linked_worktree(main, tmp_path / "game-feature", "feature")
    _register_old_handler(worktree)
    cwd = worktree / "src"

    stop = machine.run(cwd, "hook", "stop", stdin=_stop_payload())
    guard = machine.run(cwd, "hook", "pre-tool-use", stdin=_bash_payload("gh pr create --base other", cwd))
    session_start = machine.run(cwd, "hook", "session-start")
    _write(main / ".studio" / "finish-check.off", "")
    _write(main / ".studio" / "update-check.off", "")
    stop_switched_off = machine.run(cwd, "hook", "stop", stdin=_stop_payload())
    session_start_switched_off = machine.run(cwd, "hook", "session-start")
    (main / ".studio" / "finish-check.off").unlink()
    _write(worktree / ".studio" / "finish-check.txt", "message of the worktree")
    own_message = machine.run(cwd, "hook", "stop", stdin=_stop_payload())

    assert not (worktree / ".studio" / "guard.toml").exists()
    assert _stop_reason(stop) == "message of the main checkout"
    assert _decision(guard)["permissionDecision"] == "deny"
    assert "`motora migrate`" in _context(session_start, "SessionStart")
    assert _silent(stop_switched_off)
    assert _silent(session_start_switched_off)
    assert _stop_reason(own_message) == "message of the worktree"


def _migrated(root: Path, pin_before: str | None) -> tuple[Path, str]:
    root.mkdir(parents=True)
    init_repository(root)
    if pin_before is None:
        _write(root / ".gitignore", ".studio/\n")
    else:
        _write(root / ".studio" / "VERSION", pin_before)
    _write(root / "src" / "keep.txt", "keep\n")
    _commit_all(root, "before the pin")
    before_the_pin = git(root, "rev-parse", "HEAD")
    _write(root / ".gitignore", ".studio/*\n!.studio/VERSION\n")
    _write(root / ".studio" / "VERSION", ONE + "\n")
    _commit_all(root, "pin")
    _write(root / ".studio" / "guard.toml", 'pr_base = "main"\n')
    return root.resolve(), before_the_pin


@pytest.mark.parametrize("pin_before", [None, LEGACY_PIN], ids=["no pin", "legacy pin"])
def test_a_checkout_from_before_the_pin_keeps_the_guard_its_repository_last_ran(machine, tmp_path, pin_before):
    project_root, before_the_pin = _migrated(tmp_path / "game", pin_before)
    machine.registered("pre-tool-use", project_root, _bash_payload("git status", project_root))
    observation = _observation(project_root).read_text(encoding="utf-8")
    git(project_root, "checkout", "-q", before_the_pin)
    sibling = tmp_path / "game-old"
    git(project_root, "worktree", "add", "-q", "--detach", str(sibling), before_the_pin)
    places = (project_root, project_root / "src", sibling.resolve() / "src")

    results = {cwd: machine.registered("pre-tool-use", cwd, _bash_payload("gh pr create --base other", cwd))
               for cwd in places}

    assert (project_root / ".studio" / "VERSION").exists() == (pin_before is not None)
    for cwd, result in results.items():
        assert _decision(result)["permissionDecision"] == "deny", cwd
    assert _observation(project_root).read_text(encoding="utf-8") == observation
    assert not _observation(sibling).exists()


@pytest.mark.parametrize("engine_line", [f"engine {ABSENT}", "engine source-checkout", "engine ", ""],
                         ids=["not cached", "source checkout", "no tag", "empty"])
@pytest.mark.parametrize("pin_before", [None, LEGACY_PIN], ids=["no pin", "legacy pin"])
def test_a_checkout_from_before_the_pin_passes_when_its_observed_engine_cannot_run(
        machine, tmp_path, pin_before, engine_line):
    project_root, before_the_pin = _migrated(tmp_path / "game", pin_before)
    git(project_root, "checkout", "-q", before_the_pin)
    observation = _observation(project_root)
    observation.write_text(f"{engine_line}\ngit-dir {_git_directory(project_root)}\n", encoding="utf-8")

    result = machine.registered("pre-tool-use", project_root,
                                _bash_payload("gh pr create --base other", project_root))

    assert _silent(result)
    assert observation.read_text(encoding="utf-8") == f"{engine_line}\ngit-dir {_git_directory(project_root)}\n"


@pytest.mark.parametrize("pin_before", [None, LEGACY_PIN], ids=["no pin", "legacy pin"])
def test_a_checkout_from_before_the_pin_passes_when_its_observed_engine_has_no_marker(machine, tmp_path, pin_before):
    project_root, before_the_pin = _migrated(tmp_path / "game", pin_before)
    git(project_root, "checkout", "-q", before_the_pin)
    machine.entry(UNMARKED).mkdir(parents=True, exist_ok=True)
    observation = _observation(project_root)
    observation.write_text(f"engine {UNMARKED}\ngit-dir {_git_directory(project_root)}\n", encoding="utf-8")

    result = machine.registered("pre-tool-use", project_root, _bash_payload("git checkout main", project_root))

    assert _silent(result)


def _guard_payloads(cwd: Path) -> dict[str, str]:
    return {
        "pr base denied": _bash_payload("gh pr create --base other", cwd),
        "pr base allowed": _bash_payload("gh pr create --base main", cwd),
        "pr edit denied": _bash_payload("gh pr edit 3 -B other", cwd),
        "merge asks": _bash_payload("gh pr merge 12 --squash", cwd),
        "merge denied where nobody can answer": _bash_payload("gh pr merge 12", cwd, permission_mode=None),
        "merge under bypass": _bash_payload("gh pr merge 12", cwd, permission_mode="bypassPermissions"),
        "git status": _bash_payload("git status --short", cwd),
        "git switch": _bash_payload("git switch -c another", cwd),
        "chained": _bash_payload("cd src && gh pr create --base other", cwd),
        "unguarded": _bash_payload("ls -la", cwd),
        "not json": "not json",
        "empty": "",
        "list": "[]",
        "null": "null",
        "no tool input": json.dumps({"cwd": str(cwd)}),
        "command not a string": json.dumps({"tool_input": {"command": ["git", "status"]}, "cwd": str(cwd)}),
        "cwd not a string": json.dumps({"tool_input": {"command": "git status"}, "cwd": 7}),
        "permission mode not a string": json.dumps(
            {"tool_input": {"command": "git status"}, "cwd": str(cwd), "permission_mode": 5}),
    }


def test_the_launcher_answers_every_guard_payload_as_the_guard_itself_does(machine, tmp_path):
    project_root = _policy_project(tmp_path / "game", ONE)
    cwd = project_root / "src" / "deep"
    machine.run(project_root, "where")
    guard = machine.entry(ONE) / "studio" / "command_guard.py"
    answers = {}

    for name, payload in _guard_payloads(cwd).items():
        through_the_launcher = machine.run(cwd, "hook", "pre-tool-use", stdin=payload)
        direct = subprocess.run([sys.executable, str(guard)], cwd=cwd, input=payload, capture_output=True, text=True,
                                env=machine.environment(STUDIO_PROJECT_ROOT=str(project_root)))
        assert (through_the_launcher.stdout, through_the_launcher.returncode) == (direct.stdout, direct.returncode), name
        answers[name] = (direct.returncode, direct.stdout)

    assert json.loads(answers["pr base denied"][1])["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert json.loads(answers["merge asks"][1])["hookSpecificOutput"]["permissionDecision"] == "ask"
    assert answers["git status"] == (0, "")
    assert answers["not json"] == (1, "")


def _studio_project(kind: str, tmp_path, source_checkout) -> Path:
    if kind == "source checkout":
        return source_checkout
    return _pinned(tmp_path / "game", ONE)


PLACES = ["pinned project", "source checkout"]


@pytest.mark.parametrize("kind", PLACES)
def test_the_registered_guard_blocks_when_the_launcher_is_missing(machine, tmp_path, source_checkout, kind):
    project_root = _studio_project(kind, tmp_path, source_checkout)
    plugin = _plugin_without_launcher(tmp_path / "plugin")
    cwd = project_root / "studio" if kind == "source checkout" else project_root / "src" / "deep"

    result = machine.registered("pre-tool-use", cwd, _bash_payload("git status", cwd), plugin=plugin)

    assert (result.returncode, result.stdout, result.stderr) == (2, "", LAUNCHER_MISSING)
    assert not _observation(project_root).exists()


@pytest.mark.parametrize("event", ["session-start", "stop", "post-tool-use"])
def test_every_other_registered_event_exits_0_when_the_launcher_is_missing(machine, tmp_path, event):
    project_root = _pinned(tmp_path / "game", ONE)
    _board_config(project_root)
    plugin = _plugin_without_launcher(tmp_path / "plugin")
    stdin = {"stop": _stop_payload(), "post-tool-use": _board_payload()}.get(event, "")

    result = machine.registered(event, project_root, stdin, plugin=plugin)

    assert _silent(result)


def _stray_manifest(directory: Path) -> Path:
    (directory / ".git").mkdir(parents=True)
    _write(directory / "studio" / "run_phase.py", "")
    _write(directory / "studio" / "studio.manifest.json", "{}")
    return directory


def test_the_registered_guard_blocks_below_a_stray_manifest_when_the_launcher_is_missing(machine, tmp_path):
    project_root = _pinned(tmp_path / "game", ONE)
    plugin = _plugin_without_launcher(tmp_path / "plugin")
    cwd = _stray_manifest(project_root / "src" / "deep")

    result = machine.registered("pre-tool-use", cwd, _bash_payload("git status", cwd), plugin=plugin)

    assert (result.returncode, result.stdout, result.stderr) == (2, "", LAUNCHER_MISSING)
    assert not _observation(project_root).exists()


def test_the_registered_guard_applies_the_pins_policy_below_a_stray_manifest(machine, tmp_path):
    project_root = _policy_project(tmp_path / "game", ONE)
    cwd = _stray_manifest(project_root / "src" / "deep")

    result = machine.registered("pre-tool-use", cwd, _bash_payload("gh pr create --base other", cwd))

    assert _decision(result)["permissionDecision"] == "deny"
    git_directory = _git_directory(project_root)
    assert (git_directory / OBSERVATION).read_text(encoding="utf-8") == f"engine {ONE}\ngit-dir {git_directory}\n"


@pytest.mark.parametrize("kind", PLACES)
def test_the_registered_guard_blocks_when_python3_is_absent_from_path(machine, tmp_path, source_checkout, kind):
    project_root = _studio_project(kind, tmp_path, source_checkout)
    path = _path_without_python(tmp_path / "tools")
    cache = tmp_path / "cache-naming-a-removed-python"
    _write(cache / "hook-python", str(tmp_path / "removed" / "python3") + "\n")
    session = {"PATH": path, "STUDIO_CACHE": str(cache)}

    result = machine.registered("pre-tool-use", project_root, _bash_payload("git status", project_root), **session)
    silent_event = machine.registered("stop", project_root, _stop_payload(), **session)

    assert (result.returncode, result.stdout, result.stderr) == (2, "", PYTHON_MISSING)
    assert not _observation(project_root).exists()
    assert _silent(silent_event)


@pytest.mark.parametrize("kind", PLACES)
def test_the_registered_guard_blocks_when_the_engine_fails(machine, tmp_path, source_checkout, kind):
    project_root = _studio_project(kind, tmp_path, source_checkout)

    result = machine.registered("pre-tool-use", project_root, "not json")

    assert result.returncode == 2
    assert result.stdout == ""
    assert "JSONDecodeError" in result.stderr
    assert result.stderr.endswith(GUARD_FAILED)
    assert not _observation(project_root).exists()


@pytest.mark.skipif(NODE is None, reason="board capture runs in Node")
def test_stop_and_capture_never_fetch_an_engine_and_the_guard_fetches_its_own(release, tmp_path):
    machine = HookMachine(tmp_path / "cache", release.remote)
    project_root = _pinned(tmp_path / "game", ONE)
    _board_config(project_root)

    stop = machine.registered("stop", project_root, _stop_payload())
    capture = machine.registered("post-tool-use", project_root, _board_payload())
    entries_before_the_guard = _engine_entries(machine)
    guard = machine.registered("pre-tool-use", project_root, _bash_payload("git status", project_root))

    assert _silent(stop)
    assert _silent(capture)
    assert _captures(project_root) == []
    assert entries_before_the_guard == set()
    assert _silent(guard)
    assert _engine_entries(machine) == {ONE}
    git_directory = _git_directory(project_root)
    assert (git_directory / OBSERVATION).read_text(encoding="utf-8") == f"engine {ONE}\ngit-dir {git_directory}\n"


def _labelled_python(path: Path, label: str, trace: Path) -> Path:
    wrapper = _write(path, (
        "#!/bin/sh\n"
        f"printf '%s %s\\n' {label} \"$*\" >> {shlex.quote(str(trace))}\n"
        f"exec {shlex.quote(sys.executable)} \"$@\"\n"))
    wrapper.chmod(0o755)
    return wrapper


def test_a_hook_starts_python_only_in_a_project_and_prefers_the_recorded_interpreter(release, tmp_path):
    machine = _cached(HookMachine(tmp_path / "cache", release.remote), ONE)
    plain = tmp_path / "plain"
    plain.mkdir()
    init_repository(plain)
    _write(plain / "README", "plain\n")
    _commit_all(plain, "start")
    plain_worktree = _linked_worktree(plain, tmp_path / "plain-feature", "feature")
    project_root = _pinned(tmp_path / "game", ONE)
    trace = tmp_path / "interpreter-calls.txt"
    record = machine.cache / "hook-python"
    _write(record, str(_labelled_python(tmp_path / "recorded" / "python", "recorded", trace)) + "\n")
    tools = _path_without_python(tmp_path / "tools")
    _labelled_python(Path(tools) / "python3", "path", trace)
    launcher = PLUGIN / "bin" / "motora"
    stdin = {"stop": _stop_payload(), "post-tool-use": _board_payload(),
             "pre-tool-use": _bash_payload("git status", plain)}

    outside = {event: machine.registered(event, plain, stdin.get(event, ""), PATH=tools) for event in EVENTS}
    outside_worktree = machine.registered("pre-tool-use", plain_worktree, _bash_payload("git status", plain_worktree),
                                          PATH=tools)
    no_board = machine.registered("post-tool-use", project_root, _board_payload(), PATH=tools)
    calls_before_the_project = trace.read_text(encoding="utf-8") if trace.exists() else ""
    guard = machine.registered("pre-tool-use", project_root, _bash_payload("git status", project_root), PATH=tools)
    recorded_by_the_launcher = record.read_text(encoding="utf-8")
    record.unlink()
    stop = machine.registered("stop", project_root, _stop_payload(), PATH=tools)

    for event, result in outside.items():
        assert _silent(result), event
    assert _silent(outside_worktree)
    assert _silent(no_board)
    assert calls_before_the_project == ""
    assert _silent(guard)
    assert recorded_by_the_launcher == sys.executable + "\n"
    assert _stop_reason(stop) == finish_check.DEFAULT_REASON
    assert trace.read_text(encoding="utf-8").splitlines() == [
        f"recorded {launcher} hook pre-tool-use", f"path {launcher} hook stop"]


def test_the_registered_guard_passes_outside_a_studio_project_even_without_its_launcher(machine, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    init_repository(plain)
    plugin = _plugin_without_launcher(tmp_path / "plugin")
    path = _path_without_python(tmp_path / "tools")

    result = machine.registered("pre-tool-use", plain, _bash_payload("gh pr create --base other", plain),
                                plugin=plugin, PATH=path)

    assert _silent(result)
    assert not _observation(plain).exists()


def test_the_registered_guard_passes_in_a_legacy_fixture_even_without_its_launcher(machine, tmp_path):
    legacy = _pinned(tmp_path / "legacy", LEGACY_PIN)
    plugin = _plugin_without_launcher(tmp_path / "plugin")

    result = machine.registered("pre-tool-use", legacy, _bash_payload("git status", legacy), plugin=plugin)

    assert _silent(result)
    assert not _observation(legacy).exists()


def test_the_registered_guard_passes_in_a_legacy_fixture_when_python3_is_absent(machine, tmp_path):
    legacy = _pinned(tmp_path / "legacy", LEGACY_PIN)
    path = _path_without_python(tmp_path / "tools")

    result = machine.registered("pre-tool-use", legacy, _bash_payload("git status", legacy), PATH=path)

    assert _silent(result)
    assert not _observation(legacy).exists()


@pytest.mark.parametrize("content, fix", [
    ("", "must hold one release tag"),
    ("not a tag!", "must hold one release tag"),
    (" " + LEGACY_PIN, "must hold one release tag"),
    (f"{ONE}\n{TWO}\n", "must hold one release tag"),
    (None, "cannot be read"),
], ids=["empty", "invalid tag", "brace not first", "two tags", "unreadable"])
def test_the_registered_guard_blocks_on_a_pin_that_is_not_one_tag(machine, tmp_path, content, fix):
    project_root = _pinned(tmp_path / "game", ONE)
    pin_file = project_root / ".studio" / "VERSION"
    if content is None:
        if os.geteuid() == 0:
            pytest.skip("root reads any file")
        pin_file.chmod(0)
    else:
        pin_file.write_text(content, encoding="utf-8")
    cwd = project_root / "src" / "deep"

    result = machine.registered("pre-tool-use", cwd, _bash_payload("git status", cwd))

    assert (result.returncode, result.stdout) == (2, "")
    assert re.fullmatch(BAD_PIN % fix, result.stderr)
    assert not _observation(project_root).exists()


def test_the_registered_guard_blocks_below_a_broken_pin_when_the_launcher_is_missing(machine, tmp_path):
    project_root = _pinned(tmp_path / "game", ONE)
    plugin = _plugin_without_launcher(tmp_path / "plugin")
    cwd = project_root / "src" / "deep"
    _write(cwd / ".studio" / "VERSION", "not a tag!")

    result = machine.registered("pre-tool-use", cwd, _bash_payload("git status", cwd), plugin=plugin)

    assert (result.returncode, result.stdout, result.stderr) == (2, "", LAUNCHER_MISSING)
    assert not _observation(project_root).exists()


def test_the_registered_guard_finds_the_project_of_the_physical_directory(machine, tmp_path):
    project_root = _policy_project(tmp_path / "game", ONE)
    physical = project_root / "src" / "deep"
    link = tmp_path / "link"
    link.symlink_to(physical)

    result = machine.registered("pre-tool-use", link, _bash_payload("gh pr create --base other", physical),
                                PWD=str(link))

    assert _decision(result)["permissionDecision"] == "deny"
    git_directory = _git_directory(project_root)
    assert (git_directory / OBSERVATION).read_text(encoding="utf-8") == f"engine {ONE}\ngit-dir {git_directory}\n"


def test_the_registered_guard_blocks_when_the_working_directory_cannot_be_resolved(machine, tmp_path):
    project_root = _pinned(tmp_path / "game", ONE)
    unresolved = "pwd() { return 1; }; " + REGISTERED["pre-tool-use"]

    result = subprocess.run(["/bin/sh", "-c", unresolved], cwd=project_root,
                            input=_bash_payload("git status", project_root),
                            env=machine.environment(CLAUDE_PLUGIN_ROOT=str(PLUGIN)),
                            capture_output=True, text=True, timeout=30)

    assert (result.returncode, result.stdout, result.stderr) == (2, "", DIRECTORY_UNRESOLVED)
    assert not _observation(project_root).exists()


@pytest.mark.parametrize("locale", ["C", "en_US.UTF-8"])
def test_the_source_checkout_check_reads_the_manifest_the_same_in_any_locale(machine, tmp_path, locale):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    init_repository(checkout)
    _write(checkout / "studio" / "run_phase.py", "")
    (checkout / "studio" / "studio.manifest.json").write_bytes(b'{"name": "\xff", "engine_api": 1}')
    plugin = _plugin_without_launcher(tmp_path / "plugin")

    result = machine.registered("pre-tool-use", checkout, _bash_payload("git status", checkout),
                                plugin=plugin, LC_ALL=locale)

    assert (result.returncode, result.stdout, result.stderr) == (2, "", LAUNCHER_MISSING)


CONFLICTED_MANIFEST = (
    '<<<<<<< HEAD\n{"name": "studio", "engine_api": 1}\n=======\n'
    '{"name": "studio", "engine_api": 1, "version": "next"}\n>>>>>>> other\n'
)


def test_the_registered_guard_applies_a_source_checkouts_policy_while_its_manifest_is_conflicted(
        machine, source_checkout):
    (source_checkout / "studio" / "studio.manifest.json").write_text(CONFLICTED_MANIFEST, encoding="utf-8")
    _write(source_checkout / "studio" / ".studio" / "guard.toml", 'pr_base = "main"\n')
    cwd = source_checkout / "studio"

    result = machine.registered("pre-tool-use", cwd, _bash_payload("gh pr create --base other", cwd))

    assert _decision(result)["permissionDecision"] == "deny"
    assert _observation(source_checkout).read_text(encoding="utf-8") == (
        f"engine source-checkout\ngit-dir {source_checkout / '.git'}\n")


@pytest.mark.parametrize("manifest, engine_marker, expected", [
    ('{"engine_api": 1}', False, True),
    ('{"engine_api": null}', False, True),
    (CONFLICTED_MANIFEST, False, True),
    ('{"name": "studio"}', False, False),
    (None, False, False),
    ('{"engine_api": 1}', True, False),
], ids=["valid", "null", "conflicted", "no key", "no manifest", "engine cache entry"])
def test_the_shell_and_the_launcher_agree_on_what_a_source_checkout_is(tmp_path, manifest, engine_marker, expected):
    checkout = tmp_path / "checkout"
    _write(checkout / ".git" / "HEAD", "ref: refs/heads/main\n")
    _write(checkout / "studio" / "run_phase.py", "")
    if manifest is not None:
        _write(checkout / "studio" / "studio.manifest.json", manifest)
    if engine_marker:
        _write(checkout / ".git" / "studio-engine.json", "{}")
    shell_test = REGISTERED["stop"].split('until [ -f "$d/.studio/VERSION" ] || ', 1)[1].split("; do ", 1)[0]

    shell = subprocess.run(["/bin/sh", "-c", f"d=$1; if {shell_test}; then echo yes; fi", "sh", str(checkout)],
                           capture_output=True, text=True)

    assert (shell.stdout == "yes\n") == expected
    assert launcher.is_source_checkout(str(checkout)) == expected


def test_no_hook_takes_an_engine_cache_entry_for_a_source_checkout(machine):
    entry = machine.entry(ONE)
    cwd = entry / "studio"

    results = {event: machine.registered(event, cwd, {"stop": _stop_payload(), "post-tool-use": _board_payload(),
                                                      "pre-tool-use": _bash_payload("git status", cwd)}.get(event, ""))
               for event in EVENTS}

    for event, result in results.items():
        assert _silent(result), event
    assert not (entry / ".git" / OBSERVATION).exists()


@pytest.mark.parametrize("kind", PLACES)
@pytest.mark.parametrize("broken", ["launcher missing", "python3 absent", "engine fails", "healthy"])
def test_the_registered_guard_passes_whenever_the_role_flag_is_set(machine, tmp_path, source_checkout, kind, broken):
    project_root = _studio_project(kind, tmp_path, source_checkout)
    _write(project_root / ".studio" / "guard.toml", 'pr_base = "main"\n')
    _write(project_root / "studio" / ".studio" / "guard.toml", 'pr_base = "main"\n')
    options = {"STUDIO_FORGE_ROLE": "1"}
    stdin = _bash_payload("gh pr create --base other", project_root)
    if broken == "launcher missing":
        options["plugin"] = _plugin_without_launcher(tmp_path / "plugin")
    if broken == "python3 absent":
        options["PATH"] = _path_without_python(tmp_path / "tools")
    if broken == "engine fails":
        stdin = "not json"

    result = machine.registered("pre-tool-use", project_root, stdin, **options)
    through_the_launcher = machine.run(project_root, "hook", "pre-tool-use", stdin=stdin, STUDIO_FORGE_ROLE="1")
    observed_as_a_role = _observation(project_root).exists()
    without_the_flag = machine.registered("pre-tool-use", project_root,
                                          _bash_payload("gh pr create --base other", project_root))

    assert _silent(result)
    assert _silent(through_the_launcher)
    assert not observed_as_a_role
    assert _decision(without_the_flag)["permissionDecision"] == "deny"


@pytest.mark.parametrize("event", EVENTS)
def test_an_empty_role_flag_still_suppresses_every_plugin_hook(machine, tmp_path, event):
    project_root = _project_with_a_session_brief(tmp_path / "game")
    _board_config(project_root)
    stdin = {"stop": _stop_payload(), "post-tool-use": _board_payload(), "pre-tool-use": "not json"}.get(event, "")

    result = machine.run(project_root, "hook", event, stdin=stdin, STUDIO_FORGE_ROLE="")

    assert _silent(result)
    assert _silent(machine.registered(event, project_root, stdin, STUDIO_FORGE_ROLE=""))
    assert _captures(project_root) == []


@pytest.mark.parametrize("command_text, decided", [("git status --short", None), ("gh pr create --base other", "deny")])
def test_a_verdict_through_the_registration_leaves_the_observation(machine, tmp_path, command_text, decided):
    project_root = _policy_project(tmp_path / "game", ONE)
    worktree = _linked_worktree(project_root, tmp_path / "game-feature", "feature")
    cwd = worktree / "src" / "deep"

    result = machine.registered("pre-tool-use", cwd, _bash_payload(command_text, cwd))

    decision = _decision(result)
    assert (decision or {}).get("permissionDecision") == decided
    git_directory = _git_directory(worktree)
    assert git_directory == _git_directory(project_root) / "worktrees" / worktree.name
    assert (git_directory / OBSERVATION).read_text(encoding="utf-8") == f"engine {ONE}\ngit-dir {git_directory}\n"
    assert sorted(path.name for path in git_directory.iterdir() if path.name.startswith(OBSERVATION)) == [OBSERVATION]
    assert not _observation(project_root).exists()
    assert git(worktree, "status", "--porcelain") == ""


def test_a_verdict_rewrites_the_observation_only_when_it_differs(machine, tmp_path):
    project_root = _pinned(tmp_path / "game", ONE)
    observation = _observation(project_root)
    expected = f"engine {ONE}\ngit-dir {_git_directory(project_root)}\n"
    stale = {
        "another engine": expected.replace(ONE, TWO),
        "a third line": expected + "extra\n",
        "no final newline": expected.rstrip("\n"),
    }
    rewritten = {}

    for name, content in stale.items():
        observation.write_text(content, encoding="utf-8")
        assert _silent(machine.registered("pre-tool-use", project_root, _bash_payload("git status", project_root)))
        rewritten[name] = observation.read_text(encoding="utf-8")
    matching = observation.stat().st_ino
    assert _silent(machine.registered("pre-tool-use", project_root, _bash_payload("git status", project_root)))

    assert rewritten == {name: expected for name in stale}
    assert observation.stat().st_ino == matching
    assert observation.read_text(encoding="utf-8") == expected


def test_a_verdict_in_the_source_checkout_names_the_source_checkout(machine, source_checkout):
    cwd = source_checkout / "studio"

    result = machine.registered("pre-tool-use", cwd, _bash_payload("git status --short", cwd))

    assert _silent(result)
    git_directory = source_checkout / ".git"
    assert _observation(source_checkout).read_text(encoding="utf-8") == (
        f"engine source-checkout\ngit-dir {git_directory}\n")


def test_a_direct_hook_call_leaves_no_observation(machine, tmp_path):
    project_root = _policy_project(tmp_path / "game", ONE)

    result = machine.run(project_root, "hook", "pre-tool-use",
                         stdin=_bash_payload("gh pr create --base other", project_root))

    assert _decision(result)["permissionDecision"] == "deny"
    assert not _observation(project_root).exists()


def _tracing_python(folder: Path) -> SimpleNamespace:
    folder.mkdir()
    trace = folder / "engine-calls.txt"
    wrapper = _write(folder / "traced-python", (
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {shlex.quote(str(trace))}\n"
        f"exec {shlex.quote(sys.executable)} \"$@\"\n"))
    wrapper.chmod(0o755)
    return SimpleNamespace(python=str(wrapper), trace=trace)


@pytest.mark.skipif(NODE is None, reason="board capture runs in Node")
def test_every_registered_command_acts_on_the_worktree_it_runs_in_not_the_session_checkout(machine, tmp_path):
    session_checkout = _pinned(tmp_path / "game", ONE)
    _write(session_checkout / ".studio" / "finish-check.txt", "message of the session checkout")
    _write(session_checkout / ".studio" / "guard.toml", 'pr_base = "main"\n')
    _commit_all(session_checkout, "session checkout policy")
    worktree = _linked_worktree(session_checkout, tmp_path / "game-entered", "entered")
    _write(worktree / ".studio" / "VERSION", TWO)
    _write(worktree / ".studio" / "finish-check.txt", "message of the entered worktree")
    _write(worktree / ".studio" / "guard.toml", 'pr_base = "develop"\n')
    _commit_all(worktree, "entered worktree pin and policy")
    _write(worktree / ".studio" / "specs" / "a-feature.md", OWED_SPEC)
    _write(worktree / ".studio" / "specs" / "a-feature-eval-results.md", OWED_RESULTS)
    _register_old_handler(worktree)
    _board_config(worktree)
    cwd = worktree / "src" / "deep"
    traced = _tracing_python(tmp_path / "traced")
    session = {"CLAUDE_PROJECT_DIR": str(session_checkout), "STUDIO_PYTHON": traced.python}

    session_start = machine.registered("session-start", cwd, "", **session)
    stop = machine.registered("stop", cwd, _stop_payload(), **session)
    aimed_at_main = machine.registered("pre-tool-use", cwd, _bash_payload("gh pr create --base main", cwd), **session)
    aimed_at_develop = machine.registered("pre-tool-use", cwd, _bash_payload("gh pr create --base develop", cwd),
                                          **session)
    capture = machine.registered("post-tool-use", cwd, _board_payload(), **session)

    dispatcher = str(machine.entry(TWO) / "studio" / "hook.py")
    dispatched = [line.split() for line in traced.trace.read_text(encoding="utf-8").splitlines() if "hook.py" in line]
    assert dispatched == [[dispatcher, event] for event in
                          ("session-start", "stop", "pre-tool-use", "pre-tool-use", "post-tool-use")]
    brief = _context(session_start, "SessionStart").split("\n\n")
    assert brief[0].startswith("Unfinished work:")
    assert brief[-1] == migrate.UNRECOGNIZED_HANDLER_CONTEXT.format(locators="hooks.Stop[0].hooks[0]")
    assert _stop_reason(stop) == "message of the entered worktree"
    denied = _decision(aimed_at_main)
    assert denied["permissionDecision"] == "deny"
    assert "target develop; this one targets main" in denied["permissionDecisionReason"]
    assert _silent(aimed_at_develop)
    assert _silent(capture)
    assert len(_captures(worktree)) == 1
    assert _captures(session_checkout) == []
    git_directory = _git_directory(worktree)
    assert (git_directory / OBSERVATION).read_text(encoding="utf-8") == f"engine {TWO}\ngit-dir {git_directory}\n"
    assert not _observation(session_checkout).exists()


def test_the_live_test_has_a_u3_section_that_is_skipped_without_the_switch():
    environment = {name: value for name, value in os.environ.items() if name != "STUDIO_LIVE_PROOF"}

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/test_pinned_engine_live.py", "-k", "u3", "-q", "-rs",
         "-p", "no:cacheprovider"],
        cwd=STUDIO, env=environment, capture_output=True, text=True)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 skipped" in result.stdout
    assert "set STUDIO_LIVE_PROOF=1" in result.stdout


ROLE_RECORDER = """#!{python}
import json, os, subprocess, sys
arguments = sys.argv[1:]
turns = [json.loads(line) for line in sys.stdin.read().splitlines() if line.strip()]
prompt = next(turn["message"]["content"] for turn in turns if turn.get("type") == "user")
settings = json.loads(arguments[arguments.index("--settings") + 1]) if "--settings" in arguments else {{}}
groups = settings.get("hooks", {{}}).get("PreToolUse", [])
answers = {{}}
for name, text in (("pr_base", "gh pr create --base other"), ("switch", "git switch main")):
    payload = json.dumps({{"tool_name": "Bash", "tool_input": {{"command": text}}, "cwd": os.getcwd(),
                          "permission_mode": "acceptEdits"}})
    answers[name] = []
    for group in groups:
        for handler in group["hooks"]:
            ran = subprocess.run(["/bin/sh", "-c", handler["command"]], input=payload, capture_output=True, text=True)
            answers[name].append({{"status": ran.returncode, "stdout": ran.stdout, "stderr": ran.stderr}})
with open({record!r}, "a", encoding="utf-8") as handle:
    handle.write(json.dumps({{
        "stage": "writer" if "You are the WRITER" in prompt else "editor",
        "role_flag": os.environ.get("STUDIO_FORGE_ROLE"),
        "groups": groups, "answers": answers,
    }}) + "\\n")
replay = "".join(json.dumps(turn) + "\\n" for turn in turns)
finished = subprocess.run([sys.executable, {fixture!r}, *arguments], input=replay, text=True)
sys.exit(finished.returncode)
"""

CODEX_RECORDER = """#!{python}
import json, os, sys
with open({record!r}, "a", encoding="utf-8") as handle:
    handle.write(json.dumps({{"role_flag": os.environ.get("STUDIO_FORGE_ROLE")}}) + "\\n")
os.execv(sys.executable, [sys.executable, {fixture!r}, *sys.argv[1:]])
"""

HOST_RECORDER = """#!{python}
import json, os, sys
with open({record!r}, "a", encoding="utf-8") as handle:
    handle.write(json.dumps({{"role_flag": os.environ.get("STUDIO_FORGE_ROLE")}}) + "\\n")
os.execv({node!r}, [{node!r}, *sys.argv[1:]])
"""


def _repository_with_an_approved_unit(root: Path) -> Path:
    root.mkdir()
    init_repository(root)
    _write(root / ".studio" / "specs" / "demo.md", (
        "---\nstatus: approved\n---\n## Build Plan\n"
        "### 1. `demo_unit` — Show a demo\n- [ ] Prints **demo**.\n"))
    _commit_all(root, "fixture")
    return root.resolve()


def _json_lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.skipif(NODE is None, reason="the /forge host requires Node")
@pytest.mark.parametrize("claude_role, codex_role", [("writer", "editor"), ("editor", "writer")])
def test_only_roles_carry_the_role_flag_and_each_claude_role_keeps_the_guard(
        tmp_path, tmp_path_factory, monkeypatch, claude_role, codex_role, unsuspended_engine):
    project = _repository_with_an_approved_unit(tmp_path / "game")
    binaries = tmp_path_factory.mktemp("recording-clis")
    records = SimpleNamespace(claude=binaries / "claude.jsonl", codex=binaries / "codex.jsonl",
                              host=binaries / "host.jsonl", gate=binaries / "gate.txt")
    claude_fixture = _write(binaries / "claude_fixture.py", CLAUDE_FORGE_FIXTURE)
    codex_fixture = _write(binaries / "codex_fixture.py", CODEX_FORGE_FIXTURE)
    (binaries / "git").symlink_to(shutil.which("git"))
    python = sys.executable
    recorders = {
        "claude": ROLE_RECORDER.format(python=python, record=str(records.claude), fixture=str(claude_fixture)),
        "codex": CODEX_RECORDER.format(python=python, record=str(records.codex), fixture=str(codex_fixture)),
        "node": HOST_RECORDER.format(python=python, record=str(records.host), node=NODE),
    }
    for name, body in recorders.items():
        _write(binaries / name, body).chmod(0o755)
    monkeypatch.setenv("PATH", str(binaries))
    monkeypatch.delenv("STUDIO_FORGE_ROLE", raising=False)
    gate = f"echo gate=${{STUDIO_FORGE_ROLE:-unset}} >> {records.gate}"
    _write(project / ".studio" / "implementation_loop.toml", f"[gate]\ntest_command = {json.dumps(gate)}\n")
    _write(project / ".studio" / "guard.toml", 'pr_base = "main"\n')
    command(project, "git", "add", ".", check=True)
    command(project, "git", "commit", "-qm", "gate and policy", check=True)

    run = cli(project, "--spec", "demo", f"--{claude_role}-runtime", "claude", f"--{codex_role}-runtime", "codex",
              entry=unsuspended_engine)

    assert run.returncode == 0, run.stdout + run.stderr
    assert [record["role_flag"] for record in _json_lines(records.host)] == [None]
    gate_lines = records.gate.read_text(encoding="utf-8").splitlines()
    assert gate_lines
    assert set(gate_lines) == {"gate=unset"}
    assert [record["role_flag"] for record in _json_lines(records.codex)] == ["1"]
    role, = _json_lines(records.claude)
    assert role["stage"] == claude_role
    assert role["role_flag"] == "1"
    group, = role["groups"]
    assert group["matcher"] == "Bash"
    assert [handler["if"] for handler in group["hooks"]] == ["Bash(git *)", "Bash(gh *)"]
    for answer in role["answers"]["pr_base"]:
        assert answer["status"] == 0, answer["stderr"]
        decision = json.loads(answer["stdout"])["hookSpecificOutput"]
        assert decision["permissionDecision"] == "deny"
        assert decision["permissionDecisionReason"].startswith("Studio guard (pr-base): ")
    for answer in role["answers"]["switch"]:
        assert answer["status"] == 0, answer["stderr"]
        decision = json.loads(answer["stdout"])["hookSpecificOutput"]
        assert decision["permissionDecision"] == "deny"
        assert decision["permissionDecisionReason"].startswith("Studio guard (forge-branch-lock): ")
        assert "demo_unit" in decision["permissionDecisionReason"]


@pytest.mark.skipif(NODE is None, reason="the /forge host requires Node")
def test_a_role_guard_that_cannot_run_blocks_the_command(tmp_path):
    script = _write(tmp_path / "role_guard.mjs", (
        "import {roleGuardCommand} from " + json.dumps((STUDIO / "forge_host.mjs").as_uri()) + "\n"
        "console.log(roleGuardCommand({work_dir: process.argv[2]}))\n"))
    work_dir = tmp_path / "it's a work dir"
    work_dir.mkdir()
    printed = subprocess.run([NODE, str(script), str(work_dir)], capture_output=True, text=True, check=True,
                             env={**os.environ, "STUDIO_FORGE_PYTHON": sys.executable}).stdout.strip()
    probe = _write(tmp_path / "probe.py", "import os, sys\nprint(os.environ['STUDIO_PROJECT_ROOT'])\nsys.exit(0)\n")
    healthy = printed.replace(shlex.quote(str(STUDIO / "command_guard.py")), shlex.quote(str(probe)))
    assert healthy != printed

    failed = subprocess.run(["/bin/sh", "-c", printed], input="not json", capture_output=True, text=True)
    bound = subprocess.run(["/bin/sh", "-c", healthy], input="{}", capture_output=True, text=True)

    assert failed.returncode == 2
    assert failed.stdout == ""
    assert failed.stderr.splitlines()[-1].startswith("Studio guard (failed): the guard itself failed")
    assert (bound.returncode, bound.stdout) == (0, str(work_dir) + "\n")
