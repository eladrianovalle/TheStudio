import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

import pin
import run_phase
import served_prompts
import setup
from pinned_engine_support import LIVE_PROOFS, REPO, copy_engine, git, init_repository, tree_digests
from test_launcher import Machine, SYSTEM_PATH, _commit_all, _fresh_repository, _gate_toml, _pinned, launcher

STUDIO = REPO / "studio"
COMMANDS = STUDIO / "commands"
PLUGIN = STUDIO / "plugin" / "claude"
PLUGIN_COMMANDS = PLUGIN / "commands"
SPEC = REPO / "specs" / "pinned-engine.md"
ONE = "v1.0.0"
TWO = "v2.0.0"
PROMPT_PERMISSION = "Bash(${CLAUDE_PLUGIN_ROOT}/bin/motora prompt:*)"
ENGINE_DIR_CALL = '"$(motora where --engine-dir)/'
SERVED = sorted(path.stem for path in COMMANDS.glob("*.md"))
SUBCOMMANDS = set(run_phase.build_parser()._subparsers._group_actions[0].choices)
ENGINE_NODE_HELPERS = sorted(path.relative_to(STUDIO).as_posix() for path in STUDIO.rglob("*.mjs")
                             if "tests" not in path.parts)
LAUNCHER_CALL = re.compile(r"(?<![\w./-])motora ([a-z][a-z-]*)")
OLD_LAUNCHER_CALL = re.compile(r"(?<![\w./-])studio ([a-z][a-z-]*)")
OLD_LAUNCHER_FLAG = re.compile(r"(?:^|[`(;&|\"'])\s*studio (--?[a-z][a-z-]*)", re.MULTILINE)
ENTRY_POINT_CALL = re.compile(r"(\S*run_phase\.py)[\"'`]?\s+(--[a-z][a-z-]*|[a-z][a-z-]*)")
NODE_HELPER = re.compile(r"""node\s+("[^"\n]+\.mjs"|\S+\.mjs)""")
PYTHON_ON_AN_ENGINE_FILE = re.compile(r"\bpython3?\b[^\n`]*\$\(motora where --engine-dir\)")
FENCED_COMMANDS = re.compile(r"```bash\n\s*(motora [^\n]*)\n\s*```")
COMMAND_FILE_PLACEHOLDER = re.compile(
    r"\$ARGUMENTS|\$\{?CLAUDE_SESSION_ID\b\}?|\$\{CLAUDE_(?:PLUGIN_ROOT|PLUGIN_DATA|SKILL_DIR)\}")
COMMAND_IN_A_PATH = re.compile(r"[\w>}.-]/(motora:[a-z-]+)")
COMMAND_FILE = re.compile(r"(?<![\w/.-])(" + "|".join(re.escape(name) for name in SERVED) + r")\.md\b")


def _body_of(text: str) -> str:
    assert text.startswith("---\n")
    return text.split("\n---\n", 1)[1]


def _frontmatter_of(text: str) -> list[str]:
    assert text.startswith("---\n")
    return text.split("\n---\n", 1)[0].split("\n")[1:]


def _command_form() -> str:
    if not LIVE_PROOFS.exists():
        return "bang-line"
    recorded = json.loads(LIVE_PROOFS.read_text(encoding="utf-8")).get("u2")
    return recorded["command_form"] if recorded else "bang-line"


def _engine(*arguments: str, cwd: Path = REPO) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(STUDIO / "run_phase.py"), *arguments], cwd=cwd,
                          capture_output=True, text=True)


@pytest.fixture(scope="module")
def release(tmp_path_factory):
    root = tmp_path_factory.mktemp("served-release").resolve()
    source = root / "studio-source"
    source.mkdir()
    copy_engine(source)
    init_repository(source)
    forge = source / "studio" / "commands" / "forge.md"
    shipped = forge.read_text(encoding="utf-8")
    forge.write_text(shipped + "\nThis is the body of release one.\n", encoding="utf-8")
    _commit_all(source, "release one")
    git(source, "tag", "-a", ONE, "-m", "release one")
    forge.write_text(shipped, encoding="utf-8")
    _commit_all(source, "release two")
    git(source, "tag", TWO)
    git(source, "tag", launcher.RECOMMENDED_TAG)
    remote = root / "remote.git"
    git(root, "clone", "-q", "--bare", str(source), str(remote))
    return SimpleNamespace(source=source, remote=remote)


@pytest.fixture
def machine(release, tmp_path):
    return Machine((tmp_path / "cache").resolve(), release.remote)


def _tagged_body(release, tag: str, name: str) -> str:
    return _body_of(git_show(release.source, f"{tag}:studio/commands/{name}.md"))


def git_show(repository: Path, revision: str) -> str:
    return subprocess.run(["git", "-C", str(repository), "show", revision], check=True, capture_output=True,
                          text=True).stdout


@pytest.mark.parametrize("name", SERVED)
def test_prompt_prints_the_engine_body_without_frontmatter_or_an_arguments_placeholder(name):
    engine_text = (COMMANDS / f"{name}.md").read_text(encoding="utf-8")

    result = _engine("prompt", name)

    assert result.returncode == 0, result.stderr
    assert result.stdout == _body_of(engine_text)
    assert result.stdout.strip()
    assert "$ARGUMENTS" not in result.stdout
    for line in _frontmatter_of(engine_text):
        assert line not in result.stdout.splitlines()


@pytest.mark.parametrize("name", ["studio-update", "no-such-command", "../commands/forge"])
def test_prompt_exits_3_and_lists_the_served_names_for_a_name_it_does_not_serve(name):
    result = _engine("prompt", name)

    assert result.returncode == 3
    assert result.stdout == ""
    listed = result.stderr.strip().rsplit("It serves: ", 1)[1].split(", ")
    assert listed == SERVED


@pytest.mark.parametrize("arguments", [
    [], ["forge", "spec"], ["--loud", "forge"], ["forge", "--loud"], ["--to"],
    ["forge", "--to="], ["forge", "--to", "--loud"], ["--to=v1.0.0", "--to", "v2.0.0", "forge"],
])
def test_prompt_exits_64_on_bad_usage(arguments):
    result = _engine("prompt", *arguments)

    assert result.returncode == 64
    assert result.stdout == ""
    assert result.stderr.startswith("usage: motora prompt <name>")


@pytest.mark.parametrize("arguments", [["forge", "--to", "v9.9.9"], ["--to=v9.9.9", "forge"]])
def test_prompt_accepts_the_tag_option_the_launcher_reads(arguments):
    result = _engine("prompt", *arguments)

    assert result.returncode == 0, result.stderr
    assert result.stdout == _body_of((COMMANDS / "forge.md").read_text(encoding="utf-8"))


def _prompt_call(plugin_file: Path, name: str) -> str:
    lines = plugin_file.read_text(encoding="utf-8").split("\n---\n", 1)[1].splitlines()
    if _command_form() == "bang-line":
        call = re.fullmatch(r"!`(.+)`", lines[0])
        assert call, lines[0]
        return call.group(1)
    call = re.fullmatch(r"Run `(motora prompt \S+)` and follow what it prints\.", lines[0])
    assert call, lines[0]
    assert call.group(1) == f"motora prompt {name}"
    return call.group(1)


def test_each_plugin_files_prompt_call_prints_the_body_of_the_tag_its_repository_pins(release, machine, tmp_path):
    first = _pinned(tmp_path / "game-one", ONE)
    second = _pinned(tmp_path / "game-two", TWO)
    environment = machine.environment(CLAUDE_PLUGIN_ROOT=str(PLUGIN), STUDIO_PYTHON=sys.executable)
    environment["PATH"] = os.pathsep.join((str(PLUGIN / "bin"), environment["PATH"]))
    assert "release one" in _tagged_body(release, ONE, "forge")
    assert "release one" not in _tagged_body(release, TWO, "forge")

    for name in SERVED:
        call = _prompt_call(PLUGIN_COMMANDS / f"{name}.md", name)
        for project, tag in ((first, ONE), (second, TWO)):
            result = subprocess.run(["sh", "-c", call], cwd=project, env=environment, capture_output=True, text=True)
            assert result.returncode == 0, result.stderr
            assert result.stdout == _tagged_body(release, tag, name), (name, tag)


def test_the_served_set_is_every_command_body_and_has_no_update_command():
    assert "studio-update" not in SERVED
    assert served_prompts.served_names(STUDIO) == SERVED
    assert "finding-verifier" in SERVED


def test_the_plugin_has_exactly_one_command_file_per_served_body():
    assert sorted(path.name for path in PLUGIN_COMMANDS.iterdir()) == [f"{name}.md" for name in SERVED]


@pytest.mark.parametrize("name", SERVED)
def test_each_plugin_file_equals_the_template_for_the_recorded_form(name):
    engine_text = (COMMANDS / f"{name}.md").read_text(encoding="utf-8")
    frontmatter = _frontmatter_of(engine_text)
    assert not any(line.startswith("allowed-tools:") for line in frontmatter), (
        f"{name}.md allows tools; extend this template so the prompt call joins that allowed-tools line")
    prompt_call = {
        "bang-line": f'!`"${{CLAUDE_PLUGIN_ROOT}}/bin/motora" prompt {name}`',
        "fallback": f"Run `motora prompt {name}` and follow what it prints.",
    }[_command_form()]
    expected = "\n".join(["---", *frontmatter, f"allowed-tools: {PROMPT_PERMISSION}", "---", prompt_call, "",
                          "User arguments: $ARGUMENTS", ""])

    shipped = (PLUGIN_COMMANDS / f"{name}.md").read_text(encoding="utf-8")

    assert shipped == expected
    plugin_frontmatter = _frontmatter_of(shipped)
    assert [line for line in plugin_frontmatter if not line.startswith("allowed-tools:")] == frontmatter


def test_correct_keeps_model_invocation_disabled_in_the_plugin():
    assert "disable-model-invocation: true" in _frontmatter_of((COMMANDS / "correct.md").read_text(encoding="utf-8"))
    assert "disable-model-invocation: true" in _frontmatter_of(
        (PLUGIN_COMMANDS / "correct.md").read_text(encoding="utf-8"))


def test_a_body_without_frontmatter_is_served_whole():
    assert served_prompts.split_frontmatter("No frontmatter\n---\nstill body\n") == (
        [], "No frontmatter\n---\nstill body\n")
    assert served_prompts.split_frontmatter("---\nnever closed\n") == ([], "---\nnever closed\n")


def test_the_plugin_manifest_and_the_marketplace_parse_and_point_at_the_plugin():
    plugin = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    marketplace = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))

    assert plugin["name"] == "motora"
    assert sorted(path.name for path in (PLUGIN / "bin").iterdir() if path.is_file()) == [plugin["name"]]
    assert isinstance(marketplace["name"], str) and marketplace["name"]
    assert isinstance(marketplace["owner"]["name"], str) and marketplace["owner"]["name"]
    assert [(entry["name"], entry["source"]) for entry in marketplace["plugins"]] == [
        ("motora", "./studio/plugin/claude")]
    assert (REPO / marketplace["plugins"][0]["source"] / ".claude-plugin" / "plugin.json").is_file()


def _convention_problems(text: str) -> list[str]:
    problems = []
    if ".studio/source" in text:
        problems.append("names .studio/source")
    for path, following in ENTRY_POINT_CALL.findall(text):
        if not (following.startswith("--") or following in SUBCOMMANDS):
            continue
        if not path.lstrip("\"'`(").startswith("/"):
            problems.append(f"relative call to {path} {following}")
    for subcommand in LAUNCHER_CALL.findall(text):
        if subcommand not in SUBCOMMANDS:
            problems.append(f"motora {subcommand} is not a subcommand")
    for subcommand in OLD_LAUNCHER_CALL.findall(text):
        if subcommand in SUBCOMMANDS:
            problems.append(f"studio {subcommand} calls the launcher by its old name")
    for flag in OLD_LAUNCHER_FLAG.findall(text):
        problems.append(f"studio {flag} calls the launcher by its old name")
    for command in COMMAND_IN_A_PATH.findall(text):
        problems.append(f"a path names the command {command}")
    if PYTHON_ON_AN_ENGINE_FILE.search(text):
        problems.append("python runs an engine file itself; call a motora subcommand, so the launcher picks the interpreter")
    for helper in NODE_HELPER.findall(text):
        ships_with_studio = any(helper.strip('"').endswith(name) for name in ENGINE_NODE_HELPERS)
        if ships_with_studio and not helper.startswith(ENGINE_DIR_CALL):
            problems.append(f"node helper {helper} is not reached through motora where --engine-dir")
    return problems


def _string_constants(module: Path) -> list[str]:
    tree = ast.parse(module.read_text(encoding="utf-8"))
    return [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)]


@pytest.mark.parametrize("sample, problem", [
    ("Run `python .studio/source/run_phase.py prepare`", "names .studio/source"),
    ("Run `python studio/run_phase.py finalize --phase tech`", "relative call to studio/run_phase.py finalize"),
    ('python "run_phase.py" --help', 'relative call to "run_phase.py --help'),
    ("Run `motora teleport --now`", "motora teleport is not a subcommand"),
    ("Run `studio forge --plan`", "studio forge calls the launcher by its old name"),
    ("CLI ground truth is `studio --help`", "studio --help calls the launcher by its old name"),
    ("`node forge_host.mjs status`", "node helper forge_host.mjs is not reached through motora where --engine-dir"),
    ('`python3 "$(motora where --engine-dir)/message_lint.py" draft.txt`',
     "python runs an engine file itself; call a motora subcommand, so the launcher picks the interpreter"),
    ("`git worktree add <mktemp -d>/motora:sprint-review`", "a path names the command motora:sprint-review"),
])
def test_the_convention_check_catches_each_legacy_form(sample, problem):
    assert problem in _convention_problems(sample)


def test_the_convention_check_accepts_the_forms_served_bodies_use():
    accepted = (
        "Run `motora prepare --phase tech`, then `node \"$(motora where --engine-dir)/forge_host.mjs\" status`.\n"
        "/usr/bin/python3 /cache/engines/key/v1/studio/run_phase.py finalize --phase tech\n"
        "what `run_phase.py` writes\n"
        "node tools/measure-assets.mjs\n"
    )
    assert _convention_problems(accepted) == []


@pytest.mark.parametrize("name", SERVED)
def test_each_served_body_follows_the_motora_convention(name):
    assert _convention_problems(_body_of((COMMANDS / f"{name}.md").read_text(encoding="utf-8"))) == []


@pytest.mark.parametrize("name", SERVED)
def test_no_served_body_sends_the_model_to_a_command_file_a_pinned_repository_lacks(name):
    body = _body_of((COMMANDS / f"{name}.md").read_text(encoding="utf-8"))

    assert COMMAND_FILE.findall(body) == [], (
        "a pinned repository has no command files; read a body with `motora prompt <name>` instead")


@pytest.mark.parametrize("name", SERVED)
def test_no_served_body_uses_a_placeholder_only_a_command_file_gets(name):
    body = _body_of((COMMANDS / f"{name}.md").read_text(encoding="utf-8"))

    assert COMMAND_FILE_PLACEHOLDER.findall(body) == [], (
        "Claude Code fills these in before it runs the command file's prompt line, so a served body gets them "
        "as text; read the session id from CLAUDE_CODE_SESSION_ID, which the Bash tool has")


def test_the_placeholder_check_sees_the_session_placeholder_and_not_the_bash_variable():
    assert COMMAND_FILE_PLACEHOLDER.findall(
        "--session ${CLAUDE_SESSION_ID} and $CLAUDE_SESSION_ID and ${CLAUDE_PLUGIN_ROOT}/bin") == [
        "${CLAUDE_SESSION_ID}", "$CLAUDE_SESSION_ID", "${CLAUDE_PLUGIN_ROOT}"]
    assert COMMAND_FILE_PLACEHOLDER.findall('--session "$CLAUDE_CODE_SESSION_ID"') == []


def test_the_command_file_check_sees_a_body_named_by_its_file_and_not_a_lookalike():
    assert COMMAND_FILE.findall("Use the Build Plan template in `spec.md`.") == ["spec"]
    assert COMMAND_FILE.findall("Write `build-spec.md`, read studio/commands/spec.md and `motora prompt spec`.") == []



def test_this_checkouts_agents_file_carries_the_line_the_engine_writes():
    assert pin.AGENTS_LINE in (REPO / "AGENTS.md").read_text(encoding="utf-8")

def test_the_live_board_code_and_its_guides_are_gone():
    assert [path for path in (STUDIO / "board").rglob("*") if path.is_file()] == []
    assert not (STUDIO / "docs" / "BOARD_BUILD.md").exists()
    assert not (STUDIO / "docs" / "DESIGN_BOARD.md").exists()


def test_no_served_command_names_the_board_tool_a_session_id_or_a_removed_guide():
    removed = re.compile(r"board/cli\.mjs|board tool|--session\b|session[ _]id|BOARD_BUILD|DESIGN_BOARD", re.IGNORECASE)
    served = [path for folder in (COMMANDS, PLUGIN_COMMANDS) for path in sorted(folder.glob("*.md"))]
    assert served

    named = {str(path.relative_to(STUDIO)): removed.findall(path.read_text(encoding="utf-8")) for path in served}

    assert {path: found for path, found in named.items() if found} == {}


def test_pack_docs_follow_the_motora_convention():
    docs = sorted((STUDIO / "packs").glob("*/*.md"))
    assert docs
    for doc in docs:
        assert _convention_problems(doc.read_text(encoding="utf-8")) == [], doc


@pytest.mark.parametrize("module", ["offload.py", "run_phase.py"])
def test_engine_strings_follow_the_motora_convention(module):
    problems = [problem for text in _string_constants(STUDIO / module) for problem in _convention_problems(text)]
    assert problems == []


@pytest.mark.parametrize("phase", ["tech", "studio"])
def test_instructions_generated_in_a_pinned_project_name_the_absolute_engine(machine, tmp_path, phase):
    project = _pinned(tmp_path / "game", TWO)
    assert not (project / ".studio" / "source").exists()

    prepared = machine.run(project, "prepare", "--phase", phase, "--text", "A cozy farming sim", "--skip-cleanup",
                           "--json")

    assert prepared.returncode == 0, prepared.stderr
    run_dir = Path(json.loads(prepared.stdout.splitlines()[-1])["run_dir"])
    assert run_dir.is_relative_to(project / ".studio" / "output")
    generated = "".join(path.read_text(encoding="utf-8") for path in sorted(run_dir.rglob("*")) if path.is_file())
    assert _convention_problems(generated + prepared.stdout + prepared.stderr) == []
    entry_point = machine.entry(TWO) / "studio" / "run_phase.py"
    assert shlex.join([sys.executable, str(entry_point)]) + " debate-role" in generated
    assert shlex.join([sys.executable, str(entry_point)]) + " finalize" in generated


def _spec_quote(start: str, end: str) -> str:
    spec = SPEC.read_text(encoding="utf-8")
    quoted = spec[spec.index(start):spec.index(end, spec.index(start)) + len(end)]
    lines = [line.strip().removeprefix(">").strip() for line in quoted.splitlines()]
    return " ".join(lines).replace("<remote>", launcher.DEFAULT_REMOTE)


def test_the_convention_text_is_the_specs_with_the_launchers_default_remote():
    convention = _spec_quote("> Studio's instructions write every Studio command", 'studio/launchers/<tag>"`.')
    assert pin.DEFAULT_REMOTE == launcher.DEFAULT_REMOTE
    assert pin.STUDIO_CONVENTION == convention


def test_the_agents_line_and_the_bridge_template_carry_the_convention():
    line_start = _spec_quote("Read `CLAUDE.md` first: its rules apply to Codex too.", "and follow what it prints.")
    bridge = (STUDIO / "docs" / "STUDIO_BRIDGE_TEMPLATE.md").read_text(encoding="utf-8")

    assert pin.AGENTS_LINE == line_start + " " + pin.STUDIO_CONVENTION
    assert "\n" not in pin.AGENTS_LINE
    assert f"- {pin.STUDIO_CONVENTION}\n" in bridge
    assert _convention_problems(bridge[bridge.index("## 2."):bridge.index("## 3.")]) == []


def test_the_bridge_templates_gitignore_keeps_the_pin_and_specs_tracked_and_the_output_ignored(tmp_path):
    bridge = (STUDIO / "docs" / "STUDIO_BRIDGE_TEMPLATE.md").read_text(encoding="utf-8")
    snippet = re.search(r"```gitignore\n(.*?)```", bridge, re.DOTALL).group(1)
    project = _fresh_repository(tmp_path / "game")
    (project / ".gitignore").write_text(textwrap.dedent(snippet), encoding="utf-8")

    ignored = git(project, "check-ignore", "--no-index", ".studio/VERSION", ".studio/specs/board-1.md",
                  ".studio/output/run.json")

    assert pin.pin_eligibility(project) is None
    assert ignored.split() == [".studio/output/run.json"]


def test_a_session_with_no_plugin_follows_the_convention_from_the_prompt_to_the_plan(release, machine, tmp_path):
    if shutil.which("python3", path=SYSTEM_PATH) is None:
        pytest.skip("no python3 in the system directories")
    project = _fresh_repository(tmp_path / "game")
    agents = project / "AGENTS.md"
    agents.write_text("# Local instructions\n", encoding="utf-8")
    initialized = machine.run(project, "init", "--to", TWO)
    assert initialized.returncode == 0, initialized.stderr
    guide = agents.read_text(encoding="utf-8")
    assert guide == "# Local instructions\n\n" + pin.AGENTS_LINE + "\n"
    (project / ".studio" / "implementation_loop.toml").write_text(_gate_toml("echo gate"), encoding="utf-8")
    _commit_all(project, "gate")
    git(project, "checkout", "-q", "-b", "feature")
    home = tmp_path / "home"
    environment = machine.environment(PATH=SYSTEM_PATH, HOME=str(home), STUDIO_PYTHON=sys.executable)
    environment.pop("CLAUDE_PLUGIN_ROOT", None)
    environment.pop("XDG_CACHE_HOME", None)
    run_as_written, clone = (command.replace("<tag>", TWO)
                             for command in re.findall(r"`((?:python3|git clone) [^`]+)`", guide))
    assert run_as_written.endswith(" <arguments>")
    launcher_folder = home / ".cache" / "studio" / "launchers" / TWO
    launcher_file = launcher_folder / "studio" / "plugin" / "claude" / "bin" / "motora"
    launcher_folder.mkdir(parents=True)

    def studio(arguments: str) -> subprocess.CompletedProcess:
        command = run_as_written.replace("<arguments>", arguments)
        return subprocess.run(["sh", "-c", command], cwd=project, env=environment, capture_output=True, text=True)

    assert shutil.which("motora", path=SYSTEM_PATH) is None
    assert not launcher_file.exists()
    shutil.rmtree(launcher_folder)
    cloned = subprocess.run(["sh", "-c", clone.replace(pin.DEFAULT_REMOTE, shlex.quote(str(release.remote)))],
                            cwd=project, env=environment, capture_output=True, text=True)
    assert cloned.returncode == 0, cloned.stderr
    assert launcher_file.is_file()

    printed = studio("prompt forge")

    assert printed.returncode == 0, printed.stderr
    assert printed.stdout == _tagged_body(release, TWO, "forge")
    previews = re.findall(r"`motora (forge [^`]*--plan)`", printed.stdout)
    assert previews == ["forge <the user's arguments> --plan"]
    preview = studio(previews[0].replace("<the user's arguments>", shlex.quote("Write hello")))

    assert preview.returncode == 0, preview.stderr
    plan = json.loads(preview.stdout)
    assert plan["work_dir"] == str(project)
    assert plan["title"] == "Write hello"
    assert plan["gate"]["test_command"] == "echo gate"
    assert plan["branch"] == "feature"


def _setup_discovery_commands() -> list[str]:
    body = _body_of((COMMANDS / "studio-setup.md").read_text(encoding="utf-8"))
    discovery = body[body.index("### Step 0"):body.index("### Step 2")]
    return FENCED_COMMANDS.findall(discovery)


def _run_written(machine: Machine, cwd: Path, written: str) -> subprocess.CompletedProcess:
    assert written.startswith("motora ")
    return machine.run(cwd, *shlex.split(written)[1:])


def _follow_setup_discovery(machine: Machine, cwd: Path, flag: str) -> list[tuple[str, subprocess.CompletedProcess]]:
    where, init, defaults, status = _setup_discovery_commands()
    ran = [(where, _run_written(machine, cwd, where))]
    if ran[-1][1].returncode == 70:
        if flag == "--status":
            return ran
        ran.append((init, _run_written(machine, cwd, init)))
        if ran[-1][1].returncode != 0:
            return ran
    elif ran[-1][1].returncode != 0:
        return ran
    setup = defaults if flag == "--defaults" else status
    ran.append((setup, _run_written(machine, cwd, setup)))
    return ran


def test_the_setup_body_writes_discovery_before_its_first_setup_call():
    body = _body_of((COMMANDS / "studio-setup.md").read_text(encoding="utf-8"))

    assert _setup_discovery_commands() == [
        "motora where", "motora init", "motora setup --defaults", "motora setup --status"]
    assert body.index("motora where") < body.index("motora setup")
    discovery = body[body.index("### Step 0"):body.index("If the user passed `--defaults`")]
    for rule in ("**Exit 0:** continue", "**Exit 70 and the user passed `--status`:**",
                 "Studio is not set up in this repository", "`/motora:studio-setup` sets it up", "Write nothing",
                 "**Exit 70 otherwise:**", "On exit 2, report the `refused_because`", "**Exit 71:**"):
        assert rule in discovery, rule


def test_setup_discovery_with_defaults_pins_a_fresh_repository_and_applies_setup(machine, tmp_path):
    project = _fresh_repository(tmp_path / "game")

    ran = _follow_setup_discovery(machine, project, "--defaults")

    assert [written for written, _result in ran] == ["motora where", "motora init", "motora setup --defaults"]
    assert [result.returncode for _written, result in ran] == [70, 0, 0], ran[-1][1].stderr
    assert (project / ".studio" / "VERSION").read_text(encoding="utf-8") == launcher.RECOMMENDED_TAG + "\n"
    assert "Applied default configuration" in ran[-1][1].stdout
    state = json.loads((project / ".studio" / "SETUP.json").read_text(encoding="utf-8"))
    assert state["choices"]["role_pack"] == "studio_core"
    assert not (project / ".studio" / "source").exists()
    status = machine.run(project, "setup", "--target", ".", "--status")
    assert "Studio setup status:" in status.stdout
    assert "Role pack: studio_core" in status.stdout


def test_setup_discovery_with_status_in_an_uninitialized_repository_writes_nothing(machine, tmp_path):
    project = _fresh_repository(tmp_path / "game")
    before = tree_digests(project)

    ran = _follow_setup_discovery(machine, project, "--status")

    assert [written for written, _result in ran] == ["motora where"]
    assert ran[0][1].returncode == 70
    assert ran[0][1].stdout == ""
    assert "no .studio/VERSION" in ran[0][1].stderr
    assert tree_digests(project) == before
    assert not machine.cache.exists()


def test_setup_discovery_in_a_fresh_clone_of_a_committed_pin_reports_status_without_init(machine, tmp_path):
    origin = _fresh_repository(tmp_path / "origin")
    _follow_setup_discovery(machine, origin, "--defaults")
    _commit_all(origin, "set up Studio")
    clone = (tmp_path / "clone").resolve()
    git(tmp_path, "clone", "-q", str(origin), str(clone))

    ran = _follow_setup_discovery(machine, clone, "--status")

    assert [written for written, _result in ran] == ["motora where", "motora setup --status"]
    assert [result.returncode for _written, result in ran] == [0, 0], ran[-1][1].stderr
    assert json.loads(ran[0][1].stdout)["tag"] == launcher.RECOMMENDED_TAG
    assert "Studio setup status:" in ran[-1][1].stdout
    assert "Role pack: studio_core" in ran[-1][1].stdout


def test_setup_discovery_from_a_subdirectory_pins_and_configures_the_repository_root(machine, tmp_path):
    project = _fresh_repository(tmp_path / "game")
    subdirectory = project / "src" / "deep"

    ran = _follow_setup_discovery(machine, subdirectory, "--defaults")

    assert [result.returncode for _written, result in ran] == [70, 0, 0], ran[-1][1].stderr
    assert (project / ".studio" / "VERSION").is_file()
    state = json.loads((project / ".studio" / "SETUP.json").read_text(encoding="utf-8"))
    assert state["choices"]["role_pack"] == "studio_core"
    assert not (subdirectory / ".studio").exists()
    assert "Role pack: studio_core" in _run_written(machine, subdirectory, "motora setup --status").stdout


def test_the_setup_body_reads_suggestions_and_roles_through_the_launcher_for_the_project_root(machine, tmp_path):
    body = _body_of((COMMANDS / "studio-setup.md").read_text(encoding="utf-8"))
    project = _pinned(tmp_path / "game", TWO)
    (project / "pyproject.toml").write_text("[project]\nname = 'game'\n", encoding="utf-8")
    subdirectory = project / "src" / "deep"
    expected = {
        "motora setup --suggest unstale": json.dumps(setup.suggest_unstale_from_stack(project), indent=2) + "\n",
        "motora setup --suggest smoke": json.dumps(setup.suggest_smoke_from_stack(project), indent=2) + "\n",
        "motora setup --list-roles": "".join(f"  {key}: {role['title']}\n"
                                             for key, role in setup.get_manifest_roles().items()),
    }

    for written, output in expected.items():
        assert f"```bash\n{written}\n```" in body, written
        result = _run_written(machine, subdirectory, written)
        assert result.returncode == 0, result.stderr
        assert result.stdout == output, written
    assert json.loads(expected["motora setup --suggest unstale"]) != {}
    assert json.loads(expected["motora setup --suggest smoke"]) != {}


def test_check_comments_reports_a_comment_the_change_adds(machine, tmp_path):
    body = _body_of((COMMANDS / "correct.md").read_text(encoding="utf-8"))
    project = _pinned(tmp_path / "game", TWO)
    base = git(project, "rev-parse", "HEAD")
    (project / "app.py").write_text("value = 1\n", encoding="utf-8")
    _commit_all(project, "clean change")
    clean = machine.run(project, "check-comments", "--base", base, "--tree", "HEAD")
    (project / "app.py").write_text("value = 2  # tuned by hand\n", encoding="utf-8")
    _commit_all(project, "commented change")

    commented = machine.run(project, "check-comments", "--base", base, "--tree", "HEAD")

    assert "`motora check-comments --base <the commit you started from> --tree HEAD`" in body
    assert clean.returncode == 0, clean.stderr
    assert commented.returncode == 1
    assert "app.py:1: agent-added code comment" in commented.stderr


def test_lint_message_runs_outside_any_studio_project_on_the_release_that_serves_the_body(machine, tmp_path):
    body = _body_of((COMMANDS / "message-draft.md").read_text(encoding="utf-8"))
    drafts = (tmp_path / "drafts").resolve()
    drafts.mkdir()
    draft = drafts / "2026-12-11-slack-alex.txt"
    draft.write_text("Point: the build is green.\nAsk: none\n---8<---\nThe nightly build is green again.\n",
                     encoding="utf-8")
    served = machine.run(drafts, "prompt", "message-draft")

    result = machine.run(drafts, "lint-message", str(draft), "--platform", "slack")

    assert '`motora lint-message "<file>" --platform <platform>`' in body
    assert served.returncode == 0, served.stderr
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("clean")
    assert sorted(path.name for path in machine.engines().iterdir()) == [launcher.RECOMMENDED_TAG]


@pytest.mark.parametrize("flag", ["--status", "--defaults"])
def test_setup_discovery_in_the_source_checkout_reaches_setup_without_init(release, machine, tmp_path, flag):
    checkout = (tmp_path / "studio-clone").resolve()
    git(tmp_path, "clone", "-q", str(release.source), str(checkout))

    ran = _follow_setup_discovery(machine, checkout, flag)

    assert [written for written, _result in ran] == ["motora where", f"motora setup {flag}"]
    assert [result.returncode for _written, result in ran] == [0, 0], ran[-1][1].stderr
    assert json.loads(ran[0][1].stdout)["source"] == "source-checkout"
    assert not (checkout / ".studio" / "VERSION").exists()
    assert not machine.cache.exists()


def _finding(confidence: str, name: str) -> dict:
    return {"confidence": confidence, "flaw": f"{name} flaw", "quote": f'`{name}.py:1` — "{name}"',
            "impact": f"{name} breaks"}


@pytest.fixture
def run_with_findings(tmp_path):
    run_dir = tmp_path / "run_tech_000000"
    run_dir.mkdir()
    findings = [_finding("high", "first"), _finding("medium", "second"), _finding("low", "third"),
                _finding("medium", "fourth"), _finding("medium", "fifth")]
    (run_dir / "findings.json").write_text(json.dumps(findings), encoding="utf-8")
    return run_dir


def test_findings_select_prints_only_the_medium_confidence_findings(run_with_findings):
    result = _engine("findings", "select", str(run_with_findings))

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [
        {"index": 1, "quote": '`second.py:1` — "second"'},
        {"index": 3, "quote": '`fourth.py:1` — "fourth"'},
        {"index": 4, "quote": '`fifth.py:1` — "fifth"'},
    ]


def test_findings_apply_writes_adjusted_confidences_back(run_with_findings):
    verdicts = run_with_findings / "verdicts.json"
    verdicts.write_text(json.dumps([{"index": 1, "verdict": "confirmed"}, {"index": 3, "verdict": "unconfirmed"},
                                    {"index": 4, "verdict": "uncertain"}]), encoding="utf-8")

    result = _engine("findings", "apply", str(run_with_findings), str(verdicts))

    assert result.returncode == 0, result.stderr
    assert result.stdout == '{"schema":1,"updated":3}\n'
    written = json.loads((run_with_findings / "findings.json").read_text(encoding="utf-8"))
    rows = written["findings"] if isinstance(written, dict) else written
    assert [(row.get("verdict"), row.get("verified_confidence")) for row in rows] == [
        (None, None), ("confirmed", "high"), (None, None), ("unconfirmed", "low"), ("uncertain", "medium")]
    assert [row["confidence"] for row in rows] == ["high", "medium", "low", "medium", "medium"]


@pytest.mark.parametrize("step", ["select", "apply"])
def test_findings_exits_2_without_a_findings_file(tmp_path, step):
    verdicts = tmp_path / "verdicts.json"
    verdicts.write_text("[]", encoding="utf-8")
    arguments = [str(tmp_path)] if step == "select" else [str(tmp_path), str(verdicts)]

    result = _engine("findings", step, *arguments)

    assert result.returncode == 2
    assert result.stdout == ""
    assert "no findings.json" in result.stderr
    assert sorted(path.name for path in tmp_path.iterdir()) == ["verdicts.json"]


@pytest.mark.parametrize("verdicts, refusal", [
    ([{"index": 1, "verdict": "confirmed"}, {"index": 0, "verdict": "confirmed"}],
     "index 0 is not a finding select offers"),
    ([{"index": 1, "verdict": "confirmed"}, {"index": 1, "verdict": "unconfirmed"}], "index 1 appears twice"),
])
def test_findings_apply_refuses_a_verdict_select_would_not_ask_for_and_counts_nothing(
        run_with_findings, verdicts, refusal):
    verdicts_file = run_with_findings / "verdicts.json"
    verdicts_file.write_text(json.dumps(verdicts), encoding="utf-8")
    before = (run_with_findings / "findings.json").read_bytes()

    result = _engine("findings", "apply", str(run_with_findings), str(verdicts_file))

    assert result.returncode != 0
    assert result.stdout == ""
    assert refusal in result.stderr
    assert (run_with_findings / "findings.json").read_bytes() == before


def test_the_finding_verifier_body_gives_each_fresh_subagent_only_its_quote_and_the_demote_rules():
    body = _body_of((COMMANDS / "finding-verifier.md").read_text(encoding="utf-8"))
    prompt = "\n".join(line.removeprefix(">").strip() for line in body.splitlines() if line.startswith(">"))

    assert "**one fresh subagent per finding**" in body
    assert "**only its quote and the demote rules below**" in body
    assert FENCED_COMMANDS.findall(body) == [
        "motora findings select <run_dir>", "motora findings apply <run_dir> <run_dir>/verdicts.json"]
    assert "QUOTE: <quote>" in prompt
    for verdict, effect in (("confirmed", "promoted to high confidence"), ("unconfirmed", "demoted to low confidence"),
                            ("uncertain", "keeps its confidence")):
        assert re.search(rf"- `{verdict}`: [^\n]*{effect}", prompt), verdict
    for withheld in ("flaw", "impact", "contrarian", "findings.json", "run_dir"):
        assert withheld not in prompt, withheld


def test_a_subagent_that_fails_leaves_its_finding_out_of_the_verdicts():
    body = _body_of((COMMANDS / "finding-verifier.md").read_text(encoding="utf-8"))
    flattened = " ".join(body.split())

    assert "counts as `uncertain`" not in flattened
    assert "If a subagent fails or returns no verdict, leave its finding out of `verdicts.json`." in flattened
    assert "one entry per finding whose subagent returned a verdict" in flattened


def test_a_finding_left_out_of_the_verdicts_keeps_finalize_reminding(run_with_findings, capsys):
    verdicts = run_with_findings / "verdicts.json"
    verdicts.write_text(json.dumps([{"index": 1, "verdict": "confirmed"}, {"index": 3, "verdict": "uncertain"}]),
                        encoding="utf-8")
    applied = _engine("findings", "apply", str(run_with_findings), str(verdicts))
    assert applied.returncode == 0, applied.stderr

    run_phase._report_unverified_findings(run_with_findings / "findings.json", run_with_findings)

    reminder = capsys.readouterr().out
    assert "1 medium-confidence finding(s) have had no second opinion" in reminder
    assert f"/motora:finding-verifier {run_with_findings}" in reminder
