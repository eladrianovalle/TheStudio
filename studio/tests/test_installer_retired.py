import ast
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

import claude_paths
import forge
import pin
import run_phase
import setup
from pinned_engine_support import REPO, clean_env, copy_engine, git, init_repository
from test_launcher import Machine, _commit_all, _gate_toml, _pinned

STUDIO = REPO / "studio"
TAG = "v1.0.0"
DOCS = [
    "README.md",
    "CLAUDE.md",
    "AGENTS.md",
    "studio/docs/CLAUDE_CODE_USAGE.md",
    "studio/docs/ARCHITECTURE.md",
    "studio/docs/API.md",
    "studio/docs/STUDIO_BRIDGE_TEMPLATE.md",
]
REMOVED_FILES = [
    "studio/install.py",
    "studio/generate_forge.py",
    "studio/workflows/implementation-loop.js",
    "studio/workflows/finding-verifier.js",
    "studio/commands/studio-update.md",
    "studio/plugin/claude/commands/studio-update.md",
]
REMOVED_SUBCOMMANDS = ["update", "check-install", "install-guard"]
COMMAND_NAMES = sorted(path.stem for path in (STUDIO / "commands").glob("*.md"))
BARE_COMMAND = re.compile(
    r"(?<![\w:/.-])/(" + "|".join(re.escape(name) for name in COMMAND_NAMES) + r")(?![\w/-]|\.\w)"
)
HEADING = re.compile(r"^(#+) (.*)$")


def outside_migration_sections(text: str) -> list[tuple[int, str]]:
    kept = []
    migration_level = None
    for number, line in enumerate(text.splitlines(), 1):
        heading = HEADING.match(line)
        if heading:
            level = len(heading.group(1))
            if migration_level is not None and level <= migration_level:
                migration_level = None
            if migration_level is None and "migrat" in heading.group(2).lower():
                migration_level = level
        if migration_level is None:
            kept.append((number, line))
    return kept


def legacy_mentions(text: str) -> list[str]:
    problems = []
    for number, line in outside_migration_sections(text):
        if ".studio/source" in line:
            problems.append(f"line {number} names .studio/source")
        if "/studio-update" in line:
            problems.append(f"line {number} names /studio-update")
        for bare in BARE_COMMAND.findall(line):
            problems.append(f"line {number} names the bare command /{bare}")
    return problems


def tracked_files(pattern: str) -> list[Path]:
    listed = subprocess.run(
        ["git", "-C", str(REPO), "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", pattern],
        check=True, capture_output=True, text=True,
    ).stdout.split("\0")
    return [REPO / name for name in listed if name and (REPO / name).is_file()]


def imported_modules(path: Path) -> set[str]:
    imported = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            imported.add((node.module or "").split(".")[0])
    return imported


def test_no_tracked_python_file_imports_install():
    importers = [str(path.relative_to(REPO)) for path in tracked_files("*.py") if "install" in imported_modules(path)]

    assert importers == []


def test_a_planted_import_of_install_is_seen(tmp_path):
    for statement in ("import install\n", "from install import update_studio\n", "import os, install.helpers\n"):
        planted = tmp_path / "planted.py"
        planted.write_text(statement, encoding="utf-8")
        assert "install" in imported_modules(planted), statement
    planted.write_text("import installer\nfrom .install import x\n", encoding="utf-8")
    assert "install" not in imported_modules(planted)


@pytest.mark.parametrize("relative_path", REMOVED_FILES)
def test_the_installer_and_its_leftovers_are_gone(relative_path):
    assert not (REPO / relative_path).exists()


def test_owned_claude_paths_live_in_their_own_module_used_by_forge_and_setup():
    assert forge.studio_owned_claude_paths is claude_paths.studio_owned_claude_paths
    assert setup.studio_owned_claude_paths is claude_paths.studio_owned_claude_paths
    assert "claude_paths" in imported_modules(STUDIO / "forge.py")
    assert "claude_paths" in imported_modules(STUDIO / "setup.py")


def test_the_owned_command_names_follow_the_command_directory(tmp_path, monkeypatch):
    commands = tmp_path / "commands"
    commands.mkdir()
    (commands / "forge.md").write_text("body\n", encoding="utf-8")
    (commands / "brand-new.md").write_text("body\n", encoding="utf-8")
    (commands / "notes.txt").write_text("not a command\n", encoding="utf-8")
    monkeypatch.setattr(claude_paths, "ENGINE_COMMANDS", commands)
    project = tmp_path / "project"
    project.mkdir()

    assert claude_paths.command_names() == ["brand-new.md", "forge.md"]
    assert claude_paths.studio_owned_claude_paths(project) == {
        ".claude/commands/brand-new.md", ".claude/commands/forge.md",
        ".claude/commands/studio-implement.md", ".claude/commands/studio-update.md",
        ".claude/workflows/implementation-loop.js", ".claude/workflows/finding-verifier.js",
    }


def test_a_surviving_manifest_names_the_owned_paths_and_retired_commands_left_on_disk(tmp_path):
    project = tmp_path / "project"
    (project / ".studio").mkdir(parents=True)
    (project / ".claude" / "commands").mkdir(parents=True)
    (project / ".claude" / "commands" / "studio-update.md").write_text("old\n", encoding="utf-8")
    manifest = {".claude/commands/forge.md": "hash", "run_phase.py": "hash"}
    (project / ".studio" / "MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")

    assert claude_paths.studio_owned_claude_paths(project) == {
        ".claude/commands/forge.md", ".claude/commands/studio-update.md"}

    (project / ".studio" / "MANIFEST.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="Expected a manifest object"):
        claude_paths.studio_owned_claude_paths(project)


def _subcommands() -> dict:
    return run_phase.build_parser()._subparsers._group_actions[0].choices


def test_help_lists_no_installer_subcommand_and_init_takes_no_target():
    helped = subprocess.run([sys.executable, str(STUDIO / "run_phase.py"), "--help"], capture_output=True, text=True,
                            env=clean_env())
    assert helped.returncode == 0, helped.stderr
    listed = set(re.findall(r"^    ([a-z][a-z-]+)", helped.stdout, re.MULTILINE))
    assert {"init", "forge", "setup", "migrate", "check-updates"} <= listed
    for name in REMOVED_SUBCOMMANDS:
        assert name not in listed, name
        assert name not in _subcommands(), name
        assert name not in run_phase.SUBCOMMANDS, name

    init_options = [option for action in _subcommands()["init"]._actions for option in action.option_strings]
    assert sorted(init_options) == ["--help", "--to", "-h"]
    refused = subprocess.run([sys.executable, str(STUDIO / "run_phase.py"), "init", "--target", "."],
                             capture_output=True, text=True, env=clean_env())
    assert refused.returncode == 2
    assert "unrecognized arguments: --target" in refused.stderr


def _engine(checkout: Path, *arguments: str) -> subprocess.CompletedProcess:
    environment = clean_env()
    for name in ("CODEX_THREAD_ID", "CODEX_SESSION_ID", "CLAUDECODE"):
        environment.pop(name, None)
    return subprocess.run([sys.executable, str(checkout / "studio" / "run_phase.py"), *arguments], cwd=checkout,
                          env=environment, capture_output=True, text=True)


def _source_checkout_on_a_feature_branch(root: Path) -> Path:
    root.mkdir()
    copy_engine(root)
    (root / "specs").mkdir()
    (root / "specs" / "demo.md").write_text(SPEC, encoding="utf-8")
    init_repository(root)
    _commit_all(root, "source")
    git(root, "checkout", "-q", "-b", "feature")
    return root.resolve()


def test_forge_plan_and_setup_run_in_the_source_checkout_with_its_roots_unchanged(tmp_path, monkeypatch):
    checkout = _source_checkout_on_a_feature_branch(tmp_path / "checkout")

    planned = _engine(checkout, "forge", "--spec", "demo", "--unit", "demo_unit", "--plan")
    assert planned.returncode == 0, planned.stderr
    plan = json.loads(planned.stdout)
    assert plan["unit_id"] == "demo_unit"
    assert Path(plan["spec"]) == checkout / "specs" / "demo.md"
    assert plan["gate"]["test_command"] == "cd studio && python -m pytest tests/ -q"

    status = _engine(checkout, "setup", "--target", ".", "--status")
    assert status.returncode == 0, status.stderr
    assert status.stdout.strip()

    located = _engine(checkout, "where")
    assert located.returncode == 0, located.stderr
    report = json.loads(located.stdout)
    assert report["source"] == "source-checkout"
    assert Path(report["output_root"]) == checkout / "studio" / "output"

    monkeypatch.chdir(REPO)
    monkeypatch.delenv("STUDIO_ROOT", raising=False)
    monkeypatch.delenv("STUDIO_ARTIFACT_ROOT", raising=False)
    monkeypatch.setattr(run_phase, "_artifact_root_override", None)
    assert run_phase.get_artifact_root() == STUDIO
    assert run_phase.get_output_root() == STUDIO / "output"
    assert run_phase.get_specs_dir() == REPO / "specs"


@pytest.fixture(scope="module")
def machine(tmp_path_factory):
    root = tmp_path_factory.mktemp("retired-release").resolve()
    source = root / "studio-source"
    source.mkdir()
    copy_engine(source)
    init_repository(source)
    _commit_all(source, "release")
    git(source, "tag", "-a", TAG, "-m", "release")
    remote = root / "remote.git"
    git(root, "clone", "-q", "--bare", str(source), str(remote))
    return Machine(root / "cache", remote)


SPEC = ("---\nstatus: approved\n---\n## Build Plan\n"
        "### 1. `demo_unit` — Show a demo\n- [ ] Prints **demo**.\n")


def test_forge_plan_and_setup_run_in_a_pinned_fixture_with_its_roots_unchanged(machine, tmp_path):
    project = _pinned(tmp_path / "game", TAG + "\n")
    (project / ".studio" / "implementation_loop.toml").write_text(_gate_toml("echo gate"), encoding="utf-8")
    (project / ".studio" / "specs").mkdir()
    (project / ".studio" / "specs" / "demo.md").write_text(SPEC, encoding="utf-8")
    poisoned = project / ".studio" / "source"
    (poisoned / "role_packs").mkdir(parents=True)
    (poisoned / "studio.manifest.json").write_text((STUDIO / "studio.manifest.json").read_text(encoding="utf-8"),
                                                   encoding="utf-8")
    (poisoned / "role_packs" / "studio_core.json").write_text(
        json.dumps({"name": "studio_core", "roles": ["marketing"]}), encoding="utf-8")
    _commit_all(project, "gate and spec")
    engine = machine.entry(TAG) / "studio"

    located = machine.run(project / "src" / "deep", "where")
    assert located.returncode == 0, located.stderr
    report = json.loads(located.stdout)
    assert (report["source"], report["tag"]) == ("pin", TAG)
    assert Path(report["engine_dir"]) == engine
    assert Path(report["project_root"]) == project
    assert Path(report["output_root"]) == project / ".studio" / "output"

    planned = machine.run(project, "forge", "--spec", "demo", "--plan", CLAUDECODE="1")
    assert planned.returncode == 0, planned.stderr
    plan = json.loads(planned.stdout)
    assert plan["work_dir"] == str(project)
    assert Path(plan["spec"]) == project / ".studio" / "specs" / "demo.md"
    assert plan["gate"]["test_command"] == "echo gate"
    assert set(plan["studio_owned"]) == {
        *(f".claude/commands/{name}.md" for name in COMMAND_NAMES),
        ".claude/commands/studio-implement.md", ".claude/commands/studio-update.md",
        ".claude/workflows/implementation-loop.js", ".claude/workflows/finding-verifier.js",
    }

    configured = machine.run(project, "setup", "--target", ".", "--defaults")
    assert configured.returncode == 0, configured.stderr
    saved = json.loads((project / ".studio" / "SETUP.json").read_text(encoding="utf-8"))["choices"]
    shipped_pack = json.loads((engine / "role_packs" / "studio_core.json").read_text(encoding="utf-8"))
    assert saved["role_pack"] == "studio_core"
    assert saved["resolved_roles"] == shipped_pack["roles"] != ["marketing"]


def test_setup_reads_shipped_inputs_from_the_running_engine_with_no_pin_either(tmp_path):
    project = tmp_path / "game"
    poisoned = project / ".studio" / "source"
    (poisoned / "role_packs").mkdir(parents=True)
    (poisoned / "studio.manifest.json").write_text((STUDIO / "studio.manifest.json").read_text(encoding="utf-8"),
                                                   encoding="utf-8")
    (poisoned / "role_packs" / "studio_core.json").write_text(
        json.dumps({"name": "studio_core", "roles": ["marketing"]}), encoding="utf-8")

    state = setup.apply_defaults(project)

    shipped_pack = json.loads((STUDIO / "role_packs" / "studio_core.json").read_text(encoding="utf-8"))
    assert state["choices"]["resolved_roles"] == shipped_pack["roles"] != ["marketing"]


@pytest.mark.parametrize("name", ["_installed_repo_root", "_snapshot_repo", "_find_studio_dir"])
def test_the_legacy_resolvers_are_removed(name):
    holders = [str(path.relative_to(REPO)) for path in tracked_files("studio/*.py")
               if "tests" not in path.parts and name in path.read_text(encoding="utf-8")]

    assert holders == []


def test_a_source_checkout_inside_a_pinned_repository_stays_its_own_project(tmp_path, monkeypatch):
    import impl_loop

    pinned = tmp_path / "pinned"
    (pinned / ".studio").mkdir(parents=True)
    (pinned / ".studio" / "VERSION").write_text("v1.0.0\n", encoding="utf-8")
    checkout = pinned / "checkout"
    engine = checkout / "studio"
    engine.mkdir(parents=True)
    beside_the_engine = checkout / "specs"
    beside_the_engine.mkdir()
    monkeypatch.delenv("STUDIO_PROJECT_ROOT", raising=False)
    monkeypatch.delenv("STUDIO_ARTIFACT_ROOT", raising=False)
    monkeypatch.chdir(beside_the_engine)

    assert impl_loop.project_root(engine) == checkout
    assert impl_loop.project_artifact_root(engine) == engine


def test_the_project_root_no_longer_treats_a_source_directory_as_an_install(tmp_path, monkeypatch):
    import impl_loop

    repository = tmp_path / "game"
    legacy_copy = repository / ".studio" / "source"
    legacy_copy.mkdir(parents=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.delenv("STUDIO_PROJECT_ROOT", raising=False)
    monkeypatch.chdir(elsewhere)

    assert impl_loop.project_root(legacy_copy) is None


@pytest.mark.parametrize("relative_path", DOCS)
def test_no_doc_names_the_legacy_install_outside_its_migration_section(relative_path):
    problems = legacy_mentions((REPO / relative_path).read_text(encoding="utf-8"))

    assert problems == [], (
        f"{relative_path}: " + "; ".join(problems) + ". Fix: write the command as /motora:<name>, and move "
        "anything about the old installer under a heading that says Migrating. See specs/pinned-engine.md"
    )



KEEPS_THE_OLD_NAMES = {
    "studio/migrate.py": "it must recognize the AGENTS.md line old installs wrote, word for word",
    "studio/editor_results.py": "it matches phrases in measurement records written before the plugin",
}


def engine_text_files() -> list[Path]:
    patterns = [":(glob)studio/*.py", ":(glob)studio/*.mjs", ":(glob)studio/board/*.mjs",
                ":(glob)studio/config/*.toml", ":(glob)studio/commands/*.md",
                ":(glob)studio/plugin/claude/commands/*.md"]
    found = [path for pattern in patterns for path in tracked_files(pattern)]
    return sorted(path for path in found if path.relative_to(REPO).as_posix() not in KEEPS_THE_OLD_NAMES)


def test_no_engine_message_or_command_body_names_a_bare_command():
    problems = [
        f"{path.relative_to(REPO).as_posix()}:{number} names /{bare}"
        for path in engine_text_files()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        for bare in BARE_COMMAND.findall(line)
    ]

    assert engine_text_files()
    assert problems == [], (
        "; ".join(problems) + ". Fix: write the command as /motora:<name>; with the plugin a bare name does not "
        "resolve. See specs/pinned-engine.md"
    )


def test_the_files_that_keep_the_old_names_still_exist_and_still_use_them():
    for relative_path in KEEPS_THE_OLD_NAMES:
        assert BARE_COMMAND.search((REPO / relative_path).read_text(encoding="utf-8")), relative_path

PLANTED_DOC = """# Guide

Run `/motora:forge --spec demo` or `motora forge`.
The path studio/commands/forge.md and the URL https://example.test/forge are fine.

## Migrating a legacy install

The old copy lives in `.studio/source`; `/studio-update` and `/forge` are gone.

### Details

Still about `.studio/source`.

## After

{planted}
"""


@pytest.mark.parametrize(("planted", "problem"), [
    ("Read `.studio/source/run_phase.py`.", "line 16 names .studio/source"),
    ("Run `/studio-update` first.", "line 16 names /studio-update"),
    ("Then run `/forge --spec demo`.", "line 16 names the bare command /forge"),
    ("Use /run-studio-phase.", "line 16 names the bare command /run-studio-phase"),
    ("(/spec)", "line 16 names the bare command /spec"),
])
def test_a_planted_legacy_mention_outside_the_migration_section_is_reported(planted, problem):
    assert legacy_mentions(PLANTED_DOC.format(planted=planted)) == [problem]


def test_a_doc_whose_legacy_mentions_sit_in_its_migration_section_passes():
    assert legacy_mentions(PLANTED_DOC.format(planted="Nothing old here.")) == []


def test_the_bridge_template_states_the_studio_convention():
    bridge = (STUDIO / "docs" / "STUDIO_BRIDGE_TEMPLATE.md").read_text(encoding="utf-8")

    assert pin.STUDIO_CONVENTION in bridge


def test_the_tree_has_no_command_or_workflow_link_under_claude():
    for folder in (".claude/commands", ".claude/workflows"):
        assert not (REPO / folder).exists(), folder
        assert not (REPO / folder).is_symlink(), folder
    linked = [str(path.relative_to(REPO)) for path in (REPO / ".claude").rglob("*")
              if path.is_symlink() and STUDIO in path.resolve().parents]
    assert linked == []
