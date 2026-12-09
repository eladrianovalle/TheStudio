import json
import os
import re
import shutil
import subprocess
import sys
import pytest
from pathlib import Path

import install
from install import (
    install_studio,
    check_studio,
    update_studio,
    _SENTINEL_BEGIN,
    _SENTINEL_END,
)


@pytest.fixture
def studio_dir():
    return Path(__file__).resolve().parent.parent


@pytest.fixture
def target_dir(tmp_path):
    project = tmp_path / "my_game"
    project.mkdir()
    return project


@pytest.fixture
def board_files(studio_dir):
    return {path.relative_to(studio_dir).as_posix() for path in studio_dir.glob("board/*.mjs")} | {
        "docs/BOARD_BUILD.md"
    }


def assert_board_config_missing(repo, cli):
    result = subprocess.run(
        ["node", cli, "status", "--session", "s"], cwd=repo, capture_output=True, text=True
    )
    assert result.returncode == 2, result.stderr
    assert "no `.studio/board.json`" in result.stderr


def test_board_source_files(board_files):
    listed = {path for path in install.SOURCE_FILES if path.startswith("board/") or path == "docs/BOARD_BUILD.md"}
    assert listed == board_files


def test_board_cli_in_source_checkout(studio_dir):
    assert_board_config_missing(studio_dir.parent, "studio/board/cli.mjs")


@pytest.mark.parametrize("upgrade", [False, True], ids=["fresh-install", "update"])
def test_board_delivery(target_dir, studio_dir, board_files, monkeypatch, upgrade):
    subprocess.run(["git", "init", "-q", str(target_dir)], check=True)
    if upgrade:
        with monkeypatch.context() as previous:
            previous.setattr(install, "SOURCE_FILES", [p for p in install.SOURCE_FILES if p not in board_files])
            previous.setattr(install, "SLASH_COMMANDS", [n for n in install.SLASH_COMMANDS if n != "board.md"])
            install_studio(target_dir, studio_dir)
        update_studio(target_dir, studio_dir)
    else:
        install_studio(target_dir, studio_dir)

    manifest = json.loads((target_dir / ".studio/MANIFEST.json").read_text())
    assert board_files <= manifest.keys()
    for path in board_files:
        assert (target_dir / ".studio/source" / path).read_bytes() == (studio_dir / path).read_bytes()
    assert_board_config_missing(target_dir, ".studio/source/board/cli.mjs")
    command = ".claude/commands/board.md"
    assert command in manifest
    assert (target_dir / command).read_bytes() == (studio_dir.parent / command).read_bytes()
    assert board_capture_groups(target_dir) == []
    declare_board(target_dir)
    update_studio(target_dir, studio_dir)
    update_studio(target_dir, studio_dir)
    assert board_capture_groups(target_dir) == [{
        "matcher": "mcp__.*", "hooks": [{"type": "command", "command": install._board_capture_command()}]
    }]
    (target_dir / ".studio/board.json").unlink()
    update_studio(target_dir, studio_dir)
    assert board_capture_groups(target_dir) == []


def declare_board(target):
    (target / ".studio/board.json").write_text(json.dumps(
        {"adapter": "file", "board": "lantern.json", "marker_tag": "build-ready", "comment_prefix": "Build:"}))


def board_capture_groups(target):
    path = target / ".claude/settings.local.json"
    settings = json.loads(path.read_text()) if path.exists() else {}
    return [group for group in settings.get("hooks", {}).get("PostToolUse", [])
            if any("board/capture.mjs" in hook["command"] for hook in group["hooks"])]


def test_an_update_restores_a_missing_board_capture_hook(target_dir, studio_dir):
    subprocess.run(["git", "init", "-q", str(target_dir)], check=True)
    (target_dir / ".studio").mkdir()
    declare_board(target_dir)
    install_studio(target_dir, studio_dir)
    settings = target_dir / ".claude/settings.local.json"
    data = json.loads(settings.read_text())
    data["hooks"].pop("PostToolUse")
    settings.write_text(json.dumps(data))
    update_studio(target_dir, studio_dir)
    assert len(board_capture_groups(target_dir)) == 1


def test_board_capture_hook_keeps_the_repository_own_post_tool_use_hooks(target_dir, studio_dir):
    settings = target_dir / ".claude/settings.local.json"
    settings.parent.mkdir()
    own = {"matcher": "Bash", "hooks": [{"type": "command", "command": "echo mine"}]}
    settings.write_text(json.dumps({"hooks": {"PostToolUse": [own]}}))
    (target_dir / ".studio").mkdir()
    declare_board(target_dir)
    install_studio(target_dir, studio_dir)
    groups = json.loads(settings.read_text())["hooks"]["PostToolUse"]
    assert groups[0] == own
    assert len(board_capture_groups(target_dir)) == 1


def run_board_capture_hook(target, path=None):
    event = {"session_id": "s", "tool_use_id": "t1", "tool_name": "file_read",
             "tool_input": {"board": "lantern.json"}, "tool_response": {"ok": True}}
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(target), **({"PATH": path} if path else {})}
    return subprocess.run(["sh", "-c", install._board_capture_command()], input=json.dumps(event), text=True,
                          capture_output=True, env=env)


def test_board_capture_hook_starts_nothing_in_a_repository_without_a_board(target_dir, studio_dir, tmp_path):
    install_studio(target_dir, studio_dir)
    stand_in = tmp_path / "bin"
    stand_in.mkdir()
    started = tmp_path / "node-started"
    (stand_in / "node").write_text(f"#!/bin/sh\ntouch {started}\n")
    (stand_in / "node").chmod(0o755)
    result = run_board_capture_hook(target_dir, path=f"{stand_in}:{os.environ['PATH']}")
    assert result.returncode == 0
    assert not started.exists()


def test_board_capture_hook_saves_a_read_only_where_a_board_is_declared(target_dir, studio_dir):
    install_studio(target_dir, studio_dir)
    reads = target_dir / ".studio/board-reads/s"
    result = run_board_capture_hook(target_dir)
    assert (result.returncode, result.stderr) == (0, "")
    assert not reads.exists()
    declare_board(target_dir)
    result = run_board_capture_hook(target_dir)
    assert (result.returncode, result.stderr) == (0, "")
    assert len(list(reads.glob("*.json"))) == 1


class TestInstallStudio:
    def test_creates_studio_source_dir(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        source = target_dir / ".studio" / "source"
        assert source.is_dir()
        assert (source / "run_phase.py").is_file()
        assert (source / "decision_points.py").is_file()
        assert (source / "install.py").is_file()

    def test_every_install_carries_the_agpl_license_text(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        installed = (target_dir / ".studio" / "source" / "LICENSE").read_text()
        assert installed == (studio_dir.parent / "LICENSE").read_text()
        assert installed.lstrip().startswith("GNU AFFERO GENERAL PUBLIC LICENSE")

    def test_agpl_license_ships_as_a_regular_file(self, studio_dir):
        license_file = studio_dir / "LICENSE"
        assert not license_file.is_symlink()
        assert license_file.read_text() == (studio_dir.parent / "LICENSE").read_text()

    def test_installed_snapshot_imports(self, target_dir, studio_dir):
        import subprocess
        import sys

        install_studio(target_dir, studio_dir)
        source = target_dir / ".studio" / "source"
        result = subprocess.run(
            [sys.executable, "-c", "import run_phase"],
            cwd=str(source), capture_output=True, text=True,
        )
        assert result.returncode == 0, result.stderr

    def test_ships_the_obligation_queue(self, target_dir, studio_dir):
        import install as install_module

        install_studio(target_dir, studio_dir)

        assert "obligations.py" in install_module.SOURCE_FILES
        assert (target_dir / ".studio" / "source" / "obligations.py").is_file()

    def test_creates_slash_commands(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        commands = target_dir / ".claude" / "commands"
        assert (commands / "run-phase.md").is_file()
        assert (commands / "run-studio-phase.md").is_file()

    def test_slash_commands_copied_verbatim(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        src = studio_dir.parent / ".claude" / "commands" / "run-phase.md"
        dst = target_dir / ".claude" / "commands" / "run-phase.md"
        assert src.read_text() == dst.read_text()

    def test_codex_can_find_installed_commands_without_replacing_project_guidance(self, target_dir, studio_dir):
        guide = target_dir / "AGENTS.md"
        original = "# Local instructions\nUse the project gate."
        guide.write_text(original)
        for _ in range(2):
            install_studio(target_dir, studio_dir, install_hook=False, install_finish_check=False)
        assert guide.read_text().startswith(original)
        assert guide.read_text().count("`.claude/commands/`") == 1
        for name in ("spec", "forge", "run-phase", "run-studio-phase"):
            assert (target_dir / ".claude/commands" / (name + ".md")).is_file()
        guide.write_text(original)
        update_studio(target_dir, studio_dir, fetch=False, install_hook=False, install_finish_check=False)
        assert guide.read_text().startswith(original) and ".claude/commands/" in guide.read_text()

    def test_the_codex_pointer_follows_existing_guidance_after_one_blank_line(self, target_dir, studio_dir):
        guide = target_dir / "AGENTS.md"
        for original in ("# Local instructions\nUse the project gate.\n", "# Local instructions\nUse the project gate."):
            guide.write_text(original)
            install_studio(target_dir, studio_dir, install_hook=False, install_finish_check=False)
            assert guide.read_text().startswith("# Local instructions\nUse the project gate.\n\nRead `CLAUDE.md` first")

    def test_the_codex_pointer_sends_codex_to_claude_md_and_replaces_the_earlier_pointer(self, target_dir, studio_dir):
        guide = target_dir / "AGENTS.md"
        earlier = ("For Studio's `/spec`, `/forge`, `/run-phase` and `/run-studio-phase`, follow the matching "
                   "file in `.claude/commands/` and use `.studio/source/run_phase.py`.")
        guide.write_text("# Local instructions\n\n" + earlier + "\n\nKeep this line.\n")
        install_studio(target_dir, studio_dir, install_hook=False, install_finish_check=False)
        lines = guide.read_text().splitlines()
        assert lines[0] == "# Local instructions" and lines[-1] == "Keep this line."
        studio_lines = [line for line in lines if "`.claude/commands/`" in line]
        assert len(studio_lines) == 1 and lines.index(studio_lines[0]) == 2
        assert studio_lines[0].startswith("Read `CLAUDE.md` first")
        assert "missing" in studio_lines[0]

    def test_a_source_with_no_commands_leaves_no_empty_commands_dir(self, tmp_path, studio_dir):
        host = tmp_path / "host"
        host.mkdir()
        install_studio(host, studio_dir, install_hook=False)

        target = tmp_path / "other"
        target.mkdir()
        install_studio(target, host / ".studio" / "source", install_hook=False)

        assert not (target / ".claude" / "commands").exists(), (
            "the install copied no slash command but created the directory anyway"
        )

    def test_creates_version_file(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        version_path = target_dir / ".studio" / "VERSION"
        assert version_path.is_file()
        version = json.loads(version_path.read_text())
        assert "installed_at" in version
        assert "file_count" in version
        assert version["file_count"] > 0

    def test_creates_manifest(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        manifest_path = target_dir / ".studio" / "MANIFEST.json"
        assert manifest_path.is_file()
        manifest = json.loads(manifest_path.read_text())
        assert "run_phase.py" in manifest
        assert len(manifest["run_phase.py"]) == 64

    def test_manifest_covers_claude_commands_and_workflows(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        manifest = json.loads((target_dir / ".studio" / "MANIFEST.json").read_text())
        assert ".claude/commands/run-phase.md" in manifest
        assert ".claude/workflows/implementation-loop.js" in manifest
        wf = target_dir / ".claude" / "workflows" / "implementation-loop.js"
        import hashlib
        assert manifest[".claude/workflows/implementation-loop.js"] == \
            hashlib.sha256(wf.read_bytes()).hexdigest()

    def test_creates_output_and_knowledge_dirs(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        assert (target_dir / ".studio" / "output").is_dir()
        assert (target_dir / ".studio" / "knowledge").is_dir()

    def test_copies_config_files(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        source = target_dir / ".studio" / "source"
        assert (source / "config" / "scopes.toml").is_file()
        assert (source / "studio.manifest.json").is_file()

    def test_ships_scopes_guide(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        assert (target_dir / ".studio" / "source" / "docs" / "SCOPES_GUIDE.md").is_file()

    def test_ships_design_board_discipline(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        assert (target_dir / ".studio" / "source" / "docs" / "DESIGN_BOARD.md").is_file()
        manifest = json.loads((target_dir / ".studio" / "MANIFEST.json").read_text())
        assert "docs/DESIGN_BOARD.md" in manifest

    def test_ships_design_ledger_contract(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        assert (target_dir / ".studio" / "source" / "docs" / "DESIGN_LEDGER.md").is_file()
        manifest = json.loads((target_dir / ".studio" / "MANIFEST.json").read_text())
        assert "docs/DESIGN_LEDGER.md" in manifest

    def test_ships_implementation_loop(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        source = target_dir / ".studio" / "source"
        assert (source / "impl_loop.py").is_file()
        assert (source / "config" / "implementation_loop.toml").is_file()
        assert (target_dir / ".claude" / "commands" / "forge.md").is_file()
        wf = target_dir / ".claude" / "workflows" / "implementation-loop.js"
        assert wf.is_file()
        src_wf = studio_dir.parent / ".claude" / "workflows" / "implementation-loop.js"
        assert wf.read_text() == src_wf.read_text()

    def test_copies_role_packs(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        packs = list((target_dir / ".studio" / "source" / "role_packs").glob("*.json"))
        assert len(packs) > 0

    def test_no_prompt_docs_shipped(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        prompts = target_dir / ".studio" / "source" / "docs" / "role_prompts"
        assert not prompts.exists() or not list(prompts.glob("*.md"))
        from install import PROMPT_DOC_GLOB
        assert PROMPT_DOC_GLOB == "docs/role_prompts/*.md"

    def test_idempotent(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        install_studio(target_dir, studio_dir)
        assert (target_dir / ".studio" / "source" / "run_phase.py").is_file()

    def test_preserves_existing_user_files(self, target_dir, studio_dir):
        dot_studio = target_dir / ".studio"
        dot_studio.mkdir(parents=True, exist_ok=True)
        custom = dot_studio / "scopes.toml"
        custom.write_text("# my custom scopes", encoding="utf-8")

        install_studio(target_dir, studio_dir)

        assert custom.read_text() == "# my custom scopes"


class TestCheckStudio:
    def test_not_installed(self, target_dir, studio_dir):
        status = check_studio(target_dir, studio_dir)
        assert status["installed"] is False

    def test_up_to_date(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        status = check_studio(target_dir, studio_dir)
        assert status["installed"] is True
        assert status["up_to_date"] is True
        assert status["changed"] == []
        assert status["missing"] == []

    def test_detects_changed_file(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)

        installed = target_dir / ".studio" / "source" / "run_phase.py"
        installed.write_text("# tampered", encoding="utf-8")

        manifest_path = target_dir / ".studio" / "MANIFEST.json"
        manifest = json.loads(manifest_path.read_text())
        import hashlib
        manifest["run_phase.py"] = hashlib.sha256(b"# tampered").hexdigest()
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        status = check_studio(target_dir, studio_dir)
        assert status["up_to_date"] is False
        assert "run_phase.py" in status["changed"]

    def test_check_reports_locally_modified(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        f = target_dir / ".studio" / "source" / "config" / "scopes.toml"
        f.write_text(f.read_text() + "\n# local edit\n", encoding="utf-8")
        status = check_studio(target_dir, studio_dir)
        assert "config/scopes.toml" in status["locally_modified"]
        assert "run_phase.py" not in status["locally_modified"]

    def test_check_reports_locally_modified_command(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        cmd = target_dir / ".claude" / "commands" / "run-phase.md"
        cmd.write_text(cmd.read_text() + "\n<!-- local edit -->\n", encoding="utf-8")
        status = check_studio(target_dir, studio_dir)
        assert ".claude/commands/run-phase.md" in status["locally_modified"]


class TestUpdateStudio:
    def test_update_when_up_to_date(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        result = update_studio(target_dir, studio_dir)
        assert result["updated"] == 0
        assert result["added"] == 0

    def test_update_not_installed_raises(self, target_dir, studio_dir):
        with pytest.raises(FileNotFoundError):
            update_studio(target_dir, studio_dir)

    def test_update_refreshes_files(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)

        installed = target_dir / ".studio" / "source" / "run_phase.py"
        installed.write_text("# tampered", encoding="utf-8")
        manifest_path = target_dir / ".studio" / "MANIFEST.json"
        manifest = json.loads(manifest_path.read_text())
        import hashlib
        manifest["run_phase.py"] = hashlib.sha256(b"# tampered").hexdigest()
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        result = update_studio(target_dir, studio_dir)
        assert result["updated"] >= 1

        content = installed.read_text()
        assert content != "# tampered"


    def test_update_from_installed_copy(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)

        installed_source = target_dir / ".studio" / "source"
        result = update_studio(target_dir, installed_source)
        assert result["updated"] == 0
        assert result["added"] == 0

    def test_update_blocked_on_local_modification(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        cfg = target_dir / ".studio" / "source" / "config" / "scopes.toml"
        cfg.write_text(cfg.read_text() + "\n# my local tweak\n", encoding="utf-8")
        manifest_path = target_dir / ".studio" / "MANIFEST.json"
        manifest = json.loads(manifest_path.read_text())
        del manifest["verdict.py"]
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        result = update_studio(target_dir, studio_dir)
        assert result.get("blocked") is True
        assert "config/scopes.toml" in result["locally_modified"]
        assert "# my local tweak" in cfg.read_text()

        forced = update_studio(target_dir, studio_dir, force=True)
        assert not forced.get("blocked")
        assert "# my local tweak" not in cfg.read_text()

    def test_update_blocked_on_locally_modified_command(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        cmd = target_dir / ".claude" / "commands" / "run-phase.md"
        cmd.write_text(cmd.read_text() + "\n<!-- my command tweak -->\n", encoding="utf-8")
        manifest_path = target_dir / ".studio" / "MANIFEST.json"
        manifest = json.loads(manifest_path.read_text())
        del manifest["verdict.py"]
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        result = update_studio(target_dir, studio_dir)
        assert result.get("blocked") is True
        assert ".claude/commands/run-phase.md" in result["locally_modified"]
        assert "<!-- my command tweak -->" in cmd.read_text()

        forced = update_studio(target_dir, studio_dir, force=True)
        assert not forced.get("blocked")
        assert "<!-- my command tweak -->" not in cmd.read_text()


class TestSnapshotStaleDetection:
    def _stale_install(self, target_dir, studio_dir):
        import hashlib

        install_studio(target_dir, studio_dir)
        snap_file = target_dir / ".studio" / "source" / "verdict.py"
        snap_file.write_text("# stale snapshot", encoding="utf-8")
        manifest_path = target_dir / ".studio" / "MANIFEST.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["verdict.py"] = hashlib.sha256(b"# stale snapshot").hexdigest()
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    def test_check_detects_stale_via_version_source_path(
        self, target_dir, studio_dir, monkeypatch
    ):
        import install

        self._stale_install(target_dir, studio_dir)
        snapshot = target_dir / ".studio" / "source"
        monkeypatch.setattr(install, "_get_studio_root", lambda: snapshot)

        status = check_studio(target_dir)
        assert status["up_to_date"] is False
        assert "verdict.py" in status["changed"]
        assert status["warning"] is None

    def test_update_refreshes_via_resolved_live_source(
        self, target_dir, studio_dir, monkeypatch
    ):
        import install

        self._stale_install(target_dir, studio_dir)
        snapshot = target_dir / ".studio" / "source"
        monkeypatch.setattr(install, "_get_studio_root", lambda: snapshot)

        result = update_studio(target_dir)
        assert result["updated"] >= 1
        restored = (snapshot / "verdict.py").read_text()
        assert restored != "# stale snapshot"

    def test_warns_when_source_path_unresolvable(
        self, target_dir, studio_dir, monkeypatch
    ):
        import install

        install_studio(target_dir, studio_dir)
        version_path = target_dir / ".studio" / "VERSION"
        version = json.loads(version_path.read_text())
        version["source_path"] = str(target_dir / "does_not_exist")
        version_path.write_text(json.dumps(version), encoding="utf-8")

        snapshot = target_dir / ".studio" / "source"
        monkeypatch.setattr(install, "_get_studio_root", lambda: snapshot)

        status = check_studio(target_dir)
        assert status["warning"] is not None
        assert "snapshot" in status["warning"]

    def test_self_install_preserves_upstream_source_path(
        self, target_dir, studio_dir
    ):
        install_studio(target_dir, studio_dir)
        snapshot = target_dir / ".studio" / "source"

        install_studio(target_dir, snapshot)

        version = json.loads((target_dir / ".studio" / "VERSION").read_text())
        assert Path(version["source_path"]).resolve() == studio_dir.resolve()
        assert Path(version["source_path"]).resolve() != snapshot.resolve()


class TestUnresolvableSourceIsNonDestructive:
    def _install_with_dead_source_pointer(self, target_dir, studio_dir, monkeypatch):
        import install

        install_studio(target_dir, studio_dir)
        version_path = target_dir / ".studio" / "VERSION"
        version = json.loads(version_path.read_text())
        version["source_path"] = str(target_dir / "gone")
        version_path.write_text(json.dumps(version), encoding="utf-8")

        snapshot = target_dir / ".studio" / "source"
        monkeypatch.setattr(install, "_get_studio_root", lambda: snapshot)

    def test_update_deletes_no_claude_files(self, target_dir, studio_dir, monkeypatch):
        self._install_with_dead_source_pointer(target_dir, studio_dir, monkeypatch)
        claude_dir = target_dir / ".claude"
        before = sorted(
            p.relative_to(claude_dir) for p in claude_dir.rglob("*") if p.is_file()
        )
        assert before, "fixture should install at least one .claude/ file"

        result = update_studio(target_dir)

        after = sorted(
            p.relative_to(claude_dir) for p in claude_dir.rglob("*") if p.is_file()
        )
        assert after == before
        assert result["retired"] == []
        assert result["removed"] == 0

    def test_update_leaves_claude_keys_in_the_manifest(
        self, target_dir, studio_dir, monkeypatch
    ):
        self._install_with_dead_source_pointer(target_dir, studio_dir, monkeypatch)
        manifest_path = target_dir / ".studio" / "MANIFEST.json"
        before = {
            k for k in json.loads(manifest_path.read_text()) if k.startswith(".claude/")
        }
        assert before, "fixture should record at least one .claude/ key"

        update_studio(target_dir)

        after = {
            k for k in json.loads(manifest_path.read_text()) if k.startswith(".claude/")
        }
        assert after == before

    def test_update_reports_why_it_did_nothing(
        self, target_dir, studio_dir, monkeypatch
    ):
        self._install_with_dead_source_pointer(target_dir, studio_dir, monkeypatch)

        result = update_studio(target_dir)

        assert result["skipped_no_source"] is True
        assert result["warning"] is not None

    def test_explicit_source_still_updates(self, target_dir, studio_dir, monkeypatch):
        self._install_with_dead_source_pointer(target_dir, studio_dir, monkeypatch)

        result = update_studio(target_dir, studio_dir)

        assert not result.get("skipped_no_source")


class TestSlashCommandsUseDirectPaths:
    def test_no_studio_root_refs_in_source_commands(self, studio_dir):
        commands_dir = studio_dir.parent / ".claude" / "commands"
        for cmd_file in commands_dir.glob("*.md"):
            content = cmd_file.read_text(encoding="utf-8")
            assert '"$STUDIO_ROOT/' not in content, (
                f"{cmd_file.name} still contains $STUDIO_ROOT references"
            )

    def test_commands_reference_studio_source(self, studio_dir):
        commands_dir = studio_dir.parent / ".claude" / "commands"
        run_phase_cmd = commands_dir / "run-phase.md"
        content = run_phase_cmd.read_text(encoding="utf-8")
        assert ".studio/source/run_phase.py" in content


class TestClaudeMdInjection:
    def test_creates_claude_md_when_missing(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        claude_md = target_dir / "CLAUDE.md"
        assert claude_md.is_file()
        content = claude_md.read_text()
        assert _SENTINEL_BEGIN in content
        assert _SENTINEL_END in content
        assert "Think Before Coding" in content

    def test_injects_into_existing_claude_md(self, target_dir, studio_dir):
        claude_md = target_dir / "CLAUDE.md"
        claude_md.write_text("# My Game\n\nThis is my game project.\n", encoding="utf-8")

        install_studio(target_dir, studio_dir)

        content = claude_md.read_text()
        assert "# My Game" in content
        assert "This is my game project." in content
        assert _SENTINEL_BEGIN in content
        assert "Think Before Coding" in content

    def test_principles_inserted_after_heading(self, target_dir, studio_dir):
        claude_md = target_dir / "CLAUDE.md"
        claude_md.write_text("# My Game\n\nProject description.\n", encoding="utf-8")

        install_studio(target_dir, studio_dir)

        content = claude_md.read_text()
        heading_pos = content.index("# My Game")
        sentinel_pos = content.index(_SENTINEL_BEGIN)
        assert sentinel_pos > heading_pos

    def test_update_replaces_sentinel_block(self, target_dir, studio_dir):
        claude_md = target_dir / "CLAUDE.md"
        claude_md.write_text("# My Game\n\nProject description.\n", encoding="utf-8")

        install_studio(target_dir, studio_dir)
        install_studio(target_dir, studio_dir)

        content = claude_md.read_text()
        assert content.count(_SENTINEL_BEGIN) == 1
        assert content.count(_SENTINEL_END) == 1

    def test_preserves_content_around_sentinels(self, target_dir, studio_dir):
        claude_md = target_dir / "CLAUDE.md"
        claude_md.write_text(
            "# My Game\n\nProject description.\n\n## Architecture\n\nSome details.\n",
            encoding="utf-8",
        )

        install_studio(target_dir, studio_dir)

        content = claude_md.read_text()
        assert "Project description." in content
        assert "## Architecture" in content
        assert "Some details." in content

    def test_copies_principles_source_file(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        assert (target_dir / ".studio" / "source" / "docs" / "CODING_PRINCIPLES.md").is_file()


class TestClaudeMdSync:
    @staticmethod
    def _drift_block(claude_md: Path) -> None:
        content = claude_md.read_text(encoding="utf-8")
        start = content.index(_SENTINEL_BEGIN)
        end = content.index(_SENTINEL_END) + len(_SENTINEL_END)
        drifted = content[start:end].replace("Write for Humans", "OLD PRINCIPLE")
        claude_md.write_text(content[:start] + drifted + content[end:], encoding="utf-8")

    def test_fresh_install_block_not_stale(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        status = check_studio(target_dir, studio_dir)
        assert status["claude_md_stale"] is False
        assert status["up_to_date"] is True

    def test_check_detects_stale_block(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        self._drift_block(target_dir / "CLAUDE.md")
        status = check_studio(target_dir, studio_dir)
        assert status["claude_md_stale"] is True
        assert status["up_to_date"] is False

    def test_check_detects_missing_block(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        (target_dir / "CLAUDE.md").write_text(
            "# My Game\n\nNo principles block here.\n", encoding="utf-8"
        )
        status = check_studio(target_dir, studio_dir)
        assert status["claude_md_stale"] is True

    def test_missing_claude_md_not_flagged(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        (target_dir / "CLAUDE.md").unlink()
        status = check_studio(target_dir, studio_dir)
        assert status["claude_md_stale"] is False

    def test_update_refreshes_block_preserving_notes(self, target_dir, studio_dir):
        claude_md = target_dir / "CLAUDE.md"
        claude_md.write_text("# My Game\n\nMy project notes.\n", encoding="utf-8")
        install_studio(target_dir, studio_dir)

        self._drift_block(claude_md)
        claude_md.write_text(
            claude_md.read_text(encoding="utf-8") + "\n## My Section\n\nKeep me.\n",
            encoding="utf-8",
        )

        result = update_studio(target_dir, studio_dir)
        assert result.get("claude_md_refreshed") is True

        refreshed = claude_md.read_text(encoding="utf-8")
        assert "Write for Humans" in refreshed
        assert "OLD PRINCIPLE" not in refreshed
        assert "My project notes." in refreshed
        assert "Keep me." in refreshed

    def test_update_runs_when_only_block_stale(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        self._drift_block(target_dir / "CLAUDE.md")

        result = update_studio(target_dir, studio_dir)
        assert result.get("claude_md_refreshed") is True
        assert result["updated"] == 0
        assert result["added"] == 0


class TestSourceAtDefaultBranch:
    @staticmethod
    def _make_source_repo(root: Path) -> Path:
        studio = root / "studio"
        studio.mkdir(parents=True)
        subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "-q", str(root)], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.email", "t@t"], check=True)
        subprocess.run(["git", "-C", str(root), "config", "user.name", "t"], check=True)
        (studio / "marker.txt").write_text("main version\n", encoding="utf-8")
        (studio / "run_phase.py").write_text("# stand-in entrypoint\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(root), "commit", "-qm", "init"], check=True)
        return studio

    def test_disabled_yields_original(self, tmp_path):
        studio = self._make_source_repo(tmp_path / "src")
        with install._source_at_default_branch(studio, enabled=False) as (src, note):
            assert src == studio
            assert note is None

    def test_non_git_yields_original(self, tmp_path):
        plain = tmp_path / "plain" / "studio"
        plain.mkdir(parents=True)
        with install._source_at_default_branch(plain, enabled=True) as (src, note):
            assert src == plain
            assert note is None

    def test_on_main_clean_uses_fast_path(self, tmp_path):
        studio = self._make_source_repo(tmp_path / "src")
        with install._source_at_default_branch(studio, enabled=True) as (src, note):
            assert src == studio
            assert note is None

    def test_reads_main_when_parked_on_feature_branch(self, tmp_path):
        root = tmp_path / "src"
        studio = self._make_source_repo(root)
        subprocess.run(["git", "-C", str(root), "checkout", "-q", "-b", "feature"], check=True)
        (studio / "marker.txt").write_text("feature version\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "commit", "-qam", "feat"], check=True)
        (studio / "marker.txt").write_text("uncommitted edit\n", encoding="utf-8")

        with install._source_at_default_branch(studio, enabled=True) as (src, note):
            assert src != studio
            assert (src / "marker.txt").read_text(encoding="utf-8") == "main version\n"
            assert note is not None and "feature" in note

        listed = subprocess.run(
            ["git", "-C", str(root), "worktree", "list"],
            capture_output=True, text=True, check=True,
        ).stdout.strip().splitlines()
        assert len(listed) == 1

    def test_falls_back_when_the_source_dir_is_not_in_the_default_branch(self, tmp_path):
        host = tmp_path / "host"
        studio = host / "TheStudio" / "studio"
        studio.mkdir(parents=True)
        subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "-q", str(host)], check=True)
        subprocess.run(["git", "-C", str(host), "config", "user.email", "t@t"], check=True)
        subprocess.run(["git", "-C", str(host), "config", "user.name", "t"], check=True)
        (host / "README.md").write_text("someone else's repo\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(host), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(host), "commit", "-qm", "init"], check=True)
        (studio / "run_phase.py").write_text("# stand-in entrypoint\n", encoding="utf-8")

        with install._source_at_default_branch(studio, enabled=True) as (src, note):
            assert src == studio
            assert note is not None and "main" in note

        listed = subprocess.run(
            ["git", "-C", str(host), "worktree", "list"],
            capture_output=True, text=True, check=True,
        ).stdout.strip().splitlines()
        assert len(listed) == 1, "the throwaway worktree outlived the fallback"

    def test_reads_committed_main_when_dirty_on_main(self, tmp_path):
        root = tmp_path / "src"
        studio = self._make_source_repo(root)
        (studio / "marker.txt").write_text("uncommitted edit\n", encoding="utf-8")
        with install._source_at_default_branch(studio, enabled=True) as (src, note):
            assert (src / "marker.txt").read_text(encoding="utf-8") == "main version\n"
            assert note is None


class TestCheckStudioStaleness:
    @staticmethod
    def _git(repo: Path, *args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args],
                       check=True, capture_output=True, text=True)

    def _source_repo_with_remote(self, tmp_path, studio_dir):
        root = tmp_path / "src"
        studio = root / "studio"
        shutil.copytree(
            studio_dir, studio,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"),
        )
        remote = tmp_path / "origin.git"
        subprocess.run(
            ["git", "-c", "init.defaultBranch=main", "init", "--bare", "-q", str(remote)],
            check=True, capture_output=True,
        )
        subprocess.run(
            ["git", "-c", "init.defaultBranch=main", "init", "-q", str(root)],
            check=True, capture_output=True,
        )
        self._git(root, "config", "user.email", "t@t")
        self._git(root, "config", "user.name", "t")
        self._git(root, "remote", "add", "origin", str(remote))
        self._git(root, "add", "-A")
        self._git(root, "commit", "-qm", "init")
        self._git(root, "push", "-q", "-u", "origin", "main")
        return studio

    def _advance_origin(self, tmp_path, remote_name="origin.git"):
        remote = tmp_path / remote_name
        clone = tmp_path / "advancer"
        subprocess.run(["git", "clone", "-q", str(remote), str(clone)],
                       check=True, capture_output=True)
        self._git(clone, "config", "user.email", "t@t")
        self._git(clone, "config", "user.name", "t")
        (clone / "NOTES.txt").write_text("moved origin ahead\n", encoding="utf-8")
        self._git(clone, "add", "-A")
        self._git(clone, "commit", "-qm", "advance origin")
        self._git(clone, "push", "-q", "origin", "main")

    def test_stale_source_refuses_up_to_date(self, target_dir, tmp_path, monkeypatch):
        source = self._source_repo_with_remote(tmp_path, install._get_studio_root())
        install_studio(target_dir, source)
        self._advance_origin(tmp_path)
        monkeypatch.setattr(install, "_get_studio_root", lambda: source)

        status = check_studio(target_dir)

        assert status["up_to_date"] is False
        assert status["staleness"] is not None
        assert status["staleness"]["is_stale"] is True
        assert status["staleness"]["behind"] == 1
        assert status["staleness"]["remote_ref"] == "origin/main"
        assert status["changed"] == []
        assert status["missing"] == []

    def test_even_source_still_reports_up_to_date(self, target_dir, tmp_path, monkeypatch):
        source = self._source_repo_with_remote(tmp_path, install._get_studio_root())
        install_studio(target_dir, source)
        monkeypatch.setattr(install, "_get_studio_root", lambda: source)

        status = check_studio(target_dir)

        assert status["up_to_date"] is True
        assert status["staleness"] is not None
        assert status["staleness"]["is_stale"] is False

    def test_no_fetch_uses_cached_refs(self, target_dir, tmp_path, monkeypatch):
        source = self._source_repo_with_remote(tmp_path, install._get_studio_root())
        install_studio(target_dir, source)
        self._advance_origin(tmp_path)
        monkeypatch.setattr(install, "_get_studio_root", lambda: source)

        status = check_studio(target_dir, fetch=False)

        assert status["staleness"] is not None
        assert status["staleness"]["is_stale"] is False
        assert status["up_to_date"] is True

    def test_handler_exits_nonzero_on_stale_source(self, target_dir, tmp_path, monkeypatch):
        import argparse
        import run_phase

        source = self._source_repo_with_remote(tmp_path, install._get_studio_root())
        install_studio(target_dir, source)
        self._advance_origin(tmp_path)
        monkeypatch.setattr(install, "_get_studio_root", lambda: source)

        args = argparse.Namespace(target=target_dir, no_fetch=False)
        with pytest.raises(SystemExit) as exc:
            run_phase._do_check_install(args)
        assert exc.value.code == 1

    def test_status_is_json_serializable_over_stale_source(
        self, target_dir, tmp_path, monkeypatch
    ):
        import json

        source = self._source_repo_with_remote(tmp_path, install._get_studio_root())
        install_studio(target_dir, source)
        self._advance_origin(tmp_path)
        monkeypatch.setattr(install, "_get_studio_root", lambda: source)

        status = check_studio(target_dir)

        assert isinstance(status["staleness"], dict)
        assert status["staleness"]["is_stale"] is True
        json.dumps(status)

    def test_handler_shows_local_edits_over_stale_source(
        self, target_dir, tmp_path, monkeypatch, capsys
    ):
        import argparse
        import run_phase

        source = self._source_repo_with_remote(tmp_path, install._get_studio_root())
        install_studio(target_dir, source)
        self._advance_origin(tmp_path)
        monkeypatch.setattr(install, "_get_studio_root", lambda: source)
        edited = target_dir / ".studio" / "source" / "run_phase.py"
        edited.write_text(
            edited.read_text(encoding="utf-8") + "\n# local edit\n", encoding="utf-8"
        )

        args = argparse.Namespace(target=target_dir, no_fetch=False)
        with pytest.raises(SystemExit) as exc:
            run_phase._do_check_install(args)
        assert exc.value.code == 1
        out = capsys.readouterr().out
        assert "behind" in out
        assert "LOCAL EDITS" in out


_STALE_MARKER_KEY = "docs/SCOPES_GUIDE.md"
_STALE_MARKER_LINE = "\nUPDATED-ON-ORIGIN-MAIN marker line\n"


class TestUpdateStudioStaleness:
    @staticmethod
    def _git(repo, *args):
        subprocess.run(["git", "-C", str(repo), *args],
                       check=True, capture_output=True, text=True)

    def _source_repo_with_remote(self, tmp_path, studio_dir):
        root = tmp_path / "src"
        studio = root / "studio"
        shutil.copytree(
            studio_dir, studio,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache"),
        )
        remote = tmp_path / "origin.git"
        subprocess.run(
            ["git", "-c", "init.defaultBranch=main", "init", "--bare", "-q", str(remote)],
            check=True, capture_output=True,
        )
        subprocess.run(
            ["git", "-c", "init.defaultBranch=main", "init", "-q", str(root)],
            check=True, capture_output=True,
        )
        self._git(root, "config", "user.email", "t@t")
        self._git(root, "config", "user.name", "t")
        self._git(root, "remote", "add", "origin", str(remote))
        self._git(root, "add", "-A")
        self._git(root, "commit", "-qm", "init")
        self._git(root, "push", "-q", "-u", "origin", "main")
        return studio

    def _advance_origin_with_source_edit(self, tmp_path):
        remote = tmp_path / "origin.git"
        clone = tmp_path / "advancer"
        subprocess.run(["git", "clone", "-q", str(remote), str(clone)],
                       check=True, capture_output=True)
        self._git(clone, "config", "user.email", "t@t")
        self._git(clone, "config", "user.name", "t")
        marker = clone / "studio" / _STALE_MARKER_KEY
        new_content = marker.read_text(encoding="utf-8") + _STALE_MARKER_LINE
        marker.write_text(new_content, encoding="utf-8")
        self._git(clone, "add", "-A")
        self._git(clone, "commit", "-qm", "advance origin with source edit")
        self._git(clone, "push", "-q", "origin", "main")
        return new_content

    def test_update_stale_source_reinstalls_from_origin(
        self, target_dir, tmp_path, monkeypatch
    ):
        source = self._source_repo_with_remote(tmp_path, install._get_studio_root())
        install_studio(target_dir, source)
        newer = self._advance_origin_with_source_edit(tmp_path)
        monkeypatch.setattr(install, "_get_studio_root", lambda: source)

        result = update_studio(target_dir)

        assert not result.get("blocked")
        assert result["updated"] > 0
        assert result["staleness"] is not None
        assert result["staleness"]["is_stale"] is True
        assert result["staleness"]["behind"] == 1
        assert result["staleness"]["remote_ref"] == "origin/main"
        installed = target_dir / ".studio" / "source" / _STALE_MARKER_KEY
        assert installed.read_text(encoding="utf-8") == newer

    def test_no_fetch_over_stale_source_no_ops_as_today(
        self, target_dir, tmp_path, monkeypatch
    ):
        source = self._source_repo_with_remote(tmp_path, install._get_studio_root())
        install_studio(target_dir, source)
        self._advance_origin_with_source_edit(tmp_path)
        monkeypatch.setattr(install, "_get_studio_root", lambda: source)

        result = update_studio(target_dir, fetch=False)

        assert result["staleness"] is not None
        assert result["staleness"]["is_stale"] is False
        assert result["updated"] == 0 and result["added"] == 0

    def test_even_source_update_behaves_as_today(
        self, target_dir, tmp_path, monkeypatch
    ):
        source = self._source_repo_with_remote(tmp_path, install._get_studio_root())
        install_studio(target_dir, source)
        monkeypatch.setattr(install, "_get_studio_root", lambda: source)

        result = update_studio(target_dir)

        assert result["staleness"] is not None
        assert result["staleness"]["is_stale"] is False
        assert result["updated"] == 0 and result["added"] == 0

    def test_stale_source_blocked_on_local_modification(
        self, target_dir, tmp_path, monkeypatch
    ):
        source = self._source_repo_with_remote(tmp_path, install._get_studio_root())
        install_studio(target_dir, source)
        self._advance_origin_with_source_edit(tmp_path)
        monkeypatch.setattr(install, "_get_studio_root", lambda: source)
        edited = target_dir / ".studio" / "source" / "scopes.py"
        edited.write_text(edited.read_text(encoding="utf-8") + "\n# local edit\n",
                          encoding="utf-8")

        blocked = update_studio(target_dir)
        assert blocked.get("blocked") is True
        assert "scopes.py" in blocked["locally_modified"]
        assert blocked["staleness"]["is_stale"] is True

        forced = update_studio(target_dir, force=True)
        assert not forced.get("blocked")
        assert forced["updated"] > 0
        assert forced["staleness"]["is_stale"] is True

    def test_update_handler_prints_pull_hint_over_stale_source(
        self, target_dir, tmp_path, monkeypatch, capsys
    ):
        import argparse
        import run_phase

        source = self._source_repo_with_remote(tmp_path, install._get_studio_root())
        install_studio(target_dir, source)
        self._advance_origin_with_source_edit(tmp_path)
        monkeypatch.setattr(install, "_get_studio_root", lambda: source)

        args = argparse.Namespace(target=target_dir, force=False, no_fetch=False)
        run_phase._do_update(args)

        out = capsys.readouterr().out
        assert "origin/main" in out
        assert "git -C" in out and "pull" in out


class TestCommandRegistration:
    def test_every_source_command_is_registered(self, studio_dir):
        on_disk = {p.name for p in (studio_dir.parent / ".claude" / "commands").glob("*.md")}
        unregistered = sorted(on_disk - set(install.SLASH_COMMANDS))
        assert not unregistered, (
            f"these commands exist but the installer would never copy them: {unregistered}. "
            "Add them to SLASH_COMMANDS in install.py."
        )

    def test_every_registered_command_exists(self, studio_dir):
        commands_dir = studio_dir.parent / ".claude" / "commands"
        absent = sorted(n for n in install.SLASH_COMMANDS if not (commands_dir / n).is_file())
        assert not absent, f"SLASH_COMMANDS names files that don't exist: {absent}"

    def test_every_source_workflow_is_registered(self, studio_dir):
        on_disk = {p.name for p in (studio_dir.parent / ".claude" / "workflows").glob("*.js")}
        unregistered = sorted(on_disk - set(install.WORKFLOW_FILES))
        assert not unregistered, (
            f"these workflows exist but the installer would never copy them: {unregistered}. "
            "Add them to WORKFLOW_FILES in install.py."
        )

    def test_every_registered_workflow_exists(self, studio_dir):
        workflows_dir = studio_dir.parent / ".claude" / "workflows"
        absent = sorted(n for n in install.WORKFLOW_FILES if not (workflows_dir / n).is_file())
        assert not absent, f"WORKFLOW_FILES names files that don't exist: {absent}"


_SCRIPTS_THAT_TAKE_A_PAYLOAD = {"command_guard.py", "spec_rules.py"}


def _copy_of_source(tmp_path: Path, studio_dir: Path) -> Path:
    source = tmp_path / "source" / "studio"
    shutil.copytree(
        studio_dir, source,
        ignore=shutil.ignore_patterns("tests", "evals", "__pycache__", "*.pyc", ".pytest_cache"),
    )
    return source


def _run_python(*args: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, *args], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True
    )


def _relative_link_targets(markdown: str) -> list:
    targets = []
    in_fence = False
    for line in markdown.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        prose = re.sub(r"`[^`]*`", "", line)
        for target in re.findall(r"\]\(([^)\s]+)\)", prose):
            if target.startswith("#") or re.match(r"[a-z][a-z0-9+.-]*:", target):
                continue
            targets.append(target)
    return targets


def _install_problems(target_dir: Path) -> list:
    source = target_dir / ".studio" / "source"
    problems = []

    for module in sorted(source.rglob("*.py")):
        name = ".".join(module.relative_to(source).with_suffix("").parts).removesuffix(".__init__")
        imported = _run_python("-c", f"import {name}", cwd=source)
        if imported.returncode != 0:
            problems.append(f"import {name}: {imported.stderr.strip().splitlines()[-1]}")
        is_script = 'if __name__ == "__main__"' in module.read_text(encoding="utf-8")
        if is_script and module.name not in _SCRIPTS_THAT_TAKE_A_PAYLOAD:
            helped = _run_python(str(module), "--help", cwd=target_dir)
            if helped.returncode != 0:
                problems.append(f"{module.name} --help exited {helped.returncode}")

    for script in sorted(source.rglob("*.mjs")):
        for specifier in re.findall(r"from ['\"](\.{1,2}/[^'\"]+)['\"]", script.read_text(encoding="utf-8")):
            if not (script.parent / specifier).exists():
                problems.append(f"{script.relative_to(source)} imports missing {specifier}")

    installed_docs = sorted([*source.rglob("*.md"), *(target_dir / ".claude").rglob("*.md")])
    for doc in installed_docs:
        for target in _relative_link_targets(doc.read_text(encoding="utf-8")):
            if not (doc.parent / target.split("#")[0]).exists():
                problems.append(f"{doc.relative_to(target_dir)} links missing {target}")

    return problems


def test_a_fresh_install_runs_and_its_doc_links_resolve(target_dir, studio_dir, tmp_path):
    source = _copy_of_source(tmp_path, studio_dir)

    initialized = _run_python(str(source / "run_phase.py"), "init", "--target", str(target_dir), cwd=target_dir)

    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    assert (target_dir / ".studio" / "source" / "run_phase.py").is_file()
    assert _install_problems(target_dir) == []


def test_an_update_run_by_an_older_install_ships_what_the_newer_source_needs(target_dir, studio_dir, tmp_path):
    source = _copy_of_source(tmp_path, studio_dir)
    initialized = _run_python(str(source / "run_phase.py"), "init", "--target", str(target_dir), cwd=target_dir)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr

    (source / "newer_helper.py").write_text("READY = True\n", encoding="utf-8")
    (source / "docs" / "NEWER_GUIDE.md").write_text("# Newer guide\n", encoding="utf-8")
    (source / "commands" / "newer.md").write_text("# Newer command\n", encoding="utf-8")
    run_phase = source / "run_phase.py"
    run_phase_text = run_phase.read_text(encoding="utf-8")
    assert run_phase_text.count("\nimport spec_rules\n") == 1
    run_phase.write_text(
        run_phase_text.replace("\nimport spec_rules\n", "\nimport spec_rules\nimport newer_helper\n"),
        encoding="utf-8",
    )
    with (source / "install.py").open("a", encoding="utf-8") as installer:
        installer.write(
            '\nSOURCE_FILES = SOURCE_FILES + ["newer_helper.py", "docs/NEWER_GUIDE.md"]\n'
            'SLASH_COMMANDS = SLASH_COMMANDS + ["newer.md"]\n'
        )

    installed_run_phase = target_dir / ".studio" / "source" / "run_phase.py"
    updated = _run_python(str(installed_run_phase), "update", "--target", str(target_dir), "--no-fetch", cwd=target_dir)

    assert updated.returncode == 0, updated.stdout + updated.stderr
    assert _install_problems(target_dir) == []
    installed = target_dir / ".studio" / "source"
    assert (installed / "newer_helper.py").read_text(encoding="utf-8") == "READY = True\n"
    assert (installed / "docs" / "NEWER_GUIDE.md").read_text(encoding="utf-8") == "# Newer guide\n"
    assert (target_dir / ".claude" / "commands" / "newer.md").read_text(encoding="utf-8") == "# Newer command\n"
    manifest = json.loads((target_dir / ".studio" / "MANIFEST.json").read_text())
    assert {"newer_helper.py", "docs/NEWER_GUIDE.md", ".claude/commands/newer.md"} <= manifest.keys()


class TestHistoricalOrphans:
    ORPHAN = "studio-implement.md"
    ORPHAN_KEY = ".claude/commands/studio-implement.md"

    def _leave_an_orphan(self, target_dir):
        (target_dir / ".claude" / "commands" / self.ORPHAN).write_text(
            "# the pre-rename command", encoding="utf-8"
        )

    def test_it_is_reported_and_refuses_up_to_date(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        self._leave_an_orphan(target_dir)

        status = check_studio(target_dir, studio_dir)

        assert self.ORPHAN_KEY in status["orphaned"]
        assert status["up_to_date"] is False

    def test_setup_ownership_includes_historical_orphan(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        self._leave_an_orphan(target_dir)
        manifest = json.loads((target_dir / ".studio/MANIFEST.json").read_text())
        owned = {key for key in manifest if key.startswith(".claude/")}
        assert install.studio_owned_claude_paths(target_dir) == owned | {self.ORPHAN_KEY}

    def test_the_existing_prune_genuinely_cannot_see_it(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        self._leave_an_orphan(target_dir)

        status = check_studio(target_dir, studio_dir)

        assert self.ORPHAN_KEY not in status["retired"]
        assert self.ORPHAN_KEY not in status["extra"]

    def test_update_leaves_it_alone(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)
        self._leave_an_orphan(target_dir)
        orphan = target_dir / ".claude" / "commands" / self.ORPHAN

        update_studio(target_dir, studio_dir)

        assert orphan.is_file()

    def test_a_manifest_recorded_file_is_not_an_orphan(self, target_dir, studio_dir):
        install_studio(target_dir, studio_dir)

        status = check_studio(target_dir, studio_dir)

        assert status["orphaned"] == []
        assert status["up_to_date"] is True


class TestRetiredCommandRemoval:
    RETIRED_KEY = ".claude/commands/smoke.md"

    def _retire_smoke(self, monkeypatch):
        monkeypatch.setattr(
            install,
            "SLASH_COMMANDS",
            [name for name in install.SLASH_COMMANDS if name != "smoke.md"],
        )

    def test_check_reports_retired_and_refuses_up_to_date(
        self, target_dir, studio_dir, monkeypatch
    ):
        install_studio(target_dir, studio_dir)
        self._retire_smoke(monkeypatch)

        status = check_studio(target_dir, studio_dir)

        assert self.RETIRED_KEY in status["retired"]
        assert status["up_to_date"] is False

    def test_update_deletes_retired_command(self, target_dir, studio_dir, monkeypatch):
        install_studio(target_dir, studio_dir)
        command = target_dir / ".claude" / "commands" / "smoke.md"
        assert command.is_file()
        self._retire_smoke(monkeypatch)

        result = update_studio(target_dir, studio_dir)

        assert not command.exists()
        assert result["removed"] == 1
        assert result["retired"] == [self.RETIRED_KEY]

    def test_update_keeps_hand_written_command(self, target_dir, studio_dir, monkeypatch):
        install_studio(target_dir, studio_dir)
        mine = target_dir / ".claude" / "commands" / "my-own-command.md"
        mine.write_text("# my own command\n", encoding="utf-8")
        self._retire_smoke(monkeypatch)

        result = update_studio(target_dir, studio_dir)

        assert result["removed"] == 1
        assert mine.is_file()
        assert mine.read_text(encoding="utf-8") == "# my own command\n"

    def test_edited_retired_command_blocks_then_force_deletes(
        self, target_dir, studio_dir, monkeypatch
    ):
        install_studio(target_dir, studio_dir)
        command = target_dir / ".claude" / "commands" / "smoke.md"
        command.write_text("# my own edits\n", encoding="utf-8")
        self._retire_smoke(monkeypatch)

        blocked = update_studio(target_dir, studio_dir)

        assert blocked.get("blocked") is True
        assert self.RETIRED_KEY in blocked["locally_modified"]
        assert command.is_file()

        forced = update_studio(target_dir, studio_dir, force=True)

        assert not command.exists()
        assert forced["removed"] == 1

    def test_update_reports_removal_to_the_user(
        self, target_dir, studio_dir, monkeypatch, capsys
    ):
        import argparse
        import contextlib
        import run_phase

        install_studio(target_dir, studio_dir)
        self._retire_smoke(monkeypatch)
        monkeypatch.setattr(install, "_get_studio_root", lambda: studio_dir)
        monkeypatch.setattr(
            install,
            "_source_at_default_branch",
            lambda source_dir, enabled, override_ref=None: contextlib.nullcontext((source_dir, None)),
        )

        args = argparse.Namespace(
            target=target_dir, force=False, no_fetch=True, no_hook=True, pull_source=False
        )
        run_phase._do_update(args)

        out = capsys.readouterr().out
        assert "already up to date" not in out
        assert "Removed: 1 file(s)" in out
        assert "smoke.md" in out


class TestLocalEditsDisplayPath:
    def test_source_file_gets_the_snapshot_prefix(self):
        from run_phase import _installed_display_path

        assert _installed_display_path("config/scopes.toml") == ".studio/source/config/scopes.toml"

    def test_claude_command_keeps_its_repo_root_path(self):
        from run_phase import _installed_display_path

        assert _installed_display_path(".claude/commands/run-phase.md") == ".claude/commands/run-phase.md"

    def test_display_path_matches_where_the_guard_looked(self, tmp_path):
        from install import _manifest_installed_path
        from run_phase import _installed_display_path

        for rel in ("config/scopes.toml", ".claude/commands/run-phase.md"):
            assert _manifest_installed_path(tmp_path, rel) == tmp_path / _installed_display_path(rel)


class TestMissingListedSourceFile:
    MISSING = install.SOURCE_FILES[0]

    def _studio_dir_missing_one_listed_file(self, tmp_path: Path) -> Path:
        studio = tmp_path / "studio"
        studio.mkdir()
        for rel in install.SOURCE_FILES:
            if rel == self.MISSING:
                continue
            path = studio / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if rel == "install.py":
                shutil.copy(install.__file__, path)
            else:
                path.write_text("# stand-in\n", encoding="utf-8")
        return studio

    def test_collect_warns_naming_each_listed_file_that_is_absent(self, tmp_path, capsys):
        studio = self._studio_dir_missing_one_listed_file(tmp_path)

        collected = install._collect_source_files(studio)

        out = capsys.readouterr().out
        assert "WARNING" in out
        assert self.MISSING in out
        assert Path(self.MISSING) not in collected

    def test_collect_is_silent_when_every_listed_file_exists(self, tmp_path, capsys):
        studio = self._studio_dir_missing_one_listed_file(tmp_path)
        path = studio / self.MISSING
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# stand-in\n", encoding="utf-8")

        install._collect_source_files(studio)

        assert "WARNING" not in capsys.readouterr().out
