import json
import os
from pathlib import Path

import pytest

import claude_paths
import run_phase
import setup


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".git").mkdir()
    return root


def put(repo, name):
    path = repo / ".claude" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(name.encode())
    return path


def record_installed(repo, *names):
    manifest = repo / ".studio" / "MANIFEST.json"
    manifest.parent.mkdir(exist_ok=True)
    manifest.write_text(json.dumps({f".claude/{name}": "hash" for name in names}))


def convert(repo):
    return setup.apply_from_answers(repo, {"claude_sources": {"convert": True}})


def preview(repo, capsys):
    args = run_phase.parse_cli_args(["setup", "--target", str(repo), "--list-claude-sources"])
    run_phase._do_setup(args)
    return capsys.readouterr().out


def test_no_manifest_owns_nothing_and_a_manifest_owns_exactly_its_keys(repo, capsys):
    names = ["forge.md", "team/forge.md", "studio-implement.md", "custom.md"]
    for name in names:
        put(repo, f"commands/{name}")
    assert claude_paths.studio_owned_claude_paths(repo) == set()
    candidates, excluded = preview(repo, capsys).split("Excluded")
    for name in names:
        key = f".claude/commands/{name}"
        assert key in candidates and key not in excluded
    manifest = repo / ".studio/MANIFEST.json"
    manifest.parent.mkdir()
    manifest.write_text(json.dumps({".claude/commands/custom.md": "hash", "install.py": "hash"}))
    candidates, excluded = preview(repo, capsys).split("Excluded")
    for name in names:
        key = f".claude/commands/{name}"
        if name in {"custom.md", "studio-implement.md"}:
            assert key in excluded and key not in candidates
        else:
            assert key in candidates and key not in excluded


def test_cli_moves_only_candidates_and_reruns_without_moving(repo, capsys):
    commands = ["commands/build", "commands/team/forge.md"]
    skill = "skills/tester"
    skill_file = skill + "/docs/example"
    excluded = ["commands/forge.md", "settings.json", "hooks/hook", "workflows/main.js", "agents/bot.md"]
    for name in commands + [skill_file] + excluded:
        put(repo, name)
    record_installed(repo, "commands/forge.md")
    link = repo / ".claude/commands/link.md"
    link.symlink_to("forge.md")
    candidates, skipped = preview(repo, capsys).split("Excluded")
    for name in commands + [skill]:
        assert ".claude/" + name in candidates
    for name in excluded + ["commands/link.md"]:
        assert ".claude/" + name in skipped

    args = run_phase.parse_cli_args([
        "setup", "--target", str(repo), "--answers", '{"claude_sources":{"convert":true}}',
    ])
    run_phase._do_setup(args)
    sources = repo / "claude-sources"
    for name in commands + [skill]:
        old = repo / ".claude" / name
        assert old.readlink() == Path(os.path.relpath(sources / name, old.parent))
        assert not (sources / name).is_symlink()
    for name in commands + [skill_file]:
        assert (sources / name).read_bytes() == name.encode()
    for name in excluded:
        old = repo / ".claude" / name
        assert not old.is_symlink()
        assert old.read_bytes() == name.encode()
        assert not (sources / name).exists()
    assert link.readlink() == Path("forge.md")
    assert link.read_bytes() == b"commands/forge.md"
    assert not (sources / "commands/link.md").exists()
    assert setup.load_setup_state(repo)["completed_steps"]["claude_sources"] == 6

    capsys.readouterr()
    before = [(path, path.lstat()) for path in sources.rglob("*")]
    run_phase._do_setup(args)
    assert "nothing to convert" in capsys.readouterr().out.lower()
    assert all(path.lstat().st_ino == stat.st_ino for path, stat in before)


@pytest.mark.parametrize("obstacle", ["existing", "dangling", "outside"])
def test_preflight_rejects_whole_batch(repo, obstacle):
    first = put(repo, "commands/a")
    second = put(repo, "commands/z/b")
    parent = repo / "claude-sources/commands"
    parent.mkdir(parents=True)
    dest = parent / "z/b"
    if obstacle == "outside":
        (parent / "z").symlink_to(repo.parent)
        reason = "outside"
    else:
        dest.parent.mkdir()
        if obstacle == "existing":
            dest.write_text("keep")
        else:
            dest.symlink_to("missing")
        reason = "exist"
    with pytest.raises(ValueError, match=reason) as error:
        convert(repo)
    assert "claude-sources/commands/z" in str(error.value)
    assert not first.is_symlink() and not second.is_symlink()
    if obstacle == "existing":
        assert dest.read_text() == "keep"
    elif obstacle == "dangling":
        assert dest.readlink() == Path("missing")
    assert not (parent / "a").exists()
    assert not (repo.parent / "b").exists()
    assert "claude_sources" not in setup.load_setup_state(repo)["completed_steps"]


def test_preflight_rejects_a_skill_link_the_move_would_break(repo):
    put(repo, "commands/forge.md")
    record_installed(repo, "commands/forge.md")
    put(repo, "skills/demo/SKILL.md")
    rules = repo / ".claude/skills/demo/rules.md"
    rules.symlink_to("../../commands/forge.md")
    with pytest.raises(ValueError, match="rules.md"):
        convert(repo)
    assert rules.read_bytes() == b"commands/forge.md"
    assert not (repo / ".claude/skills/demo").is_symlink()
    assert "claude_sources" not in setup.load_setup_state(repo)["completed_steps"]


def test_skill_links_that_survive_the_move_are_converted(repo):
    put(repo, "commands/build")
    put(repo, "skills/demo/SKILL.md")
    (repo / "README.md").write_text("readme")
    links = {"own.md": "SKILL.md", "build": "../../commands/build", "readme": "../../../README.md"}
    for name, target in links.items():
        (repo / ".claude/skills/demo" / name).symlink_to(target)
    convert(repo)
    skill = repo / "claude-sources/skills/demo"
    assert (skill / "own.md").read_bytes() == b"skills/demo/SKILL.md"
    assert (skill / "build").read_bytes() == b"commands/build"
    assert (skill / "readme").read_text() == "readme"


def test_preflight_rejects_a_skill_link_a_linked_destination_would_break(repo):
    put(repo, "skills/demo/SKILL.md")
    (repo / "README.md").write_text("readme")
    readme = repo / ".claude/skills/demo/readme"
    readme.symlink_to("../../../README.md")
    (repo / "other/deep/skills").mkdir(parents=True)
    (repo / "claude-sources").mkdir()
    (repo / "claude-sources/skills").symlink_to("../other/deep/skills")
    with pytest.raises(ValueError, match="readme"):
        convert(repo)
    assert readme.read_text() == "readme"
    assert not (repo / ".claude/skills/demo").is_symlink()
    assert "claude_sources" not in setup.load_setup_state(repo)["completed_steps"]


@pytest.mark.parametrize("interrupted", [False, True])
def test_recovers_second_pair_and_completes_remaining_work(repo, monkeypatch, interrupted):
    first, second, last = [put(repo, f"commands/{name}") for name in "abc"]
    setup.apply_defaults(repo)
    marker = second.with_name(".b.studio-link")
    rename = Path.rename

    def fail_second(path, destination):
        if path == marker:
            if interrupted:
                raise KeyboardInterrupt()
            raise OSError("injected rename failure")
        return rename(path, destination)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", fail_second)
        if interrupted:
            with pytest.raises(KeyboardInterrupt):
                convert(repo)
        else:
            with pytest.raises(ValueError) as error:
                convert(repo)
            assert ".claude/commands/a" in str(error.value)
            assert ".claude/commands/b" in str(error.value)
    assert first.is_symlink() and first.read_bytes() == b"commands/a"
    assert not last.is_symlink()
    assert "claude_sources" not in setup.load_setup_state(repo)["completed_steps"]
    if interrupted:
        assert not second.exists() and marker.read_bytes() == b"commands/b"
    else:
        assert not list(repo.rglob("*.studio-link"))
        assert not second.is_symlink() and second.read_bytes() == b"commands/b"

    assert convert(repo)["completed_steps"]["claude_sources"] == 6
    assert not list(repo.rglob("*.studio-link"))
    for path in (first, second, last):
        assert path.is_symlink() and path.read_text() == f"commands/{path.name}"


def test_ambiguous_and_abandoned_markers(repo):
    old = put(repo, "commands/build")
    marker = old.with_name(".build.studio-link")
    marker.symlink_to("other")
    with pytest.raises(ValueError, match="ambiguous") as error:
        convert(repo)
    assert str(marker.relative_to(repo)) in str(error.value)
    assert marker.readlink() == Path("other")
    assert old.read_bytes() == b"commands/build" and not old.is_symlink()
    assert "claude_sources" not in setup.load_setup_state(repo)["completed_steps"]

    marker.unlink()
    marker.symlink_to("../../claude-sources/commands/build")
    assert convert(repo)["completed_steps"]["claude_sources"] == 6
    assert not marker.is_symlink()
    assert old.is_symlink() and old.read_bytes() == b"commands/build"


def test_ambiguous_pair_with_both_paths_intact_is_left_for_user(repo):
    old = put(repo, "commands/build")
    marker = old.with_name(".build.studio-link")
    dest = repo / "claude-sources/commands/build"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"user copy")
    marker.symlink_to(os.path.relpath(dest, marker.parent))
    with pytest.raises(ValueError, match="ambiguous") as error:
        convert(repo)
    for path in old, dest, marker:
        assert str(path) in str(error.value)
    assert dest.read_bytes() == b"user copy"
    assert old.read_bytes() == b"commands/build"
    assert marker.is_symlink()
    assert "claude_sources" not in setup.load_setup_state(repo)["completed_steps"]


@pytest.mark.parametrize("reserved", [".claude", ".git"])
def test_destination_cannot_redirect_into_claude_or_git(repo, reserved):
    old = put(repo, "commands/build")
    parent = repo / "claude-sources/commands"
    parent.parent.mkdir()
    parent.symlink_to(repo / reserved)
    with pytest.raises(ValueError, match=reserved):
        convert(repo)
    assert old.is_file() and not old.is_symlink()
    assert not (repo / reserved / "build").exists()


def test_move_failure_removes_prepared_link(repo, monkeypatch):
    old = put(repo, "commands/build")

    def deny_move(path, destination):
        raise PermissionError(str(path))

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", deny_move)
        with pytest.raises(ValueError, match="commands/build"):
            convert(repo)
    assert not old.is_symlink() and old.read_bytes() == b"commands/build"
    assert not list(repo.rglob("*.studio-link"))
    assert convert(repo)["completed_steps"]["claude_sources"] == 6


@pytest.mark.parametrize("category", ["commands", "skills"])
def test_linked_source_directory_is_excluded(repo, category):
    (repo / ".claude").mkdir()
    external = repo.parent / "external"
    (external / "sample").mkdir(parents=True)
    original = external / "sample/file"
    original.write_text("unchanged")
    link = repo / ".claude" / category
    link.symlink_to(external)
    convert(repo)
    assert link.readlink() == external
    assert not original.is_symlink() and original.read_text() == "unchanged"
    assert not (repo / "claude-sources").exists()


def test_non_root_cannot_convert(repo):
    nested = repo / "nested"
    old = put(nested, "commands/own")
    with pytest.raises(ValueError, match="repository root"):
        convert(nested)
    assert not old.is_symlink()


def test_defaults_decline_and_wizard_requests_consent(repo):
    old = put(repo, "commands/build")
    state = setup.apply_defaults(repo)
    assert state["choices"]["claude_sources"] == "declined"
    assert state["completed_steps"]["claude_sources"] == state["setup_version"] == 6
    assert not old.is_symlink()
    wizard = (Path(setup.__file__).parent / "commands/studio-setup.md").read_text()
    step = wizard.split("--list-claude-sources", 1)[1]
    before_apply = step.split('"convert": true', 1)[0].lower()
    assert "candidates" in before_apply and "excluded" in before_apply and "?" in before_apply
    assert '"convert": false' in step


def test_a_yes_on_windows_keeps_an_earlier_decline(repo, monkeypatch):
    put(repo, "commands/build")
    setup.apply_defaults(repo)
    class WindowsOs:
        name = "nt"

        def __getattr__(self, attribute):
            return getattr(os, attribute)

    monkeypatch.setattr(setup, "os", WindowsOs())
    with pytest.raises(ValueError, match="unavailable on Windows"):
        setup._answer_claude_sources(repo, setup.load_setup_state(repo), {"convert": True})
    state = setup.load_setup_state(repo)
    assert state["choices"]["claude_sources"] == "declined"
    assert "claude_sources" in state["completed_steps"]
