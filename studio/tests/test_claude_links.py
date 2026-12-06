import os
from pathlib import Path

import pytest

import install

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def expected_links():
    links = {}
    for name in install.SLASH_COMMANDS:
        links[Path(".claude/commands") / name] = (f"../../studio/commands/{name}", Path("studio/commands") / name)
    for name in install.WORKFLOW_FILES:
        links[Path(".claude/workflows") / name] = (f"../../studio/workflows/{name}", Path("studio/workflows") / name)
    links[Path(".claude/workflows/tests")] = ("../../studio/workflows/tests", Path("studio/workflows/tests"))
    return links


def link_problems(root):
    problems = []
    for link, (link_text, target) in expected_links().items():
        path = root / link
        if not path.is_symlink():
            problems.append(f"{link} is not a link")
            continue
        if os.readlink(path) != link_text:
            problems.append(f"{link} points at {os.readlink(path)}, not {link_text}")
            continue
        if path.resolve() != (root / target).resolve():
            problems.append(f"{link} does not resolve to {target}")
    return problems


def test_every_shipped_command_and_workflow_is_a_link_to_its_studio_source():
    assert link_problems(REPO_ROOT) == []


def test_every_studio_source_is_regular_content():
    for _, target in expected_links().values():
        path = REPO_ROOT / target
        assert path.exists() and not path.is_symlink(), target


def test_no_regular_file_is_left_under_the_claude_source_folders():
    for folder in (REPO_ROOT / ".claude/commands", REPO_ROOT / ".claude/workflows"):
        regular = [entry.name for entry in folder.iterdir() if not entry.is_symlink()]
        assert regular == [], folder


@pytest.fixture
def mirrored_repo(tmp_path):
    for link, (link_text, target) in expected_links().items():
        source = tmp_path / target
        if target.name == "tests":
            source.mkdir(parents=True, exist_ok=True)
        else:
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_text(target.name)
        (tmp_path / link).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / link).symlink_to(link_text)
    return tmp_path


def test_a_faithful_copy_of_the_layout_passes(mirrored_repo):
    assert link_problems(mirrored_repo) == []


def test_two_swapped_command_links_are_caught(mirrored_repo):
    first, second = install.SLASH_COMMANDS[0], install.SLASH_COMMANDS[1]
    first_link = mirrored_repo / ".claude/commands" / first
    second_link = mirrored_repo / ".claude/commands" / second
    first_link.unlink()
    second_link.unlink()
    first_link.symlink_to(f"../../studio/commands/{second}")
    second_link.symlink_to(f"../../studio/commands/{first}")
    problems = link_problems(mirrored_repo)
    assert len(problems) == 2


def test_an_install_copies_regular_files_equal_to_the_studio_sources(tmp_path):
    import json

    target = tmp_path / "consumer"
    target.mkdir()
    install.install_studio(target, REPO_ROOT / "studio", install_hook=False, install_finish_check=False)
    manifest = json.loads((target / ".studio" / "MANIFEST.json").read_text())
    for name in install.SLASH_COMMANDS:
        installed = target / ".claude/commands" / name
        assert installed.is_file() and not installed.is_symlink(), name
        assert installed.read_bytes() == (REPO_ROOT / "studio/commands" / name).read_bytes(), name
        assert f".claude/commands/{name}" in manifest
    for name in install.WORKFLOW_FILES:
        installed = target / ".claude/workflows" / name
        assert installed.is_file() and not installed.is_symlink(), name
        assert installed.read_bytes() == (REPO_ROOT / "studio/workflows" / name).read_bytes(), name
        assert f".claude/workflows/{name}" in manifest
