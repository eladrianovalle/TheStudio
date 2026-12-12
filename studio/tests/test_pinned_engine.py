import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import pin
from pinned_engine_support import REPO, clean_env, copy_engine, set_writable, tree_digests, write_marker


OVERRIDE_COMMAND = "echo worktree-override-sentinel"
MAIN_COMMAND = "echo main-checkout-gate"
NODE = shutil.which("node")


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


PINNED_TAG = "v2026.12.10"


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    checkout = tmp_path_factory.mktemp("engine-checkout").resolve()
    studio = copy_engine(checkout)
    write_marker(checkout, PINNED_TAG)
    set_writable(checkout, False)
    before = tree_digests(checkout)
    yield studio
    after = tree_digests(checkout)
    set_writable(checkout, True)
    assert after == before


def _gate_toml(command: str) -> str:
    return f'[gate]\ntest_command = "{command}"\nstatic_checks = []\nrequire_mutation_check = false\n'


@pytest.fixture
def pinned(tmp_path):
    main = (tmp_path / "game").resolve()
    (main / ".studio").mkdir(parents=True)
    (main / "src" / "deep").mkdir(parents=True)
    (main / "src" / "deep" / "keep.txt").write_text("keep\n", encoding="utf-8")
    (main / ".studio" / "VERSION").write_text(PINNED_TAG + "\n", encoding="utf-8")
    (main / ".studio" / "implementation_loop.toml").write_text(_gate_toml(MAIN_COMMAND), encoding="utf-8")
    (main / ".gitignore").write_text(".studio/output/\n", encoding="utf-8")
    _git(main, "init", "-q", "-b", "main")
    _git(main, "config", "user.name", "Fixture")
    _git(main, "config", "user.email", "fixture@example.test")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "pin")
    worktree = (tmp_path / "game-feature").resolve()
    _git(main, "worktree", "add", "-q", "-b", "feature", str(worktree))
    (worktree / ".studio" / "implementation_loop.toml").write_text(_gate_toml(OVERRIDE_COMMAND), encoding="utf-8")
    _git(worktree, "commit", "-qam", "worktree override")
    return main, worktree


def _resolution(engine: Path, cwd: Path, **env: str) -> dict:
    probe = (
        "import json, sys\n"
        f"sys.path.insert(0, {str(engine)!r})\n"
        "import impl_loop, run_phase\n"
        "print(json.dumps({\n"
        "    'artifact_root': str(run_phase.get_artifact_root()),\n"
        "    'output_root': str(run_phase.get_output_root()),\n"
        "    'specs_dir': str(run_phase.get_specs_dir()),\n"
        "    'forge_artifact_root': str(impl_loop.project_artifact_root(impl_loop.STUDIO_ROOT)),\n"
        "    'forge_test_command': impl_loop.load_loop_config().test_command,\n"
        "}))\n"
    )
    result = subprocess.run([sys.executable, "-c", probe], cwd=cwd, env=clean_env(**env),
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _prepare(engine: Path, cwd: Path, **env: str) -> Path:
    result = subprocess.run(
        [sys.executable, str(engine / "run_phase.py"), "prepare", "--phase", "tech", "--text", "pinned probe",
         "--skip-cleanup", "--json"],
        cwd=cwd, env=clean_env(**env), capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return Path(json.loads(result.stdout.splitlines()[-1])["run_dir"]).resolve()


def _changed_files(root: Path, before: dict[str, str]) -> set[str]:
    after = _snapshot(root)
    return {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}


USAGE_TALLY = ".studio/usage.log"


def _snapshot(root: Path) -> dict[str, str]:
    return {name: digest for name, digest in tree_digests(root).items() if Path(name).parts[0] != ".git"}


@pytest.mark.parametrize("where", ["root", "subdirectory", "linked worktree"])
def test_engine_outside_the_project_writes_only_into_the_selected_worktree(engine, pinned, where):
    main, worktree = pinned
    cwd, owner = {"root": (main, main), "subdirectory": (main / "src" / "deep", main),
                  "linked worktree": (worktree, worktree)}[where]
    other = worktree if owner == main else main
    owner_before, other_before = _snapshot(owner), _snapshot(other)

    resolved = _resolution(engine, cwd)
    run_dir = _prepare(engine, cwd)

    assert resolved["artifact_root"] == str(owner)
    assert resolved["forge_artifact_root"] == str(owner)
    assert resolved["output_root"] == str(owner / ".studio" / "output")
    assert resolved["specs_dir"] == str(owner / ".studio" / "specs")
    expected_gate = OVERRIDE_COMMAND if owner == worktree else MAIN_COMMAND
    assert resolved["forge_test_command"] == expected_gate
    assert run_dir.is_relative_to(owner / ".studio" / "output")
    changed = _changed_files(owner, owner_before)
    assert changed
    outside_output = {name for name in changed if not name.startswith(".studio/output/")}
    assert outside_output <= {"docs/studio-bridge.md", USAGE_TALLY}
    assert _changed_files(other, other_before) <= ({USAGE_TALLY} if other == main else set())
    assert not (other / ".studio" / "output").exists()


def test_studio_project_root_wins_over_the_current_directory(engine, pinned):
    main, worktree = pinned
    main_before = _snapshot(main)

    resolved = _resolution(engine, main / "src" / "deep", STUDIO_PROJECT_ROOT=str(worktree))
    run_dir = _prepare(engine, main / "src" / "deep", STUDIO_PROJECT_ROOT=str(worktree))

    assert resolved["artifact_root"] == str(worktree)
    assert resolved["forge_artifact_root"] == str(worktree)
    assert resolved["forge_test_command"] == OVERRIDE_COMMAND
    assert run_dir.is_relative_to(worktree / ".studio" / "output")
    assert _changed_files(main, main_before) <= {USAGE_TALLY}
    assert not (main / ".studio" / "output").exists()


@pytest.mark.parametrize("start", ["repository root", "studio directory"])
def test_source_checkout_keeps_studio_output_and_top_level_specs(start):
    cwd = REPO if start == "repository root" else REPO / "studio"
    resolved = _resolution(REPO / "studio", cwd)

    assert resolved["artifact_root"] == str(REPO / "studio")
    assert resolved["forge_artifact_root"] == str(REPO / "studio")
    assert resolved["output_root"] == str(REPO / "studio" / "output")
    assert resolved["specs_dir"] == str(REPO / "specs")


def test_forge_plan_from_the_engine_reads_the_linked_worktrees_override(engine, pinned):
    main, worktree = pinned
    result = subprocess.run(
        [sys.executable, str(engine / "run_phase.py"), "forge", "Write hello", "--plan",
         "--work-dir", str(worktree), "--writer-runtime", "claude"],
        cwd=main, env=clean_env(), capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    plan = json.loads(result.stdout)
    config = worktree / ".studio" / "implementation_loop.toml"
    base = _git(worktree, "rev-parse", "HEAD")

    assert plan["gate"]["test_command"] == OVERRIDE_COMMAND
    assert plan["test_command"] == (
        f'"{sys.executable}" "{engine / "gate_routes.py"}" --config "{config}" --base {base}'
    )
    assert plan["work_dir"] == str(worktree)


def _stub_runtime(folder: Path, name: str, record: Path) -> None:
    script = folder / name
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"with open({str(record)!r}, 'a', encoding='utf-8') as handle:\n"
        "    handle.write(json.dumps({'args': sys.argv[1:], 'stdin': sys.stdin.read()}) + '\\n')\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    script.chmod(0o755)


@pytest.mark.skipif(NODE is None, reason="the /forge host requires Node")
def test_writer_launch_from_the_engine_is_sandboxed_and_names_absolute_engine_paths(engine, pinned, tmp_path):
    main, worktree = pinned
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    record = tmp_path / "claude-calls.jsonl"
    _stub_runtime(stubs, "claude", record)
    _stub_runtime(stubs, "codex", tmp_path / "codex-calls.jsonl")
    env = clean_env(PATH=str(stubs) + os.pathsep + os.environ.get("PATH", ""))

    subprocess.run(
        [sys.executable, str(engine / "run_phase.py"), "forge", "Write hello",
         "--work-dir", str(worktree), "--writer-runtime", "claude"],
        cwd=main, env=env, capture_output=True, text=True, timeout=300,
    )

    calls = [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]
    assert len(calls) >= 1
    writer = calls[0]
    args = writer["args"]
    settings = json.loads(args[args.index("--settings") + 1])
    assert settings["sandbox"]["enabled"] is True
    assert settings["sandbox"]["failIfUnavailable"] is True
    assert settings["sandbox"]["network"] == {"allowLocalBinding": True}
    turns = [json.loads(line) for line in writer["stdin"].splitlines() if line.strip()]
    prompt = next(turn["message"]["content"] for turn in turns if turn.get("type") == "user")
    assert "You are the WRITER" in prompt
    assert (
        f'"{sys.executable}" "{engine / "code_comments.py"}" --repo "{worktree}" --base HEAD --working-tree'
        in prompt
    )
    assert f'To run Studio itself, run "{sys.executable}" "{engine / "run_phase.py"}"' in prompt
    attempts = list((worktree / ".studio" / "output" / "impl_loop").glob("*/attempt-*.json"))
    assert attempts
    assert not (main / ".studio" / "output").exists()


def test_init_replaces_the_agents_line_an_earlier_release_wrote_instead_of_adding_a_second(tmp_path):
    project = (tmp_path / "game").resolve()
    project.mkdir()
    _git(project, "init", "-q", "-b", "main")
    agents = project / "AGENTS.md"
    agents.write_text("# Agents\n\n" + pin.PREVIOUS_AGENTS_LINES[0] + "\n\nOur own notes.\n", encoding="utf-8")

    report, exit_code = pin.init(REPO / "studio", project, PINNED_TAG)

    assert (report["status"], exit_code) == ("pinned", 0)
    assert agents.read_text(encoding="utf-8") == "# Agents\n\n" + pin.AGENTS_LINE + "\n\nOur own notes.\n"


@pytest.mark.parametrize("agents_md", ["link to CLAUDE.md", "link outside the repository", "directory"])
def test_init_leaves_an_agents_md_that_is_not_a_regular_file_alone_and_says_so(tmp_path, capsys, agents_md):
    project = (tmp_path / "game").resolve()
    project.mkdir()
    _git(project, "init", "-q", "-b", "main")
    claude_md = project / "CLAUDE.md"
    claude_md.write_text("# Rules\n", encoding="utf-8")
    shared = tmp_path / "shared-agents.md"
    shared.write_text("# Shared\n", encoding="utf-8")
    agents = project / "AGENTS.md"
    if agents_md == "directory":
        agents.mkdir()
    else:
        agents.symlink_to("CLAUDE.md" if agents_md == "link to CLAUDE.md" else shared)

    report, exit_code = pin.init(REPO / "studio", project, PINNED_TAG)

    assert (report["status"], exit_code) == ("pinned", 0)
    assert claude_md.read_text(encoding="utf-8") == "# Rules\n"
    assert shared.read_text(encoding="utf-8") == "# Shared\n"
    assert agents.is_symlink() or agents.is_dir()
    assert (project / ".studio" / "VERSION").read_text(encoding="utf-8") == PINNED_TAG + "\n"
    assert capsys.readouterr().err == (
        "motora init: agents_md_skipped: AGENTS.md is a link or not a regular file, so init left it alone; "
        f"add this line to the file Codex reads: {pin.AGENTS_LINE}\n"
    )


@pytest.mark.parametrize("version, problem, fix", [
    (None, "has no pin", "merge the commit that pinned Studio into its branch"),
    ('{"installed_at": "2026-11-30T00:00:00Z"}\n', "still has the legacy install",
     "merge the commit that pinned Studio into its branch, or run `motora migrate` there"),
    ("v1\nv2\n", "has a .studio/VERSION that is not one release tag", "make it one line naming one tag"),
])
def test_forge_names_why_a_target_without_a_tag_pin_is_refused_and_what_fixes_it(engine, pinned, version, problem,
                                                                                    fix):
    main, worktree = pinned
    nested = main / "worktrees" / "old"
    _git(main, "worktree", "add", "-q", "-b", "old", str(nested))
    if version is None:
        (nested / ".studio" / "VERSION").unlink()
    else:
        (nested / ".studio" / "VERSION").write_text(version, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(engine / "run_phase.py"), "forge", "Write hello", "--plan",
         "--work-dir", str(nested), "--writer-runtime", "claude"],
        cwd=nested, env=clean_env(), capture_output=True, text=True,
    )

    assert result.returncode == 2
    assert result.stdout == ""
    assert result.stderr == f"motora: pin_mismatch: running {PINNED_TAG}, target {nested} {problem}; {fix}\n"


@pytest.fixture(scope="module")
def source_checkouts(tmp_path_factory):
    main = tmp_path_factory.mktemp("source-checkout").resolve() / "studio-main"
    main.mkdir()
    copy_engine(main)
    _git(main, "init", "-q", "-b", "main")
    _git(main, "config", "user.name", "Fixture")
    _git(main, "config", "user.email", "fixture@example.test")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "source checkout")
    worktree = main.parent / "studio-branch"
    _git(main, "worktree", "add", "-q", "-b", "branch", str(worktree))
    (worktree / "studio" / ".studio" / "implementation_loop.toml").write_text(_gate_toml(OVERRIDE_COMMAND),
                                                                             encoding="utf-8")
    _git(worktree, "commit", "-qam", "branch override")
    return main, worktree


def test_a_linked_source_worktree_named_as_the_project_keeps_its_studio_layout(source_checkouts):
    main, worktree = source_checkouts

    resolved = _resolution(main / "studio", main, STUDIO_PROJECT_ROOT=str(worktree))

    assert resolved["artifact_root"] == str(worktree / "studio")
    assert resolved["forge_artifact_root"] == str(worktree / "studio")
    assert resolved["output_root"] == str(worktree / "studio" / "output")
    assert resolved["specs_dir"] == str(worktree / "specs")
    assert resolved["forge_test_command"] == OVERRIDE_COMMAND


@pytest.mark.skipif(NODE is None, reason="the /forge host requires Node")
def test_the_writer_of_a_linked_source_worktree_runs_that_worktrees_own_engine(source_checkouts, tmp_path):
    main, worktree = source_checkouts
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    record = tmp_path / "claude-calls.jsonl"
    _stub_runtime(stubs, "claude", record)
    _stub_runtime(stubs, "codex", tmp_path / "codex-calls.jsonl")
    env = clean_env(PATH=str(stubs) + os.pathsep + os.environ.get("PATH", ""))

    subprocess.run(
        [sys.executable, str(main / "studio" / "run_phase.py"), "forge", "Write hello",
         "--work-dir", str(worktree), "--writer-runtime", "claude"],
        cwd=main, env=env, capture_output=True, text=True, timeout=300,
    )

    writer = json.loads(record.read_text(encoding="utf-8").splitlines()[0])
    turns = [json.loads(line) for line in writer["stdin"].splitlines() if line.strip()]
    prompt = next(turn["message"]["content"] for turn in turns if turn.get("type") == "user")
    assert f'To run Studio itself, run "{sys.executable}" "{worktree / "studio" / "run_phase.py"}"' in prompt
