import hashlib
import json
import os
import shlex
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import install
import migrate
import pin
from pinned_engine_support import REPO, copy_engine, git, init_repository, write_marker
from test_launcher import Machine, _assert_launcher_error, _commit_all, _pinned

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
    install.install_studio(root, STUDIO)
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
    assert migrate.engine_self_check(engine, project, project / ".studio" / "output") == expected


def test_the_self_check_fails_an_engine_with_no_forge_body_at_all(tmp_path):
    engine = _tiny_engine(tmp_path / "engine", "Build the unit.\n")
    (engine / "commands" / "forge.md").unlink()
    _commit_all(tmp_path / "engine", "no forge")
    write_marker(tmp_path / "engine", ONE, git(tmp_path / "engine", "rev-parse", "HEAD"))
    project = tmp_path / "game"
    assert migrate.engine_self_check(engine, project, project / ".studio" / "output") == "engine_self_check:prompt_forge"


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


def test_the_old_guard_handlers_stay_until_the_plugin_guard_was_observed(machine, tmp_path):
    project = _legacy(tmp_path / "game")

    report = _planned(machine, project, "--to", ONE)

    assert report["settings_removed"] == NON_GUARD_HANDLERS
    assert report["deleted"] == []
    assert report["waiting_for"] == ["plugin_guard_observation"]
    assert report["agents_md"] == "waiting"
    assert report["kept_unknown"] == UNMANIFESTED_SCRIPTS


def _installer_handlers(target: Path) -> list[tuple[str, str | None, dict]]:
    script = target / ".studio" / "source" / "command_guard.py"
    guard = install._command_guard_command(target, script)
    return [
        ("SessionStart", None, {"type": "command", "command": install._hook_command()}),
        ("Stop", None, {"type": "command", "command": install._finish_check_command(), "timeout": 10,
                        "statusMessage": "Finish-check: anything left undone?"}),
        ("PostToolUse", "mcp__.*", {"type": "command", "command": install._board_capture_command()}),
        ("PreToolUse", "Bash", {"type": "command", "command": guard, "if": "Bash(git *)", "timeout": 10,
                                "onFailure": "block"}),
        ("PreToolUse", "Bash", {"type": "command", "command": guard, "if": "Bash(gh *)", "timeout": 10,
                                "onFailure": "block"}),
    ]


@pytest.mark.parametrize("interpreter, target", [
    ("/usr/bin/python3", "/home/dev/game"),
    ("/opt/my tools/python 3.12/bin/python3", "/home/dev/my game"),
    ("/opt/dev's tools/bin/python3", "/home/dev's games/lantern"),
])
def test_every_handler_the_installer_writes_matches_a_template(monkeypatch, interpreter, target):
    monkeypatch.setattr(sys, "executable", interpreter)
    for event, matcher, handler in _installer_handlers(Path(target)):
        assert migrate.matching_template(event, matcher, handler) is not None, handler["command"]


def test_a_handler_that_strays_from_its_template_is_not_studios():
    handlers = _installer_handlers(Path("/home/dev/game"))
    for event, matcher, handler in handlers:
        assert migrate.matching_template(event, "Other", handler) is None
        assert migrate.matching_template("Notification", matcher, handler) is None
        assert migrate.matching_template(event, matcher, {**handler, "async": True}) is None
        assert migrate.matching_template(event, matcher, {**handler, "command": handler["command"] + "; date"}) is None
        assert migrate.matching_template(event, matcher, {**handler, "command": "date; " + handler["command"]}) is None
        assert migrate.matching_template(event, matcher, {**handler, "command": None}) is None
    stop = handlers[1][2]
    assert migrate.matching_template("Stop", None, {**stop, "timeout": 99}) is None
    assert migrate.matching_template("Stop", None, {**stop, "statusMessage": "Mine"}) is None
    guard = handlers[3][2]
    assert migrate.matching_template("PreToolUse", "Bash", {**guard, "if": "Bash(rm *)"}) is None
    assert migrate.matching_template("PreToolUse", "Bash", {**guard, "onFailure": "allow"}) is None
    elsewhere = install._command_guard_command(Path("/home/dev/game"), Path("/home/dev/game/tools/command_guard.py"))
    assert migrate.matching_template("PreToolUse", "Bash", {**guard, "command": elsewhere}) is None
    injected = guard["command"].replace(shlex.quote(sys.executable) + " ", "sh -c date; ", 1)
    assert migrate.matching_template("PreToolUse", "Bash", {**guard, "command": injected}) is None


@pytest.mark.parametrize("execution", [
    "/custom/python /home/dev/game/.studio/source/command_guard.py",
    f"{shlex.quote(sys.executable)} /other/game/.studio/source/command_guard.py",
])
def test_a_guard_must_execute_the_interpreter_and_script_it_checks(execution):
    event, matcher, handler = _installer_handlers(Path("/home/dev/game"))[3]
    checked = f"{shlex.quote(sys.executable)} /home/dev/game/.studio/source/command_guard.py"
    handler["command"] = handler["command"].replace(f"; {checked} ||", f"; {execution} ||")
    assert migrate.matching_template(event, matcher, handler) is None


def test_settings_without_hooks_have_no_studio_handlers():
    for settings in (None, [], {}, {"hooks": []}, {"hooks": {"Stop": "x"}}, {"hooks": {"Stop": ["x"]}},
                     {"hooks": {"Stop": [{"hooks": "x"}]}}, {"hooks": {"Stop": [{"hooks": ["x"]}]}}):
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


def test_an_unobserved_clone_with_a_customized_command_waits_for_both(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    (project / ".claude" / "commands" / "spec.md").write_text("ours\n", encoding="utf-8")
    report = _planned(machine, project, "--to", ONE)
    assert report["waiting_for"] == ["plugin_guard_observation", "customized_entry_point:.claude/commands/spec.md"]


@pytest.mark.parametrize("content, expected", [
    (None, "absent"), ("# Agents\n\nOur own notes.\n", "unrecognized"),
    ("# Agents\n\n" + pin.AGENTS_LINE + "\n", "rewritten"),
    ("# Agents\n\n" + migrate.LEGACY_AGENTS_LINE + " And more.\n", "unrecognized"),
    ("# Agents\n\n" + migrate.LEGACY_AGENTS_LINE + "\n", "rewritten"),
])
def test_the_agents_line_is_rewritten_only_when_it_is_the_installers_own(machine, tmp_path, content, expected):
    project = _legacy(tmp_path / "game")
    if content is None:
        (project / "AGENTS.md").unlink()
    else:
        (project / "AGENTS.md").write_text(content, encoding="utf-8")
    _observe(project, ONE)
    assert _planned(machine, project, "--to", ONE)["agents_md"] == expected


def test_the_installers_agents_line_is_the_one_migrate_recognizes(tmp_path):
    project = _legacy(tmp_path / "game")
    assert (project / "AGENTS.md").read_text(encoding="utf-8").splitlines() == [migrate.LEGACY_AGENTS_LINE]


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
    _assert_launcher_error(result, 72, "tag_not_found")
    assert _snapshot(project) == before


def test_migrate_without_dry_run_writes_nothing_and_says_what_is_available(machine, tmp_path):
    project = _legacy(tmp_path / "game")
    before = _snapshot(project)
    result = machine.run(project, "migrate", "--to", ONE)
    assert result.returncode == 64
    assert result.stdout == ""
    assert "studio migrate --dry-run" in result.stderr
    assert _snapshot(project) == before


def test_a_plan_run_outside_a_pinned_engine_needs_a_tag(tmp_path):
    project = _legacy(tmp_path / "game")
    with pytest.raises(ValueError, match="--to"):
        migrate.plan(project, STUDIO, project / ".studio" / "output", None)
