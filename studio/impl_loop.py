#!/usr/bin/env python3
from __future__ import annotations

from config_loading import tomllib
import delivery_record
import gate_routes
import marker_scan
import pin
import red_on_base
import spec_drift
import spec_rules
from stats import parse_frontmatter
import argparse
import configparser
import hashlib
import json
import os
import re
import shlex
import string
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import List


STUDIO_ROOT = Path(__file__).resolve().parent

VALID_MANDATES = {"contrarian", "off"}

VALID_READ_SCOPES = {"touched", "touched+importers"}

LEGACY_STATIC_CHECK_COMMANDS = {
    "ruff": "ruff check {paths}",
    "eslint": "npx eslint {paths}",
    "mypy": "mypy {paths}",
}

WORK_DIR_MISSING = "missing"
WORK_DIR_NOT_A_WORKTREE = "not-a-worktree"
WORK_DIR_DIFFERENT_REPO = "different-repo"
WORK_DIR_UNQUOTABLE = "unquotable"

BRANCH_PROTECTED = "protected-branch"
BRANCH_WRONG = "wrong-branch"
BRANCH_DIRTY_TREE = "dirty-tree"

_PROTECTED_BRANCHES = ("main", "master")

_DIRTY_PATHS_SHOWN = 10

_ALLOWED = set(string.ascii_letters + string.digits + "/._- ~")

_KNOWN_BAD = {
    '"': "ends the quoted string early",
    "\\": "a trailing one escapes the closing quote",
    "`": "runs as a command substitution",
    "$": "expands as a variable",
}

_INVISIBLE = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}

_ALLOWED_SUMMARY = "letters, digits, and any of / . _ - ~ or a space"


class WorkDirError(ValueError):
    pass


class BranchError(ValueError):
    pass


class LoopConfigError(ValueError):
    pass


STACK_MARKERS: list[tuple[str, tuple[str, ...]]] = [
    ("unity", ("ProjectSettings/ProjectVersion.txt", "*.csproj")),
    ("rust", ("Cargo.toml",)),
    ("python", ("pyproject.toml", "setup.py", "requirements.txt", "conftest.py")),
    ("node", ("package.json",)),
]


@dataclass(frozen=True)
class StackProfile:
    stacks: tuple[str, ...] = ()
    test_command: str | None = None
    static_checks: tuple[str, ...] = ()
    require_mutation_check: bool = False
    mutation_command: str | None = None
    mutation_note: str = ""


PROFILES: dict[str, StackProfile] = {
    "unity": StackProfile(stacks=("unity",)),
    "rust": StackProfile(stacks=("rust",)),
}


def _first_marker(root: Path, patterns: tuple[str, ...]) -> str | None:
    for pattern in patterns:
        if "*" in pattern:
            matches = sorted(match.name for match in root.glob(pattern))
            if matches:
                return matches[0]
        elif (root / pattern).exists():
            return pattern
    return None


def _matched_markers(root: Path) -> list[tuple[str, str]]:
    matched = []
    for stack, patterns in STACK_MARKERS:
        marker = _first_marker(root, patterns)
        if marker is not None:
            matched.append((stack, marker))
    return matched


def detect_stacks(root: Path) -> list[str]:
    return [stack for stack, _ in _matched_markers(root)]


def _read_package_json(root: Path) -> dict:
    try:
        with open(root / "package.json", "rb") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _node_profile(root: Path) -> StackProfile:
    package = _read_package_json(root)
    scripts = package.get("scripts")
    dev_dependencies = package.get("devDependencies")
    if not isinstance(scripts, dict):
        scripts = {}
    if not isinstance(dev_dependencies, dict):
        dev_dependencies = {}

    has_test_script = bool(str(scripts.get("test", "")).strip())
    lint_script = str(scripts.get("lint", "")).strip()
    has_eslint_dependency = "eslint" in dev_dependencies

    if lint_script:
        static_checks: tuple[str, ...] = ("npm run lint",)
    elif has_eslint_dependency:
        static_checks = ("npx eslint {paths}",)
    else:
        static_checks = ()

    return StackProfile(
        stacks=("node",),
        test_command="npm test" if has_test_script else None,
        static_checks=static_checks,
    )


def _is_set(value: object) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple)):
        return any(_is_set(item) for item in value)
    return False


def _mutmut_paths_are_set(root: Path) -> bool:
    setup_cfg = root / "setup.cfg"
    if setup_cfg.is_file():
        parser = configparser.RawConfigParser()
        try:
            parser.read(setup_cfg, encoding="utf-8")
        except (configparser.Error, OSError, UnicodeDecodeError):
            pass
        else:
            if _is_set(parser.get("mutmut", "paths_to_mutate", fallback="")):
                return True

    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        try:
            with open(pyproject, "rb") as handle:
                data = tomllib.load(handle)
        except (OSError, ValueError):
            return False
        tool = data.get("tool")
        mutmut = tool.get("mutmut") if isinstance(tool, dict) else None
        if isinstance(mutmut, dict) and _is_set(mutmut.get("paths_to_mutate")):
            return True

    return False


def _python_profile(root: Path) -> StackProfile:
    if _mutmut_paths_are_set(root):
        return StackProfile(
            stacks=("python",),
            test_command="pytest -q",
            static_checks=("ruff check {paths}",),
            require_mutation_check=True,
            mutation_command="mutmut run",
        )
    return StackProfile(
        stacks=("python",),
        test_command="pytest -q",
        static_checks=("ruff check {paths}",),
        require_mutation_check=False,
        mutation_command="mutmut run",
        mutation_note=(
            "The mutation gate is off because nothing here sets mutmut's paths_to_mutate, so "
            "`mutmut run` would guess at a directory this repository may not have. To turn "
            "it on, set paths_to_mutate in a [mutmut] section of setup.cfg (or [tool.mutmut] "
            "in pyproject.toml), then set require_mutation_check to true. Scope it narrowly: "
            "mutmut runs the whole suite again for every mutant."
        ),
    )


def resolve_profile(root: Path) -> StackProfile:
    stacks = tuple(detect_stacks(root))
    if len(stacks) != 1:
        return StackProfile(stacks=stacks)
    if stacks[0] == "node":
        return _node_profile(root)
    if stacks[0] == "python":
        return _python_profile(root)
    return PROFILES[stacks[0]]


def _detected_line(profile: StackProfile, root: Path) -> str:
    markers = dict(_matched_markers(root))
    named = [f"{stack} ({markers[stack]})" for stack in profile.stacks]

    if not named:
        return "nothing — no marker file Studio recognises is present here."

    if len(named) > 1:
        both = (
            f"{named[0]} and {named[1]} both match"
            if len(named) == 2
            else ", ".join(named[:-1]) + f" and {named[-1]} all match"
        )
        return (
            f"{both}. Pick one by writing the command yourself; guessing here would gate "
            "one language's code with the other's test runner."
        )

    stack = profile.stacks[0]
    if stack == "unity":
        return (
            f"{named[0]}. Studio ships no test command for Unity — a batchmode run needs a "
            "wrapper that reads the result file, because Unity reports success even when "
            "it discovered no tests at all."
        )
    if stack == "node":
        return (
            f'{named[0]}. package.json declares no "test" script. `npm test` in this repo '
            'exits with "missing script: test", which would fail your unit for the wrong '
            "reason."
        )
    return f"{named[0]}. Studio ships no test command for {stack.capitalize()}."


FORGE_RULES_FILE = "studio/commands/forge.md"


def _with_fix(message: str, fix: str) -> str:
    return f"{message}\n  Fix: {fix}\n  See {FORGE_RULES_FILE} (`motora prompt forge` prints it)"


def _no_test_command_message(config_path: Path) -> str:
    if config_path.exists():
        found = "the file is there, but gate.test_command in it is blank or missing."
        fix = [
            f"Fill in the test_command line in {config_path}:",
            "",
            "    [gate]",
            '    test_command = "<the command that runs this repo\'s tests>"',
        ]
        fix_line = f"fill in gate.test_command in {config_path} with the command that runs this repo's tests."
    else:
        found = "there is no file at that path."
        fix = [
            f"Write {config_path}:",
            "",
            "    [gate]",
            '    test_command = "<the command that runs this repo\'s tests>"',
            "",
            "Or run /motora:studio-setup, which writes that file for you.",
        ]
        fix_line = f"write {config_path} with a [gate] test_command, or run /motora:studio-setup, which writes it."
    return _with_fix("\n".join([
        "gate.test_command is not set, and Studio has no default for this repository.",
        "",
        f"  Looked in:  {config_path}",
        f"  Found:      {found}",
        "",
        "/motora:forge runs a test gate; without a command it would ask the writer agent to invent",
        "one and then believe whatever it reported back. It will not do that.",
        "",
        *fix,
        "",
        "If this repository has no tests at all, that is the real answer and there is",
        "nothing to set: /motora:forge is for code you can prove still works. Use /motora:spec to",
        "settle the design and build it the ordinary way.",
    ]), fix_line)


def _no_mutation_command_message(config_path: Path) -> str:
    return "\n".join([
        "gate.require_mutation_check is on, but gate.mutation_command is empty.",
        "",
        f"  Looked in:  {config_path}",
        "",
        "The writer would be told to run the mutation check with no command to run.",
        "",
        f"Give it one in {config_path}, or turn the check off there:",
        "",
        "    [gate]",
        '    mutation_command = "<the command that mutation-tests this repo>"',
        "    # or, if this repo has no mutation tooling:",
        "    require_mutation_check = false",
    ])


def _bare_static_check_name_message(entry: str, config_path: Path) -> str:
    replacement = LEGACY_STATIC_CHECK_COMMANDS[entry.strip()]
    return _with_fix("\n".join([
        f'gate.static_checks holds "{entry}", which is a tool name and not a command to run.',
        "",
        f"  Looked in:  {config_path}",
        "",
        "static_checks now holds the commands /motora:forge actually runs, so a bare name would run",
        "nothing and still report a clean static check.",
        "",
        f"Replace that entry in {config_path}:",
        "",
        "    [gate]",
        f'    static_checks = ["{replacement}"]',
        "",
        "{paths} is replaced with the paths the unit is scoped to. A command without it runs as",
        'written, which is what you want for a wrapper like "make lint" or "npm run lint".',
    ]), f'replace "{entry}" with "{replacement}" in {config_path}.')


def _require_gate_commands(config: LoopConfig, config_path: Path) -> None:
    if not config.test_command.strip():
        raise LoopConfigError(_no_test_command_message(config_path))
    if config.require_mutation_check and not config.mutation_command.strip():
        raise LoopConfigError(_no_mutation_command_message(config_path))
    for entry in config.static_checks:
        if isinstance(entry, str) and entry.strip() in LEGACY_STATIC_CHECK_COMMANDS:
            raise LoopConfigError(_bare_static_check_name_message(entry, config_path))


@dataclass
class LoopConfig:
    test_command: str
    static_checks: List[str] = field(default_factory=list)
    require_mutation_check: bool = False
    mutation_command: str = ""
    observe_command: str = ""
    deliver_on_gate_fail: bool = True
    mandate: str = "contrarian"
    read_scope: str = "touched+importers"
    output_budget: int = 400
    claude_model: str = "opus"
    codex_model: str = "gpt-6.2-sol"
    refusals: str = "allow"

    def __post_init__(self):
        if self.refusals not in ("allow", "strict"):
            raise ValueError("loop.refusals must be one of ('allow', 'strict')")
        if self.mandate not in VALID_MANDATES:
            raise ValueError(
                f"editor.mandate must be one of {VALID_MANDATES}, got '{self.mandate}'"
            )
        if not isinstance(self.static_checks, list):
            raise ValueError("gate.static_checks must be a list")
        if not isinstance(self.output_budget, int) or isinstance(self.output_budget, bool):
            raise ValueError("editor.output_budget must be an integer")
        if self.read_scope not in VALID_READ_SCOPES:
            raise ValueError(
                f"editor.read_scope must be one of {VALID_READ_SCOPES}, got '{self.read_scope}'"
            )
        if not isinstance(self.test_command, str):
            raise ValueError("gate.test_command must be a string")
        if not isinstance(self.deliver_on_gate_fail, bool):
            raise ValueError("loop.deliver_on_gate_fail must be a boolean")
        if not isinstance(self.require_mutation_check, bool):
            raise ValueError("gate.require_mutation_check must be a boolean")
        if not isinstance(self.mutation_command, str):
            raise ValueError("gate.mutation_command must be a string")
        if not isinstance(self.observe_command, str):
            raise ValueError("gate.observe_command must be a string")
        for name in ("claude_model", "codex_model"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"editor.{name} must be a non-empty string")

    @property
    def editor_enabled(self) -> bool:
        return self.mandate != "off"


PROJECT_ROOT_ENV = "STUDIO_PROJECT_ROOT"


def project_root(studio_root: Path) -> Path | None:
    configured = os.environ.get(PROJECT_ROOT_ENV)
    if configured:
        return Path(configured).expanduser().resolve()
    studio_root = studio_root.resolve()
    cwd = Path.cwd().resolve()

    if cwd.is_relative_to(studio_root.parent):
        return studio_root.parent

    for directory in [cwd, *cwd.parents]:
        if (directory / pin.PIN_FILE).is_file():
            return directory

    if (cwd / ".studio").is_dir():
        return cwd

    return None


def is_source_package(directory: Path) -> bool:
    return directory.name == "studio" and pin.is_source_checkout(directory.parent)


def artifact_root_of(project: Path, studio_root: Path) -> Path:
    project = project.resolve()
    studio_root = studio_root.resolve()
    if project == studio_root.parent:
        return studio_root
    if pin.is_source_checkout(project):
        return project / "studio"
    return project


def project_artifact_root(studio_root: Path) -> Path:
    env = os.environ.get("STUDIO_ARTIFACT_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    project = project_root(studio_root)
    if project is None:
        return studio_root
    return artifact_root_of(project, studio_root)


def project_config_root(repo_root: Path) -> Path:
    package = repo_root / "studio"
    if (package / "impl_loop.py").is_file():
        return package
    return repo_root


def _resolve_config_path(path: Path | None, studio_root: Path) -> Path | None:
    if path is not None:
        return Path(path)
    local = project_artifact_root(studio_root) / ".studio" / "implementation_loop.toml"
    if local.exists():
        return local
    shipped = studio_root / "config" / "implementation_loop.toml"
    if shipped.exists():
        return shipped
    return None


def _gate_config_path(path: Path | None, repo_root: Path) -> Path:
    if path is not None:
        return Path(path)
    return repo_root / ".studio" / "implementation_loop.toml"


def load_loop_config(
    path: Path | None = None,
    studio_root: Path | None = None,
    test_command_fallback: str | None = None,
) -> LoopConfig:
    if path is not None and not Path(path).exists():
        raise FileNotFoundError(f"Loop config not found at explicit path: {path}")

    root = studio_root if studio_root is not None else STUDIO_ROOT
    repo_root = project_artifact_root(root)
    gate_file = _gate_config_path(path, repo_root)

    config_path = _resolve_config_path(path, root)
    if config_path is None:
        raise LoopConfigError(_no_test_command_message(gate_file))

    try:
        with open(config_path, "rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"Invalid TOML in {config_path}: {e}") from e

    loop = data.get("loop", {})
    gate = data.get("gate", {})
    editor = data.get("editor", {})
    for name, table in (("loop", loop), ("gate", gate), ("editor", editor)):
        if not isinstance(table, dict):
            raise ValueError(f"'{name}' must be a table/dict: {config_path}")

    defaults = LoopConfig(test_command="")
    test_command = gate.get("test_command", defaults.test_command)
    if test_command_fallback and isinstance(test_command, str) and not test_command.strip():
        test_command = test_command_fallback
    resolved = LoopConfig(
        refusals=loop.get("refusals", defaults.refusals),
        deliver_on_gate_fail=loop.get("deliver_on_gate_fail", defaults.deliver_on_gate_fail),
        test_command=test_command,
        static_checks=gate.get("static_checks", list(defaults.static_checks)),
        require_mutation_check=gate.get("require_mutation_check", defaults.require_mutation_check),
        mutation_command=gate.get("mutation_command", defaults.mutation_command),
        observe_command=gate.get("observe_command", defaults.observe_command),
        mandate=editor.get("mandate", defaults.mandate),
        read_scope=editor.get("read_scope", defaults.read_scope),
        output_budget=editor.get("output_budget", defaults.output_budget),
        claude_model=editor.get("claude_model", defaults.claude_model),
        codex_model=editor.get("codex_model", defaults.codex_model),
    )
    _require_gate_commands(resolved, gate_file)
    return resolved


def _git_common_dir(directory: Path) -> str | None:
    result = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=str(directory),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    return os.path.realpath(result.stdout.strip())


def _show(character: str) -> str:
    return _INVISIBLE.get(character, character)


def explain_unquotable_path(path_text: str) -> str | None:
    if all(character in _ALLOWED for character in path_text):
        return None

    shown_path = ""
    carets = ""
    for character in path_text:
        shown = _show(character)
        shown_path += shown
        carets += ("^" if character not in _ALLOWED else " ") * len(shown)

    lines = [
        f"work-dir {WORK_DIR_UNQUOTABLE}: this path holds characters the loop "
        "cannot safely quote:",
        "",
        f"    {shown_path}",
        f"    {carets.rstrip()}",
    ]

    reported: list[str] = []
    for character in path_text:
        if character in _KNOWN_BAD and character not in reported:
            reported.append(character)
            lines.append(f"    '{_show(character)}' {_KNOWN_BAD[character]}")

    lines += [
        "",
        'The loop renders this path into `git -C "<path>"` inside instruction text '
        "an agent then runs, so anything outside the accepted set could change what "
        f"that agent runs. Accepted: {_ALLOWED_SUMMARY}. Rename the directory.",
    ]
    return "\n".join(lines)


def validate_work_dir(work_dir: str | Path, main_repo: Path | None = None) -> Path:
    path = Path(work_dir).expanduser().resolve()
    unquotable = explain_unquotable_path(str(path))
    if unquotable is not None:
        raise WorkDirError(_with_fix(
            unquotable,
            "rename the directory so its path holds only the accepted characters, and pass the new path.",
        ))
    if not path.is_dir():
        raise WorkDirError(_with_fix(
            f"work-dir {WORK_DIR_MISSING}: no directory at {path}",
            "pass --work-dir the path of an existing worktree of this repository; "
            "`git worktree list` shows them.",
        ))

    work_dir_git = _git_common_dir(path)
    if work_dir_git is None:
        raise WorkDirError(_with_fix(
            f"work-dir {WORK_DIR_NOT_A_WORKTREE}: {path} is not inside a git worktree",
            "make one with `git worktree add <path> <branch>` and pass that path, or drop --work-dir.",
        ))

    main_repo_git = _git_common_dir(main_repo if main_repo is not None else STUDIO_ROOT)
    if work_dir_git != main_repo_git:
        raise WorkDirError(_with_fix(
            f"work-dir {WORK_DIR_DIFFERENT_REPO}: {path} belongs to the repository at "
            f"{work_dir_git}, not to this one ({main_repo_git})",
            "pass a worktree of this repository, or run /motora:forge from the repository that path belongs to.",
        ))
    return path


def _git_output(directory: Path, *arguments: str) -> str | None:
    result = subprocess.run(
        ["git", *arguments],
        cwd=str(directory),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    return result.stdout


def validate_branch(directory: str | Path, expected_branch: str) -> str:
    path = Path(directory)
    if expected_branch in _PROTECTED_BRANCHES:
        raise BranchError(_with_fix(
            f"branch {BRANCH_PROTECTED}: the loop commits as it goes and never commits "
            f"straight to {expected_branch}. Switch {path} to a feature branch, such as "
            "impl/<unit_id>, and run /motora:forge again.",
            "create a feature branch such as impl/<unit_id>, switch the tree to it, and run /motora:forge again.",
        ))

    current_branch = (_git_output(path, "branch", "--show-current") or "").strip()
    if current_branch != expected_branch:
        found = (
            f"is on {current_branch}"
            if current_branch
            else "is not on any branch (a detached HEAD, or not a git repository)"
        )
        raise BranchError(_with_fix(
            f"branch {BRANCH_WRONG}: the plan commits to {expected_branch}, but {path} "
            f"{found}. Something moved the checkout after the plan was made. Check it out "
            "again, or give the run a worktree of its own with --work-dir, and run /motora:forge "
            "again.",
            "check out the planned branch again, or give the run its own worktree with --work-dir.",
        ))

    status = _git_output(path, "status", "--porcelain")
    if status is None:
        raise BranchError(_with_fix(
            f"branch {BRANCH_DIRTY_TREE}: `git status` failed in {path}, so there is no "
            "telling whether anything is uncommitted. Run `git status` there, fix what it "
            "reports, then run /motora:forge again.",
            "run `git status` in that directory, fix what it reports, then run /motora:forge again.",
        ))

    uncommitted = status.splitlines()
    if uncommitted:
        lines = [
            f"branch {BRANCH_DIRTY_TREE}: {path} has {len(uncommitted)} uncommitted "
            "path(s):",
            "",
        ]
        lines += [f"    {entry}" for entry in uncommitted[:_DIRTY_PATHS_SHOWN]]
        if len(uncommitted) > _DIRTY_PATHS_SHOWN:
            lines.append(f"    ... and {len(uncommitted) - _DIRTY_PATHS_SHOWN} more")
        lines += [
            "",
            "The writer commits with `git add -A`, so these would land in the unit's "
            "commit, and the loop undoes a bad edit with `git reset --hard`, which would "
            "delete the uncommitted ones. Commit or stash them there, then run /motora:forge again.",
        ]
        raise BranchError(_with_fix("\n".join(lines), "commit or stash those paths, then run /motora:forge again."))

    return expected_branch


def runtime_knobs(config: LoopConfig) -> dict:
    return {
        "editor_enabled": config.editor_enabled,
        "refusals": config.refusals,
        "test_command": config.test_command,
        "static_checks": config.static_checks,
        "require_mutation_check": config.require_mutation_check,
        "mutation_command": config.mutation_command,
        "observe_command": config.observe_command,
        "read_scope": config.read_scope,
        "output_budget": config.output_budget,
        "editor_models": {"claude": config.claude_model, "codex": config.codex_model},
    }


def pack_check_command(path: Path | None = None) -> str | None:
    import packs

    config_path = _resolve_config_path(path, STUDIO_ROOT).resolve()
    try:
        departments = packs.load_declaration(config_path)
    except packs.PackConfigError as error:
        raise LoopConfigError(str(error)) from error
    if not departments:
        return None
    run_phase = STUDIO_ROOT / "run_phase.py"
    for quoted_path in (sys.executable, str(run_phase), str(config_path)):
        refusal = explain_unquotable_path(quoted_path)
        if refusal is not None:
            raise LoopConfigError(
                f"{config_path} declares a pack, but its check cannot be quoted into static_checks.\n{refusal}"
            )
    return f'"{sys.executable}" "{run_phase}" check-packs --config "{config_path}"'


def fact_check_command(static_checks: list[str], base_sha: str) -> str | None:
    registered = any(entry.split()[-1:] == [FACT_CHECK_SUBCOMMAND] for entry in static_checks)
    if not registered:
        return None
    run_phase = STUDIO_ROOT / "run_phase.py"
    for quoted_path in (sys.executable, str(run_phase)):
        refusal = explain_unquotable_path(quoted_path)
        if refusal is not None:
            raise LoopConfigError(
                f"static_checks registers {FACT_CHECK_SUBCOMMAND}, but its rerun at the final check cannot be "
                f"quoted.\n{refusal}"
            )
    return f'"{sys.executable}" "{run_phase}" {FACT_CHECK_SUBCOMMAND} --base {base_sha}'


def gate_command(config_path: Path, base_sha: str) -> str:
    runner = STUDIO_ROOT / "gate_routes.py"
    for quoted_path in (sys.executable, str(runner), str(config_path)):
        refusal = explain_unquotable_path(quoted_path)
        if refusal is not None:
            raise LoopConfigError(
                f"{config_path} gates this unit, but its runner cannot be quoted into the agents' test command.\n{refusal}"
            )
    return f'"{sys.executable}" "{runner}" --config "{config_path}" --base {base_sha}'


def _gate_suites(config_path: Path) -> tuple[dict, str | None]:
    with open(config_path, "rb") as handle:
        gate = tomllib.load(handle).get("gate", {})
    top_level = _git_output(config_path.parent, "rev-parse", "--show-toplevel")
    if top_level is None:
        gate_config = None
        repository_root = _tree_root(Path.cwd())
    else:
        repository_root = Path(top_level.strip()).resolve()
        gate_config = config_path.relative_to(repository_root).as_posix()
    if "suites" not in gate:
        return {}, gate_config
    try:
        suites = gate_routes.check_suites(gate["suites"], repository_root, config_path)
    except gate_routes.SuiteError as error:
        raise LoopConfigError(_with_fix(str(error), error.fix)) from error
    return suites, gate_config


def _gate_config_digest(tree: Path, gate_config: str | None) -> str | None:
    if gate_config is None:
        return None
    return gate_routes.file_digest(_tree_root(tree) / gate_config)


def load_knobs(path: Path | None = None, test_command_fallback: str | None = None) -> dict:
    knobs = runtime_knobs(load_loop_config(path, test_command_fallback=test_command_fallback))
    pack_check = pack_check_command(path)
    if pack_check is not None:
        knobs["static_checks"] = [*knobs["static_checks"], pack_check]
    knobs["suites"], knobs["gate_config"] = _gate_suites(_resolve_config_path(path, STUDIO_ROOT).resolve())
    return knobs


FACT_CHECK_SUBCOMMAND = "check-engine-facts"

LOOP_RECORD_NAME = "studio-forge.json"
LOOP_LOCK_NAME = "studio-forge.lock"

RECORD_UNCHECKED = "unchecked-loop"
RECORD_UNREADABLE = "unreadable-record"
RECORD_LAUNCHING = "launch-in-progress"

CHECK_WRONG_BRANCH = "wrong-branch"
CHECK_NO_WRITER_COMMIT = "no-writer-commit"
CHECK_TESTS_FAILED = "tests-failed"
CHECK_PACKS_FAILED = "packs-failed"
CHECK_FACTS_FAILED = "facts-failed"
CHECK_GATE_CONFIG_CHANGED = "gate-config-changed"
CHECK_TESTS_PASS_ON_BASE = "tests-pass-on-base"
CHECK_TESTS_NOT_REPLAYED = "tests-not-replayed"
CHECK_DECLARED_TESTS_RED = "declared-no-behavior-tests-red"
CHECK_LOAD_FAILURE_NOT_VOUCHED = "load-failure-not-vouched"
CHECK_TEST_MARKERS_ADDED = "test-markers-added"
CHECK_DELIVERY_NOT_PUBLISHED = "delivery-not-published"
CHECK_TESTED_TREE_DIFFERS = "tested-tree-differs"

FINAL_CHECK_LOCK_WAIT_SECONDS = 5
LOCK_POLL_SECONDS = 0.1

VOUCHED = "vouched"
VOUCH_TEXT_FIELDS = ("behavior", "wrong_result_rejected")
DISPOSITIONS_THAT_KEEP_A_VOUCH = ("committed", "unchanged")

_RECORD_TEXT_FIELDS = ("unit_id", "branch", "tree", "base_sha", "test_command", "started_at")
_RECORD_OPTIONAL_TEXT_FIELDS = ("pack_check", "checked_at")

_MISSING_UNIT_ID_MESSAGE = (
    "--branch needs a unit id: pass --unit <id>, or a --spec whose Build Plan has exactly one unit. "
    "If /motora:forge sent this, the session is running an older copy of the command: restart it."
)


class RecordError(ValueError):
    pass


class CheckError(ValueError):
    pass


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _git_dir(tree: Path) -> Path | None:
    output = _git_output(tree, "rev-parse", "--absolute-git-dir")
    if output is None:
        return None
    return Path(output.strip())


def _tree_root(tree: Path) -> Path:
    output = _git_output(tree, "rev-parse", "--show-toplevel")
    if output is None:
        return tree.resolve()
    return Path(output.strip())


def check_command(tree: Path) -> str:
    return shlex.join([sys.executable, str(STUDIO_ROOT / "impl_loop.py"), "--check", "--work-dir", str(tree)])


def replay_command(tree: Path) -> str:
    return shlex.join([sys.executable, str(STUDIO_ROOT / "impl_loop.py"), "--replay", "--work-dir", str(tree)])


def editor_handoff_path(root: Path, unit_id: str) -> Path:
    return root / ".studio" / "output" / "impl_loop" / unit_id / f"impl--{unit_id}--editor.json"


def _write_record(path: Path, record: dict) -> None:
    descriptor, temporary_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
    os.replace(temporary_name, path)


def _read_record(path: Path) -> dict:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"it is not readable JSON: {error}") from error
    if not isinstance(record, dict):
        raise ValueError("it does not hold a JSON object")
    for name in _RECORD_TEXT_FIELDS:
        if not isinstance(record.get(name), str):
            raise ValueError(f"its {name} is missing or is not text")
    for name in _RECORD_OPTIONAL_TEXT_FIELDS:
        if name not in record or not (record[name] is None or isinstance(record[name], str)):
            raise ValueError(f"its {name} is missing or is neither text nor null")
    if not isinstance(record.get("problems"), list):
        raise ValueError("its problems is missing or is not a list")
    suites = record.get("suites", {})
    try:
        gate_routes.check_suites(suites, None, path)
    except gate_routes.SuiteError as error:
        raise ValueError(f"its suites is malformed: {error}") from error
    gate_config = record.get("gate_config")
    if not (gate_config is None or isinstance(gate_config, str)):
        raise ValueError("its gate_config is neither text nor null")
    gate_config_sha256 = record.get("gate_config_sha256")
    if not (gate_config_sha256 is None or isinstance(gate_config_sha256, str)):
        raise ValueError("its gate_config_sha256 is neither text nor null")
    fact_check = record.get("fact_check")
    if not (fact_check is None or isinstance(fact_check, str)):
        raise ValueError("its fact_check is neither text nor null")
    return {
        **record,
        "suites": suites,
        "gate_config": gate_config,
        "gate_config_sha256": gate_config_sha256,
        "fact_check": fact_check,
    }


@contextmanager
def _record_lock(lock_path: Path, refusal: Exception, wait_seconds: float = 0):
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError as error:
            if time.monotonic() >= deadline:
                raise refusal from error
            time.sleep(LOCK_POLL_SECONDS)
    try:
        yield
    finally:
        os.close(descriptor)
        lock_path.unlink()


def open_loop_record(
    tree: Path,
    unit_id: str,
    branch: str,
    base_sha: str,
    test_command: str,
    pack_check: str | None,
    suites: dict,
    gate_config: str | None,
    gate_config_sha256: str | None = None,
    fact_check: str | None = None,
) -> str:
    root = _tree_root(tree)
    path = _git_dir(root) / LOOP_RECORD_NAME
    lock_path = path.with_name(LOOP_LOCK_NAME)
    refusal = RecordError(_with_fix(
        f"{RECORD_LAUNCHING}: another /motora:forge run, launch or check holds {lock_path} and is using this tree "
        "right now, so nothing was launched.",
        f"let it finish, then run /motora:forge again; if nothing is running, remove {lock_path}.",
    ))
    with _record_lock(lock_path, refusal):
        if path.exists():
            try:
                existing = _read_record(path)
            except ValueError as why:
                raise RecordError(_with_fix(
                    f"{RECORD_UNREADABLE}: {path} is there but cannot be read as a /motora:forge loop record ({why}). "
                    "A /motora:forge run may still be holding this tree, so nothing was launched.",
                    f"look at {path}; once no /motora:forge run is using this tree, remove it and run /motora:forge again.",
                )) from why
            if existing["checked_at"] is None:
                raise RecordError(_with_fix(
                    f"{RECORD_UNCHECKED}: the /motora:forge run of {existing['unit_id']} on {existing['branch']}, "
                    f"started {existing['started_at']}, was never checked. Check it before launching another:\n\n"
                    f"    {check_command(root)}",
                    "run that command, read what it reports, then run /motora:forge again.",
                ))
        launched_at = _utc_now()
        _write_record(path, {
            "unit_id": unit_id,
            "branch": branch,
            "tree": str(root),
            "base_sha": base_sha,
            "test_command": test_command,
            "pack_check": pack_check,
            "fact_check": fact_check,
            "suites": suites,
            "gate_config": gate_config,
            "gate_config_sha256": gate_config_sha256,
            "started_at": launched_at,
            "checked_at": None,
            "problems": [],
        })
        return launched_at


def _is_writer_commit(subject: str, unit_id: str) -> bool:
    return re.match(rf"writer: {re.escape(unit_id)}(?![A-Za-z0-9_])", subject) is not None


def _git_problems(root: Path, record: dict) -> list[dict]:
    problems = []
    current_branch = (_git_output(root, "branch", "--show-current") or "").strip()
    if current_branch != record["branch"]:
        found = f"on {current_branch}" if current_branch else "on no branch"
        problems.append({
            "name": CHECK_WRONG_BRANCH,
            "detail": f"{root} is {found}, not on {record['branch']}, the branch the loop was launched on.",
        })
    subjects = _git_output(root, "log", "--format=%s", f"{record['base_sha']}..HEAD")
    if subjects is None:
        problems.append({
            "name": CHECK_NO_WRITER_COMMIT,
            "detail": f"git cannot list the commits from {record['base_sha']} to HEAD, so no "
                      f"`writer: {record['unit_id']}` commit can be found.",
        })
    elif not any(_is_writer_commit(subject, record["unit_id"]) for subject in subjects.splitlines()):
        problems.append({
            "name": CHECK_NO_WRITER_COMMIT,
            "detail": f"no commit from {record['base_sha']} to HEAD has a subject starting "
                      f"`writer: {record['unit_id']}`.",
        })
    return problems


def _run_recorded_check(command: str, root: Path) -> tuple[int, list[str]]:
    result = subprocess.run(
        command, shell=True, cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    sys.stderr.write(result.stdout)
    printed_lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    return result.returncode, printed_lines or ["it printed nothing"]


def check_loop(tree: Path, lock_wait_seconds: float = 0) -> int:
    if not tree.is_dir():
        raise CheckError(f"Could not check: there is no directory at {tree}.")
    git_dir = _git_dir(tree)
    if git_dir is None:
        raise CheckError(f"Could not check: {tree} is not inside a git worktree, so it has no /motora:forge loop record.")
    path = git_dir / LOOP_RECORD_NAME
    lock_path = git_dir / LOOP_LOCK_NAME
    refusal = CheckError(
        f"Could not check: another /motora:forge run, launch or check holds {lock_path} and is using this tree "
        f"right now. No test was run. If nothing is running, remove {lock_path}."
    )
    with _record_lock(lock_path, refusal, lock_wait_seconds):
        return _check_record(tree, path)


def delivered_attempt(tree: Path) -> dict | None:
    git_dir = _git_dir(tree)
    if git_dir is None:
        return None
    try:
        record = _read_record(git_dir / LOOP_RECORD_NAME)
    except ValueError:
        return None
    return _delivered_attempt(_tree_root(tree), record)


def _delivered_attempt(root: Path, record: dict) -> dict | None:
    attempt = delivery_record.load_attempt(root, record["unit_id"], record.get("attempt"))
    if attempt is None or not delivery_record.is_delivered(attempt):
        return None
    return attempt


def _files_differing_from_head(root: Path, unit_id: str) -> list[str]:
    listing = _git_output(root, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all")
    if listing is None:
        return ["(git status failed, so the tree could not be compared)"]
    attempt_folder = f"{delivery_record.ATTEMPTS_DIRECTORY}/{unit_id}/"
    host_output = re.compile(
        rf"\?\? {re.escape(attempt_folder)}"
        rf"(?:attempt-{delivery_record.ATTEMPT_ID.pattern}|impl--{re.escape(unit_id)}--(?:writer|editor))\.json"
    )
    return [entry[3:] for entry in listing.split("\0") if entry and not host_output.fullmatch(entry)]


def _tested_tree_problem(attempt: dict, differing: list[str], when: str) -> dict:
    return {
        "name": CHECK_TESTED_TREE_DIFFERS,
        "detail": f"{when}, these files differ from {attempt['final_sha'][:12]}, the commit the forge run "
                  f"delivered, so the tests do not show that the delivered commit passes and its record was not "
                  f"published: {', '.join(differing)}",
        "fix": "commit elsewhere, stash or remove what differs, then run the check again; it publishes the record "
               "once the tree matches the delivered commit.",
    }


def _unpublishable_problems(root: Path, record: dict, attempt: dict, when: str) -> list[dict]:
    fix = (
        "return the checkout to that branch and commit, then run the check again; it publishes the record once "
        "they match."
    )
    current_branch = (_git_output(root, "branch", "--show-current") or "").strip()
    if current_branch != record["branch"] or attempt["branch"] != record["branch"]:
        found = f"on {current_branch}" if current_branch else "on no branch"
        return [{
            "name": CHECK_DELIVERY_NOT_PUBLISHED,
            "detail": f"{root} is {found}, not on {record['branch']}, the branch the forge run delivered on, so "
                      "its record was not published.",
            "fix": fix,
        }]
    head = (_git_output(root, "rev-parse", "HEAD") or "").strip()
    if head != attempt["final_sha"]:
        return [{
            "name": CHECK_DELIVERY_NOT_PUBLISHED,
            "detail": f"{record['branch']} is at {head[:12] or 'no commit'}, not at {attempt['final_sha'][:12]}, "
                      "the commit the forge run left, so its record was not published. A commit made after the "
                      "delivery, such as a revert, changes what the record would describe.",
            "fix": fix,
        }]
    if delivery_record.delivered_sha(attempt) is None:
        return []
    differing = _files_differing_from_head(root, record["unit_id"])
    if differing:
        return [_tested_tree_problem(attempt, differing, when)]
    return []


def _publish_delivery(root: Path, record: dict, attempt: dict, problems: list[dict]) -> str | None:
    blockers = _unpublishable_problems(root, record, attempt, "After the tests ran")
    if blockers:
        problems.extend(blockers)
        return None
    built = delivery_record.build(
        root, attempt, [f"{problem['name']}: {problem['detail']}" for problem in problems],
    )
    try:
        return delivery_record.publish(root, record["branch"], attempt["final_sha"], built)
    except ValueError as error:
        problems.append({
            "name": CHECK_DELIVERY_NOT_PUBLISHED,
            "detail": f"the record could not be committed on {attempt['final_sha'][:12]}: {error}",
            "fix": "fix what the message names and run the check again.",
        })
        return None


def _finish_marker(path: Path, record: dict, problems: list[str]) -> None:
    if not problems:
        path.unlink()
        return
    _write_record(path, {**record, "checked_at": _utc_now(), "problems": problems})


def _finish_published_delivery(path: Path, record: dict, attempt: dict, published: bytes) -> int:
    try:
        outcome = json.loads(published)["check"]
        clean = outcome["clean"] is True
        problems = [str(problem) for problem in outcome["problems"]]
    except (ValueError, KeyError, TypeError) as error:
        raise CheckError(
            f"Could not check: the record published for attempt {attempt['attempt']} cannot be read ({error}). "
            "No test was run."
        ) from error
    if not clean and not problems:
        problems = ["the published record says the check was not clean and lists no problem"]
    _finish_marker(path, record, [] if clean else problems)
    print(json.dumps({
        "clean": clean,
        "unit_id": record["unit_id"],
        "branch": record["branch"],
        "delivery": _delivery_report(record, attempt, None),
        "problems": problems,
    }))
    print(
        f"The record of this delivery was already committed, so nothing was added and no test was run. "
        f"The check that published it found {'no problem' if clean else 'these problems'}."
        + "".join(f"\n{problem}" for problem in problems),
        file=sys.stderr,
    )
    return 0 if clean else 1


def _delivery_report(record: dict, attempt: dict, commit: str | None) -> dict:
    return {
        "attempt": attempt["attempt"],
        "record": delivery_record.record_path(record["unit_id"], attempt["attempt"]),
        "published_now": commit,
    }


def _recorded_loop(path: Path, action: str) -> dict:
    if not path.exists():
        raise CheckError(f"Nothing to {action}: there is no /motora:forge loop record at {path}.")
    try:
        return _read_record(path)
    except ValueError as why:
        raise CheckError(
            f"Could not {action}: {path} cannot be read as a /motora:forge loop record ({why}). No test was run."
        ) from why


def preview_replay(tree: Path) -> int:
    if not tree.is_dir():
        raise CheckError(f"Could not replay: there is no directory at {tree}.")
    git_dir = _git_dir(tree)
    if git_dir is None:
        raise CheckError(f"Could not replay: {tree} is not inside a git worktree, so it has no /motora:forge loop record.")
    lock_path = git_dir / LOOP_LOCK_NAME
    if not lock_path.exists():
        raise CheckError(
            f"Could not replay: no /motora:forge run holds {lock_path}, and --replay runs only inside a run's lock. "
            "No test was run."
        )
    record = _recorded_loop(git_dir / LOOP_RECORD_NAME, "replay")
    root = _tree_root(tree)
    problems = _git_problems(root, record)
    if problems:
        listed = " ".join(f"{problem['name']}: {problem['detail']}" for problem in problems)
        raise CheckError(f"Could not replay: {listed} No test was run.")
    try:
        gate_routes.config_changed(root, record["base_sha"], record["gate_config"], record["gate_config_sha256"])
    except gate_routes.RoutesError as error:
        raise CheckError(f"Could not replay: {error}. No test was run.") from error
    candidates = []
    if red_on_base.no_new_behavior_reason(root, record) is None:
        base_replay = red_on_base.replay(root, record)
        try:
            candidates = red_on_base.load_only_candidates(root, base_replay)
        except red_on_base.ReplayError as error:
            raise CheckError(f"Could not replay: {error}.") from error
    print(json.dumps({"unit_id": record["unit_id"], "candidates": candidates}))
    return 0


def _vouch_identity(entry: dict) -> tuple:
    return tuple(entry.get(name) for name in red_on_base.VOUCH_IDENTITY)


def _attested_vouches(root: Path, record: dict) -> tuple[list[dict], list[tuple], str | None]:
    attestation = record.get("editor_attestation")
    if not isinstance(attestation, dict):
        return [], [], "this launch's loop record holds no editor attestation"
    if attestation.get("unit_id") != record["unit_id"]:
        return [], [], "the editor attestation names another unit"
    delivered_sha = attestation.get("delivered_sha")
    if not isinstance(delivered_sha, str) or not red_on_base.only_record_commits_since(root, delivered_sha):
        return [], [], "HEAD moved after the host recorded the editor's handoff"
    disposition = attestation.get("disposition")
    if disposition not in DISPOSITIONS_THAT_KEEP_A_VOUCH:
        return [], [], f"the editor's pass ended `{disposition}`, so its handoff does not describe the delivered tree"
    try:
        handoff_bytes = editor_handoff_path(root, record["unit_id"]).read_bytes()
    except OSError:
        return [], [], "the editor's handoff file cannot be read"
    if hashlib.sha256(handoff_bytes).hexdigest() != attestation.get("handoff_sha256"):
        return [], [], "the editor's handoff file is not the one the host recorded"
    try:
        handoff = json.loads(handoff_bytes)
    except ValueError:
        return [], [], "the editor's handoff file is not JSON"
    vouches = handoff.get("load_failure_vouches") if isinstance(handoff, dict) else None
    if not isinstance(vouches, list):
        vouches = []
    offered = attestation.get("offered")
    if not isinstance(offered, list):
        offered = []
    return (
        [vouch for vouch in vouches if isinstance(vouch, dict)],
        [_vouch_identity(entry) for entry in offered if isinstance(entry, dict)],
        None,
    )


def _vouch_refusal(was_offered: bool, matching: list[dict]) -> str | None:
    if not was_offered:
        return "the editor was not shown this test"
    if not matching:
        return "the editor's handoff holds no vouch for it"
    if len(matching) > 1:
        return f"the editor's handoff holds {len(matching)} entries for it"
    vouch = matching[0]
    if vouch.get("verdict") != VOUCHED:
        return "the editor did not vouch for it"
    for name in VOUCH_TEXT_FIELDS:
        if not isinstance(vouch.get(name), str) or not vouch[name].strip():
            return f"the vouch leaves `{name}` empty"
    return None


def _read_vouches(root: Path, record: dict, base_replay: dict) -> tuple[list[dict], list[dict]]:
    cases = red_on_base.load_only_cases(base_replay)
    vouches, offered, refusal = _attested_vouches(root, record)
    listed = []
    answered = set()
    for case in cases:
        identity = _vouch_identity(case)
        matching = [vouch for vouch in vouches if _vouch_identity(vouch) == identity]
        reason = refusal or _vouch_refusal(identity in offered, matching)
        only_vouch = matching[0] if len(matching) == 1 else {}
        entry = {**case, "accepted": reason is None}
        for name in VOUCH_TEXT_FIELDS:
            entry[name] = only_vouch.get(name) if isinstance(only_vouch.get(name), str) else ""
        if reason is not None:
            entry["reason"] = reason
        if identity in offered:
            answered.add(identity)
        listed.append(entry)
    unmatched = [vouch for vouch in vouches if _vouch_identity(vouch) not in answered]
    _mark_cut_cases(root, record, listed)
    return listed, unmatched


def _mark_cut_cases(root: Path, record: dict, listed: list[dict]) -> None:
    unvouched_by_file = {}
    for entry in listed:
        if not entry["accepted"]:
            unvouched_by_file.setdefault(entry["file"], []).append(entry)
    for path, entries in unvouched_by_file.items():
        if red_on_base.delivered_blob(root, path) in (None, entries[0]["pinned_blob"]):
            continue
        reported, run_reason = red_on_base.delivered_cases(root, record, path, entries[0]["runner"])
        for entry in entries:
            if run_reason is not None:
                entry["reason"] += f"; the run of the delivered file could not show the test was cut ({run_reason})"
            elif (entry["classname"], entry["name"]) not in reported:
                entry["cut"] = True


def _check_record(tree: Path, path: Path) -> int:
    record = _recorded_loop(path, "check")

    root = _tree_root(tree)
    attempt = _delivered_attempt(root, record)
    publishing = False
    if attempt is not None:
        published = delivery_record.published_bytes(root, record["unit_id"], attempt["attempt"])
        if published is not None and record["checked_at"] is None:
            return _finish_published_delivery(path, record, attempt, published)
        publishing = published is None
    problems = _unpublishable_problems(root, record, attempt, "Before any test ran") if publishing else []
    publishable = not problems
    if publishable:
        problems = _git_problems(root, record)
    tests = []
    packs = None
    if record["pack_check"] is not None:
        packs = {"command": record["pack_check"], "exit_code": None}
    facts = None
    if record["fact_check"] is not None:
        facts = {"command": record["fact_check"], "exit_code": None}
    base_replay = red_on_base.not_run("a git check failed, so no test ran")
    scan = marker_scan.not_scanned("a git check failed, so no test file was scanned")
    spec = spec_drift.not_assessed("a git check failed, so the spec was not read")

    if not problems:
        try:
            changed = gate_routes.changed_files(root, record["base_sha"])
            gate_config_changed = gate_routes.config_changed(
                root, record["base_sha"], record["gate_config"], record["gate_config_sha256"],
            )
        except gate_routes.RoutesError as error:
            raise CheckError(f"Could not check: {error}. No test was run.") from error
        if gate_config_changed:
            problems.append(_gate_config_changed_problem(record))
        routes, _unclaimed = gate_routes.route(record["suites"], record["test_command"], changed)
        tests = gate_routes.run(root, routes)
        for test_run in tests:
            if test_run["exit_code"] != 0:
                problems.append(_tests_failed_problem(test_run))
        if packs is not None:
            packs["exit_code"], lines = _run_recorded_check(packs["command"], root)
            if packs["exit_code"] != 0:
                problems.append({
                    "name": CHECK_PACKS_FAILED,
                    "detail": f"the pack check exited {packs['exit_code']}: {lines[0]}",
                })
        if facts is not None:
            facts["exit_code"], lines = _run_recorded_check(facts["command"], root)
            if facts["exit_code"] != 0:
                failure_line = next((line for line in lines if not line.startswith("warning: ")), lines[0])
                problems.append({
                    "name": CHECK_FACTS_FAILED,
                    "detail": f"the engine fact check exited {facts['exit_code']}: {failure_line}",
                })
        base_replay = red_on_base.replay(root, record)
        declared_reason = red_on_base.no_new_behavior_reason(root, record)
        if "files" in base_replay:
            base_replay["vouches"], base_replay["unmatched_vouches"] = [], []
            if declared_reason is None:
                base_replay["vouches"], base_replay["unmatched_vouches"] = _read_vouches(root, record, base_replay)
        problems.extend(_replay_problems(base_replay, declared_reason))
        scan = marker_scan.scan(root, record)
        problems.extend(_marker_problem(marker) for marker in scan["markers"])
        spec = spec_drift.check_block(root, record)

    published_now = None
    if publishing and publishable:
        published_now = _publish_delivery(root, record, attempt, problems)

    clean = not problems
    _finish_marker(path, record, [f"{problem['name']}: {problem['detail']}" for problem in problems])

    print(json.dumps({
        "clean": clean,
        "unit_id": record["unit_id"],
        "branch": record["branch"],
        **({} if attempt is None else {"delivery": _delivery_report(record, attempt, published_now)}),
        "tests": tests,
        "packs": packs,
        "facts": facts,
        "problems": problems,
        "base_replay": base_replay,
        "scan": scan,
        "spec": spec,
    }))
    pinned_changed = base_replay.get("pinned_changed", [])
    if pinned_changed:
        file_kind = "pinned" if base_replay.get("test_data") else "test"
        listed = "\n".join(f"  {entry['change']}: {entry['path']}" for entry in pinned_changed)
        print(
            f"These {file_kind} files changed after the unit's first writer commit. They do not hold the unit, "
            f"but a person should read each change before the branch is pushed:\n{listed}",
            file=sys.stderr,
        )
    hollow = [entry for entry in scan["assertions"] if entry["test"] is not None]
    if hollow:
        listed = "\n".join(f"  {entry['finding']}: {entry['path']}::{entry['test']}" for entry in hollow)
        print(
            "These new or changed tests assert nothing about the code, or only that a mock was called. They do "
            f"not hold the unit, but a person should read each one before the branch is pushed:\n{listed}",
            file=sys.stderr,
        )
    if not clean:
        sentences = "\n".join(_problem_sentence(problem) for problem in problems)
        fix = (
            "fix what each problem names and run the check again; until it passes, tell the user before "
            "the branch is pushed."
        )
        if any(problem["name"] == CHECK_GATE_CONFIG_CHANGED for problem in problems):
            fix += (
                f" Checking again cannot clear {CHECK_GATE_CONFIG_CHANGED}: once a person has read that change, "
                f"delete {path} or launch the unit again."
            )
        print(_with_fix(f"The /motora:forge unit {record['unit_id']} is not clean.\n{sentences}", fix), file=sys.stderr)
        return 1
    return 0


def _problem_sentence(problem: dict) -> str:
    sentence = f"{problem['name']}: {problem['detail']}"
    if "fix" in problem:
        return _with_fix(sentence, problem["fix"])
    return sentence


def _replay_problems(base_replay: dict, declared_reason: str | None) -> list[dict]:
    if "files" not in base_replay:
        return [_not_replayed_problem([f"no test file could be listed: {base_replay['reason']}"])]
    in_scope = base_replay["files"] + base_replay["edited"]
    problems = []
    unassessed = [f"{entry['path']}: {entry['reason']}" for entry in in_scope if entry["reason"] is not None]
    if unassessed:
        problems.append(_not_replayed_problem(unassessed))
    cases = list(red_on_base.assessed_cases(base_replay))
    red_cases = [
        red_on_base.case_name((case["classname"], case["name"]))
        for case in cases if case["outcome"] in red_on_base.FAILING_OUTCOMES
    ]
    if declared_reason is not None and red_cases:
        problems.append({
            "name": CHECK_DECLARED_TESTS_RED,
            "detail": f"the unit's spec entry declares no new behavior ({declared_reason}), yet "
                      f"{', '.join(red_cases)} fails on {base_replay['unit_base']}, the commit this unit started from.",
            "fix": "rebuild from the unit base. If the unit adds behavior, first remove the `No new behavior` line "
                   "from its approved spec. Otherwise, make the test pass on base.",
        })
    if declared_reason is None and base_replay["verdict"] == red_on_base.PASS_ON_BASE:
        passing = list(dict.fromkeys(
            case["path"] for case in cases if case["outcome"] == red_on_base.CASE_PASSED_ON_BASE
        ))
        problems.append({
            "name": CHECK_TESTS_PASS_ON_BASE,
            "detail": f"every new case in {', '.join(passing)} passed on {base_replay['unit_base']}, "
                      "the commit this unit started from.",
            "fix": "rebuild from the unit base with a new test that fails there, or first declare "
                   "`- **No new behavior:** <reason>` in its approved spec.",
        })
    not_vouched = [
        entry for entry in base_replay.get("vouches", []) if not entry["accepted"] and not entry.get("cut")
    ]
    if not_vouched:
        listed = "".join(
            f"\n  {entry['file']}: {red_on_base.case_name((entry['classname'], entry['name']))} ({entry['reason']})"
            for entry in not_vouched
        )
        problems.append({
            "name": CHECK_LOAD_FAILURE_NOT_VOUCHED,
            "detail": f"these new tests could not load on {base_replay['unit_base']}, the commit this unit started "
                      f"from, and no accepted editor vouch covers them:{listed}",
            "fix": "the editor must vouch for each listed test or cut it. Rebuild from the unit base, so the "
                   "editor is shown each one and either vouches for the text that was replayed or deletes the "
                   "test. Or change the test so it loads on base and fails in its body there.",
        })
    return problems


def _marker_problem(marker: dict) -> dict:
    return {
        "name": CHECK_TEST_MARKERS_ADDED,
        "detail": f"{marker['path']}:{marker['line']} {marker['kind']}",
        "fix": "remove the marker so the test runs, and check again. This unit added that line to a test file, "
               "and it skips a test or runs only some of them.",
    }


def _not_replayed_problem(reasons: list[str]) -> dict:
    listed = "".join(f"\n  {reason}" for reason in reasons)
    return {
        "name": CHECK_TESTS_NOT_REPLAYED,
        "detail": f"Studio could not show that this unit's new tests fail without its change:{listed}",
        "fix": "fix the listed reasons and check again. If the fix changes the gate config or pinned tests, "
               "rebuild from the unit base with those fixes in place.",
    }


def _tests_failed_problem(test_run: dict) -> dict:
    if test_run["suite"] is None:
        named = "the default test command"
    else:
        named = f"the {test_run['suite']} suite's command"
    return {
        "name": CHECK_TESTS_FAILED,
        "detail": f"{named} `{test_run['command']}` exited {test_run['exit_code']}.",
    }


def _gate_config_changed_problem(record: dict) -> dict:
    return {
        "name": CHECK_GATE_CONFIG_CHANGED,
        "detail": f"{record['gate_config']} changed since {record['base_sha']}, so the next launch on this branch "
                  "would be gated by a config this unit wrote; a person should read that change.",
    }


_SPEC_REFUSAL_FIXES = {
    spec_rules.MISSING_FILE: "pass the spec's path, or a slug whose file is in specs/ or .studio/specs/.",
    spec_rules.NO_BUILD_PLAN: "give the spec a `## Build Plan` section, or run /motora:forge without --spec to build "
                              "the unit ungraded against its title.",
    spec_rules.UNKNOWN_UNIT: "pass --unit with one of the unit ids listed above.",
    spec_rules.AMBIGUOUS_UNIT: "pass --unit with one of the unit ids listed above; if an id opens two entries, "
                               "rename one of them in the spec.",
    spec_rules.UNRUNNABLE_UNIT_ID: "rename the unit in the spec's Build Plan to lower-case letters, digits and "
                                   "underscores before its first build.",
    spec_rules.NO_CRITERIA: "add `- [ ]` acceptance criteria to the unit's Build Plan entry, or run /motora:forge "
                            "without --spec to build it ungraded against its title.",
    spec_rules.BAD_OBSERVE_MARKER: "rewrite the marker as (observe: `<arguments>`) with balanced quotes and at least "
                                   "one argument, or remove it.",
}


class SpecUnitError(ValueError):
    pass


def _spec_candidates(spec: str) -> list[Path]:
    file_name = spec if spec.endswith(".md") else f"{spec}.md"
    return list(dict.fromkeys([
        Path(spec),
        Path(file_name),
        Path("specs") / file_name,
        Path(".studio") / "specs" / file_name,
    ]))


def resolve_spec_unit(spec: str, unit_id: str | None) -> dict:
    candidates = _spec_candidates(spec)
    spec_path = next((candidate for candidate in candidates if candidate.is_file()), None)
    try:
        if spec_path is None:
            tried = ", ".join(str(candidate) for candidate in candidates)
            raise spec_rules.UnitRefusal(spec_rules.MISSING_FILE, f"no spec file at any of: {tried}.")
        spec_text = spec_path.read_text(encoding="utf-8")
        resolved = spec_rules.unit_criteria(spec_text, unit_id)
    except spec_rules.UnitRefusal as refusal:
        where = "" if spec_path is None else f" ({spec_path})"
        raise SpecUnitError(_with_fix(f"{refusal}{where}", _SPEC_REFUSAL_FIXES[refusal.reason])) from refusal
    return {
        "unit_id": resolved.unit_id,
        "acceptance_criteria": resolved.acceptance_criteria,
        "spec_file": str(spec_path),
        "spec_status": parse_frontmatter(spec_text).get("status") or None,
    }


def no_grader_message(config_path: Path | None) -> str:
    config = str(config_path) if config_path is not None else "the loop config"
    return _with_fix(
        f'no-grader: Forge requires an independent editor, but [editor] mandate is "off" in {config}.',
        f'set [editor] mandate = "contrarian" in {config}.',
    )


def _parse_arguments(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="impl_loop.py",
        description="Print the implementation loop's runtime knobs as JSON.",
    )
    parser.add_argument(
        "config_path",
        nargs="?",
        help="Explicit path to a loop config .toml (default: the resolution chain).",
    )
    parser.add_argument(
        "--work-dir",
        help="Directory the loop's agents must work in; must be a git worktree of this repo.",
    )
    parser.add_argument(
        "--branch",
        help="Branch the loop is about to commit to; the tree must be clean and on it.",
    )
    parser.add_argument(
        "--unit",
        help="The unit this launch builds; --branch needs it, or a --spec planning exactly one unit.",
    )
    parser.add_argument(
        "--spec",
        help="The spec the unit comes from; with no --unit, its Build Plan must hold exactly one unit.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="After a /motora:forge run: run the recorded suites the unit's changes fall under, plus the default, and say whether the unit is clean.",
    )
    parser.add_argument(
        "--replay",
        action="store_true",
        help="Inside a /motora:forge run's lock: replay the unit's new tests on its base and print the cases that only failed to load there. Writes nothing.",
    )
    args = parser.parse_args(argv[1:])
    if args.check or args.replay:
        flag = "--check" if args.check else "--replay"
        if args.config_path or args.branch or args.unit or args.spec or (args.check and args.replay):
            parser.error(f"{flag} takes only --work-dir.")
        return args
    if args.branch and not (args.unit or args.spec):
        parser.error(_MISSING_UNIT_ID_MESSAGE)
    return args


def _launch(args: argparse.Namespace) -> str:
    path = Path(args.config_path) if args.config_path else None
    unit = resolve_spec_unit(args.spec, args.unit) if args.spec else None
    knobs = load_knobs(path)
    if unit is not None:
        if not knobs["editor_enabled"]:
            raise SpecUnitError(no_grader_message(_resolve_config_path(path, STUDIO_ROOT)))
        knobs.update(unit)
    unit_id = unit["unit_id"] if unit is not None else args.unit

    if args.work_dir:
        knobs["work_dir"] = str(validate_work_dir(args.work_dir))

    if unit is not None:
        sentence = spec_drift.launch_sentence(Path(knobs["work_dir"]) if args.work_dir else Path.cwd(), unit["spec_file"])
        if sentence is not None:
            print(sentence, file=sys.stderr)

    if args.branch:
        tree_being_built = Path(knobs["work_dir"]) if args.work_dir else Path.cwd()
        knobs["branch"] = validate_branch(tree_being_built, args.branch)
        knobs["base_sha"] = subprocess.check_output(
            ["git", "-C", tree_being_built, "rev-parse", "HEAD"], text=True,
        ).strip()
        knobs["gate_command"] = gate_command(_resolve_config_path(path, STUDIO_ROOT).resolve(), knobs["base_sha"])
        knobs["launched_at"] = open_loop_record(
            tree_being_built,
            unit_id=unit_id,
            branch=knobs["branch"],
            base_sha=knobs["base_sha"],
            test_command=knobs["test_command"],
            pack_check=pack_check_command(path),
            suites=knobs["suites"],
            gate_config=knobs["gate_config"],
            gate_config_sha256=_gate_config_digest(tree_being_built, knobs["gate_config"]),
            fact_check=fact_check_command(knobs["static_checks"], knobs["base_sha"]),
        )

    return json.dumps(knobs)


def _cli(argv: List[str]) -> str:
    return _launch(_parse_arguments(argv))


def main(argv: List[str]) -> int:
    args = _parse_arguments(argv)
    if args.check or args.replay:
        tree = Path(args.work_dir).expanduser().resolve() if args.work_dir else Path.cwd()
        try:
            return check_loop(tree) if args.check else preview_replay(tree)
        except CheckError as error:
            print(error, file=sys.stderr)
            return 2
    try:
        print(_launch(args))
    except (WorkDirError, BranchError, LoopConfigError, RecordError, SpecUnitError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
