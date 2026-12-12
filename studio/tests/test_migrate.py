import hashlib
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import migrate
import pin
import run_phase
from legacy_install_support import (INSTALLER_AGENTS_LINE, OLDER_INSTALLER_AGENTS_LINE, command_guard_command,
                                    legacy_handlers, legacy_install)
from pinned_engine_support import REPO, copy_engine, git, init_repository, write_marker
from test_launcher import Machine, _assert_launcher_error, _commit_all, _pinned, launcher

STUDIO = REPO / "studio"
ONE = "v1.0.0"
TWO = "v2.0.0"
ABSENT = "v9.9.9"
OBSERVATION = "studio-guard-observed"
OUTPUT_TYPES = {
    "schema": int, "status": str, "pin": str,
    "deleted": list, "kept_modified": list, "kept_unknown": list, "kept_unsafe": list,
    "settings_removed": list, "settings_unrecognized": list,
    "agents_md": str, "waiting_for": list, "refused_because": (str, type(None)), "preserved_mismatch": list,
}
AGENTS_VALUES = {"rewritten", "unrecognized", "absent", "waiting"}
NON_GUARD_HANDLERS = ["hooks.PostToolUse[0].hooks[0]", "hooks.SessionStart[0].hooks[0]", "hooks.Stop[0].hooks[0]"]
GUARD_HANDLERS = ["hooks.PreToolUse[0].hooks[0]", "hooks.PreToolUse[0].hooks[1]"]
UNMANIFESTED_SCRIPTS = [".studio/source/command_guard.py", ".studio/source/finish_check.py"]


@pytest.fixture(scope="module")
def release(tmp_path_factory):
    root = tmp_path_factory.mktemp("migrate-release").resolve()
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


@pytest.fixture(scope="module")
def machine(release):
    return Machine(release.root / "cache", release.remote)


def _legacy(root: Path) -> Path:
    (root / ".studio").mkdir(parents=True)
    (root / ".studio" / "board.json").write_text("{}", encoding="utf-8")
    (root / ".studio" / "guard.toml").write_text('pr_base = "main"\n', encoding="utf-8")
    (root / ".studio" / "specs").mkdir()
    (root / ".studio" / "specs" / "lantern.md").write_text("# Lantern\n", encoding="utf-8")
    legacy_install(root, STUDIO)
    init_repository(root)
    _commit_all(root, "legacy install")
    return root.resolve()


def test_a_fixture_repository_starts_no_background_maintenance(tmp_path):
    init_repository(tmp_path)

    assert git(tmp_path, "config", "--get", "maintenance.auto") == "false"


def _activated(root: Path, tag: str) -> Path:
    project = _legacy(root)
    (project / ".studio" / "VERSION").write_text(tag + "\n", encoding="utf-8")
    _commit_all(project, "pin")
    return project


def _git_directory(project: Path) -> str:
    return git(project, "rev-parse", "--absolute-git-dir")


def _observe(project: Path, engine: str, git_directory: str | None = None) -> None:
    own = _git_directory(project)
    text = f"engine {engine}\ngit-dir {git_directory or own}\n"
    (Path(own) / OBSERVATION).write_text(text, encoding="utf-8")


def _snapshot(root: Path) -> dict[str, str]:
    listing = {}
    for directory, subdirectories, files in os.walk(root):
        for name in subdirectories + files:
            path = Path(directory) / name
            relative = str(path.relative_to(root))
            if path.is_symlink():
                listing[relative] = "link to " + os.readlink(path)
            elif path.is_dir():
                listing[relative] = "directory"
            else:
                listing[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return listing


def _manifest(project: Path) -> dict:
    return json.loads((project / ".studio" / "MANIFEST.json").read_text(encoding="utf-8"))


def _write_manifest(project: Path, manifest) -> None:
    (project / ".studio" / "MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")


def _settings(project: Path) -> dict:
    return json.loads((project / ".claude" / "settings.local.json").read_text(encoding="utf-8"))


def _write_settings(project: Path, settings: dict) -> None:
    (project / ".claude" / "settings.local.json").write_text(json.dumps(settings, indent=2), encoding="utf-8")


def _assert_contract(report: dict) -> None:
    assert list(report) == list(OUTPUT_TYPES)
    for name, expected in OUTPUT_TYPES.items():
        assert isinstance(report[name], expected), name
        if expected is list:
            assert all(isinstance(item, str) for item in report[name]), name
    assert type(report["schema"]) is int and report["schema"] == 1
    assert report["agents_md"] in AGENTS_VALUES
    assert report["preserved_mismatch"] == []


def _dry_run(machine: Machine, project: Path, *arguments: str, **extra: str) -> dict:
    before = _snapshot(project)
    result = machine.run(project, "migrate", *arguments, "--dry-run", **extra)
    assert _snapshot(project) == before
    report = json.loads(result.stdout)
    _assert_contract(report)
    expected_exit = {"planned": 0, "refused": 2}[report["status"]]
    assert result.returncode == expected_exit, result.stdout + result.stderr
    assert (report["refused_because"] is None) == (report["status"] == "planned")
    return report


def _planned(machine: Machine, project: Path, *arguments: str) -> dict:
    report = _dry_run(machine, project, *arguments)
    assert report["status"] == "planned", report
    return report


def _assert_refused(machine: Machine, project: Path, reason: str, *arguments: str, **extra: str) -> None:
    report = _dry_run(machine, project, *arguments, **extra)
    assert report["status"] == "refused"
    assert report["refused_because"] == reason
    for name, expected in OUTPUT_TYPES.items():
        if expected is list:
            assert report[name] == [], name


def _installed(key: str) -> str:
    return key if key.startswith(".claude/") else f".studio/source/{key}"


def _matching_manifest_files_in_roots(project: Path) -> list[str]:
    roots = (".claude/commands/", ".claude/workflows/", ".studio/source/")
    matching = []
    for key, digest in _manifest(project).items():
        installed = _installed(key)
        if not installed.startswith(roots):
            continue
        path = project / installed
        if path.is_file() and not path.is_symlink() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            matching.append(installed)
    return sorted(matching)


def test_an_unparseable_settings_file_is_refused(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    (project / ".claude" / "settings.local.json").write_text('{"hooks": ', encoding="utf-8")
    _assert_refused(machine, project, "settings_not_json", "--to", ONE)


@pytest.mark.parametrize("content", [
    "{not json", "[]", json.dumps({"run_phase.py": 5}), json.dumps({"run_phase.py": "abc123"}),
    json.dumps({"run_phase.py": "g" * 64}),
])
def test_an_invalid_manifest_is_refused(machine, tmp_path, content):
    project = _legacy(tmp_path / "game")
    (project / ".studio" / "MANIFEST.json").write_text(content, encoding="utf-8")
    _assert_refused(machine, project, "manifest_invalid", "--to", ONE)


@pytest.mark.parametrize("key", [
    "/etc/passwd", "", "docs\\API.md", "docs//API.md", "./run_phase.py", "docs/../../outside.py", "docs/.",
    ".claude/commands/../../escape.md", "docs/",
])
def test_an_invalid_manifest_key_is_refused_by_name(machine, tmp_path, key):
    project = _legacy(tmp_path / "game")
    manifest = _manifest(project)
    manifest[key] = "0" * 64
    _write_manifest(project, manifest)
    _assert_refused(machine, project, f"manifest_key_invalid:{key}", "--to", ONE)


@pytest.mark.parametrize("linked", [".claude/commands", ".claude/workflows", ".studio/source", ".claude",
                                    ".studio/source/docs", ".studio/source/packs/game"])
def test_a_symlinked_deletion_root_or_directory_above_an_entry_is_refused(machine, tmp_path, linked):
    project = _legacy(tmp_path / "game")
    moved = tmp_path / "moved-away"
    (project / linked).rename(moved)
    (project / linked).symlink_to(moved, target_is_directory=True)
    _assert_refused(machine, project, f"symlinked_ancestor:{linked}", "--to", ONE)


def test_a_pin_git_would_ignore_is_refused(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    git(project, "rm", "-q", "--cached", ".studio/VERSION")
    (project / ".gitignore").write_text(".studio/\n", encoding="utf-8")
    _assert_refused(machine, project, "pin_ignored", "--to", ONE)


def _the_pin_ignored_line(stderr: str, command: str) -> str:
    prefix = f"motora {command}: pin_ignored: "
    lines = [line for line in stderr.splitlines() if line.startswith(prefix)]
    assert len(lines) == 1, stderr
    return lines[0]


def _assert_it_names_the_fix(line: str) -> None:
    assert "`.studio/*` instead of `.studio/`" in line
    assert "`!.studio/VERSION`" in line
    assert ".git/info/exclude" in line


@pytest.mark.parametrize("rules", [".gitignore", ".git/info/exclude"])
def test_a_refused_ignored_pin_names_a_fix_that_works(machine, tmp_path, rules):
    project = _legacy(tmp_path / "game")
    git(project, "rm", "-q", "--cached", ".studio/VERSION")
    with (project / rules).open("a", encoding="utf-8") as handle:
        handle.write(".studio/\n")

    refused = machine.run(project, "migrate", "--to", ONE, "--dry-run")
    _assert_it_names_the_fix(_the_pin_ignored_line(refused.stderr, "migrate"))
    text = (project / rules).read_text(encoding="utf-8")
    (project / rules).write_text(text.replace(".studio/\n", ".studio/*\n!.studio/VERSION\n"), encoding="utf-8")

    assert json.loads(refused.stdout)["refused_because"] == "pin_ignored"
    assert pin.pin_eligibility(project) is None
    assert _planned(machine, project, "--to", ONE)["pin"] == ONE


def test_the_engines_init_refusing_an_ignored_pin_names_the_same_fix(tmp_path, capsys):
    project = tmp_path / "game"
    project.mkdir()
    (project / ".gitignore").write_text(".studio/\n", encoding="utf-8")
    init_repository(project)

    report, exit_code = pin.init(STUDIO, project, ONE)

    assert (report["refused_because"], exit_code) == ("pin_ignored", 2)
    _assert_it_names_the_fix(_the_pin_ignored_line(capsys.readouterr().err, "init"))


def test_a_to_that_differs_from_a_tag_pin_is_refused(machine, tmp_path):
    project = _activated(tmp_path / "game", ONE)
    _assert_refused(machine, project, "pin_differs", "--to", TWO)
    assert _planned(machine, project, "--to", ONE)["pin"] == ONE


def test_an_engine_whose_cache_entry_changed_is_refused(release, tmp_path):
    own_machine = Machine((tmp_path / "cache").resolve(), release.remote)
    project = _legacy(tmp_path / "game")
    _planned(own_machine, project, "--to", ONE)
    edited = own_machine.entry(ONE) / "studio" / "LICENSE"
    edited.chmod(0o644)
    edited.write_text("edited by hand\n", encoding="utf-8")
    _assert_refused(own_machine, project, "engine_self_check:where_unverified", "--to", ONE)


def test_an_engine_that_writes_outside_the_projects_output_is_refused(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _assert_refused(machine, project, "engine_self_check:output_root", "--to", ONE,
                    STUDIO_ARTIFACT_ROOT=str(elsewhere))


def _tiny_engine(root: Path, forge_body: str) -> Path:
    commands = root / "studio" / "commands"
    commands.mkdir(parents=True)
    (commands / "forge.md").write_text(f"---\ndescription: forge\n---\n{forge_body}", encoding="utf-8")
    init_repository(root)
    _commit_all(root, "engine")
    write_marker(root, ONE, git(root, "rev-parse", "HEAD"))
    return root / "studio"


@pytest.mark.parametrize("forge_body, expected", [
    ("Build the unit.\n", None), ("  \n", "engine_self_check:prompt_forge"),
])
def test_the_self_check_needs_a_forge_body(tmp_path, forge_body, expected):
    engine = _tiny_engine(tmp_path / "engine", forge_body)
    project = tmp_path / "game"
    assert migrate.engine_self_check(engine, project, project / ".studio" / "output", ONE) == expected


def test_the_self_check_fails_an_engine_with_no_forge_body_at_all(tmp_path):
    engine = _tiny_engine(tmp_path / "engine", "Build the unit.\n")
    (engine / "commands" / "forge.md").unlink()
    _commit_all(tmp_path / "engine", "no forge")
    write_marker(tmp_path / "engine", ONE, git(tmp_path / "engine", "rev-parse", "HEAD"))
    project = tmp_path / "game"
    assert migrate.engine_self_check(engine, project, project / ".studio" / "output", ONE) == "engine_self_check:prompt_forge"


def test_the_self_check_refuses_an_engine_of_another_release(tmp_path):
    engine = _tiny_engine(tmp_path / "engine", "Build the unit.\n")
    project = tmp_path / "game"
    assert migrate.engine_self_check(engine, project, project / ".studio" / "output", TWO) == "engine_self_check:tag"


def test_a_second_tag_cannot_pin_a_release_the_launcher_did_not_check(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    legacy_pin = _pin_text(project)

    _assert_refused(machine, project, "engine_self_check:tag", "--to", ONE, "--to", TWO)
    real_run = machine.run(project, "migrate", "--to", ONE, "--to", TWO)

    assert real_run.returncode == 2
    assert json.loads(real_run.stdout)["refused_because"] == "engine_self_check:tag"
    assert _pin_text(project) == legacy_pin


def test_settings_with_a_number_json_cannot_write_back_are_refused(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    settings = project / ".claude" / "settings.local.json"
    text = settings.read_text(encoding="utf-8").rstrip()
    assert text.endswith("}")
    settings.write_text(text[:-1].rstrip() + ',\n  "limit": 1e400\n}\n', encoding="utf-8")
    assert json.loads(settings.read_text(encoding="utf-8"))["limit"] == float("inf")

    _assert_refused(machine, project, "settings_not_json", "--to", ONE)


def test_the_first_failing_preflight_check_is_the_one_reported(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    manifest = _manifest(project)
    manifest["../outside.py"] = "0" * 64
    _write_manifest(project, manifest)
    moved = tmp_path / "moved-away"
    (project / ".studio" / "source").rename(moved)
    (project / ".studio" / "source").symlink_to(moved, target_is_directory=True)
    _assert_refused(machine, project, "manifest_key_invalid:../outside.py", "--to", ONE)
    (project / ".claude" / "settings.local.json").write_text("not json", encoding="utf-8")
    _assert_refused(machine, project, "settings_not_json", "--to", ONE)


@pytest.mark.parametrize("requested, exit_code, reason", [
    (ABSENT, 72, "tag_not_found"), ("not a tag", 75, "bad_pin"),
])
def test_an_unresolvable_to_is_a_launcher_error_with_no_json(machine, tmp_path, requested, exit_code, reason):
    project = _legacy(tmp_path / "game")
    before = _snapshot(project)
    result = machine.run(project, "migrate", "--to", requested, "--dry-run")
    _assert_launcher_error(result, exit_code, reason)
    assert _snapshot(project) == before


def test_a_malformed_to_under_a_tag_pin_is_a_launcher_error_with_no_json(machine, tmp_path):
    project = _activated(tmp_path / "game", ONE)
    before = _snapshot(project)
    result = machine.run(project, "migrate", "--to", "not a tag", "--dry-run")
    _assert_launcher_error(result, 75, "bad_pin")
    assert _snapshot(project) == before


def _customize_the_tree(project: Path, tmp_path: Path) -> SimpleNamespace:
    source = project / ".studio" / "source"
    (source / "verdict.py").write_text("print('an older shipped release')\n", encoding="utf-8")
    (source / "notes.txt").write_text("my notes\n", encoding="utf-8")
    (source / "docs" / "mine").mkdir()
    (source / "docs" / "mine" / "plan.md").write_text("a plan\n", encoding="utf-8")
    outside = tmp_path / "outside-stats.py"
    outside.write_bytes((source / "stats.py").read_bytes())
    (source / "stats.py").unlink()
    (source / "stats.py").symlink_to(outside)
    (source / "linked-directory").symlink_to(tmp_path, target_is_directory=True)
    manifest = _manifest(project)
    (project / ".claude" / "settings.json").write_text("{}\n", encoding="utf-8")
    manifest[".claude/settings.json"] = hashlib.sha256(b"{}\n").hexdigest()
    (project / ".claude" / "agents").mkdir()
    (project / ".claude" / "agents" / "helper.md").write_text("helper\n", encoding="utf-8")
    manifest[".claude/agents/helper.md"] = hashlib.sha256(b"helper\n").hexdigest()
    manifest["docs/never-installed.md"] = "0" * 64
    manifest["role_packs"] = "0" * 64
    _write_manifest(project, manifest)
    return SimpleNamespace(
        modified=[".studio/source/verdict.py"],
        unknown=sorted([".studio/source/notes.txt", ".studio/source/docs/mine/plan.md",
                        ".studio/source/linked-directory", *UNMANIFESTED_SCRIPTS]),
        unsafe=sorted([".claude/settings.json", ".claude/agents/helper.md", ".studio/source/stats.py",
                       ".studio/source/role_packs"]),
    )


def test_a_dry_run_sorts_every_file_into_its_class(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    expected = _customize_the_tree(project, tmp_path)
    _observe(project, ONE)

    report = _planned(machine, project, "--to", ONE)

    assert report["pin"] == ONE
    assert report["kept_modified"] == expected.modified
    assert report["kept_unknown"] == expected.unknown
    assert report["kept_unsafe"] == expected.unsafe
    assert report["deleted"] == _matching_manifest_files_in_roots(project)
    assert len(report["deleted"]) > 50
    kept = set(expected.modified + expected.unknown + expected.unsafe)
    assert not kept.intersection(report["deleted"])
    assert ".claude/commands/forge.md" in report["deleted"]
    assert ".claude/workflows/implementation-loop.js" in report["deleted"]
    assert ".studio/source/run_phase.py" in report["deleted"]
    assert report["waiting_for"] == []
    assert report["agents_md"] == "rewritten"


def test_an_uppercase_digest_still_matches_its_file(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    manifest = _manifest(project)
    manifest["verdict.py"] = manifest["verdict.py"].upper()
    _write_manifest(project, manifest)
    _observe(project, ONE)
    assert ".studio/source/verdict.py" in _planned(machine, project, "--to", ONE)["deleted"]


def test_template_matching_handlers_are_removed_and_a_marked_stranger_is_unrecognized(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    settings = _settings(project)
    settings["hooks"]["Stop"][0]["hooks"].append(
        {"type": "command", "command": 'python3 "$CLAUDE_PROJECT_DIR/.studio/source/finish_check.py"'})
    settings["hooks"]["Stop"][0]["hooks"].append({"type": "command", "command": "echo done"})
    settings["hooks"]["SessionStart"].append(
        {"hooks": [{"type": "command", "command": "my-tool check-updates --quiet"}]})
    settings["permissions"] = {"allow": ["Bash(ls:*)"]}
    _write_settings(project, settings)
    _observe(project, ONE)

    report = _planned(machine, project, "--to", ONE)

    assert report["settings_removed"] == sorted(NON_GUARD_HANDLERS + GUARD_HANDLERS)
    assert report["settings_unrecognized"] == ["hooks.SessionStart[1].hooks[0]", "hooks.Stop[0].hooks[1]"]
    assert report["waiting_for"] == ["unrecognized_handler:hooks.Stop[0].hooks[1]"]


def test_the_old_guard_handlers_stay_until_the_plugin_guard_was_observed(machine, tmp_path):
    project = _legacy(tmp_path / "game")

    report = _planned(machine, project, "--to", ONE)

    assert report["settings_removed"] == NON_GUARD_HANDLERS
    assert report["deleted"] == []
    assert report["waiting_for"] == ["plugin_guard_observation"]
    assert report["agents_md"] == "waiting"
    assert report["kept_unknown"] == UNMANIFESTED_SCRIPTS


@pytest.mark.parametrize("interpreter, target", [
    ("/usr/bin/python3", "/home/dev/game"),
    ("/opt/my tools/python 3.12/bin/python3", "/home/dev/my game"),
    ("/opt/dev's tools/bin/python3", "/home/dev's games/lantern"),
])
def test_every_handler_the_installer_writes_matches_a_template(monkeypatch, interpreter, target):
    monkeypatch.setattr(sys, "executable", interpreter)
    for event, matcher, handler in legacy_handlers(Path(target)):
        assert migrate.matching_template(event, matcher, handler) is not None, handler["command"]


def _under_another_matcher(event: str, matcher: str | None, handler: dict) -> tuple:
    return event, "Other", handler


def _under_another_event(event: str, matcher: str | None, handler: dict) -> tuple:
    return "Notification", matcher, handler


def _with_an_extra_key(event: str, matcher: str | None, handler: dict) -> tuple:
    return event, matcher, {**handler, "async": True}


def _with_a_command_after_it(event: str, matcher: str | None, handler: dict) -> tuple:
    return event, matcher, {**handler, "command": handler["command"] + "; date"}


def _with_a_command_before_it(event: str, matcher: str | None, handler: dict) -> tuple:
    return event, matcher, {**handler, "command": "date; " + handler["command"]}


def _with_no_command(event: str, matcher: str | None, handler: dict) -> tuple:
    return event, matcher, {**handler, "command": None}


INSTALLER_HANDLER_INDEXES = range(len(legacy_handlers(Path("/home/dev/game"))))


@pytest.mark.parametrize("handler_index", INSTALLER_HANDLER_INDEXES)
@pytest.mark.parametrize("stray", [
    _under_another_matcher, _under_another_event, _with_an_extra_key, _with_a_command_after_it,
    _with_a_command_before_it, _with_no_command,
])
def test_a_handler_that_strays_from_its_template_is_not_studios(handler_index, stray):
    event, matcher, handler = legacy_handlers(Path("/home/dev/game"))[handler_index]
    assert migrate.matching_template(*stray(event, matcher, handler)) is None


def test_a_changed_key_or_another_guard_script_is_not_studios():
    handlers = legacy_handlers(Path("/home/dev/game"))
    stop = handlers[1][2]
    assert migrate.matching_template("Stop", None, {**stop, "timeout": 99}) is None
    assert migrate.matching_template("Stop", None, {**stop, "statusMessage": "Mine"}) is None
    guard = handlers[3][2]
    assert migrate.matching_template("PreToolUse", "Bash", {**guard, "if": "Bash(rm *)"}) is None
    assert migrate.matching_template("PreToolUse", "Bash", {**guard, "onFailure": "allow"}) is None
    elsewhere = command_guard_command(Path("/home/dev/game"), Path("/home/dev/game/tools/command_guard.py"))
    assert migrate.matching_template("PreToolUse", "Bash", {**guard, "command": elsewhere}) is None
    injected = guard["command"].replace(shlex.quote(sys.executable) + " ", "sh -c date; ", 1)
    assert migrate.matching_template("PreToolUse", "Bash", {**guard, "command": injected}) is None


@pytest.mark.parametrize("execution", [
    "/custom/python /home/dev/game/.studio/source/command_guard.py",
    f"{shlex.quote(sys.executable)} /other/game/.studio/source/command_guard.py",
])
def test_a_guard_must_execute_the_interpreter_and_script_it_checks(execution):
    event, matcher, handler = legacy_handlers(Path("/home/dev/game"))[3]
    checked = f"{shlex.quote(sys.executable)} /home/dev/game/.studio/source/command_guard.py"
    handler["command"] = handler["command"].replace(f"; {checked} ||", f"; {execution} ||")
    assert migrate.matching_template(event, matcher, handler) is None


@pytest.mark.parametrize("settings", [
    None, [], {}, {"hooks": []}, {"hooks": {"Stop": "x"}}, {"hooks": {"Stop": ["x"]}},
    {"hooks": {"Stop": [{"hooks": "x"}]}}, {"hooks": {"Stop": [{"hooks": ["x"]}]}},
])
def test_settings_without_hooks_have_no_studio_handlers(settings):
    found = migrate.classify_handlers(settings)
    assert (found.non_guard, found.guard, found.unrecognized) == ([], [], [])


@pytest.mark.parametrize("state", ["missing", "older tag", "another worktree", "extra line", "matching"])
def test_only_an_observation_of_this_tag_in_this_git_directory_ends_the_wait(machine, tmp_path, state):
    project = _legacy(tmp_path / "game")
    if state == "older tag":
        _observe(project, "v0.9.0")
    elif state == "another worktree":
        _observe(project, ONE, str(tmp_path / "other" / ".git" / "worktrees" / "other"))
    elif state == "extra line":
        _observe(project, ONE)
        with (Path(_git_directory(project)) / OBSERVATION).open("a", encoding="utf-8") as handle:
            handle.write("engine v0.9.0\n")
    elif state == "matching":
        _observe(project, ONE)

    report = _planned(machine, project, "--to", ONE)

    waiting = "plugin_guard_observation" in report["waiting_for"]
    assert waiting == (state != "matching")
    assert (report["settings_removed"] == sorted(NON_GUARD_HANDLERS + GUARD_HANDLERS)) == (state == "matching")
    assert bool(report["deleted"]) == (state == "matching")


def test_a_linked_worktree_does_not_inherit_the_main_checkouts_observation(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    linked = (tmp_path / "linked").resolve()
    git(project, "worktree", "add", "-q", "-b", "side", str(linked))
    (Path(_git_directory(linked)) / OBSERVATION).write_bytes((Path(_git_directory(project)) / OBSERVATION).read_bytes())

    assert _planned(machine, linked, "--to", ONE)["waiting_for"] == ["plugin_guard_observation"]
    _observe(linked, ONE)
    assert _planned(machine, linked, "--to", ONE)["waiting_for"] == []


def test_customized_entry_points_are_waited_for_by_path(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    commands = project / ".claude" / "commands"
    workflows = project / ".claude" / "workflows"
    with (commands / "forge.md").open("a", encoding="utf-8") as handle:
        handle.write("\nOur own extra step.\n")
    (workflows / "implementation-loop.js").write_text("export const mine = true;\n", encoding="utf-8")
    (commands / "calls-workflow.md").write_text("Run `node .claude/workflows/implementation-loop.js`.\n",
                                                encoding="utf-8")
    (commands / "reads-source.md").write_text("Look in .studio/source for the rules.\n", encoding="utf-8")
    (commands / "runs-engine.md").write_text("python run_phase.py prepare\n", encoding="utf-8")
    (workflows / "chains.js").write_text("const next = 'spec.md';\n", encoding="utf-8")
    (commands / "unrelated.md").write_text("Summarize the changelog.\n", encoding="utf-8")
    (commands / "linked.md").symlink_to(commands / "reads-source.md")
    (project / ".studio" / "source" / "mine.md").write_text("python run_phase.py prepare\n", encoding="utf-8")
    (project / ".studio" / "source" / "verdict.py").write_text("changed\n", encoding="utf-8")
    _observe(project, ONE)

    report = _planned(machine, project, "--to", ONE)

    assert report["waiting_for"] == [
        "customized_entry_point:.claude/commands/calls-workflow.md",
        "customized_entry_point:.claude/commands/forge.md",
        "customized_entry_point:.claude/commands/linked.md",
        "customized_entry_point:.claude/commands/reads-source.md",
        "customized_entry_point:.claude/commands/runs-engine.md",
        "customized_entry_point:.claude/workflows/chains.js",
        "customized_entry_point:.claude/workflows/implementation-loop.js",
    ]
    assert report["kept_modified"] == [".claude/commands/forge.md", ".claude/workflows/implementation-loop.js",
                                       ".studio/source/verdict.py"]
    assert {".claude/commands/unrelated.md", ".claude/commands/linked.md",
            ".studio/source/mine.md"} <= set(report["kept_unknown"])
    assert report["deleted"] == []
    assert report["agents_md"] == "waiting"
    assert report["settings_removed"] == sorted(NON_GUARD_HANDLERS + GUARD_HANDLERS)


@pytest.mark.parametrize("mention, holds", [
    ("Update docs/api-spec.md before the release.\n", False),
    ("Refresh the dashboard.md page.\n", False),
    ("Keep docs/forge.md in step with the code.\n", False),
    ("Then follow spec.md.\n", True),
    ('Read "$CLAUDE_PROJECT_DIR/.claude/commands/board.md" first.\n', True),
])
def test_a_users_command_holds_the_cleanup_only_when_it_names_an_installed_file_whole(machine, tmp_path, mention,
                                                                                       holds):
    project = _legacy(tmp_path / "game")
    (project / ".claude" / "commands" / "ours.md").write_text(mention, encoding="utf-8")
    _observe(project, ONE)

    report = _planned(machine, project, "--to", ONE)

    assert report["waiting_for"] == (["customized_entry_point:.claude/commands/ours.md"] if holds else [])
    assert ".claude/commands/ours.md" in report["kept_unknown"]


def test_an_unobserved_clone_with_a_customized_command_waits_for_both(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    (project / ".claude" / "commands" / "spec.md").write_text("ours\n", encoding="utf-8")
    report = _planned(machine, project, "--to", ONE)
    assert report["waiting_for"] == ["plugin_guard_observation", "customized_entry_point:.claude/commands/spec.md"]


@pytest.mark.parametrize("entry_point", [".claude/commands/forge.md", ".claude/workflows/implementation-loop.js"])
def test_a_manifest_listed_entry_point_replaced_by_a_link_holds_the_cleanup(machine, tmp_path, entry_point):
    project = _legacy(tmp_path / "game")
    ours = project / "ours.md"
    ours.write_text("python .studio/source/run_phase.py prepare\n", encoding="utf-8")
    (project / entry_point).unlink()
    (project / entry_point).symlink_to(ours)
    _observe(project, ONE)

    report, exit_code = _run(machine, project)

    assert exit_code == 0
    assert report["status"] == "pending"
    assert report["waiting_for"] == ["customized_entry_point:" + entry_point]
    assert entry_point in report["kept_unsafe"]
    assert report["deleted"] == []
    assert (project / ".studio" / "source" / "run_phase.py").is_file()


@pytest.mark.parametrize("content, expected", [
    (None, "absent"), ("# Agents\n\nOur own notes.\n", "unrecognized"),
    ("# Agents\n\n" + pin.AGENTS_LINE + "\n", "rewritten"),
    ("# Agents\n\n" + INSTALLER_AGENTS_LINE + " And more.\n", "unrecognized"),
    ("# Agents\n\n" + INSTALLER_AGENTS_LINE + "\n", "rewritten"),
    ("# Agents\n\n" + OLDER_INSTALLER_AGENTS_LINE + "\n", "rewritten"),
    ("# Agents\n\n" + OLDER_INSTALLER_AGENTS_LINE + " And more.\n", "unrecognized"),
])
def test_the_agents_line_is_rewritten_only_when_it_is_the_installers_own(machine, tmp_path, content, expected):
    project = _legacy(tmp_path / "game")
    if content is None:
        (project / "AGENTS.md").unlink()
    else:
        (project / "AGENTS.md").write_text(content, encoding="utf-8")
    _observe(project, ONE)
    assert _planned(machine, project, "--to", ONE)["agents_md"] == expected


def test_a_clone_mid_migration_is_planned_from_its_pin_with_nothing_written(machine, tmp_path):
    project = _activated(tmp_path / "game", ONE)

    waiting = _planned(machine, project)
    _observe(project, ONE)
    observed = _planned(machine, project)

    assert waiting["pin"] == ONE
    assert waiting["waiting_for"] == ["plugin_guard_observation"]
    assert waiting["deleted"] == []
    assert observed["waiting_for"] == []
    assert observed["deleted"] == _matching_manifest_files_in_roots(project)
    assert observed["settings_removed"] == sorted(NON_GUARD_HANDLERS + GUARD_HANDLERS)


def test_a_cold_project_cache_uses_an_external_temporary_engine(release, tmp_path):
    project = _activated(tmp_path / "game", ONE)
    machine = Machine(project / ".studio" / "cache", release.remote)
    scratch = tmp_path / "scratch"
    scratch.mkdir()

    report = _dry_run(machine, project, TMPDIR=str(scratch))

    assert report["status"] == "planned"
    assert list(scratch.iterdir()) == []


def test_an_already_pinned_clone_is_planned_with_nothing_to_remove(machine, tmp_path):
    project = _pinned(tmp_path / "game", TWO + "\n")
    _observe(project, TWO)

    report = _planned(machine, project)

    assert report == {
        "schema": 1, "status": "planned", "pin": TWO,
        "deleted": [], "kept_modified": [], "kept_unknown": [], "kept_unsafe": [],
        "settings_removed": [], "settings_unrecognized": [],
        "agents_md": "absent", "waiting_for": [], "refused_because": None, "preserved_mismatch": [],
    }


def test_a_legacy_dry_run_defaults_to_the_recommended_tag_named_by_the_launcher(release, tmp_path):
    recommended = Machine(release.root / "cache", release.remote)
    project = _legacy(tmp_path / "game")
    before = _snapshot(project)
    result = recommended.run(project, "migrate", "--dry-run")
    line = _assert_launcher_error(result, 72, "tag_not_found")
    assert f" has no tag {launcher.RECOMMENDED_TAG};" in line
    assert _snapshot(project) == before


def test_a_plan_run_outside_a_pinned_engine_needs_a_tag(tmp_path):
    project = _legacy(tmp_path / "game")
    with pytest.raises(ValueError, match="--to"):
        migrate.plan(project, STUDIO, project / ".studio" / "output", None)


LEGACY_ROOTS = (".claude/commands/", ".claude/workflows/", ".studio/source/")
WORKFLOW = ".claude/workflows/implementation-loop.js"
WORKFLOW_CALL = "Run `node .claude/workflows/implementation-loop.js`.\n"
REPORT_LISTS = ("deleted", "kept_modified", "kept_unknown", "kept_unsafe", "settings_removed", "settings_unrecognized")
REAL_EXITS = {"migrated": 0, "pending": 0, "refused": 2, "post-check-failed": 1}
UNPRESERVED = (".studio/MANIFEST.json", ".studio/VERSION", ".studio/update-check.json")


class Interrupted(Exception):
    pass


def _interrupt_after(step: str):
    def after_step(name: str) -> None:
        if name == step:
            raise Interrupted(step)
    return after_step


def _migrate(machine: Machine, project: Path, *arguments: str) -> dict:
    result = machine.run(project, "migrate", *arguments)
    report = json.loads(result.stdout)
    _assert_contract(report)
    assert result.returncode == REAL_EXITS[report["status"]], result.stdout + result.stderr
    return report


def _cached_engine(machine: Machine, project: Path) -> Path:
    _planned(machine, project, "--to", ONE)
    return machine.entry(ONE) / "studio"


def _run(machine: Machine, project: Path, after_step=None) -> tuple[dict, int]:
    engine = _cached_engine(machine, project)
    output_root = project / ".studio" / "output"
    if after_step is None:
        return migrate.run(project, engine, output_root, ONE)
    return migrate.run(project, engine, output_root, ONE, after_step)


def _tree(project: Path) -> dict[str, str]:
    return {path: entry for path, entry in _snapshot(project).items() if path.split(os.sep)[0] != ".git"}


def _files(listing: dict[str, str]) -> dict[str, str]:
    return {path: entry for path, entry in listing.items() if entry != "directory"}


def _legacy_files(project: Path) -> dict[str, str]:
    return {path: entry for path, entry in _files(_tree(project)).items() if path.startswith(LEGACY_ROOTS)}


def _preserved(project: Path) -> dict[str, str]:
    kept = {}
    for path, entry in _files(_tree(project)).items():
        in_studio = path.startswith(".studio/") and not path.startswith(".studio/source/") and path not in UNPRESERVED
        if in_studio or path == "CLAUDE.md":
            kept[path] = entry
    return kept


def _handler_commands(project: Path, event: str) -> list[str]:
    groups = _settings(project).get("hooks", {}).get(event, [])
    return [handler["command"] for group in groups for handler in group["hooks"]]


def _old_guard_registered(project: Path) -> bool:
    commands = _handler_commands(project, "PreToolUse")
    return len([command for command in commands if ".studio/source/command_guard.py" in command]) == 2


def _old_non_guard_handlers(project: Path) -> list[str]:
    return [
        event for event in ("SessionStart", "Stop", "PostToolUse")
        if any(".studio/source/" in command for command in _handler_commands(project, event))
    ]


def _plugin_guard_proven(project: Path) -> bool:
    observation = Path(_git_directory(project)) / OBSERVATION
    if not observation.is_file() or _pin_text(project) != ONE + "\n":
        return False
    return observation.read_text(encoding="utf-8") == f"engine {ONE}\ngit-dir {_git_directory(project)}\n"


def _pin_text(project: Path) -> str:
    return (project / ".studio" / "VERSION").read_text(encoding="utf-8")


def _twin(project: Path, twin: Path, observed: bool) -> Path:
    shutil.copytree(project, twin, symlinks=True)
    if observed:
        _observe(twin, ONE)
    return twin


@pytest.mark.parametrize("observed", [False, True])
@pytest.mark.parametrize("step", ["A", "S1", "S2", "S3", "S4"])
def test_an_interruption_after_any_step_keeps_a_guard_and_a_rerun_finishes(machine, tmp_path, observed, step):
    project = _legacy(tmp_path / "game")
    if observed:
        _observe(project, ONE)
    reference = _twin(project, tmp_path / "reference", observed)
    reference_report, _exit_code = _run(machine, reference)
    assert reference_report["status"] == ("migrated" if observed else "pending")

    with pytest.raises(Interrupted):
        _run(machine, project, _interrupt_after(step))

    assert _pin_text(project) == ONE + "\n"
    assert _old_guard_registered(project) or _plugin_guard_proven(project)
    assert _old_guard_registered(project) == (not observed or step in ("A", "S1"))
    assert _old_non_guard_handlers(project) == (["SessionStart", "Stop", "PostToolUse"] if step == "A" else [])
    source_removed = not (project / ".studio" / "source" / "run_phase.py").exists()
    assert source_removed == (observed and step in ("S3", "S4"))
    manifest_removed = not (project / ".studio" / "MANIFEST.json").exists()
    assert manifest_removed == (observed and step == "S4")

    resumed, exit_code = _run(machine, project)
    assert (resumed["status"], exit_code) == (reference_report["status"], 0)
    assert _tree(project) == _tree(reference)
    _run(machine, project)
    assert _tree(project) == _tree(reference)


def test_an_interruption_between_two_unlinks_resumes_to_the_same_tree(machine, tmp_path, monkeypatch):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    reference = _twin(project, tmp_path / "reference", True)
    _run(machine, reference)
    unlink_if_unchanged = migrate._unlink_if_unchanged
    calls = []

    def interrupted_unlink(*arguments):
        calls.append(arguments)
        if len(calls) > 5:
            raise Interrupted("unlink")
        return unlink_if_unchanged(*arguments)

    monkeypatch.setattr(migrate, "_unlink_if_unchanged", interrupted_unlink)
    with pytest.raises(Interrupted):
        _run(machine, project)
    monkeypatch.undo()

    assert _plugin_guard_proven(project)
    assert (project / ".studio" / "MANIFEST.json").exists()
    assert len(_legacy_files(project)) == len(_legacy_files(_legacy(tmp_path / "untouched"))) - 5
    report, _exit_code = _run(machine, project)
    assert report["status"] == "migrated"
    assert _tree(project) == _tree(reference)


def test_the_old_guard_is_retired_only_for_this_tag_in_this_git_directory(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _observe(project, "v0.9.0")
    assert _migrate(machine, project, "--to", ONE)["waiting_for"] == ["plugin_guard_observation"]
    assert _old_guard_registered(project)
    _observe(project, ONE, str(tmp_path / "other" / ".git"))
    assert _migrate(machine, project)["status"] == "pending"
    assert _old_guard_registered(project)
    assert _old_non_guard_handlers(project) == []
    assert (project / WORKFLOW).exists()

    _observe(project, ONE)
    report = _migrate(machine, project)

    assert report["status"] == "migrated"
    assert report["settings_removed"] == GUARD_HANDLERS
    assert _settings(project) == {"hooks": {}}


def test_a_real_run_removes_exactly_what_the_dry_run_before_it_listed(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _customize_the_tree(project, tmp_path)
    (project / ".studio" / "update-check.json").write_text("{}\n", encoding="utf-8")
    _observe(project, ONE)
    before = _files(_tree(project))

    planned = _planned(machine, project, "--to", ONE)
    report = _migrate(machine, project, "--to", ONE)

    assert report["status"] == "migrated"
    for name in REPORT_LISTS:
        assert report[name] == planned[name], name
    after = _files(_tree(project))
    removed = set(before) - set(after)
    assert removed == set(planned["deleted"]) | {".studio/MANIFEST.json", ".studio/update-check.json"}
    assert set(planned["deleted"]) == set(_legacy_files_matching(before, planned["deleted"]))
    assert not set(after) - set(before)
    changed = {path for path in after if after[path] != before[path]}
    assert changed == {".studio/VERSION", ".claude/settings.local.json", "AGENTS.md"}
    assert after[".claude/settings.json"] == hashlib.sha256(b"{}\n").hexdigest()
    assert after[".claude/agents/helper.md"] == hashlib.sha256(b"helper\n").hexdigest()
    assert (tmp_path / "outside-stats.py").exists()
    assert not (project / ".claude" / "workflows").exists()
    assert (project / ".studio" / "source" / "docs" / "mine" / "plan.md").exists()
    assert not (project / ".studio" / "source" / "packs").exists()
    assert _pin_text(project) == ONE + "\n"


def _legacy_files_matching(listing: dict[str, str], paths: list[str]) -> list[str]:
    return [path for path in paths if path.startswith(LEGACY_ROOTS) and path in listing]


def _shipped_file(project: Path) -> tuple[Path, str]:
    shipped = project / ".studio" / "source" / "stats.py"
    shipped.parent.mkdir(parents=True)
    shipped.write_bytes(b"shipped\n")
    return shipped, hashlib.sha256(b"shipped\n").hexdigest()


def _replace_with_other_bytes(shipped: Path) -> None:
    replacement = shipped.with_name("replacement")
    replacement.write_bytes(b"the owner's work\n")
    os.replace(replacement, shipped)


def _rewrite_in_place(shipped: Path) -> None:
    shipped.write_bytes(b"the owner's work\n")


def _replace_with_a_link(shipped: Path) -> None:
    elsewhere = shipped.with_name("elsewhere")
    elsewhere.write_bytes(b"the owner's work\n")
    shipped.unlink()
    shipped.symlink_to(elsewhere)


@pytest.mark.parametrize("change, kept_under", [
    (_replace_with_other_bytes, "kept_modified"),
    (_rewrite_in_place, "kept_modified"),
    (_replace_with_a_link, "kept_unsafe"),
])
def test_a_file_that_changes_after_it_was_hashed_is_kept(tmp_path, monkeypatch, change, kept_under):
    project = tmp_path / "game"
    shipped, digest = _shipped_file(project)
    ancestors_are_directories = migrate._ancestors_are_directories

    def change_then_check(root: Path, path: str) -> bool:
        change(shipped)
        return ancestors_are_directories(root, path)

    monkeypatch.setattr(migrate, "_ancestors_are_directories", change_then_check)

    kept_as = migrate._unlink_if_unchanged(project, ".studio/source/stats.py", digest)

    assert kept_as == kept_under
    assert shipped.read_bytes() == b"the owner's work\n"


def test_an_unchanged_file_is_removed(tmp_path):
    project = tmp_path / "game"
    shipped, digest = _shipped_file(project)

    kept_as = migrate._unlink_if_unchanged(project, ".studio/source/stats.py", digest)

    assert kept_as is None
    assert not os.path.lexists(shipped)


def test_a_file_replaced_by_a_pipe_is_kept_without_waiting_on_it(tmp_path):
    project = tmp_path / "game"
    piped, digest = _shipped_file(project)
    piped.unlink()
    os.mkfifo(piped)
    script = ("import sys, migrate; from pathlib import Path; "
              "print(migrate._unlink_if_unchanged(Path(sys.argv[1]), '.studio/source/stats.py', sys.argv[2]))")

    result = subprocess.run([sys.executable, "-c", script, str(project), digest], cwd=STUDIO,
                            capture_output=True, text=True, timeout=60)

    assert result.stdout.strip() == "kept_unsafe", result.stderr
    assert stat.S_ISFIFO(os.lstat(piped).st_mode)


def test_a_file_that_changes_after_classification_is_kept(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    source = project / ".studio" / "source"
    outside = tmp_path / "outside"
    outside.mkdir()
    shipped_stats = (source / "stats.py").read_bytes()
    docs = sorted(path.relative_to(project).as_posix() for path in (source / "docs").rglob("*") if path.is_file())

    def tamper(step: str) -> None:
        if step != "S2":
            return
        (source / "verdict.py").write_text("edited while migrating\n", encoding="utf-8")
        (outside / "stats.py").write_bytes(shipped_stats)
        (source / "stats.py").unlink()
        (source / "stats.py").symlink_to(outside / "stats.py")
        (source / "docs").rename(outside / "docs")
        (source / "docs").symlink_to(outside / "docs", target_is_directory=True)

    report, exit_code = _run(machine, project, tamper)

    assert (report["status"], exit_code) == ("migrated", 0)
    assert report["kept_modified"] == [".studio/source/verdict.py"]
    assert report["kept_unsafe"] == sorted([".studio/source/stats.py", *docs])
    assert len(docs) > 3
    assert not set(report["deleted"]).intersection([".studio/source/verdict.py", ".studio/source/stats.py", *docs])
    assert ".studio/source/run_phase.py" in report["deleted"]
    assert (source / "verdict.py").read_text(encoding="utf-8") == "edited while migrating\n"
    assert (outside / "stats.py").read_bytes() == shipped_stats
    assert (source / "stats.py").is_symlink()
    for path in docs:
        assert (outside / Path(path).relative_to(".studio/source")).is_file(), path
    assert not (source / "run_phase.py").exists()


@pytest.mark.parametrize("entry_point, content, port", [
    (".claude/commands/forge.md", None, "restore"),
    (".claude/commands/forge.md", None, "delete"),
    (".claude/commands/ours.md", WORKFLOW_CALL, "delete"),
])
def test_a_customized_entry_point_holds_all_legacy_files_until_it_is_ported(machine, tmp_path, entry_point, content,
                                                                           port):
    project = _legacy(tmp_path / "game")
    shipped = (project / entry_point).read_bytes() if content is None else None
    (project / entry_point).write_bytes(shipped + WORKFLOW_CALL.encode() if content is None else content.encode())
    _observe(project, ONE)
    legacy_before = _legacy_files(project)
    agents_before = (project / "AGENTS.md").read_bytes()

    report = _migrate(machine, project, "--to", ONE)

    assert report["status"] == "pending"
    assert report["waiting_for"] == [f"customized_entry_point:{entry_point}"]
    assert report["deleted"] == []
    assert report["agents_md"] == "waiting"
    assert _legacy_files(project) == legacy_before
    assert len(legacy_before) > 50
    assert (project / WORKFLOW).is_file()
    assert (project / "AGENTS.md").read_bytes() == agents_before
    assert (project / ".studio" / "MANIFEST.json").exists()
    assert _pin_text(project) == ONE + "\n"
    assert not _old_guard_registered(project)

    if port == "restore":
        (project / entry_point).write_bytes(shipped)
    else:
        (project / entry_point).unlink()
    finished = _migrate(machine, project)

    assert finished["status"] == "migrated"
    assert finished["waiting_for"] == []
    assert finished["agents_md"] == "rewritten"
    assert _legacy_files(project) == {
        path: entry for path, entry in legacy_before.items() if path in UNMANIFESTED_SCRIPTS
    }
    assert not (project / ".studio" / "MANIFEST.json").exists()
    assert (project / "AGENTS.md").read_text(encoding="utf-8") == pin.AGENTS_LINE + "\n"


@pytest.mark.parametrize("content, expected, status", [
    ("# Agents\r\n\r\n" + INSTALLER_AGENTS_LINE + "\r\n\r\nOur own notes.\n",
     "# Agents\r\n\r\n" + pin.AGENTS_LINE + "\r\n\r\nOur own notes.\n", "rewritten"),
    ("# Agents\n\n" + INSTALLER_AGENTS_LINE, "# Agents\n\n" + pin.AGENTS_LINE, "rewritten"),
    ("# Agents\n\n" + INSTALLER_AGENTS_LINE + " And more.\n", None, "unrecognized"),
    ("# Agents\n\n  " + INSTALLER_AGENTS_LINE + "\n", None, "unrecognized"),
    ("# Agents\n\n" + OLDER_INSTALLER_AGENTS_LINE + "\n\nOur own notes.\n",
     "# Agents\n\n" + pin.AGENTS_LINE + "\n\nOur own notes.\n", "rewritten"),
    ("# Agents\n\n" + OLDER_INSTALLER_AGENTS_LINE + " And more.\n", None, "unrecognized"),
])
def test_cleanup_rewrites_only_the_installers_own_agents_line(machine, tmp_path, content, expected, status):
    project = _legacy(tmp_path / "game")
    (project / "AGENTS.md").write_bytes(content.encode())
    _observe(project, ONE)

    report = _migrate(machine, project, "--to", ONE)

    assert (report["status"], report["agents_md"]) == ("migrated", status)
    assert (project / "AGENTS.md").read_bytes() == (expected or content).encode()


def test_migrate_in_a_pinned_repository_rewrites_the_agents_line_an_earlier_release_wrote(machine, tmp_path):
    project = _pinned(tmp_path / "game", ONE)
    (project / "AGENTS.md").write_text("# Agents\n\n" + pin.PREVIOUS_AGENTS_LINES[0] + "\n\nOur own notes.\n",
                                       encoding="utf-8")
    _observe(project, ONE)

    report = _migrate(machine, project)

    assert (report["status"], report["agents_md"]) == ("migrated", "rewritten")
    assert (project / "AGENTS.md").read_text(encoding="utf-8") == (
        "# Agents\n\n" + pin.AGENTS_LINE + "\n\nOur own notes.\n")


def test_a_users_handler_beside_studios_survives_in_place(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    first = {"type": "command", "command": "my-tool check-updates --quiet"}
    last = {"type": "command", "command": "echo session started"}
    between_guards = {"type": "command", "command": "echo checking git", "if": "Bash(git *)"}
    settings = _settings(project)
    session_group = settings["hooks"]["SessionStart"][0]
    session_group["hooks"] = [first, *session_group["hooks"], last]
    session_group["note"] = "ours"
    guard_group = settings["hooks"]["PreToolUse"][0]
    guards = list(guard_group["hooks"])
    guard_group["hooks"] = [guards[0], between_guards, guards[1]]
    settings["hooks"]["Stop"].insert(0, {"hooks": [{"type": "command", "command": "echo stopping"}]})
    settings["hooks"]["Notification"] = []
    settings["permissions"] = {"allow": ["Bash(ls:*)"], "deny": []}
    settings["env"] = {"OURS": "1"}
    _write_settings(project, settings)

    pending = _migrate(machine, project, "--to", ONE)

    assert pending["settings_unrecognized"] == ["hooks.SessionStart[0].hooks[0]"]
    assert pending["settings_removed"] == ["hooks.PostToolUse[0].hooks[0]", "hooks.SessionStart[0].hooks[1]",
                                           "hooks.Stop[1].hooks[0]"]
    unobserved = _settings(project)
    assert unobserved["hooks"]["PreToolUse"] == [{"matcher": "Bash", "hooks": [guards[0], between_guards, guards[1]]}]
    assert unobserved["hooks"]["SessionStart"] == [{"hooks": [first, last], "note": "ours"}]

    _observe(project, ONE)
    assert _migrate(machine, project)["status"] == "migrated"

    assert _settings(project) == {
        "hooks": {
            "SessionStart": [{"hooks": [first, last], "note": "ours"}],
            "Stop": [{"hooks": [{"type": "command", "command": "echo stopping"}]}],
            "PreToolUse": [{"matcher": "Bash", "hooks": [between_guards]}],
            "Notification": [],
        },
        "permissions": {"allow": ["Bash(ls:*)"], "deny": []},
        "env": {"OURS": "1"},
    }
    assert list(_settings(project)) == ["hooks", "permissions", "env"]


OLDER_SESSION_START = (
    f'"{sys.executable}" "$CLAUDE_PROJECT_DIR/.studio/source/run_phase.py" check-updates --target "$CLAUDE_PROJECT_DIR"'
)


def test_an_unrecognized_handler_that_runs_the_legacy_source_holds_the_cleanup(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    settings = _settings(project)
    settings["hooks"]["SessionStart"][0]["hooks"][0]["command"] = OLDER_SESSION_START
    _write_settings(project, settings)
    _observe(project, ONE)

    planned = _planned(machine, project, "--to", ONE)
    report = _migrate(machine, project, "--to", ONE)

    assert planned["waiting_for"] == ["unrecognized_handler:hooks.SessionStart[0].hooks[0]"]
    assert (report["status"], report["waiting_for"]) == ("pending", planned["waiting_for"])
    assert report["settings_unrecognized"] == ["hooks.SessionStart[0].hooks[0]"]
    assert report["deleted"] == []
    assert report["agents_md"] == "waiting"
    assert _handler_commands(project, "SessionStart") == [OLDER_SESSION_START]
    assert (project / ".studio" / "source" / "run_phase.py").is_file()
    assert (project / ".studio" / "MANIFEST.json").is_file()

    settings = _settings(project)
    del settings["hooks"]["SessionStart"]
    _write_settings(project, settings)
    finished = _migrate(machine, project)

    assert (finished["status"], finished["waiting_for"]) == ("migrated", [])
    assert ".studio/source/run_phase.py" in finished["deleted"]
    assert not (project / ".studio" / "MANIFEST.json").exists()


def test_the_session_brief_names_what_a_migration_without_an_old_guard_waits_for(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    settings = _settings(project)
    del settings["hooks"]["PreToolUse"]
    _write_settings(project, settings)

    before = run_phase._old_handler_context(project)
    first = _migrate(machine, project, "--to", ONE)
    waiting = run_phase._old_handler_context(project)
    _observe(project, ONE)
    observed = run_phase._old_handler_context(project)
    finished = _migrate(machine, project)
    after = run_phase._old_handler_context(project)

    assert before == ""
    assert (first["status"], first["waiting_for"]) == ("pending", ["plugin_guard_observation"])
    assert waiting == migrate.OBSERVATION_WAIT_CONTEXT
    assert "a git or gh command has run through the plugin's guard" in waiting
    assert "run `motora migrate` again" in waiting
    assert observed == migrate.FINISH_CONTEXT
    assert "run `motora migrate`" in observed
    assert finished["status"] == "migrated"
    assert after == ""


def test_the_session_brief_names_an_old_guard_only_once_migrate_can_retire_it(machine, tmp_path):
    project = _activated(tmp_path / "game", ONE)

    registered = run_phase._old_handler_context(project)
    _migrate(machine, project)
    waiting = run_phase._old_handler_context(project)
    _observe(project, ONE)
    observed = run_phase._old_handler_context(project)
    _migrate(machine, project)
    finished = run_phase._old_handler_context(project)

    assert registered == migrate.OLD_HANDLER_CONTEXT
    assert "run `motora migrate` to retire it" in registered
    assert waiting == migrate.OBSERVATION_WAIT_CONTEXT
    assert observed == migrate.OLD_HANDLER_CONTEXT
    assert finished == ""


def test_the_session_brief_names_the_customized_commands_a_migration_waits_on(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    with (project / ".claude" / "commands" / "forge.md").open("a", encoding="utf-8") as handle:
        handle.write("\nOur own extra step.\n")
    (project / ".claude" / "commands" / "ours.md").write_text(WORKFLOW_CALL, encoding="utf-8")
    _observe(project, ONE)

    report = _migrate(machine, project, "--to", ONE)
    line = run_phase._old_handler_context(project)

    assert report["status"] == "pending"
    assert line == migrate.ENTRY_POINT_WAIT_CONTEXT.format(
        paths=".claude/commands/forge.md, .claude/commands/ours.md")
    assert "port or delete each one, then run `motora migrate`" in line


def test_the_session_brief_names_an_unrecognized_hook_to_remove_by_hand(machine, tmp_path):
    project = _activated(tmp_path / "game", ONE)
    settings = _settings(project)
    settings["hooks"]["SessionStart"][0]["hooks"][0]["command"] = OLDER_SESSION_START
    _write_settings(project, settings)
    _observe(project, ONE)

    beside_recognized_hooks = run_phase._old_handler_context(project)
    _migrate(machine, project)
    alone = run_phase._old_handler_context(project)

    assert beside_recognized_hooks == migrate.OLD_HANDLER_CONTEXT
    assert alone == migrate.UNRECOGNIZED_HANDLER_CONTEXT.format(locators="hooks.SessionStart[0].hooks[0]")
    assert "remove it from that file by hand" in alone
    assert ".claude/settings.local.json" in alone


def _link_the_settings(project: Path, tmp_path: Path) -> None:
    settings = project / ".claude" / "settings.local.json"
    shared = tmp_path / "shared-settings.json"
    shared.write_bytes(settings.read_bytes())
    settings.unlink()
    settings.symlink_to(shared)


def _link_the_workflows(project: Path, tmp_path: Path) -> None:
    workflows = project / ".claude" / "workflows"
    shared = tmp_path / "shared-workflows"
    workflows.rename(shared)
    workflows.symlink_to(shared)


def _break_the_manifest(project: Path, tmp_path: Path) -> None:
    (project / ".studio" / "MANIFEST.json").write_text("[]", encoding="utf-8")


@pytest.mark.parametrize("change, reason", [
    (_link_the_settings, "settings_symlinked"),
    (_link_the_workflows, "symlinked_ancestor:.claude/workflows"),
    (_break_the_manifest, "manifest_invalid"),
])
def test_the_session_brief_says_how_to_fix_what_makes_migrate_refuse(machine, tmp_path, change, reason):
    project = _activated(tmp_path / "game", ONE)
    change(project, tmp_path)

    line = run_phase._old_handler_context(project)
    refused = machine.run(project, "migrate")

    assert json.loads(refused.stdout)["refused_because"] == reason
    kind, _separator, detail = reason.partition(":")
    assert line == migrate.REFUSED_CONTEXT.format(reason=reason,
                                                  fix=migrate.REFUSAL_FIXES[kind].format(detail=detail))
    assert "Then run `motora migrate`." in line


def test_the_session_brief_leaves_a_users_hook_that_only_mentions_check_updates_alone(tmp_path):
    project = _pinned(tmp_path / "game", ONE)
    (project / ".claude").mkdir()
    users_hook = {"type": "command", "command": "my-tool check-updates --quiet"}
    _write_settings(project, {"hooks": {"SessionStart": [{"hooks": [users_hook]}]}})

    assert run_phase._old_handler_context(project) == ""


def test_settings_with_nothing_of_studios_are_not_rewritten(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    ours = '{"permissions": {"allow": []},\n   "hooks": {"Stop": [{"hooks": []}, "odd"], "Other": "odd"}}'
    (project / ".claude" / "settings.local.json").write_text(ours, encoding="utf-8")
    _observe(project, ONE)

    assert _migrate(machine, project, "--to", ONE)["status"] == "migrated"

    assert (project / ".claude" / "settings.local.json").read_text(encoding="utf-8") == ours


def _with_project_data(project: Path) -> None:
    studio = project / ".studio"
    for name, text in {
        "threads/lantern.md": "thread\n", "output/run_market_1/advocate.md": "advocate\n",
        "implementation_loop.toml": '[gate]\ntest_command = "make test"\n', "roles/engineering.md": "our role\n",
        "update.toml": 'pull_source = "never"\n', "knowledge/run_log.md": "log\n", "finish-check.txt": "ours\n",
    }.items():
        (studio / name).parent.mkdir(parents=True, exist_ok=True)
        (studio / name).write_text(text, encoding="utf-8")
    (studio / "latest-spec").symlink_to("specs/lantern.md")
    with (project / "CLAUDE.md").open("a", encoding="utf-8") as handle:
        handle.write("\nOur own project notes.\n")


def test_project_data_is_byte_identical_after_migration(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _with_project_data(project)
    _observe(project, ONE)
    before = _preserved(project)

    assert _migrate(machine, project, "--to", ONE)["status"] == "migrated"

    assert _preserved(project) == before
    assert {
        ".studio/specs/lantern.md", ".studio/threads/lantern.md", ".studio/output/run_market_1/advocate.md",
        ".studio/implementation_loop.toml", ".studio/guard.toml", ".studio/roles/engineering.md",
        ".studio/update.toml", ".studio/latest-spec", "CLAUDE.md",
    } <= set(before)
    assert not (project / ".studio" / "source" / "run_phase.py").exists()


def _edit_a_spec(project: Path) -> str:
    (project / ".studio" / "specs" / "lantern.md").write_text("# Lantern, edited\n", encoding="utf-8")
    return ".studio/specs/lantern.md"


def _add_a_role(project: Path) -> str:
    (project / ".studio" / "roles" / "new.md").write_text("new\n", encoding="utf-8")
    return ".studio/roles/new.md"


def _remove_the_update_config(project: Path) -> str:
    (project / ".studio" / "update.toml").unlink()
    return ".studio/update.toml"


def _relink_the_latest_spec(project: Path) -> str:
    (project / ".studio" / "latest-spec").unlink()
    (project / ".studio" / "latest-spec").symlink_to("threads/lantern.md")
    return ".studio/latest-spec"


def _replace_claude_md(project: Path) -> str:
    (project / "CLAUDE.md").write_text("replaced\n", encoding="utf-8")
    return "CLAUDE.md"


@pytest.mark.parametrize("change", [
    _edit_a_spec, _add_a_role, _remove_the_update_config, _relink_the_latest_spec, _replace_claude_md,
])
def test_a_preserved_file_changed_during_the_run_fails_the_post_check(machine, tmp_path, monkeypatch, capsys, change):
    project = _legacy(tmp_path / "game")
    _with_project_data(project)
    _observe(project, ONE)
    engine = _cached_engine(machine, project)
    changed = []
    real_run = migrate.run

    def run_with_a_forced_change(*arguments):
        def after_step(step: str) -> None:
            if step == "S1":
                changed.append(change(project))
        return real_run(*arguments, after_step)

    monkeypatch.setattr(migrate, "run", run_with_a_forced_change)
    monkeypatch.setenv("STUDIO_ROOT", str(engine))
    monkeypatch.setenv("STUDIO_PROJECT_ROOT", str(project))
    monkeypatch.delenv("STUDIO_ARTIFACT_ROOT", raising=False)
    monkeypatch.chdir(project)
    capsys.readouterr()

    exit_code = run_phase._do_migrate(SimpleNamespace(to=ONE, dry_run=False))

    report = json.loads(capsys.readouterr().out)
    assert exit_code == 1
    assert report["status"] == "post-check-failed"
    assert report["preserved_mismatch"] == changed
    assert len(changed) == 1
    assert report["refused_because"] is None
    assert list(report) == list(OUTPUT_TYPES)


def test_a_refused_real_run_writes_nothing(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    (project / ".claude" / "settings.local.json").write_text("not json", encoding="utf-8")
    before = _snapshot(project)

    report = _migrate(machine, project, "--to", ONE)

    assert (report["status"], report["refused_because"]) == ("refused", "settings_not_json")
    assert _snapshot(project) == before


def test_a_real_run_on_a_plain_pinned_clone_changes_nothing(machine, tmp_path):
    project = _pinned(tmp_path / "game", TWO + "\n")
    _observe(project, TWO)
    before = _tree(project)

    report = _migrate(machine, project)

    assert (report["status"], report["pin"], report["agents_md"]) == ("migrated", TWO, "absent")
    assert _tree(project) == before


UNTRACKED_REMNANTS = (".studio/source", ".studio/MANIFEST.json", ".claude/settings.local.json")


def _legacy_with_untracked_remnants(root: Path) -> Path:
    (root / ".studio").mkdir(parents=True)
    legacy_install(root, STUDIO)
    ignored = "".join(f"/{path}\n" for path in UNTRACKED_REMNANTS) + "/.studio/output/\n"
    (root / ".gitignore").write_text(ignored, encoding="utf-8")
    init_repository(root)
    _commit_all(root, "legacy install")
    return root.resolve()


def _copy_remnants(origin: Path, clone: Path) -> None:
    for path in UNTRACKED_REMNANTS:
        if (origin / path).is_dir():
            shutil.copytree(origin / path, clone / path)
        else:
            (clone / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origin / path, clone / path)


def test_a_committed_migration_reaches_a_fresh_clone_and_an_older_one(machine, tmp_path):
    origin = _legacy_with_untracked_remnants(tmp_path / "origin")
    older = (tmp_path / "older").resolve()
    git(tmp_path, "clone", "-q", str(origin), str(older))
    _copy_remnants(origin, older)
    _observe(origin, ONE)
    assert _migrate(machine, origin, "--to", ONE)["status"] == "migrated"
    _commit_all(origin, "migrate to the pinned engine")

    fresh = (tmp_path / "fresh").resolve()
    git(tmp_path, "clone", "-q", str(origin), str(fresh))
    located = machine.run(fresh, "where")
    assert located.returncode == 0, located.stderr
    assert (json.loads(located.stdout)["tag"], json.loads(located.stdout)["project_root"]) == (ONE, str(fresh))
    assert not (fresh / ".claude" / "commands").exists()

    git(older, "pull", "-q")
    assert _pin_text(older) == ONE + "\n"
    assert (older / ".studio" / "source" / "run_phase.py").exists()
    waiting = _migrate(machine, older)
    assert (waiting["status"], waiting["waiting_for"]) == ("pending", ["plugin_guard_observation"])
    assert waiting["deleted"] == []
    assert _old_guard_registered(older)
    assert _old_non_guard_handlers(older) == []
    assert (older / ".studio" / "source" / "run_phase.py").exists()

    _observe(older, ONE)
    finished = _migrate(machine, older)
    assert finished["status"] == "migrated"
    assert ".studio/source/run_phase.py" in finished["deleted"]
    assert finished["settings_removed"] == GUARD_HANDLERS
    assert not (older / ".studio" / "MANIFEST.json").exists()
    assert _legacy_files(older) == {
        path: entry for path, entry in _legacy_files(origin).items() if path in UNMANIFESTED_SCRIPTS
    }
    assert git(older, "status", "--porcelain") == ""
    settled = _tree(older)

    again = _migrate(machine, older)
    assert (again["status"], again["deleted"], again["settings_removed"]) == ("migrated", [], [])
    assert again["kept_unknown"] == UNMANIFESTED_SCRIPTS
    assert _tree(older) == settled


def test_setup_in_a_pending_clone_reads_role_packs_from_the_cached_engine(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    assert _migrate(machine, project, "--to", ONE)["status"] == "pending"
    legacy_pack = project / ".studio" / "source" / "role_packs" / "studio_core.json"
    legacy_pack.write_text(json.dumps({"name": "studio_core", "roles": ["marketing"]}), encoding="utf-8")
    cached_pack = json.loads((machine.entry(ONE) / "studio" / "role_packs" / "studio_core.json").read_text("utf-8"))

    result = machine.run(project, "setup", "--target", ".", "--defaults")

    assert result.returncode == 0, result.stdout + result.stderr
    saved = json.loads((project / ".studio" / "SETUP.json").read_text(encoding="utf-8"))["choices"]
    assert saved["role_pack"] == "studio_core"
    assert saved["resolved_roles"] == cached_pack["roles"]
    assert len(saved["resolved_roles"]) > 1


def test_a_directory_the_manifest_names_is_reported_kept_and_stays(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    manifest = _manifest(project)
    manifest["role_packs"] = "0" * 64
    _write_manifest(project, manifest)
    named = project / ".studio" / "source" / "role_packs"
    assert named.is_dir()

    report, exit_code = _run(machine, project)

    assert (report["status"], exit_code) == ("migrated", 0)
    assert ".studio/source/role_packs" in report["kept_unsafe"]
    assert named.is_dir()


def test_a_legacy_record_that_is_a_directory_does_not_stop_cleanup(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    record = project / ".studio" / "update-check.json"
    record.mkdir()

    report, exit_code = _run(machine, project)

    assert (report["status"], exit_code) == ("migrated", 0)
    assert not (project / ".studio" / "MANIFEST.json").exists()
    assert record.is_dir()


def test_a_command_edited_during_cleanup_keeps_everything_it_calls(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    edited = project / ".claude" / "commands" / "forge.md"
    agents_before = (project / "AGENTS.md").read_bytes()

    def edit_a_shipped_command(step: str) -> None:
        if step == "S2":
            with edited.open("a", encoding="utf-8") as handle:
                handle.write("\nOur own extra step.\n")

    report, exit_code = _run(machine, project, edit_a_shipped_command)
    again, exit_code_again = _run(machine, project)

    assert (report["status"], exit_code) == ("pending", 0)
    assert report["waiting_for"] == ["customized_entry_point:.claude/commands/forge.md"]
    assert report["kept_modified"] == [".claude/commands/forge.md"]
    assert report["agents_md"] == "waiting"
    assert all(path.startswith(".claude/commands/") for path in report["deleted"])
    assert (project / ".claude" / "workflows" / "implementation-loop.js").is_file()
    assert (project / ".studio" / "source" / "run_phase.py").is_file()
    assert (project / ".studio" / "MANIFEST.json").is_file()
    assert (project / "AGENTS.md").read_bytes() == agents_before
    assert (again["status"], exit_code_again) == ("pending", 0)
    assert again["deleted"] == []
    assert again["waiting_for"] == ["customized_entry_point:.claude/commands/forge.md"]


def test_a_preserved_file_edited_while_files_are_classified_fails_the_post_check(machine, tmp_path, monkeypatch):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    engine = _cached_engine(machine, project)
    classify = migrate.classify

    def edit_then_classify(root: Path, entries: dict):
        (project / ".studio" / "specs" / "lantern.md").write_text("edited during the scan\n", encoding="utf-8")
        return classify(root, entries)

    monkeypatch.setattr(migrate, "classify", edit_then_classify)

    report, exit_code = migrate.run(project, engine, project / ".studio" / "output", ONE)

    assert (report["status"], exit_code) == ("post-check-failed", 1)
    assert report["preserved_mismatch"] == [".studio/specs/lantern.md"]


def test_a_classified_file_that_became_a_directory_is_kept(tmp_path):
    project = tmp_path / "game"
    shipped, digest = _shipped_file(project)
    shipped.unlink()
    shipped.mkdir()

    kept_as = migrate._unlink_if_unchanged(project, ".studio/source/stats.py", digest)

    assert kept_as == "kept_unsafe"
    assert shipped.is_dir()


def test_a_deletion_root_swapped_for_a_link_during_cleanup_is_not_swept(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    outside = tmp_path / "outside"
    outside.mkdir()

    def swap_the_workflows_root(step: str) -> None:
        if step == "S2":
            (project / ".claude" / "workflows").rename(outside / "workflows")
            (outside / "workflows" / "empty").mkdir()
            (project / ".claude" / "workflows").symlink_to(outside / "workflows", target_is_directory=True)

    _run(machine, project, swap_the_workflows_root)

    assert (outside / "workflows" / "empty").is_dir()
    assert (outside / "workflows" / "implementation-loop.js").is_file()


def test_a_studio_directory_swapped_for_a_link_keeps_its_records(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    outside = tmp_path / "outside"
    outside.mkdir()

    def swap_the_studio_directory(step: str) -> None:
        if step == "S3":
            (project / ".studio").rename(outside / ".studio")
            (project / ".studio").symlink_to(outside / ".studio", target_is_directory=True)

    _run(machine, project, swap_the_studio_directory)

    assert (outside / ".studio" / "MANIFEST.json").is_file()


def test_a_command_moved_to_claude_sources_still_keeps_the_workflow_it_calls(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    moved = project / "claude-sources" / "commands" / "mine.md"
    moved.parent.mkdir(parents=True)
    moved.write_text("Run `node .claude/workflows/implementation-loop.js` now.\n", encoding="utf-8")
    link = project / ".claude" / "commands" / "mine.md"
    link.symlink_to(os.path.relpath(moved, link.parent))

    report, exit_code = _run(machine, project)

    assert (report["status"], exit_code) == ("pending", 0)
    assert report["waiting_for"] == ["customized_entry_point:.claude/commands/mine.md"]
    assert report["deleted"] == []
    assert (project / ".claude" / "workflows" / "implementation-loop.js").is_file()
    assert link.is_symlink()


def _shared_commands(tmp_path: Path, deploy: str) -> Path:
    shared = tmp_path / "shared-commands"
    shared.mkdir()
    (shared / "deploy.md").write_text(deploy, encoding="utf-8")
    (shared / "notes.md").write_text("Summarize the changelog.\n", encoding="utf-8")
    return shared


@pytest.mark.parametrize("deploy, holds", [
    ("Run `python .studio/source/run_phase.py prepare`.\n", True),
    ("Run the deploy script.\n", False),
])
def test_a_linked_command_directory_holds_the_cleanup_while_a_file_in_it_calls_the_legacy_copy(machine, tmp_path,
                                                                                                deploy, holds):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    link = project / ".claude" / "commands" / "team"
    link.symlink_to(_shared_commands(tmp_path, deploy))

    report, exit_code = _run(machine, project)

    assert exit_code == 0
    if holds:
        assert (report["status"], report["waiting_for"]) == ("pending", ["customized_entry_point:.claude/commands/team"])
        assert (project / ".studio" / "source" / "run_phase.py").is_file()
    else:
        assert (report["status"], report["waiting_for"]) == ("migrated", [])
    assert link.is_symlink()


@pytest.mark.parametrize("name, target", [
    ("design.md", "../../.studio/source/docs/DESIGN_BOARD.md"),
    ("our-forge.md", "forge.md"),
    ("source", "../../.studio/source/docs"),
])
def test_a_link_into_files_migrate_would_delete_holds_the_cleanup(machine, tmp_path, name, target):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    link = project / ".claude" / "commands" / name
    link.symlink_to(target)
    assert link.exists()

    report, exit_code = _run(machine, project)

    assert (report["status"], exit_code) == ("pending", 0)
    assert report["waiting_for"] == ["customized_entry_point:.claude/commands/" + name]
    assert report["deleted"] == []
    assert link.exists()



@pytest.mark.parametrize("name, target", [
    ("reference.md", ".studio/source/docs/BOARD_BUILD.md"),
    ("docs", ".studio/source/docs"),
])
def test_a_link_inside_a_linked_command_directory_into_files_migrate_would_delete_holds_the_cleanup(
        machine, tmp_path, name, target):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    shared = _shared_commands(tmp_path, "Run the deploy script.\n")
    (shared / name).symlink_to(project / target)
    (project / ".claude" / "commands" / "team").symlink_to(shared)

    report, exit_code = _run(machine, project)

    assert (report["status"], exit_code) == ("pending", 0)
    assert report["waiting_for"] == ["customized_entry_point:.claude/commands/team"]
    assert report["deleted"] == []
    assert (shared / name).exists()

def test_a_link_to_a_users_own_command_does_not_hold_the_cleanup(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    commands = project / ".claude" / "commands"
    (commands / "changelog.md").write_text("Summarize the changelog.\n", encoding="utf-8")
    (commands / "log.md").symlink_to("changelog.md")

    report, exit_code = _run(machine, project)

    assert (report["status"], report["waiting_for"], exit_code) == ("migrated", [], 0)
    assert (commands / "log.md").read_text(encoding="utf-8") == "Summarize the changelog.\n"


def test_a_link_that_loops_does_not_hold_the_cleanup_or_stop_the_run(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    (project / ".claude" / "commands" / "loop.md").symlink_to("loop.md")

    report, exit_code = _run(machine, project)

    assert (report["status"], report["waiting_for"], exit_code) == ("migrated", [], 0)
    assert ".claude/commands/loop.md" in report["kept_unknown"]



def test_a_linked_command_directory_that_contains_a_link_to_itself_does_not_stop_the_run(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    shared = _shared_commands(tmp_path, "Run the deploy script.\n")
    (shared / "again").symlink_to(shared)
    (project / ".claude" / "commands" / "team").symlink_to(shared)

    report, exit_code = _run(machine, project)

    assert (report["status"], report["waiting_for"], exit_code) == ("migrated", [], 0)

def test_a_linked_settings_file_is_refused_and_left_as_it_was(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    settings = project / ".claude" / "settings.local.json"
    shared = tmp_path / "shared-settings.json"
    shared.write_bytes(settings.read_bytes())
    settings.unlink()
    settings.symlink_to(shared)
    shared_before = shared.read_bytes()

    _assert_refused(machine, project, "settings_symlinked", "--to", ONE)
    real_run = machine.run(project, "migrate", "--to", ONE)

    assert real_run.returncode == 2
    assert json.loads(real_run.stdout)["refused_because"] == "settings_symlinked"
    assert settings.is_symlink()
    assert shared.read_bytes() == shared_before


def test_a_linked_agents_file_is_left_alone_and_reported(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    agents = project / "AGENTS.md"
    shared = tmp_path / "shared-agents.md"
    shared.write_bytes(agents.read_bytes())
    agents.unlink()
    agents.symlink_to(shared)
    shared_before = shared.read_bytes()

    report, exit_code = _run(machine, project)

    assert (report["status"], exit_code) == ("migrated", 0)
    assert report["agents_md"] == "unrecognized"
    assert agents.is_symlink()
    assert shared.read_bytes() == shared_before


def test_a_claude_md_that_links_to_agents_md_lets_the_agents_line_change(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    _observe(project, ONE)
    claude_md = project / "CLAUDE.md"
    claude_md.unlink()
    claude_md.symlink_to("AGENTS.md")

    report, exit_code = _run(machine, project)

    assert (report["status"], exit_code) == ("migrated", 0)
    assert report["preserved_mismatch"] == []
    assert report["agents_md"] == "rewritten"
    assert claude_md.is_symlink()
    assert (project / "AGENTS.md").read_text(encoding="utf-8") == pin.AGENTS_LINE + "\n"
